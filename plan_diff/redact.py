"""Secret handling. Plan JSON holds sensitive values in clear text; only display strings leave.

Uses only the standard library.
"""

import json
import re

from .fields import ABSENT, UNKNOWN, Walker, child, join, scalars

REDACTED = "[redacted]"
ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])")
# A plan-text attribute line: keep "  ~ password = " and hide what follows.
ASSIGNMENT = re.compile(r"^(\s*(?:[-+~<>/]+\s+)?[\w\"\[\]. -]+?\s+=\s)")


class Secrets:
    """Every sensitive literal found anywhere in the plan, matched by substring."""

    def __init__(self):
        self.literals = set()

    def add(self, value):
        for scalar in scalars(value):
            # Booleans carry almost no secret and would hide every true/false in the review.
            if isinstance(scalar, bool) or scalar == "":
                continue
            text = scalar if isinstance(scalar, str) else json.dumps(scalar)
            self.literals.add(text)
            self.literals.add(json.dumps(text, ensure_ascii=False)[1:-1])

    def masked(self, value, mask, walker, path=""):
        # Collect the parts of value that mask (or a config glob) marks sensitive.
        if mask is True or walker.forced(path):
            self.add(value)
        elif isinstance(value, dict):
            for key, v in value.items():
                self.masked(v, child(mask, key), walker, join(path, key))
        elif isinstance(value, list):
            for i, v in enumerate(value):
                self.masked(v, child(mask, i), walker, join(path, i))

    def found_in(self, text):
        return any(literal in text for literal in self.literals)


def collect(doc, globs=()):
    secrets = Secrets()
    for section in ("resource_changes", "resource_drift"):
        for entry in doc.get(section) or []:
            change = entry.get("change") or {}
            walker = Walker(entry.get("type", ""), globs)
            for side in ("before", "after"):
                secrets.masked(change.get(side), change.get(side + "_sensitive", False), walker)
    for change in (doc.get("output_changes") or {}).values():
        for side in ("before", "after"):
            secrets.masked(change.get(side), change.get(side + "_sensitive", False), Walker())
    for state in ("prior_state", "planned_values"):
        # prior_state nests its modules under "values"; planned_values holds them directly.
        values = (doc.get(state) or {}).get("values", doc.get(state) or {})
        for resource in state_resources(values.get("root_module") or {}):
            walker = Walker(resource.get("type", ""), globs)
            secrets.masked(resource.get("values"), resource.get("sensitive_values", False), walker)
        for output in (values.get("outputs") or {}).values():
            if output.get("sensitive"):
                secrets.add(output.get("value"))
    declared = (doc.get("configuration") or {}).get("root_module", {}).get("variables") or {}
    for name, variable in (doc.get("variables") or {}).items():
        if (declared.get(name) or {}).get("sensitive"):
            secrets.add((variable or {}).get("value"))
    return secrets


def state_resources(root):
    stack = [root]
    while stack:
        module = stack.pop()
        yield from module.get("resources") or []
        stack.extend(module.get("child_modules") or [])


def display(value, hidden, secrets):
    # The only form in which a planned value leaves the analyze step.
    if value is ABSENT:
        return "∅"
    if value is UNKNOWN:
        return UNKNOWN.display
    if hidden:
        return REDACTED
    text = json.dumps(value, ensure_ascii=False, separators=(", ", ": "))
    return REDACTED if secrets.found_in(text) else text


def plan_text(text, secrets):
    # Strip terminal colour, then hide every line holding a sensitive literal.
    lines = []
    for line in ANSI.sub("", text).replace("\r\n", "\n").split("\n"):
        if secrets.found_in(line):
            prefix = ASSIGNMENT.match(line)
            keep = prefix[1] if prefix and not secrets.found_in(prefix[1]) else ""
            line = keep + REDACTED
        lines.append(line)
    return "\n".join(lines)
