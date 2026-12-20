"""Deterministic single-shell session builder for environment initialization and simulation launch.

Preserves shell semantics for workflows that depend on ``export``, ``cd``, and ``source ./setenv``:
- All initialization steps and the simulation command run in ONE controlled shell session.
- ``once_per_session`` steps (e.g. ``source ./setenv``) are deduplicated so they execute at most once.
- ``set -e`` plus explicit failure checks guarantee that an initialization failure aborts
  immediately before simulation execution and preserves the failing exit code.
- Structured ``argv`` commands are escaped with ``shlex.quote`` and launched with ``exec``
  so the simulation's exact exit code and signal handling are preserved.
"""

import shlex
from collections.abc import Mapping, Sequence

from v2v_experiment_manager.config.profiles import CommandStep


def quote_argv(argv: Sequence[str]) -> str:
    """Safely shell-quote an explicit argument vector."""
    return " ".join(shlex.quote(arg) for arg in argv)


def build_shell_session_script(
    *,
    environment: Mapping[str, str],
    init_steps: Sequence[CommandStep],
    working_directory: str,
    final_executable: str | None = None,
    final_arguments: Sequence[str] = (),
    final_shell_command: str | None = None,
) -> str:
    """Build a deterministic POSIX/bash script that initializes the session and runs the command."""
    if (final_executable is None) == (final_shell_command is None):
        raise ValueError("must provide exactly one of final_executable or final_shell_command")

    lines: list[str] = ["set -e"]

    # 1. Export resolved environment variables in deterministic sorted order.
    for key in sorted(environment):
        lines.append(f"export {key}={shlex.quote(environment[key])}")

    # 2. Run ordered initialization steps in the SAME shell session.
    seen_once: set[tuple[str | None, str | None, tuple[str, ...] | None]] = set()
    for step in init_steps:
        signature = (step.working_directory, step.shell, step.argv)
        if step.once_per_session:
            if signature in seen_once:
                continue
            seen_once.add(signature)

        if step.working_directory:
            lines.append(f"cd {shlex.quote(step.working_directory)}")

        if step.argv is not None:
            cmd = quote_argv(step.argv)
        else:
            assert step.shell is not None
            cmd = step.shell

        if step.allow_failure:
            lines.append(f"{cmd} || true")
        else:
            lines.append(cmd)

    # 3. Transition to the effective simulation working directory.
    lines.append(f"cd {shlex.quote(working_directory)}")

    # 4. Execute the simulation command, preserving exit code.
    if final_executable is not None:
        full_argv = (final_executable, *final_arguments)
        lines.append(f"exec {quote_argv(full_argv)}")
    else:
        assert final_shell_command is not None
        lines.append(final_shell_command)

    return "\n".join(lines) + "\n"


def build_validation_script(
    *,
    environment: Mapping[str, str],
    init_steps: Sequence[CommandStep],
    working_directory: str,
    validation_step: CommandStep,
) -> str:
    """Build a single-shell script that initializes the session and runs one validation command."""
    effective_wd = validation_step.working_directory or working_directory
    if validation_step.argv is not None:
        return build_shell_session_script(
            environment=environment,
            init_steps=init_steps,
            working_directory=effective_wd,
            final_executable=validation_step.argv[0],
            final_arguments=validation_step.argv[1:],
        )
    assert validation_step.shell is not None
    return build_shell_session_script(
        environment=environment,
        init_steps=init_steps,
        working_directory=effective_wd,
        final_shell_command=validation_step.shell,
    )
