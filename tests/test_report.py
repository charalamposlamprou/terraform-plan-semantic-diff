import copy
import re

import pytest
from conftest import output, plan, resource, update

from plan_diff.analyze import analyze
from plan_diff.report import COMMENT_LIMIT, MARKER, NO_CHANGES, markdown, validate
from plan_diff.summary import summary_rows

SG_BEFORE = {"ingress": [{"cidr_blocks": ["10.20.0.0/16"]}]}
SG_AFTER = {"ingress": [{"cidr_blocks": ["0.0.0.0/0"]}]}


def report(env, *changes, text=None, **extra):
    return analyze(env, plan(*changes, **extra), text)


def table_lines(body):
    return [line for line in body.split("\n") if line.startswith("| **")]


def test_no_changes():
    body = markdown([report("staging"), report("production")], "a" * 40)
    assert body.startswith(MARKER + "\n")
    assert NO_CHANGES in body and "<code>staging</code>, <code>production</code>" in body
    assert "| What changed |" not in body


def test_counts_table_and_headline():
    body = markdown(
        [
            report("production", resource("aws_x.a", ["create"], None, {"n": 1})),
            report("staging", update("aws_x.b", {"n": 1}, {"n": 2})),
        ],
        "0123456789abcdef" * 2 + "01234567",
    )
    assert "**2 resource changes** · 2 environments · head <code>0123456</code>" in body
    # Environments in natural order, whatever order the reports came in.
    assert (
        "| <code>staging</code> | 0 | 1 | 0 | 0 | 0 | 0 |\n| <code>production</code> | 1 | 0"
        in body
    )
    assert "✅ No risky changes found." in body


def test_identical_changes_across_environments_collapse():
    sg = update("aws_security_group.bastion", SG_BEFORE, SG_AFTER)
    body = markdown([report("staging", sg), report("production", sg)])
    rows = table_lines(body)
    assert rows == [
        "| **Update** <code>aws_security_group.bastion</code>: "
        "<code>ingress&#91;0&#93;.cidr_blocks&#91;0&#93;</code> 10.20.0.0/16 → 0.0.0.0/0 "
        "| <code>staging</code>, <code>production</code> |"
    ]
    warning = [line for line in body.split("\n") if "Internet exposure" in line]
    assert len(warning) == 1 and warning[0].endswith(
        "<code>staging</code>, <code>production</code>"
    )


def test_different_values_get_their_own_rows():
    body = markdown(
        [
            report(
                "staging", update("aws_ecs_service.api", {"desired_count": 2}, {"desired_count": 3})
            ),
            report(
                "production",
                update("aws_ecs_service.api", {"desired_count": 6}, {"desired_count": 3}),
            ),
        ]
    )
    assert len(table_lines(body)) == 2


def test_creates_collapse_by_address():
    def policy(env):
        return resource("aws_iam_policy.ci", ["create"], None, {"name": f"ci-{env}"})

    body = markdown(
        [report("staging", policy("staging")), report("production", policy("production"))]
    )
    assert table_lines(body) == [
        "| **Create** <code>aws_iam_policy.ci</code> | <code>staging</code>, <code>production</code> |"
    ]


def test_inline_fields_are_capped():
    change = update("aws_x.a", {k: 1 for k in "abcde"}, {k: 2 for k in "abcde"})
    (row,) = table_lines(markdown([report("staging", change)]))
    assert row.count("1 → 2") == 3 and "+2 more" in row


def test_replace_row_shows_what_forces_it():
    change = resource(
        "aws_instance.bastion",
        ["delete", "create"],
        {"ami": "ami-1", "hibernation": False},
        {"ami": "ami-2"},
        replace_paths=[["ami"]],
    )
    (row,) = table_lines(markdown([report("staging", change)]))
    assert "<code>ami</code> ami-1 → ami-2 (forces replacement) |" in row
    assert "hibernation" not in row


def test_rows_sort_risky_first_then_by_action():
    body = markdown(
        [
            report(
                "production",
                update("aws_x.plain", {"a": 1}, {"a": 2}),
                resource("aws_x.new", ["create"], None, {"a": 1}),
                resource("aws_x.moved", ["no-op"], {}, {}, previous_address="aws_x.old"),
                update("aws_ecs_service.api", {"desired_count": 6}, {"desired_count": 3}),
                resource("aws_x.gone", ["delete"], {"a": 1}, None),
                resource("aws_s3_bucket.data", ["delete"], {"a": 1}, None),
                outputs={"ip": output(["update"], "1.1.1.1", "2.2.2.2")},
            )
        ]
    )
    order = [re.search(r"<code>([^<]+)</code>", row)[1] for row in table_lines(body)]
    assert order == [
        "aws_s3_bucket.data",
        "aws_x.gone",
        "aws_ecs_service.api",
        "aws_x.new",
        "aws_x.plain",
        "aws_x.old",
        "ip",
    ]


def test_caution_and_warning_boxes():
    body = markdown(
        [
            report("production", resource("aws_s3_bucket.data", ["delete"], {"a": 1}, None)),
            report("staging", errored=True),
        ]
    )
    caution = body.index("> [!CAUTION]")
    assert caution < body.index("| What changed |")
    assert (
        "> - Plan failed. Changes shown for this environment may be incomplete · <code>staging</code>"
        in body
    )
    assert "> - Destroys stateful <code>aws_s3_bucket.data</code> · <code>production</code>" in body
    assert "[!WARNING]" not in body


