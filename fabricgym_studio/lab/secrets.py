"""Keeping a credential's secret values off the screen outside the editor.

A kind's ``secrets`` are pointers such as ``credentials/*/password``: segments split on ``/``,
``*`` matching any one mapping key or list index (the same reading the editor's masking uses).
Two things are cut here: a file's text (the disk version a Save conflict shows) and the
messages of schema errors, which jsonschema words with the offending value in them.
Both fail closed.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Final

import yaml

MASK_CHAR: Final = "\N{BULLET}"
WITHHELD: Final = "(not shown: this file does not parse, so its secret values cannot be hidden)"

# Validators whose message names keys or schema values only, never the instance's value.
_NAME_ONLY = frozenset({"required", "additionalProperties", "unevaluatedProperties"})


def _segments(pattern: str) -> list[str]:
    return [s for s in pattern.split("/") if s != ""]


def _matches(path: Sequence[Any], pattern: list[str]) -> bool:
    return len(path) == len(pattern) and all(
        want == "*" or want == str(got) for want, got in zip(pattern, path, strict=True)
    )


def _overlaps(path: Sequence[Any], pattern: list[str]) -> bool:
    """``path`` is at, below or above a secret: its error may quote the secret."""
    n = min(len(path), len(pattern))
    return all(
        want == "*" or want == str(got) for want, got in zip(pattern[:n], path[:n], strict=True)
    )


def touches_secret(path: Sequence[Any], patterns: Sequence[str]) -> bool:
    return any(_overlaps(path, _segments(p)) for p in patterns)


def redacted_message(validator: str, validator_value: Any, original: str) -> str:
    """A message for a schema error at a secret, built from the rule that failed and not the
    value: what the validator keyword says, never the instance."""
    if validator in _NAME_ONLY:
        return original
    if validator == "type":
        kinds = validator_value if isinstance(validator_value, list) else [validator_value]
        return "must be of type " + " or ".join(str(k) for k in kinds)
    if validator in ("oneOf", "anyOf", "allOf"):
        return "does not match the allowed forms"
    if validator == "enum":
        return "must be one of the allowed values"
    if validator == "const":
        return "must have the required value"
    return f"fails the schema's {validator} rule"


def _scalars(node: yaml.Node) -> list[yaml.ScalarNode]:
    if isinstance(node, yaml.ScalarNode):
        return [node]
    if isinstance(node, yaml.MappingNode):
        return [s for _k, v in node.value for s in _scalars(v)]
    if isinstance(node, yaml.SequenceNode):
        return [s for v in node.value for s in _scalars(v)]
    return []


def _walk(
    node: yaml.Node, path: list[str], patterns: list[list[str]], out: list[yaml.Node]
) -> None:
    if any(_matches(path, p) for p in patterns):
        out.extend(_scalars(node))
    elif isinstance(node, yaml.MappingNode):
        for k, v in node.value:
            key = str(k.value) if isinstance(k, yaml.ScalarNode) else ""
            _walk(v, [*path, key], patterns, out)
    elif isinstance(node, yaml.SequenceNode):
        for i, v in enumerate(node.value):
            _walk(v, [*path, str(i)], patterns, out)


def mask_text(text: str, patterns: Sequence[str]) -> str:
    """``text`` with every value at a secret path replaced by bullets (newlines kept), or
    ``WITHHELD`` when it cannot be parsed to find them. A value that is an alias to an anchor is
    not a scalar node here, so the anchor is masked only where it sits at a secret path: the
    whole text is withheld when it uses aliases at all."""
    if not patterns:
        return text
    wanted = [_segments(p) for p in patterns]
    try:
        roots = list(yaml.compose_all(text))
        if len(roots) > 1 or any(_has_alias(r) for r in roots if r is not None):
            return WITHHELD
    except yaml.YAMLError:
        return WITHHELD
    found: list[yaml.Node] = []
    for root in roots:
        if root is not None:
            _walk(root, [], wanted, found)
    chars = list(text)
    for node in found:
        for i in range(node.start_mark.index, node.end_mark.index):
            if chars[i] not in "\r\n":
                chars[i] = MASK_CHAR
    return "".join(chars)


def _has_alias(node: yaml.Node, seen: set[int] | None = None) -> bool:
    """Whether the document uses an alias (compose shares the anchored node, so a node seen
    twice is one)."""
    seen = set() if seen is None else seen
    if id(node) in seen:
        return True
    seen.add(id(node))
    if isinstance(node, yaml.MappingNode):
        return any(_has_alias(c, seen) for kv in node.value for c in kv)
    if isinstance(node, yaml.SequenceNode):
        return any(_has_alias(c, seen) for c in node.value)
    return False
