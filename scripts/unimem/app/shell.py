"""Minimal application shell data. Feature pages own their content and controls."""

import os

import agent_quota
import environment_scope
from memory_entries import LAYERS
from . import vault_service
from .signals import environment_label

SCOPE_CONTRACT_VERSION = 1


def shell_state(libraries, key, screen, *, desktop, agent_home=None):
    library = libraries[key]
    current = environment_scope.current_environment_id()
    personal = key == "primary" and library.role == "personal"
    update = "desktop" if desktop else "cli"
    if os.environ.get("UNIFIED_MEMORY_TRIAL_HOME"):
        update = "trial"
    elif os.environ.get("UNIFIED_MEMORY_UI_PREVIEW") == "1":
        update = "preview"
    paths = {}
    if not desktop:
        paths = {"indexPath": str(library.index), "skillsPath": str(library.root / "skills")}
        if library.allow_user_managed:
            paths["notesPath"] = str(library.folder)
    choices = [{"key": k, "label": lib.label, "access": "personal" if lib.role == "personal"
                else "readonly" if lib.is_readonly else "team"} for k, lib in libraries.items()]
    return {
        "library": key, "label": library.label, "libraries": choices, "screen": screen, "desktop": desktop,
        "device": environment_label(current), "current": current, "paths": paths, "update": update,
        "layers": [k for k in LAYERS if k in library.allowed_layers],
        "vault": personal and vault_service.enabled(), "reviews": personal,
        # The usage page already updates this badge from its own live snapshot.
        "quota": None if screen == "quotas" else agent_quota.sidebar_alert_badge(home=agent_home),
    }
