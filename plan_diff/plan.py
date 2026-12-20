"""Terraform plan JSON: actions, moves, imports, drift and outputs. Uses only the standard library."""

from dataclasses import dataclass, field, replace

from .fields import ABSENT, UNKNOWN, Leaf, Walker, path_text, within

COUNTED = ("add", "change", "destroy", "replace", "import", "move")
ACTIONS = ("create", "update", "replace", "delete", "read", "forget", "move", "import")
EMPTY = ({}, [], "")


class PlanError(ValueError):
    """The input is not a plan JSON document Terraform would produce."""


@dataclass
class Change:
    address: str
    type: str
    action: str
    before: object
    after: object
    leaves: list
    order: str = ""
    moved_from: str = ""
    importing: bool = False
    unknown: int = 0


@dataclass
class Plan:
    errored: bool
    changes: list
    drift: list
    outputs: list
    counts: dict = field(default_factory=dict)


def expect(condition, message="Unexpected plan JSON structure."):
    if not condition:
        raise PlanError(message)


def action_of(actions, moved, importing):
    expect(type(actions) is list and actions and all(type(a) is str for a in actions))
    if actions == ["no-op"]:
        return "import" if importing else "move" if moved else None
    if "forget" in actions:
        return "forget"
    if sorted(actions) == ["create", "delete"]:
        return "replace"
    expect(len(actions) == 1 and actions[0] in ("create", "update", "delete", "read"))
    return actions[0]


def change_leaves(walker, change, action):
    leaves = walker.leaves(
        change.get("before"),
        change.get("after"),
        change.get("before_sensitive", False),
        change.get("after_sensitive", False),
        change.get("after_unknown", False),
    )
    forced = replace_paths(change)
    if forced:
        # Fields that force the replacement come first.
        leaves = [
            replace(leaf, forced=any(within(leaf.path, p) for p in forced)) for leaf in leaves
        ]
        leaves.sort(key=lambda leaf: not leaf.forced)
    if action not in ("create", "replace"):
        return leaves, 0
    # A new object's computed attributes are counted rather than listed.
    keep = [leaf for leaf in leaves if leaf.after is not UNKNOWN or leaf.forced]
    return keep, len(leaves) - len(keep)


def replace_paths(change):
    paths = change.get("replace_paths") or []
    expect(type(paths) is list and all(type(p) is list for p in paths))
    return [path_text(p) for p in paths]


def resource_entry(entry, globs):
    expect(type(entry) is dict and type(entry.get("change")) is dict)
    address, type_name = entry.get("address"), entry.get("type")
    expect(type(address) is str and address and type(type_name) is str)
    if entry.get("deposed"):
        address += " (deposed)"
    return address, type_name, entry["change"], Walker(type_name, globs)


def parse_changes(doc, globs):
    changes = []
    for entry in doc.get("resource_changes") or []:
        address, type_name, change, walker = resource_entry(entry, globs)
        moved = entry.get("previous_address") or ""
        importing = bool(change.get("importing"))
        action = action_of(change.get("actions"), moved, importing)
        if action is None:
            continue
        leaves, unknown = change_leaves(walker, change, action)
        order = ""
        if action == "replace":
            order = "create-first" if change["actions"][0] == "create" else "delete-first"
        changes.append(
            Change(
                address,
                type_name,
                action,
                change.get("before"),
                change.get("after"),
                leaves,
                order,
                moved,
                importing,
                unknown,
            )
        )
    return changes


def parse_drift(doc, globs, changes):
    # Refresh noise (null becoming [], computed IDs, timestamps) is dropped. Drift is kept when
    # the object is gone, when the plan changes the same attribute, or Terraform marks it relevant.
    touched = {c.address: {top(leaf.path) for leaf in c.leaves} for c in changes}
    relevant = {}
    for ref in doc.get("relevant_attributes") or []:
        expect(type(ref) is dict and type(ref.get("attribute", [])) is list)
        relevant.setdefault(ref.get("resource"), []).append(path_text(ref.get("attribute", [])))
    drift = []
    for entry in doc.get("resource_drift") or []:
        address, type_name, change, walker = resource_entry(entry, globs)
        action = action_of(change.get("actions"), "", False)
        if action not in ("update", "delete"):
            continue
        leaves = [leaf for leaf in change_leaves(walker, change, action)[0] if not noise(leaf)]
        wanted = [
            leaf
            for leaf in leaves
            if top(leaf.path) in touched.get(address, ())
            or any(within(leaf.path, p) for p in relevant.get(address, ()))
        ]
        if action == "delete" or wanted:
            drift.append(
                Change(address, type_name, action, change.get("before"), None, wanted or leaves)
            )
    return drift


def blank(value):
    return value is ABSENT or any(type(value) is type(e) and value == e for e in EMPTY)


def noise(leaf):
    return blank(leaf.before) and blank(leaf.after)


def top(path):
    for i, c in enumerate(path):
        if c in ".[":
            return path[:i]
    return path


def parse_outputs(doc):
    outputs = []
    for name, change in (doc.get("output_changes") or {}).items():
        expect(type(change) is dict)
        action = action_of(change.get("actions"), "", False)
        if action is None:
            continue
        leaves = Walker().leaves(
            change.get("before"),
            change.get("after"),
            change.get("before_sensitive", False),
            change.get("after_sensitive", False),
            change.get("after_unknown", False),
        )
        if action in ("create", "delete") and not leaves:
            # A null output appearing or disappearing still shows as one row.
            leaves = [Leaf("", ABSENT, ABSENT, False)]
        outputs.append(Change(name, "output", action, None, None, leaves))
    return outputs


def counts(changes):
    found = dict.fromkeys(COUNTED, 0)
    names = {"create": "add", "update": "change", "delete": "destroy", "replace": "replace"}
    for change in changes:
        if change.action in names:
            found[names[change.action]] += 1
        found["import"] += change.importing
        found["move"] += bool(change.moved_from)
    return found


def parse(doc, globs=()):
    expect(
        type(doc) is dict and type(doc.get("format_version")) is str, "Not a plan JSON document."
    )
    errored = doc.get("errored", False)
    expect(type(errored) is bool)
    changes = parse_changes(doc, globs)
    plan = Plan(errored, changes, parse_drift(doc, globs, changes), parse_outputs(doc))
    plan.counts = counts(changes)
    return plan
