"""The mapping path grammar: `$`, `.name`, `[n]`, and `$.length`.

No filters, wildcards or expressions. A missing path is None."""
from __future__ import annotations

import re

_STEP = re.compile(r"\.([A-Za-z_][A-Za-z0-9_-]*)|\[(\d{1,6})\]")
MAX_PATH_CHARS = 200


class PathError(ValueError):
    pass


def parse_path(path: object) -> tuple[str | int, ...]:
    """`$.a.b[0].c` -> ("a", "b", 0, "c"). Raises PathError."""
    if not isinstance(path, str) or not 1 <= len(path) <= MAX_PATH_CHARS:
        raise PathError("path must be text")
    if not path.startswith("$"):
        raise PathError("path must start with $")
    steps: list[str | int] = []
    pos = 1
    while pos < len(path):
        match = _STEP.match(path, pos)
        if match is None:
            raise PathError(f"bad path at position {pos}")
        steps.append(match.group(1) if match.group(1) is not None else int(match.group(2)))
        pos = match.end()
    return tuple(steps)


def resolve(data: object, steps: tuple[str | int, ...]) -> object:
    """Follow parsed steps; None if anything is missing. A final `length`
    step on a list or dict that has no such key gives its size."""
    node = data
    for index, step in enumerate(steps):
        last = index == len(steps) - 1
        if isinstance(step, int):
            if not isinstance(node, list) or step >= len(node):
                return None
            node = node[step]
        elif isinstance(node, dict) and step in node:
            node = node[step]
        elif step == "length" and last and isinstance(node, (list, dict)):
            return len(node)
        else:
            return None
    return node


def scalar(value: object) -> object:
    """Fields must be display scalars: containers and non-finite floats are None."""
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if isinstance(value, (int, float)):
        return value if value == value and value not in (float("inf"), float("-inf")) else None
    return None
