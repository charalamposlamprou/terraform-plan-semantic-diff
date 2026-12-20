import json

import pytest
from conftest import plan, resource, update

from plan_diff.cli import main


def write_plan(tmp_path, name, doc):
    path = tmp_path / name
    path.write_text(json.dumps(doc))
    return path


def analyze(tmp_path, env, doc, *extra):
    out = tmp_path / f"{env}.report.json"
    code = main(
        ["analyze", env, str(write_plan(tmp_path, f"{env}.json", doc)), "-o", str(out), *extra]
    )
    return code, out


def test_analyze_writes_a_report(tmp_path):
    code, out = analyze(tmp_path, "staging", plan(update("aws_x.a", {"v": 1}, {"v": 2})))
    assert code == 0 and json.loads(out.read_text())["env"] == "staging"


def test_analyze_exits_1_for_an_errored_plan_but_writes_the_report(tmp_path):
    code, out = analyze(tmp_path, "staging", plan(errored=True))
    assert code == 1 and json.loads(out.read_text())["errored"] is True


def test_analyze_reads_plan_text_and_config(tmp_path):
    text = tmp_path / "plan.txt"
    text.write_text('  ~ value = "plain-old" -> "plain-new"\n')
    config = tmp_path / "cfg.yaml"
    config.write_text("sensitiveAttributes: [aws_ssm_parameter.value]\n")
    doc = plan(update("aws_ssm_parameter.a", {"value": "plain-old"}, {"value": "plain-new"}))
    code, out = analyze(tmp_path, "staging", doc, "--text", str(text), "--config", str(config))
    assert code == 0 and "plain-old" not in out.read_text()


@pytest.mark.parametrize(
    "doc,args",
    [
        ("not json", ()),
        ({"no": "format_version"}, ()),
        (plan(), ("--config", "BAD")),
    ],
)
def test_analyze_exits_2_on_bad_input(tmp_path, capsys, doc, args):
    if args:
        (tmp_path / "BAD").write_text("unknownKey: 1\n")
        args = ("--config", str(tmp_path / "BAD"))
    path = tmp_path / "p.json"
    path.write_text(doc if isinstance(doc, str) else json.dumps(doc))
    assert main(["analyze", "staging", str(path), "-o", str(tmp_path / "r.json"), *args]) == 2
    assert not (tmp_path / "r.json").exists()
    assert "not json" not in capsys.readouterr().err


def test_analyze_rejects_bad_environment_names(tmp_path):
    code, _ = analyze(tmp_path, "prod;rm", plan())
    assert code == 2


@pytest.fixture
def reports(tmp_path):
    docs = {
        "staging": plan(update("aws_x.a", {"v": 1}, {"v": 2})),
        "production": plan(
            update("aws_x.a", {"v": 1}, {"v": 2}),
            update("aws_iam_role.ci", {"p": "a"}, {"p": "b"}),
        ),
        "dev": plan(resource("aws_s3_bucket.data", ["delete"], {"id": "x"}, None)),
    }
    return {env: analyze(tmp_path, env, doc)[1] for env, doc in docs.items()}


@pytest.mark.parametrize(
    "envs,fail_on,expected",
    [
        (("staging",), "warning", 0),
        (("staging", "production"), "never", 0),
        (("staging", "production"), "caution", 0),
        (("staging", "production"), "warning", 1),
        (("dev",), "caution", 1),
        (("dev",), "never", 0),
    ],
)
def test_render_fail_on(reports, tmp_path, envs, fail_on, expected):
    out = tmp_path / "comment.md"
    args = ["render", *(str(reports[e]) for e in envs), "-o", str(out), "--fail-on", fail_on]
    assert main(args) == expected
    assert out.read_text().startswith("<!-- terraform-plan-semantic-diff:v1 -->\n")


def test_render_exits_1_when_a_plan_errored(tmp_path):
    _, out = analyze(tmp_path, "staging", plan(errored=True))
    assert main(["render", str(out)]) == 1


def test_render_writes_the_full_review_to_the_step_summary(reports, tmp_path, monkeypatch, capsys):
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    assert main(["render", str(reports["staging"]), "--head", "f" * 40]) == 0
    printed = capsys.readouterr().out
    assert summary.read_text().strip() == printed.strip()
    assert "head <code>fffffff</code>" in printed


def test_render_exits_2_on_invalid_or_duplicate_reports(reports, tmp_path, capsys):
    bad = tmp_path / "bad.json"
    bad.write_text('{"version": 1}')
    assert main(["render", str(bad)]) == 2
    assert main(["render", str(reports["staging"]), str(reports["staging"])]) == 2
    assert "Rendering failed" in capsys.readouterr().err
