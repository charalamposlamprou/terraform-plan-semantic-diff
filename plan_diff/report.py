"""Strict report protocol and the review comment built from it. Uses only the standard library."""

import re

from .alerts import ALL_CLEAR, box
from .details import env_blocks, plan_output
from .markup import code
from .plan import ACTIONS, COUNTED
from .risk import CAUTION, MAX_RISKS, RULES, WARNING
from .summary import env_ranks, plural, summary_rows, table

MARKER = "<!-- terraform-plan-semantic-diff:v1 -->"
VERSION = 1
ENV_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
REPORT_KEYS = {
    "version",
    "env",
    "errored",
    "counts",
    "changes",
    "outputs",
    "drift",
    "risks",
    "plan_text",
    "truncated",
}
CHANGE_KEYS = {
    "address",
    "type",
    "action",
    "order",
    "moved_from",
    "importing",
    "fields",
    "unknown",
    "omitted",
}
MAX_ENVS = 64
MAX_ITEMS = 1000
MAX_FIELDS = 256
MAX_WORD = 2048
MAX_TEXT = 600_000
MAX_COUNT = 10_000_000
# GitHub rejects comments over 65,536 characters; the job summary takes up to 1 MiB.
COMMENT_LIMIT = 65_000
SUMMARY_LIMIT = 1_000_000
NO_CHANGES = "No changes. Infrastructure matches the configuration."
SIZE_NOTE = "to fit GitHub's comment size limit. The workflow job summary has all of it."


def require(condition):
    if not condition:
        raise ValueError("Invalid plan review report.")


def array(value, n):
    require(type(value) is list and len(value) <= n)
    return value


def word(value, n=MAX_WORD):
    return type(value) is str and len(value) <= n


def count(value):
    return type(value) is int and 0 <= value <= MAX_COUNT


def validate_fields(fields):
    for row in array(fields, MAX_FIELDS):
        require(type(row) is list and len(row) == 4 and all(map(word, row[:3])))
        require(type(row[3]) is bool)


def validate(report):
    require(type(report) is dict and set(report) == REPORT_KEYS and report["version"] == VERSION)
    require(word(report["env"]) and ENV_NAME.fullmatch(report["env"]))
    require(type(report["errored"]) is bool and type(report["truncated"]) is bool)
    counts = report["counts"]
    require(
        type(counts) is dict and set(counts) == set(COUNTED) and all(map(count, counts.values()))
    )
    for change in array(report["changes"], MAX_ITEMS):
        require(type(change) is dict and set(change) == CHANGE_KEYS)
        require(all(word(change[k]) for k in ("address", "type", "moved_from")))
        require(change["action"] in ACTIONS and type(change["importing"]) is bool)
        require(change["order"] in ("", "create-first", "delete-first"))
        require(count(change["unknown"]) and count(change["omitted"]) and change["address"])
        require(change["action"] != "move" or change["moved_from"])
        validate_fields(change["fields"])
    for output in array(report["outputs"], MAX_ITEMS):
        require(type(output) is dict and set(output) == {"name", "action", "fields"})
        require(word(output["name"]) and output["action"] in ("create", "update", "delete"))
        validate_fields(output["fields"])
    for drift in array(report["drift"], MAX_ITEMS):
        require(type(drift) is dict and set(drift) == {"address", "type", "action", "fields"})
        require(word(drift["address"]) and word(drift["type"]))
        require(drift["action"] in ("update", "delete"))
        validate_fields(drift["fields"])
    for entry in array(report["risks"], MAX_RISKS):
        require(type(entry) is list and len(entry) == 7 and all(map(word, entry)))
        require(entry[0] in (CAUTION, WARNING) and entry[1] in RULES)
        require((entry[0] == CAUTION) == (entry[1] in ("errored", "stateful")))
        if entry[1] == "drift":
            require(re.fullmatch(r"(update|delete):[0-9]{1,6}", entry[6]))
        if entry[1] == "stateful":
            require(entry[6] in ("delete", "replace"))
    text = report["plan_text"]
    require(text is None or word(text, MAX_TEXT))