def test_moves_outputs_and_sensitive_values_read_well():
    body = markdown(
        [
            report(
                "staging",
                resource(
                    "aws_nat_gateway.main",
                    ["no-op"],
                    {},
                    {},
                    previous_address="aws_nat_gateway.this",
                ),
                outputs={"conn": output(["update"], "a-secret", "b-secret", sensitive=True)},
            )
        ]
    )
    assert "**Move** <code>aws_nat_gateway.this</code> → <code>aws_nat_gateway.main</code>" in body
    assert "**Output** <code>conn</code> changed (value hidden)" in body
    assert "# aws_nat_gateway.this has moved to aws_nat_gateway.main" in body


def test_full_changes_use_terraform_style_diffs():
    change = update(
        "aws_iam_policy.ci", {"policy": '{"a":1}', "path": "/"}, {"policy": '{"a":2}', "path": "/"}
    )
    body = markdown([report("staging", change)])
    assert "<details><summary>Full changes by environment</summary>" in body
    assert "```diff\n# aws_iam_policy.ci will be updated in-place\n" in body
    assert '-  policy = jsonencode({"a":1})\n+  policy = jsonencode({"a":2})' in body


def test_plan_output_is_collapsed_per_environment():
    body = markdown(
        [
            report(
                "production",
                update("aws_x.a", {"a": 1}, {"a": 2}),
                text="\x1b[1mPlan:\x1b[0m 0 to add",
            )
        ]
    )
    assert (
        "<details><summary>Plan output — <code>production</code></summary>\n\n```text\nPlan: 0 to add\n```"
        in body
    )


def test_untrusted_text_is_escaped():
    address = 'aws_x.a["<img src=x>|@octocat"]'
    change = update(address, {"v": "</details>"}, {"v": "`|<b>@team"})
    body = markdown([report("staging", change)])
    table = body.split("<details>")[0]
    for raw in ("<img", "@octocat", "@team", "<b>", "</details>"):
        assert raw not in table
    # Inside code fences the text stays as is; GitHub does not parse HTML or mentions there.
    assert body.count("</details>") == 2
    assert all(line.count(" | ") <= 2 for line in table_lines(body))


def test_fences_outgrow_backtick_runs():
    change = update("aws_x.a", {"v": "a"}, {"v": "````` break out"})
    body = markdown([report("staging", change)], limit=COMMENT_LIMIT)
    assert "\n``````diff\n" in body


def test_control_characters_stay_on_one_line():
    change = update("aws_x.a", {"v": "a"}, {"v": "line\nbreak‮"})
    body = markdown([report("staging", change)])
    assert "‮" not in body


def big_reports(text=True):
    changes = [update(f"aws_x.r{i}", {"v": "a" * 300}, {"v": "b" * 300}) for i in range(150)]
    return [
        report(env, *changes, text=("x" * 100 + "\n") * 400 if text else None)
        for env in ("staging", "production")
    ]


def test_size_budget_drops_plan_text_first():
    reports = [
        report(env, update("aws_x.a", {"v": 1}, {"v": 2}), text="y" * 40_000)
        for env in ("staging", "production")
    ]
    body = markdown(reports)
    assert len(body) <= COMMENT_LIMIT
    assert "_Plan output is left out to fit GitHub's comment size limit." in body
    assert "# aws_x.a will be updated in-place" in body


def test_size_budget_cuts_details_then_table():
    body = markdown(big_reports())
    assert len(body) <= COMMENT_LIMIT
    assert re.search(r"_[0-9]+ more change blocks are left out to fit", body)
    assert "| What changed |" in body
    full = markdown(big_reports(), limit=1_000_000)
    assert "Plan output — <code>production</code>" in full and "left out" not in full


def test_validation_rejects_tampered_reports():
    good = report("staging", update("aws_x.a", {"v": 1}, {"v": 2}))
    validate(good)
    tampered = []
    for mutate in (
        lambda r: r.update(extra=1),
        lambda r: r.update(env="bad env"),
        lambda r: r["changes"][0].update(action="explode"),
        lambda r: r["changes"][0]["fields"][0].append("x"),
        lambda r: r["risks"].append(["warning", "stateful", "a", "", "", "", "delete"]),
        lambda r: r["risks"].append(["caution", "drift", "a", "", "", "", "update:0"]),
        lambda r: r["counts"].update(add=-1),
        lambda r: r.update(plan_text=5),
    ):
        bad = copy.deepcopy(good)
        mutate(bad)
        tampered.append(bad)
    for bad in tampered:
        with pytest.raises(ValueError):
            validate(bad)
    with pytest.raises(ValueError):
        markdown([good, copy.deepcopy(good)])


def test_summary_rows_are_plain_pairs():
    rows = summary_rows([report("staging", update("aws_x.a", {"v": 1}, {"v": 2}))])
    assert rows == [
        ("**Update** <code>aws_x.a</code>: <code>v</code> 1 → 2", "<code>staging</code>")
    ]
