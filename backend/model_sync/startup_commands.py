"""Command visibility for stored and generated model launch configurations."""
import re

from pydantic import TypeAdapter, ValidationError

StartupCommands = dict[str, dict[str, dict[str, str]]]
_COMMANDS = TypeAdapter(StartupCommands)
MASKED_COMMAND = "# 此启动命令包含敏感参数，已隐藏"

# Match credential flags and assignments, not tuning flags such as --max-num-batched-tokens.
_KEY = r"(?:api[-_]?key|access[-_]?key|private[-_]?key|secret(?:[-_]?key)?|token|password|passwd|credentials?|authorization)"
_SENSITIVE = re.compile(
    rf"""--[\w-]*{_KEY}(?=[\s=])|{_KEY}["']?\s*[:=]|\b(?:bearer|basic)\s+\S+|://[^/@\s?#]+@""",
    re.IGNORECASE,
)


def display_command(command: str, *, reveal_sensitive: bool) -> str:
    return MASKED_COMMAND if not reveal_sensitive and _SENSITIVE.search(command) else command


def stored_commands(raw: str | None, *, reveal_sensitive: bool) -> StartupCommands | None:
    if not raw:
        return None
    try:
        commands = _COMMANDS.validate_json(raw)
    except ValidationError:
        return None
    if not reveal_sensitive:
        for scenarios in commands.values():
            for hardware in scenarios.values():
                for device, command in hardware.items():
                    hardware[device] = display_command(command, reveal_sensitive=False)
    return commands


def contains_mask(commands: StartupCommands) -> bool:
    return any(
        MASKED_COMMAND in command
        for scenarios in commands.values()
        for hardware in scenarios.values()
        for command in hardware.values()
    )
