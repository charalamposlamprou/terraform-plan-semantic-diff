"""Builders for plan JSON documents shaped like `terraform show -json` output."""

import copy

CHANGE_KEYS = {
    "before_sensitive",
    "after_sensitive",
    "after_unknown",
    "replace_paths",
    "importing",
    "action_reason",
}


def resource(address, actions, before=None, after=None, **extra):
    change = {
        "actions": list(actions),
        "before": copy.deepcopy(before),
        "after": copy.deepcopy(after),
    }
    change.update({k: v for k, v in extra.items() if k in CHANGE_KEYS})
    entry = {
        "address": address,
        "mode": "data" if address.startswith("data.") else "managed",
        "type": address.split("[")[0].split(".")[-2],
        "name": address.split("[")[0].split(".")[-1],
        "change": change,
    }
    entry.update({k: v for k, v in extra.items() if k not in CHANGE_KEYS})
    return entry


def update(address, before, after, **extra):
    return resource(address, ["update"], before, after, **extra)


def plan(*changes, drift=(), outputs=None, variables=None, sensitive_vars=(), **extra):
    doc = {
        "format_version": "1.2",
        "terraform_version": "1.10.5",
        "resource_changes": list(changes),
        "resource_drift": list(drift),
        "output_changes": outputs or {},
        "variables": {k: {"value": v} for k, v in (variables or {}).items()},
        "configuration": {
            "root_module": {
                "variables": {
                    k: ({"sensitive": True} if k in sensitive_vars else {}) for k in variables or {}
                }
            }
        },
        "errored": False,
    }
    doc.update(extra)
    return doc


def output(actions, before, after, sensitive=False, unknown=False):
    return {
        "actions": list(actions),
        "before": before,
        "after": after,
        "after_unknown": unknown,
        "before_sensitive": sensitive,
        "after_sensitive": sensitive,
    }
