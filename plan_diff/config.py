"""The optional .plan-diff.yaml review policy."""

from dataclasses import dataclass
from pathlib import Path

import yaml

KEYS = {
    "version",
    "productionEnvironments",
    "statefulTypes",
    "sensitiveAttributes",
    "ignoreAddresses",
}
MAX_ENTRIES = 1024
MAX_FILE = 256 * 1024
DEFAULT_PROD = ("prod", "production")


class ConfigError(ValueError):
    """The review policy file is malformed."""


@dataclass(frozen=True)
class Config:
    production: frozenset = frozenset(DEFAULT_PROD)
    stateful: tuple = ()
    sensitive: tuple = ()
    ignore: tuple = ()

    def is_production(self, env):
        return env.lower() in self.production


def strings(data, key):
    value = data.get(key, [])
    if not (
        type(value) is list
        and len(value) <= MAX_ENTRIES
        and all(type(v) is str and 0 < len(v) <= 256 for v in value)
    ):
        raise ConfigError(f"{key} must be a list of non-empty strings.")
    return tuple(value)


def read(path):
    # A missing file is an empty policy.
    if path is None or not Path(path).is_file():
        return {}
    text = Path(path).read_bytes()
    if len(text) > MAX_FILE:
        raise ConfigError("Config file is too large.")
    data = yaml.safe_load(text) or {}
    if type(data) is not dict or set(data) - KEYS:
        raise ConfigError(f"Config keys must be among: {', '.join(sorted(KEYS))}.")
    if data.get("version", 1) != 1:
        raise ConfigError("Only config version 1 is supported.")
    return data


def load(head=None, base=None):
    # Head is the PR's file. With the base branch's file as well, lists that add protection are
    # combined, and ignoreAddresses comes from base only, so a PR cannot hide its own warnings.
    head_data, base_data = read(head), read(base)
    both = (head_data, base_data)
    effective = [head_data] + ([base_data] if base is not None else [])
    production = {
        e.lower() for d in effective for e in strings(d, "productionEnvironments") or DEFAULT_PROD
    }
    ignore_from = base_data if base is not None else head_data
    return Config(
        production=frozenset(production),
        stateful=tuple(dict.fromkeys(v for d in both for v in strings(d, "statefulTypes"))),
        sensitive=tuple(dict.fromkeys(v for d in both for v in strings(d, "sensitiveAttributes"))),
        ignore=strings(ignore_from, "ignoreAddresses"),
    )
