import json

from conftest import output, plan, resource, update

from plan_diff.analyze import analyze, serialise
from plan_diff.config import Config
from plan_diff.fields import ABSENT, UNKNOWN
from plan_diff.redact import REDACTED, Secrets, collect, display, plan_text

SECRET = "hunter2-Example-Secret"


def fields(report, address):
    return {
        row[0]: row[1:3]
        for c in report["changes"]
        if c["address"] == address
        for row in c["fields"]
    }


def test_displays():
    secrets = Secrets()
    assert display(ABSENT, False, secrets) == "∅"
    assert display(UNKNOWN, False, secrets) == "(known after apply)"
    assert display("x", True, secrets) == REDACTED
    assert display({"a": [1, "b"]}, False, secrets) == '{"a": [1, "b"]}'


def test_sensitive_leaf_shows_redacted_on_both_sides():
    change = update(
        "aws_db_instance.main",
        {"password": "old-pass-1", "deletion_protection": True},
        {"password": "new-pass-2", "deletion_protection": False},
        before_sensitive={"password": True},
        after_sensitive={"password": True},
    )
    report = analyze("staging", plan(change))
    assert fields(report, "aws_db_instance.main")["password"] == [REDACTED, REDACTED]
    assert "old-pass-1" not in serialise(report) and "new-pass-2" not in serialise(report)


def test_nested_sensitive_value_inside_a_list():
    change = update(
        "aws_ecs_task_definition.api",
        {"env": [{"name": "TOKEN", "value": "tok-old-123"}]},
        {"env": [{"name": "TOKEN", "value": "tok-new-456"}]},
        before_sensitive={"env": [{"value": True}]},
        after_sensitive={"env": [{"value": True}]},
    )
    report = analyze("staging", plan(change))
    assert fields(report, "aws_ecs_task_definition.api") == {"env[0].value": [REDACTED, REDACTED]}


def test_secret_literal_elsewhere_is_suppressed():
    # The password leaks into a non-sensitive tag through string interpolation.
    leak = update(
        "aws_instance.app",
        {"tags": {"note": "x"}},
        {"tags": {"note": f"db={SECRET};mode=rw"}},
    )
    db = resource(
        "aws_db_instance.main",
        ["no-op"],
        {"password": SECRET},
        {"password": SECRET},
        before_sensitive={"password": True},
        after_sensitive={"password": True},
    )
    report = analyze("staging", plan(leak, db))
    assert fields(report, "aws_instance.app")["tags.note"] == ['"x"', REDACTED]
    assert SECRET not in serialise(report)


def test_secret_from_drift_output_variable_and_state_are_collected():
    doc = plan(
        drift=[
            update("aws_x.a", {"v": "drift-secret-1"}, {"v": "z"}, before_sensitive={"v": True})
        ],
        outputs={"conn": output(["update"], "out-secret-2", "out-secret-3", sensitive=True)},
        variables={"db_password": "var-secret-4", "region": "us-east-1"},
        sensitive_vars=("db_password",),
        prior_state={
            "values": {
                "outputs": {"token": {"sensitive": True, "value": "state-secret-5"}},
                "root_module": {
                    "child_modules": [
                        {
                            "resources": [
                                {
                                    "type": "random_password",
                                    "values": {"result": "state-secret-6"},
                                    "sensitive_values": {"result": True},
                                }
                            ]
                        }
                    ]
                },
            }
        },
        planned_values={"outputs": {"k": {"sensitive": True, "value": {"n": "plan-secret-7"}}}},
    )
    literals = collect(doc).literals
    for n, word in enumerate(["drift", "out", "out", "var", "state", "state", "plan"], start=1):
        assert f"{word}-secret-{n}" in literals
    assert "us-east-1" not in literals


def test_booleans_are_never_secret_literals():
    secrets = Secrets()
    secrets.add({"enabled": True, "n": 5432, "s": "", "v": None})
    assert secrets.literals == {"5432"}


def test_json_escaped_literals_match():
    secrets = Secrets()
    secrets.add('quo"te')
    assert secrets.found_in(json.dumps({"a": 'x quo"te'}))


def test_config_sensitive_attributes():
    change = update("aws_ssm_parameter.db", {"value": "plain-old"}, {"value": "plain-new"})
    config = Config(sensitive=("aws_ssm_parameter.value",))
    report = analyze("staging", plan(change), config=config)
    assert fields(report, "aws_ssm_parameter.db")["value"] == [REDACTED, REDACTED]
    assert "plain-old" not in serialise(report)
    # Without the glob the same values are shown.
    assert "plain-old" in serialise(analyze("staging", plan(change)))


def test_config_glob_on_a_block_hides_the_whole_block():
    change = update("aws_x.a", {"settings": {"k": "v1"}}, {"settings": {"k": "v2"}})
    report = analyze("staging", plan(change), config=Config(sensitive=("*.settings",)))
    assert fields(report, "aws_x.a") == {"settings": [REDACTED, REDACTED]}


def test_plan_text_lines_with_a_secret_are_hidden_and_colour_is_stripped():
    secrets = Secrets()
    secrets.add(SECRET)
    text = (
        "\x1b[1m  # aws_x.a\x1b[0m will be updated\n"
        f'  ~ note = "a" -> "{SECRET}"\n'
        f"{SECRET} printed bare\r\n"
        "  + name = (known after apply)\n"
    )
    assert plan_text(text, secrets).split("\n") == [
        "  # aws_x.a will be updated",
        f"  ~ note = {REDACTED}",
        REDACTED,
        "  + name = (known after apply)",
        "",
    ]


def test_plan_text_in_report_is_redacted():
    doc = plan(variables={"pw": SECRET}, sensitive_vars=("pw",))
    report = analyze("staging", doc, f"line with {SECRET}\nclean line")
    assert report["plan_text"] == f"{REDACTED}\nclean line"


def test_risk_values_are_displays():
    change = update(
        "aws_security_group.a",
        {"ingress": [{"cidr_blocks": [SECRET]}]},
        {"ingress": [{"cidr_blocks": ["0.0.0.0/0"]}]},
    )
    doc = plan(change, variables={"pw": SECRET}, sensitive_vars=("pw",))
    (risk,) = analyze("staging", doc)["risks"]
    assert risk[4] == REDACTED and risk[5] == '"0.0.0.0/0"'
