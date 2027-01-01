"""Install stable launchers for CLI, hooks and MCP, independent of app location."""

import os
import shlex
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

from library_paths import (
    FRAMEWORK_ROOT, SCOPE_RUNTIME_FILES, SCOPE_RUNTIME_MARKER, package_runtime_files, verify_scope_runtime,
)

from unimem.features.clients.catalog import stable_bin_dir

SCOPE_CONTRACT_VERSION = 1


def resolve_python_cmd():
    executable = Path(sys.executable)
    resources = executable.parent.parent.parent
    wrapper = resources / "umem-python"
    if resources.name == "Resources" and wrapper.is_file() and executable.parent.parent.name == "python":
        return str(wrapper)
    return sys.executable


SHIM_TARGETS = {
    "umem-mcp": "mcp/server.py",
    "umem-hook": "scripts/cursor_hook.py",
    "umem": "scripts/memoryctl.py",
}


def render_shim(rel_script):
    """Return a POSIX launcher that runs `rel_script` with the current runtime.

    If the recorded runtime vanished (app moved or replaced), fall back to the app bundles in the
    usual install locations so configured clients keep working until the app regenerates the shim.
    """
    py, framework = shlex.quote(resolve_python_cmd()), shlex.quote(str(FRAMEWORK_ROOT))
    runtime = SCOPE_RUNTIME_FILES + package_runtime_files(FRAMEWORK_ROOT)
    components = " ".join(f'"$2/{name}"' for name in runtime)
    root_override = ""
    if rel_script in (SHIM_TARGETS["umem-mcp"], SHIM_TARGETS["umem-hook"]):
        root_override = """# A runtime override takes precedence over the path saved when connecting a client.
if [ -n "${UNIFIED_MEMORY_ROOT:-}" ]; then
  set -- "$@" "--memory-root=$UNIFIED_MEMORY_ROOT"
fi
"""
    return f"""#!/bin/sh
# Managed by Unified Memory; regenerated whenever the app or memoryctl runs. Do not edit.
PY={py}
FW={framework}
runtime_ready() {{
  [ -x "$1" ] && [ -f "$2/scripts/runtime_scope.json" ] && [ -f "$2/scripts/runtime_packages.json" ] || return 1
  LC_ALL=C command -p awk '
    {{ sub(/\\r$/, "") }}
    $0 == "{SCOPE_RUNTIME_MARKER}" {{ found[FILENAME] = 1 }}
    END {{ for (i=1; i<ARGC; i++) if (!(ARGV[i] in found)) exit 1 }}
  ' {components} 2>/dev/null
}}
if ! runtime_ready "$PY" "$FW"; then
  PY=
  # Tests and sandboxed callers can disable host-level app discovery.  The
  # default keeps the recovery path for a moved app without weakening the
  # normal install behavior.
  if [ "${{UNIFIED_MEMORY_DISABLE_APP_FALLBACK:-0}}" != "1" ]; then
    for APP in "$HOME/Applications/Unified Memory.app" "/Applications/Unified Memory.app"; do
      R="$APP/Contents/Resources"
      if runtime_ready "$R/umem-python" "$R/framework"; then
        PY="$R/umem-python"; FW="$R/framework"; break
      fi
    done
  fi
  if [ -z "$PY" ]; then
    echo "Environment-aware Unified Memory runtime not found. Upgrade the app or CLI, then reconnect managed clients." >&2
    exit 127
  fi
fi
{root_override}exec "$PY" -B "$FW/{rel_script}" "$@"
"""


def ensure_stable_shims(home=None):
    """Create or refresh the stable launchers. Returns the list of paths that changed."""
    verify_scope_runtime(FRAMEWORK_ROOT)
    directory = stable_bin_dir(home)
    directory.mkdir(parents=True, exist_ok=True)
    changed = []
    for name, rel in SHIM_TARGETS.items():
        target = directory / name
        content = render_shim(rel)
        if target.is_file() and not target.is_symlink() and target.read_text(encoding="utf-8") == content \
                and os.access(target, os.X_OK):
            continue
        with NamedTemporaryFile("w", dir=directory, delete=False, encoding="utf-8") as tmp:
            tmp.write(content)
            staged = Path(tmp.name)
        staged.chmod(0o755)
        os.replace(staged, target)
        changed.append(str(target))
    return changed
