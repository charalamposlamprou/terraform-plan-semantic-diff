import argparse
import json
import os
import sys
from pathlib import Path

from .report import COMMENT_LIMIT, SUMMARY_LIMIT, markdown
from .risk import CAUTION

FAIL_ON = ("never", "warning", "caution")


def analyze_command(args):
    # Imported here so render and publish stay standard-library only.
    from .analyze import analyze, serialise
    from .config import ConfigError, load
    from .plan import PlanError

    try:
        config = load(args.config, args.base_config)
        doc = json.loads(args.plan.read_text(encoding="utf-8"))
        text = args.text.read_text(encoding="utf-8") if args.text else None
        report = analyze(args.name, doc, text, config)
    except (ConfigError, PlanError) as exc:
        print(f"Plan analysis failed: {exc}", file=sys.stderr)
        return 2
    except Exception:
        # Never echo exception text: it can quote plan content.
        print("Plan analysis failed. Check the plan JSON, plan text and config.", file=sys.stderr)
        return 2
    args.output.write_text(serialise(report), encoding="utf-8")
    return int(report["errored"])


def outcome(reports, fail_on):
    # 1 when a plan errored or a risk reaches the --fail-on level.
    levels = {entry[0] for r in reports for entry in r["risks"]}
    if any(r["errored"] for r in reports):
        return 1
    if fail_on == "caution":
        return int(CAUTION in levels)
    return int(fail_on == "warning" and bool(levels))


def render_command(args):
    try:
        reports = [json.loads(p.read_text(encoding="utf-8")) for p in args.reports]
        body = markdown(reports, args.head, COMMENT_LIMIT)
        full = markdown(reports, args.head, SUMMARY_LIMIT)
    except Exception:
        print("Rendering failed. A report is missing, malformed or duplicated.", file=sys.stderr)
        return 2
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(full + "\n")
    if args.output:
        args.output.write_text(body + "\n", encoding="utf-8")
    else:
        print(body)
    return outcome(reports, args.fail_on)


def publish_command(args):
    from .publish import ApiError, context, publish

    try:
        print(publish(context(), args.comment.read_text(encoding="utf-8").rstrip("\n")))
    except Exception as exc:
        detail = f" {exc}." if isinstance(exc, ApiError) else ""
        print(
            "Publication failed. Check the comment file, event context and pull-requests: write."
            + detail,
            file=sys.stderr,
        )
        return 1
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="plan-diff", description="Review Terraform plans")
    commands = parser.add_subparsers(dest="command", required=True)

    analyze = commands.add_parser("analyze", help="turn one plan into a redacted report")
    analyze.add_argument("name", help="environment name, e.g. production")
    analyze.add_argument("plan", type=Path, help="output of terraform show -json")
    analyze.add_argument("--text", type=Path, help="output of terraform show -no-color")
    analyze.add_argument("--config", type=Path, default=Path(".plan-diff.yaml"))
    analyze.add_argument("--base-config", type=Path, help="the base branch's config")
    analyze.add_argument("-o", "--output", type=Path, required=True)
    analyze.set_defaults(run=analyze_command)

    render = commands.add_parser("render", help="build the review comment from reports")
    render.add_argument("reports", type=Path, nargs="+")
    render.add_argument("-o", "--output", type=Path)
    render.add_argument("--head", help="head commit SHA shown in the comment")
    render.add_argument("--fail-on", choices=FAIL_ON, default="never")
    render.set_defaults(run=render_command)

    publish = commands.add_parser("publish", help="create or update the PR comment")
    publish.add_argument("comment", type=Path)
    publish.set_defaults(run=publish_command)

    args = parser.parse_args(argv)
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
