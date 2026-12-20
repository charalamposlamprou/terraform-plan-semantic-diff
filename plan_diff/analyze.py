"""One environment's plan → a redacted report. Raw plan values never leave this module."""

import json

from .config import Config
from .markup import clip
from .plan import parse
from .redact import collect, display, plan_text
from .report import ENV_NAME, VERSION
from .risk import MAX_RISKS, RULES, evaluate

MAX_CHANGES = 1000
MAX_FIELDS = 256
MAX_VALUE = 1000
MAX_TEXT = 300_000


def analyze(env, doc, text=None, config=None):
    config = config or Config()
    if not ENV_NAME.fullmatch(env):
        raise ValueError("Environment names use letters, digits, '.', '_' and '-'.")
    secrets = collect(doc, config.sensitive)
    plan = parse(doc, config.sensitive)
    truncated = False

    def fields(leaves):
        nonlocal truncated
        truncated |= len(leaves) > MAX_FIELDS
        return [
            [
                leaf.path,
                clip(display(leaf.before, leaf.hidden, secrets), MAX_VALUE),
                clip(display(leaf.after, leaf.hidden, secrets), MAX_VALUE),
                leaf.forced,
            ]
            for leaf in leaves[:MAX_FIELDS]
        ]

    changes = []
    for change in plan.changes[:MAX_CHANGES]:
        changes.append(
            {
                "address": change.address,
                "type": change.type,
                "action": change.action,
                "order": change.order,
                "moved_from": change.moved_from,
                "importing": change.importing,
                "fields": fields(change.leaves),
                "unknown": change.unknown,
                "omitted": max(0, len(change.leaves) - MAX_FIELDS),
            }
        )
    risks = []
    findings = sorted(evaluate(plan, env, config), key=lambda f: RULES.index(f.rule))
    for finding in findings[:MAX_RISKS]:
        leaf = finding.leaf
        row = fields([leaf])[0][:3] if leaf else ["", "", ""]
        risks.append([finding.level, finding.rule, finding.address, *row, finding.extra])
    if text is not None:
        truncated |= len(text) > MAX_TEXT
        text = plan_text(text[:MAX_TEXT], secrets)
    return {
        "version": VERSION,
        "env": env,
        "errored": plan.errored,
        "counts": plan.counts,
        "changes": changes,
        "outputs": [
            {"name": o.address, "action": o.action, "fields": fields(o.leaves)}
            for o in plan.outputs[:MAX_CHANGES]
        ],
        "drift": [
            {"address": d.address, "type": d.type, "action": d.action, "fields": fields(d.leaves)}
            for d in plan.drift[:MAX_CHANGES]
        ],
        "risks": risks,
        "plan_text": text,
        "truncated": truncated
        or len(findings) > MAX_RISKS
        or any(len(x) > MAX_CHANGES for x in (plan.changes, plan.outputs, plan.drift)),
    }


def serialise(report):
    return json.dumps(report, ensure_ascii=False, indent=1) + "\n"
