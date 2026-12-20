"""The caution and warning boxes at the top of a review. Uses only the standard library."""

from .markup import inline, plain
from .risk import CAUTION, RULES

MAX_ALERTS = 20
ALL_CLEAR = "✅ No risky changes found."
VERBS = {"create": "creates", "update": "changes", "delete": "destroys", "replace": "replaces"}
TITLES = {CAUTION: "**Errors or data loss**", "warning": "**Needs a careful look**"}
LABELS = {
    "exposure": "Internet exposure",
    "protection": "Protection off",
    "capacity": "Capacity drop",
    "size": "Size change",
}


def risk_text(entry, limit):
    _, rule, address, field, before, after, extra = entry

    def c(value):
        return inline(value, limit)

    def change():
        if after == "∅":
            return f"{c(field)} removed"
        old = "" if before == "∅" else c(plain(before, limit)) + " "
        return f"{c(field)} {old}→ {c(plain(after, limit))}"

    if rule == "errored":
        return "Plan failed. Changes shown for this environment may be incomplete"
    if rule == "stateful":
        text = f"{VERBS[extra].capitalize()} stateful {c(address)}"
        return text + (f" ({c(field)} forces replacement)" if field else "")
    if rule == "destroy":
        return f"Destroys {c(address)}"
    if rule == "replace":
        return f"Replaces {c(address)}" + (f" ({c(field)} forces replacement)" if field else "")
    if rule == "iam":
        return f"IAM: {VERBS.get(extra, 'changes')} {c(address)}"
    if rule == "policy":
        return f"Policy: {c(address)} {c(field)} {'set' if before == '∅' else 'changed'}"
    if rule == "drift":
        action, more = extra.split(":")
        if action == "delete":
            return f"Deleted outside Terraform: {c(address)}"
        text = f"Changed outside Terraform: {c(address)}"
        if field:
            text += f" {c(field)}" + (f" (+{more} more)" if more != "0" else "")
        return text
    return f"{LABELS[rule]}: {c(address)} {change()}"


def grouped(risks):
    # Identical risks in several environments become one line that lists every environment.
    lines = {}
    for env, entry in risks:
        lines.setdefault(tuple(entry), []).append(env)
    return sorted(lines.items(), key=lambda kv: RULES.index(kv[0][1]))


def box(kind, risks, envs_text, limit=80):
    lines = [f"> [!{kind.upper()}]", "> " + TITLES[kind]]
    entries = grouped(risks)
    for entry, envs in entries[:MAX_ALERTS]:
        lines.append(f"> - {risk_text(entry, limit)} · {envs_text(envs)}")
    if len(entries) > MAX_ALERTS:
        lines.append(f"> - +{len(entries) - MAX_ALERTS} more")
    return "\n".join(lines)
