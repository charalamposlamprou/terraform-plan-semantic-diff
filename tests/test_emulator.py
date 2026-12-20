"""End to end: apply the sample root on AWS Emulator, apply the review patch, plan and review.

Run with tests/emulator/run.sh, which points every AWS client at the emulator.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from plan_diff.analyze import analyze, serialise
from plan_diff.report import markdown

pytestmark = pytest.mark.emulator
ROOT = Path(__file__).resolve().parent.parent
ENVS = ("staging", "production")
OLD_PASSWORD = {"staging": "Staging-Rotate-Me-7f3a", "production": "Prod-Rotate-Me-2c81"}
NEW_PASSWORD = {"staging": "Staging-New-Secret-91c2", "production": "Prod-New-Secret-d407"}
# AWS provider 6.23 and later read bucket tags through S3 Control, which prefixes the account ID
# to the endpoint host; the emulator's certificate only covers 127.0.0.1 and localhost.
OVERRIDE = """
terraform {
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "6.22.0"
    }
  }
}

provider "aws" {
  s3_use_path_style = true
}
"""


def run(*cmd, cwd, env=None):
    result = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=900)
    assert result.returncode == 0, result.stdout[-2000:] + result.stderr[-2000:]
    return result.stdout


def terraform(workdir, env_name, *args, password):
    env = {**os.environ, "TF_IN_AUTOMATION": "1", "TF_VAR_db_password": password}
    flags = ("-no-color",) if args[0] == "show" else ("-input=false", "-no-color")
    return run("terraform", *args, *flags, cwd=workdir, env=env)


def plan_env(tmp, env_name):
    work = tmp / env_name
    shutil.copytree(ROOT / "examples" / "terraform", work)
    (work / "emulator_override.tf").write_text(OVERRIDE)
    init = (
        "init",
        f"-backend-config=envs/{env_name}.backend.hcl",
        "-backend-config=use_path_style=true",
    )
    terraform(work, env_name, *init, password="")
    varfile = f"-var-file=envs/{env_name}.tfvars"
    terraform(work, env_name, "apply", "-auto-approve", varfile, password=OLD_PASSWORD[env_name])
    # Someone tags the worker group by hand; the plan will revert it.
    run(
        "aws", "autoscaling", "create-or-update-tags", "--tags",
        f"ResourceId=shop-{env_name}-workers,ResourceType=auto-scaling-group,Key=owner,"
        "Value=platform-oncall,PropagateAtLaunch=false",
        cwd=work,
    )  # fmt: skip
    run("patch", "-s", "-p3", "-i", str(ROOT / "examples" / "review.patch"), cwd=work)
    new = NEW_PASSWORD[env_name]
    terraform(work, env_name, "plan", "-lock=false", varfile, "-out=plan.tfplan", password=new)
    plan = json.loads(terraform(work, env_name, "show", "-json", "plan.tfplan", password=new))
    text = terraform(work, env_name, "show", "plan.tfplan", password=new)
    return plan, text


@pytest.fixture(scope="module")
def plans(tmp_path_factory):
    if not os.environ.get("PLAN_DIFF_EMULATOR"):
        pytest.skip("run through tests/emulator/run.sh")
    tmp = tmp_path_factory.mktemp("emulator")
    run("aws", "s3api", "create-bucket", "--bucket", "acme-terraform-state", cwd=tmp)
    out = {env: plan_env(tmp, env) for env in ENVS}
    keep = os.environ.get("PLAN_DIFF_KEEP")
    if keep:
        for env, (plan, text) in out.items():
            Path(keep, f"{env}.json").write_text(json.dumps(plan, indent=1))
            Path(keep, f"{env}.txt").write_text(text)
    return out


@pytest.fixture(scope="module")
def reports(plans):
    return {env: analyze(env, plan, text) for env, (plan, text) in plans.items()}


def test_real_plans_hold_secrets_and_reports_do_not(plans, reports):
    for env, (plan, _) in plans.items():
        raw = json.dumps(plan)
        assert NEW_PASSWORD[env] in raw and OLD_PASSWORD[env] in raw
        report = serialise(reports[env])
        for secret in (*OLD_PASSWORD.values(), *NEW_PASSWORD.values()):
            assert secret not in report


def test_actions_moves_and_replacements(reports):
    for report in reports.values():
        by_address = {c["address"]: c for c in report["changes"]}
        nat = by_address["aws_nat_gateway.main"]
        assert (nat["action"], nat["moved_from"]) == ("move", "aws_nat_gateway.this")
        bastion = by_address["aws_instance.bastion"]
        assert bastion["action"] == "replace" and bastion["fields"][0][0] == "ami"
        assert bastion["fields"][0][3] is True and bastion["unknown"] > 0
        db = {row[0]: row[1:3] for row in by_address["aws_db_instance.main"]["fields"]}
        assert db["password"] == ["[redacted]", "[redacted]"]
        assert db["deletion_protection"] == ["true", "false"]
        assert by_address["aws_iam_policy.ci_deploy"]["action"] == "create"
    prod = {c["address"]: c for c in reports["production"]["changes"]}
    assert prod["aws_s3_bucket.legacy_reports[0]"]["action"] == "delete"
    assert prod["aws_ecs_service.api"]["fields"][0][:3] == ["desired_count", "6", "3"]


def test_risks_and_drift(reports):
    rules = {env: {(r[1], r[2]) for r in report["risks"]} for env, report in reports.items()}
    shared = {
        ("replace", "aws_instance.bastion"),
        ("exposure", "aws_security_group.bastion"),
        ("iam", "aws_iam_policy.ci_deploy"),
        ("protection", "aws_db_instance.main"),
        ("drift", "aws_autoscaling_group.workers"),
    }
    assert rules["staging"] == shared
    assert rules["production"] == shared | {
        ("stateful", "aws_s3_bucket.legacy_reports[0]"),
        ("capacity", "aws_ecs_service.api"),
    }
    for report in reports.values():
        assert [d["address"] for d in report["drift"]] == ["aws_autoscaling_group.workers"]


def test_review_collapses_environments(reports):
    body = markdown(list(reports.values()), "0" * 40)
    assert "> [!CAUTION]" in body and "> [!WARNING]" in body
    both = "<code>staging</code>, <code>production</code>"
    assert f"IAM: creates <code>aws_iam_policy.ci_deploy</code> · {both}" in body
    assert (
        f"**Move** <code>aws_nat_gateway.this</code> → <code>aws_nat_gateway.main</code> | {both} |"
        in body
    )
    assert "Plan output — <code>production</code>" in body
