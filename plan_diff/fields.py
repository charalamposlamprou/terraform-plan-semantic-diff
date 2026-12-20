"""Field-level comparison of a planned change. Uses only the standard library."""

import json
import re
from dataclasses import dataclass
from fnmatch import fnmatchcase

IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*")
NAME = re.compile(r"(?:^|\.)([A-Za-z_][A-Za-z0-9_-]*)(?:\[[^\]]*\])*$")


class Marker:
    """A placeholder value with a fixed display string."""

    def __init__(self, display):
        self.display = display

    def __repr__(self):
        return self.display


ABSENT = Marker("∅")
UNKNOWN = Marker("(known after apply)")


@dataclass(frozen=True)
class Leaf:
    """One changed value. Raw values never leave the analyze step."""

    path: str
    before: object
    after: object
    hidden: bool
    forced: bool = False


def join(path, key):
    # Paths read like Terraform references: ingress[0].cidr_blocks[1], tags["kubernetes.io/role"].
    if isinstance(key, int):
        return f"{path}[{key}]"
    if IDENT.fullmatch(key):
        return f"{path}.{key}" if path else key
    return f"{path}[{json.dumps(key, ensure_ascii=False)}]"


def path_text(segments):
    # A replace_paths or relevant_attributes entry in the same notation.
    path = ""
    for segment in segments:
        path = join(path, segment)
    return path


def leaf_name(path):
    # The last attribute name in a path, without indices: "ingress[0].cidr_blocks[1]" → "cidr_blocks".
    match = NAME.search(path)
    return match[1] if match else ""


def within(path, prefix):
    # True when path is prefix itself or lies inside it.
    return path == prefix or (path.startswith(prefix) and path[len(prefix)] in ".[") or not prefix


def child(mask, key):
    if mask is True:
        return True
    if isinstance(mask, dict) and isinstance(key, str):
        return mask.get(key, False)
    if isinstance(mask, list) and isinstance(key, int) and key < len(mask):
        return mask[key]
    return False


def item(value, key):
    if isinstance(value, dict) and isinstance(key, str):
        found = value.get(key)
    elif isinstance(value, list) and isinstance(key, int) and key < len(value):
        found = value[key]
    else:
        found = None
    return ABSENT if found is None else found


def keys(*values):
    # Mapping keys in first-seen order, or list indices up to the longest list.
    if any(isinstance(v, dict) for v in values):
        return list(dict.fromkeys(k for v in values if isinstance(v, dict) for k in v))
    return list(range(max((len(v) for v in values if isinstance(v, list)), default=0)))


def same(a, b):
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(map(same, a, b))
    return type(a) is type(b) and a == b


def container(value):
    return isinstance(value, (dict, list))


class Walker:
    """Walks before/after with the sensitive and unknown masks Terraform attaches to them."""

    def __init__(self, type_name="", sensitive_globs=()):
        self.type_name, self.globs = type_name, tuple(sensitive_globs)

    def forced(self, path):
        # Config sensitiveAttributes, e.g. "aws_ssm_parameter.value" or "*.password".
        ref = f"{self.type_name}.{path}"
        return bool(path) and any(fnmatchcase(ref, glob) for glob in self.globs)

    def leaves(self, before, after, before_sensitive=False, after_sensitive=False, unknown=False):
        out = []
        self.walk(
            norm(before), norm(after), before_sensitive, after_sensitive, unknown, "", False, out
        )
        return out

    def walk(self, before, after, bs, as_, au, path, hidden, out):
        hidden = hidden or bs is True or as_ is True or self.forced(path)
        if au is True:
            out.append(Leaf(path, before, UNKNOWN, hidden or any_true(bs)))
            return
        if hidden:
            if not same(before, after):
                out.append(Leaf(path, before, after, True))
            return
        if container(before) or container(after) or container(au):
            if container(before) and container(after) and type(before) is not type(after):
                out.append(Leaf(path, before, after, any_true(bs) or any_true(as_)))
                return
            # A scalar replaced by a block (or the reverse) still shows its scalar side.
            if before is not ABSENT and not container(before):
                out.append(Leaf(path, before, ABSENT, False))
            if after is not ABSENT and not container(after):
                out.append(Leaf(path, ABSENT, after, False))
            nested = [v for v in (before, after, au) if container(v)]
            for key in keys(*nested):
                self.walk(
                    item(before, key),
                    item(after, key),
                    child(bs, key),
                    child(as_, key),
                    child(au, key),
                    join(path, key),
                    False,
                    out,
                )
            return
        if not same(before, after):
            out.append(Leaf(path, before, after, False))


def norm(value):
    return ABSENT if value is None else value


def any_true(mask):
    if mask is True:
        return True
    if isinstance(mask, dict):
        return any(map(any_true, mask.values()))
    if isinstance(mask, list):
        return any(map(any_true, mask))
    return False


def scalars(value):
    # Every scalar inside a value, depth first.
    if isinstance(value, dict):
        for v in value.values():
            yield from scalars(v)
    elif isinstance(value, list):
        for v in value:
            yield from scalars(v)
    elif value is not None:
        yield value
