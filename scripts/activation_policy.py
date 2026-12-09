"""Machine-local activation policy shared by integrations, hooks and MCP."""

import json

from library_paths import config_base_dir, _atomic_write_json

MODES = ("automatic", "skill-only")
MANUAL_INSTRUCTIONS = (
    "Unified Memory is in skill-only mode. Do not automatically read, search, "
    "write or capture memories at task start, during work or before replying. "
    "Use Unified Memory only when the user manually invokes the unified-memory "
    "skill or explicitly asks to use Unified Memory / 统一记忆 / 统一内存. "
    "A task mentioning memory, a reusable finding, or another skill invocation "
    "does not activate Unified Memory. Activation applies only to the requested "
    "task; it does not authorize automatic use in later tasks. Once activated, "
    "read the unified-memory skill and MEMORY.md §0, then follow their workflow."
)


def policy_path():
    return config_base_dir() / "activation.json"


def activation_mode():
    try:
        data = json.loads(policy_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return "automatic"  # Existing installations keep their current behavior.
    except (OSError, ValueError):
        return "skill-only"  # A damaged preference must not reactivate memory.
    return data.get("mode") if isinstance(data, dict) and data.get("mode") in MODES else "skill-only"


def skill_only():
    return activation_mode() == "skill-only"


def save_activation_mode(mode):
    if mode not in MODES:
        raise ValueError("Unsupported activation mode: " + str(mode))
    _atomic_write_json(policy_path(), {"version": 1, "mode": mode})