def validate_all(reports):
    require(0 < len(reports) <= MAX_ENVS)
    for report in reports:
        validate(report)
    require(len({r["env"] for r in reports}) == len(reports))


def quiet(report):
    return not (
        report["changes"]
        or report["outputs"]
        or report["drift"]
        or report["risks"]
        or report["errored"]
    )


def counts_table(reports):
    lines = [
        "| Environment | Add | Change | Destroy | Replace | Import | Move |",
        "|---|---|---|---|---|---|---|",
    ]
    for report in reports:
        cells = " | ".join(str(report["counts"][k]) for k in COUNTED)
        lines.append(f"| {code(report['env'])} | {cells} |")
    return "\n".join(lines)


def headline(reports, head):
    tail = f" · head {code(head[:7])}" if head else ""
    total = sum(len(r["changes"]) for r in reports)
    return f"**{plural(total, 'resource change')}** · {plural(len(reports), 'environment')}" + tail


def boxes(reports):
    def envs_text(envs):
        return ", ".join(map(code, envs))

    parts = []
    for level in (CAUTION, WARNING):
        risks = [(r["env"], e) for r in reports for e in r["risks"] if e[0] == level]
        if risks:
            parts.append(box(level, risks, envs_text))
    if not parts and any(r["changes"] for r in reports):
        parts.append(ALL_CLEAR)
    return parts


def details(reports, budget):
    # Environment sections inside one collapsible; stop between blocks when the budget runs out.
    opening, closing = "<details><summary>Full changes by environment</summary>", "</details>"
    parts, used, left = [opening], len(opening) + len(closing) + 400, 0
    for report in reports:
        heading, blocks = env_blocks(report)
        if not blocks:
            continue
        for i, block in enumerate(blocks):
            piece = (heading + "\n\n" if i == 0 else "") + block
            if left or used + len(piece) + 2 > budget:
                left += 1
                continue
            parts.append(piece)
            used += len(piece) + 2
    if left:
        verb = "is" if left == 1 else "are"
        parts.append(f"_{plural(left, 'more change block')} {verb} left out {SIZE_NOTE}_")
    if len(parts) == 1:
        return ""
    return "\n\n".join([*parts, closing])


def markdown(reports, head=None, limit=COMMENT_LIMIT):
    validate_all(reports)
    ranks = env_ranks(r["env"] for r in reports)
    reports = sorted(reports, key=lambda r: ranks[r["env"]])
    top = [MARKER, "### Terraform plan review"]
    if all(map(quiet, reports)):
        envs = ", ".join(code(r["env"]) for r in reports)
        top += [NO_CHANGES, f"Environments: {envs}" + (f" · head {code(head[:7])}" if head else "")]
        return "\n\n".join(top)
    top += [headline(reports, head), counts_table(reports), *boxes(reports)]
    if any(r["truncated"] for r in reports):
        top.append("_Some details were cut at the analysis limits._")
    rows = summary_rows(reports)
    texts = [plan_output(r) for r in reports if r["plan_text"]]

    def compose(row_limit, detail_budget, with_text):
        parts = [*top, table(rows, row_limit) if rows else ""]
        parts.append(details(reports, detail_budget))
        if with_text:
            parts.extend(texts)
        elif texts:
            parts.append(f"_Plan output is left out {SIZE_NOTE}_")
        return "\n\n".join(p for p in parts if p)

    full = compose(len(rows), limit, True)
    if len(full) <= limit:
        return full
    # Drop the plan output first, then cut the full changes, then the table.
    lean = compose(len(rows), 0, False)
    if len(lean) <= limit:
        return compose(len(rows), limit - len(lean), False)
    for row_limit in (100, 50, 20, 0):
        lean = compose(row_limit, 0, False)
        if len(lean) <= limit:
            return lean
    return "\n\n".join([*top[:3], f"_The change list is left out {SIZE_NOTE}_"])[:limit]
