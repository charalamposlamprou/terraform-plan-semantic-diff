"""Full changes per environment and the collapsed plan output. Uses only the standard library."""

import json
import re

from .markup import code
from .summary import VERBS, plural

HEADERS = {
    "create": "will be created",
    "update": "will be updated in-place",
    "replace": "must be replaced",
    "delete": "will be destroyed",
    "read": "will be read during apply",
    "forget": "will no longer be managed by Terraform",
    "import": "will be imported",
}


def visible(line):
    # Code blocks show text as is; only control characters are spelled out, one line per line.
    return "".join(c if c.isprintable() or c == "\t" else ascii(c)[1:-1] for c in line)


def fenced(lang, lines):
    body = "\n".join(map(visible, lines))
    # A fence longer than any backtick run inside, so a value can't close the block.
    longest = max((len(s) for s in re.findall(r"`{3,}", body)), default=2)
    fence = "`" * (longest + 1)
    return f"{fence}{lang}\n{body}\n{fence}"


def value_text(display):
    # A JSON document held in a string reads better as jsonencode(...), as Terraform shows it.
    try:
        value = json.loads(display)
        inner = json.loads(value) if isinstance(value, str) else None
    except ValueError:
        return display
    if isinstance(inner, (dict, list)):
        return "jsonencode(" + json.dumps(inner, ensure_ascii=False, separators=(",", ":")) + ")"
    return display


def field_lines(fields, prefix=""):
    lines = []
    for path, before, after, forced in fields:
        name = prefix + ("." + path if prefix and path and path[0] != "[" else path)
        note = "   # forces replacement" if forced else ""
        if before != "∅":
            lines.append(f"-  {name} = {value_text(before)}{note}")
        if after != "∅":
            lines.append(f"+  {name} = {value_text(after)}{note}")
    return lines


def header(change):
    address, action = change["address"], change["action"]
    if action == "move":
        return f"# {change['moved_from']} has moved to {address}"
    text = f"# {address} {HEADERS[action]}"
    if action == "replace" and change["order"] == "create-first":
        text += " (create before destroy)"
    if change["moved_from"]:
        text += f" (moved from {change['moved_from']})"
    if change["importing"] and action != "import":
        text += " (imported first)"
    return text


def change_block(change):
    verb = VERBS[change["action"]]
    lines = [header(change), *field_lines(change["fields"])]
    if change["unknown"]:
        lines.append(f"#  {plural(change['unknown'], 'value')} known after apply")
    if change["omitted"]:
        lines.append(f"#  {plural(change['omitted'], 'more field')} not shown")
    return f"**{verb}** · {code(change['address'])}\n\n" + fenced("diff", lines)


def drift_block(drift):
    verb = "deleted" if drift["action"] == "delete" else "changed"
    lines = [f"# {drift['address']} has {verb} outside of Terraform", *field_lines(drift["fields"])]
    return f"**Changed outside Terraform** · {code(drift['address'])}\n\n" + fenced("diff", lines)


def outputs_block(outputs):
    lines = ["# Changes to outputs"]
    for output in outputs:
        lines.extend(field_lines(output["fields"], output["name"]))
    return "**Outputs**\n\n" + fenced("diff", lines)


def env_blocks(report):
    # The environment heading and each block it holds, so the size budget can stop between them.
    blocks = [change_block(c) for c in report["changes"]]
    blocks += [drift_block(d) for d in report["drift"]]
    if report["outputs"]:
        blocks.append(outputs_block(report["outputs"]))
    heading = f"#### {code(report['env'])} · {plural(len(report['changes']), 'change')}"
    return heading, blocks


def plan_output(report):
    summary = f"Plan output — {code(report['env'])}"
    body = fenced("text", report["plan_text"].split("\n"))
    return f"<details><summary>{summary}</summary>\n\n{body}\n\n</details>"
