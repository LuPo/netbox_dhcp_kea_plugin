"""Render a JSON value as HTML in which every object and array can be folded.

Each object or array is a ``<details>`` element, so folding needs no JavaScript. Opened, the
tree reads as the same indented JSON NetBox's ``json`` filter shows, keys sorted the same way.
Folded, an object shows its size and, when it has one, the key that identifies it (a subnet,
a class name), so a folded list of subnets or classes stays readable.
"""

import json

from django.utils.html import escape
from django.utils.safestring import mark_safe

# The first of these an object has is shown while it is folded.
LABEL_KEYS = ("name", "subnet", "library", "hostname", "hw-address", "ip-address", "pool", "space", "code")

# An array of plain values no longer than this stays on one line.
INLINE_MAX = 80


def _is_container(value):
    return isinstance(value, (dict, list))


def _scalar(value):
    if isinstance(value, str):
        css = "kea-json-string"
    elif value is None or isinstance(value, bool):
        css = "kea-json-literal"
    else:
        css = "kea-json-number"
    return f'<span class="{css}">{escape(json.dumps(value, ensure_ascii=False))}</span>'


def _key(key):
    return f'<span class="kea-json-key">{escape(json.dumps(key, ensure_ascii=False))}</span>: '


def _inline(value):
    """One-line HTML for an empty container or a short array of plain values, else None."""
    if not value:
        return "{}" if isinstance(value, dict) else "[]"
    if isinstance(value, list) and not any(_is_container(item) for item in value):
        if len(json.dumps(value, ensure_ascii=False)) <= INLINE_MAX:
            return "[" + ", ".join(_scalar(item) for item in value) + "]"
    return None


def _label(value):
    for key in LABEL_KEYS:
        if key in value and not _is_container(value[key]):
            return f" {_key(key)}{_scalar(value[key])}"
    return ""


def _node(value, key, comma, depth, open_depth, out):
    prefix = _key(key) if key is not None else ""
    tail = "," if comma else ""

    if not _is_container(value):
        out.append(f"<div>{prefix}{_scalar(value)}{tail}</div>")
        return
    inline = _inline(value)
    if inline is not None:
        out.append(f"<div>{prefix}{inline}{tail}</div>")
        return

    is_dict = isinstance(value, dict)
    opening, closing = ("{", "}") if is_dict else ("[", "]")
    count = len(value)
    noun = ("key" if count == 1 else "keys") if is_dict else ("item" if count == 1 else "items")
    label = _label(value) if is_dict else ""
    is_open = open_depth is None or depth < open_depth

    out.append(
        f"<details{' open' if is_open else ''}><summary>{prefix}{opening}"
        f'<span class="kea-json-folded">{label} … {count} {noun} {closing}{tail}</span></summary>'
        '<div class="kea-json-children">'
    )
    items = sorted(value.items(), key=lambda item: item[0]) if is_dict else [(None, item) for item in value]
    for index, (child_key, child) in enumerate(items):
        _node(child, child_key, index < len(items) - 1, depth + 1, open_depth, out)
    out.append(f"</div><div>{closing}{tail}</div></details>")


def json_tree(value, open_depth=None):
    """HTML for ``value`` with foldable objects and arrays.

    ``open_depth``: objects and arrays at this depth or deeper start folded (the outermost one
    is depth 0); None opens everything.
    """
    out = []
    _node(value, None, False, 0, open_depth, out)
    return mark_safe("".join(out))  # noqa: S308 - every key and value above is escaped
