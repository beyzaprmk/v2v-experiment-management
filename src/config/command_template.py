"""Simulation command templates.

The simulation's real command line is not known to this repository, so it is configured as an
argument-vector template. Each element may contain placeholders:

``{run_id}`` ``{scenario_id}`` ``{seed}`` ``{output_dir}`` ``{simulation_repository}``
``{param:NAME}`` (value of experiment parameter NAME; must be a scalar)

Literal braces are not supported. Rendering never involves a shell.
"""

import re
from collections.abc import Mapping, Sequence
from typing import Any

PLACEHOLDER_RE = re.compile(r"\{([a-z_]+)(?::([A-Za-z0-9_.-]+))?\}")
SIMPLE_PLACEHOLDERS = frozenset(
    {"run_id", "scenario_id", "seed", "output_dir", "simulation_repository", "execution_request"}
)


def check_template(argv: Sequence[str]) -> None:
    """Raise ``ValueError`` if any element uses an unknown or malformed placeholder."""
    for index, element in enumerate(argv):
        for match in PLACEHOLDER_RE.finditer(element):
            name, arg = match.group(1), match.group(2)
            if name == "param":
                if arg is None:
                    raise ValueError(f"argv[{index}]: '{{param}}' needs a name, e.g. '{{param:platoon_size}}'")
            elif name not in SIMPLE_PLACEHOLDERS or arg is not None:
                raise ValueError(f"argv[{index}]: unknown placeholder {match.group(0)!r}")
        leftover = PLACEHOLDER_RE.sub("", element)
        if "{" in leftover or "}" in leftover:
            raise ValueError(f"argv[{index}]: malformed placeholder or literal brace in {element!r}")


def _scalar_text(name: str, value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (str, int, float)):
        return str(value)
    raise ValueError(f"parameter {name!r} is not a scalar and cannot be substituted into argv")


def render_template(argv: Sequence[str], values: Mapping[str, str], parameters: Mapping[str, Any]) -> tuple[str, ...]:
    """Render ``argv``; ``values`` supplies the simple placeholders."""
    check_template(argv)

    def substitute(match: re.Match[str]) -> str:
        name, arg = match.group(1), match.group(2)
        if name == "param":
            if arg not in parameters:
                raise ValueError(f"command template references undefined parameter {arg!r}")
            return _scalar_text(arg, parameters[arg])
        return values[name]

    return tuple(PLACEHOLDER_RE.sub(substitute, element) for element in argv)
