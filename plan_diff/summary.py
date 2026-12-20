"""The "What changed | Where" table. Uses only the standard library."""

from .markup import code, shown

ENV_TIERS = (
    {"dev", "development", "test", "qa", "sandbox", "demo"},
    {"staging", "stage", "uat", "preprod", "pre-prod"},
    {"prod", "production"},
)
INLINE_FIELDS = 3
MAX_ROWS = 100
VERBS = {
    "create": "Create",
    "update": "Update",
    "replace": "Replace",
    "delete": "Destroy",
    "read": "Read",
    "forget": "Forget",
    "move": "Move",
    "import": "Import",
}
# Destroys and replaces first, then creates, updates, everything else and outputs.
ACTION_RANK = {"delete": 0, "replace": 0, "create": 1, "update": 2, "output": 4}
# Field contents of these actions live in the full changes, not in the table.
CONTENT_HIDDEN = {"create", "delete", "read", "forget", "move", "import"}


def plural(n, word):
    return f"{n} {word}" + ("" if n == 1 else "s")


def env_ranks(envs):
    # Natural environment order: dev-like, staging-like, prod-like, then unknown labels.
    def tier(env):
        return next((i for i, names in enumerate(ENV_TIERS) if env.lower() in names), 3)

    ordered = sorted(dict.fromkeys(envs), key=tier)
    return {env: i for i, env in enumerate(ordered)}


def leaf_text(path, before, after, forced=False):
    name = code(path) + " " if path else ""
    if before == after == "[redacted]":
        text = name + "changed (value hidden)"
    elif after == "∅":
        text = name + "removed"
    elif before == "∅":
        text = f"{name}→ {shown(after)}"
    else:
        text = f"{name}{shown(before)} → {shown(after)}"
    return text + (" (forces replacement)" if forced else "")


def fields_text(fields, omitted=0):
    parts = [leaf_text(*row) for row in fields[:INLINE_FIELDS]]
    more = len(fields) - INLINE_FIELDS + omitted
    if more > 0:
        parts.append(f"+{more} more")
    return ", ".join(parts)


def resource_row(change):
    action, address = change["action"], change["address"]
    fields = change["fields"]
    if action == "replace":
        # What forces the replacement; the rest is in the full changes.
        fields = [row for row in fields if row[3]]
    key = (
        address,
        action,
        change["moved_from"],
        change["importing"],
        () if action in CONTENT_HIDDEN else tuple(map(tuple, fields)),
    )
    if action == "move":
        return key, f"**Move** {code(change['moved_from'])} → {code(address)}"
    verb = "Import and update" if change["importing"] and action == "update" else VERBS[action]
    label = f"**{verb}** {code(address)}"
    if change["moved_from"]:
        label += f" (moved from {code(change['moved_from'])})"
    if action == "forget":
        label += " (leaves state, not destroyed)"
    if action not in CONTENT_HIDDEN and fields:
        omitted = change["omitted"] if action != "replace" else 0
        label += ": " + fields_text(fields, omitted)
    return key, label


def output_row(output):
    fields = output["fields"]
    key = ("output", output["name"], output["action"], tuple(map(tuple, fields)))
    label = f"**Output** {code(output['name'])}"
    if len(fields) == 1 and fields[0][0] == "":
        _, before, after, _ = fields[0]
        if output["action"] == "create" and after == "∅":
            return key, label + " added"
        if output["action"] == "delete":
            return key, label + " removed"
        return key, label + " " + leaf_text("", before, after)
    return key, label + ": " + fields_text(fields)


class Row:
    def __init__(self, label, rank, seen):
        self.label, self.rank, self.seen, self.envs = label, rank, seen, []


def summary_rows(reports):
    # One row per distinct change; identical changes in several environments share it.
    ranks = env_ranks(r["env"] for r in reports)
    rows = {}
    for report in reports:
        env = report["env"]
        flagged = {}
        for level, _, address, *_ in report["risks"]:
            flagged[address] = min(flagged.get(address, 2), 0 if level == "caution" else 1)
        entries = [(c, *resource_row(c)) for c in report["changes"]]
        entries += [(None, *output_row(o)) for o in report["outputs"]]
        for change, key, label in entries:
            action = change["action"] if change else "output"
            risk = flagged.get(change["address"], 2) if change else 2
            row = rows.setdefault(key, Row(label, [risk, ACTION_RANK.get(action, 3)], len(rows)))
            row.rank[0] = min(row.rank[0], risk)
            row.envs.append(env)
    ordered = sorted(rows.values(), key=lambda r: (*r.rank, r.seen))
    return [
        (row.label, ", ".join(code(e) for e in sorted(row.envs, key=ranks.get))) for row in ordered
    ]


def table(rows, limit=MAX_ROWS):
    lines = ["| What changed | Where |", "|---|---|"]
    lines.extend(f"| {what} | {where} |" for what, where in rows[:limit])
    if len(rows) > limit:
        lines.append(f"| +{len(rows) - limit} more changes, listed below | |")
    return "\n".join(lines)
