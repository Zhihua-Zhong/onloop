"""Edit a YAML file the person also edits by hand, changing only what changed (0.8.0; spike S4).

    edit(text, path, value) -> text      set the value at a path of mapping keys (DELETE removes the key)
    digest(text) -> str                  the hash a form carries, so a save over a hand edit is refused
    Refused                              raised when an edit cannot be made surgically, or would not load as intended

A naive load-and-dump loses every comment (spike S4: 0 of 19 kept). PyYAML's composer gives each node its start and end
in the text, so only the changed lines are rewritten:
- a scalar is replaced in place, so a comment after it on its line stays;
- a list or mapping value is rewritten as its own block, under its key, at the key's indent;
- a new key goes after its parent mapping's last line, at the children's indent;
- removing a key removes its lines and the comment lines indented under it.
Every edit is checked: the result must load to exactly the intended data, or the edit is refused and nothing changes.
"""

from __future__ import annotations

import copy
import hashlib
from typing import Any

import yaml

DELETE = object()


class Refused(ValueError):
    pass


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _node_at(
    root: yaml.Node, path: list[str]
) -> tuple[yaml.Node | None, yaml.MappingNode | None, yaml.Node | None]:
    node, parent, key_node = root, None, None
    for k in path:
        if not isinstance(node, yaml.MappingNode):
            raise Refused(f"{'.'.join(path)}: {k!r} is not under a mapping")
        parent, found = node, None
        for kn, vn in node.value:
            if kn.value == k:
                found = (kn, vn)
                break
        if found is None:
            return None, parent, None
        key_node, node = found
    return node, parent, key_node


def _last_leaf(node: yaml.Node) -> yaml.Node:
    if isinstance(node, yaml.MappingNode) and not node.flow_style and node.value:
        return _last_leaf(node.value[-1][1])
    if isinstance(node, yaml.SequenceNode) and not node.flow_style and node.value:
        return _last_leaf(node.value[-1])
    return node


def _end_of_value(text: str, node: yaml.Node, deeper_than: int) -> int:
    """The index after the line that ends `node`, and after the comment lines indented deeper than `deeper_than` that
    follow it: they belong to that value."""
    leaf = _last_leaf(node)
    nl = text.find("\n", max(0, leaf.end_mark.index - 1))
    at = len(text) if nl == -1 else nl + 1
    while at < len(text):
        nl = text.find("\n", at)
        line = text[at : len(text) if nl == -1 else nl]
        stripped = line.lstrip(" ")
        if stripped.startswith("#") and len(line) - len(stripped) > deeper_than:
            at = len(text) if nl == -1 else nl + 1
        else:
            break
    return at


def _scalar(value: Any) -> str:
    out = yaml.safe_dump(value, default_flow_style=True, width=10_000, allow_unicode=True).strip()
    return out.removesuffix("...").strip()


def _block(key: str, value: Any, indent: int) -> str:
    body = yaml.safe_dump(
        {key: value}, default_flow_style=False, sort_keys=False, width=10_000, allow_unicode=True
    )
    return "".join(" " * indent + line + "\n" for line in body.splitlines())


def _is_scalar(value: Any) -> bool:
    return not isinstance(value, (dict, list))


def _set(text: str, path: list[str], value: Any) -> str:
    root = yaml.compose(text) if text.strip() else None
    if root is None:  # an empty file, or comments only: they stay, and the key goes after them
        lead = text if not text or text.endswith("\n") else text + "\n"
        return lead + _block(path[0], value if len(path) == 1 else _nest(path[1:], value), 0)
    node, parent, key_node = _node_at(root, path)
    if node is not None:
        if isinstance(node, yaml.ScalarNode) and _is_scalar(value) and "\n" not in str(value):
            a, b = node.start_mark.index, node.end_mark.index
            return text[:a] + _scalar(value) + text[b:]
        if parent is not None and parent.flow_style:
            raise Refused(f"{'.'.join(path)} is inside a one-line mapping; edit it by hand")
        col = key_node.start_mark.column
        a = text.rfind("\n", 0, key_node.start_mark.index) + 1
        b = _end_of_value(text, node, col)
        return text[:a] + _block(path[-1], value, col) + text[b:]
    # a new key: under its parent, which may itself be new
    if len(path) > 1:
        holder, _, _ = _node_at(root, path[:-1])
        if holder is None:
            return _set(text, path[:-1], {path[-1]: value})
    else:
        holder = root
    if not isinstance(holder, yaml.MappingNode) or holder.flow_style:
        raise Refused(f"{'.'.join(path[:-1]) or 'the top level'} is not a block mapping")
    indent = holder.value[0][0].start_mark.column if holder.value else holder.start_mark.column + 2
    # after the last child, and after comment lines at the children's indent or deeper: a commented-out key stays
    # with its mapping, above the new one
    at = (
        _end_of_value(text, holder.value[-1][1], indent - 1)
        if holder.value
        else _end_of_value(text, holder, indent - 1)
    )
    if at > 0 and text[at - 1] != "\n":
        text, at = text[:at] + "\n" + text[at:], at + 1
    return text[:at] + _block(path[-1], value, indent) + text[at:]


def _nest(path: list[str], value: Any) -> Any:
    for k in reversed(path):
        value = {k: value}
    return value


def _delete(text: str, path: list[str]) -> str:
    node, parent, key_node = _node_at(yaml.compose(text), path)
    if node is None:
        return text
    if parent is not None and parent.flow_style:
        raise Refused(f"{'.'.join(path)} is inside a one-line mapping; edit it by hand")
    a = text.rfind("\n", 0, key_node.start_mark.index) + 1
    return text[:a] + text[_end_of_value(text, node, key_node.start_mark.column) :]


def edit(text: str, path: list[str], value: Any) -> str:
    """`text` with the value at `path` set (or removed, with DELETE). The result loads to exactly the intended data."""
    if not path:
        raise Refused("an edit needs a key")
    before = yaml.safe_load(text) if text.strip() else {}
    if before is None:
        before = {}
    if not isinstance(before, dict):
        raise Refused("the file's top level is not a mapping")
    want = copy.deepcopy(before)
    d = want
    for k in path[:-1]:
        nxt = d.get(k)
        if nxt is None:
            nxt = d[k] = {}
        if not isinstance(nxt, dict):
            raise Refused(f"{'.'.join(path)}: {k!r} is not a mapping")
        d = nxt
    if value is DELETE:
        d.pop(path[-1], None)
        new = _delete(text, path)
    else:
        d[path[-1]] = value
        new = _set(text, path, value)
    got = yaml.safe_load(new) if new.strip() else {}
    if (got or {}) != want:
        raise Refused(f"{'.'.join(path)}: the edit would not load as intended, so nothing was changed")
    return new
