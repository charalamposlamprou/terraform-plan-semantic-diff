"""The sample plans, the sample policy and the README's example review stay in step."""

import json
from pathlib import Path

from plan_diff.analyze import analyze, serialise
from plan_diff.config import load
from plan_diff.report import markdown

ROOT = Path(__file__).resolve().parent.parent
PLANS = ROOT / "examples" / "plans"
SECRETS = (
    "Staging-Rotate-Me-7f3a",
    "Staging-New-Secret-91c2",
    "Prod-Rotate-Me-2c81",
    "Prod-New-Secret-d407",
)


def sample_reports():
    return [
        analyze(
            env, json.loads((PLANS / f"{env}.json").read_text()), (PLANS / f"{env}.txt").read_text()
        )
        for env in ("staging", "production")
    ]


def test_sample_plans_hold_secrets_that_reports_drop():
    raw = "".join((PLANS / f"{env}.json").read_text() for env in ("staging", "production"))
    reports = "".join(map(serialise, sample_reports()))
    for secret in SECRETS:
        assert secret in raw and secret not in reports


def test_readme_shows_the_rendered_sample():
    review = markdown(sample_reports())
    top = review.split("<details>")[0].rstrip()
    assert top in (ROOT / "README.md").read_text()


def test_sample_review_shows_every_scenario():
    review = markdown(sample_reports())
    for text in (
        "Destroys stateful <code>aws_s3_bucket.legacy_reports&#91;0&#93;</code> · <code>production</code>",
        "Replaces <code>aws_instance.bastion</code> (<code>ami</code> forces replacement)",
        "Internet exposure: <code>aws_security_group.bastion</code>",
        "IAM: creates <code>aws_iam_policy.ci_deploy</code> · <code>staging</code>, <code>production</code>",
        "Protection off: <code>aws_db_instance.main</code>",
        "Capacity drop: <code>aws_ecs_service.api</code>",
        "Changed outside Terraform: <code>aws_autoscaling_group.workers</code>",
        "<code>password</code> changed (value hidden)",
        "**Move** <code>aws_nat_gateway.this</code> → <code>aws_nat_gateway.main</code>",
        "**Output** <code>db_connection_string</code> changed (value hidden)",
        "Plan output — <code>production</code>",
    ):
        assert text in review
    assert len(review) <= 65_000


def test_sample_policy_parses():
    config = load(ROOT / ".plan-diff.yaml")
    assert config.production == {"production"} and "aws_ssm_parameter.value" in config.sensitive
