#!/usr/bin/env python3
"""Legacy script and import surface. New code imports the owning unimem modules."""

from unimem.interfaces.cli import main

SCOPE_CONTRACT_VERSION = 1

if __name__ == "__main__":
    main()
else:
    # Existing extensions import these names from memoryctl. Keep the exports
    # here so applications never need to import a CLI to reach another service.
    import shutil
    import sys
    from pathlib import Path

    from library_paths import FRAMEWORK_ROOT, data_root, validate_mount_id
    from unimem.app.control import (
        STOCK_LIBRARY_DOCS, _connect_locked, _disconnect_locked, _set_activation_mode, check_revision,
        client_defaults, client_plan, client_revision, config_recovery, connect_agent,
        disconnect_agent, inspect_skills_matrix, integration_files, refresh_stock_library_docs,
        resolve_targets, save_client_defaults, set_activation_mode, set_skill_enabled,
    )
    from unimem.app.doctor import probe_mcp_environment, run_doctor
    from unimem.app.libraries import (
        BULLET_LINK_PREFIX_RE, _check_mount_revision, check_library_integrity,
        initialize_library, mount_add, mount_config_revision, mount_list, mount_remove, mount_update,
        rebuild_library_index, setup_library_sync, sync_libraries,
    )
    from unimem.features.clients.antigravity import (
        _check_agy_plugin_dirs, _cleanup_legacy_agy_loose_files, _matching_agy_handler,
        agy_quiet_command, configure_agy_mcp, desired_agy_mcp_entry, desired_agy_plugin_files,
        inspect_agy_plugin, install_agy_hooks, is_our_agy_mcp, reconcile_agy_rule_after_gemini,
        selected_agy_hooks,
    )
    from unimem.features.clients.catalog import (
        MCP_SERVER, _agent_mcp_path, _claude_desktop_config_path, agent_specs,
        gemini_instructions_path, scan_stray_agent_memories, shim_path, stable_bin_dir,
    )
    from unimem.features.clients.enrollment import session_mcp_connected
    from unimem.features.clients.formats import (
        AGY_MCP_KEY, CODEX_ENV_VARS, DSH_BLOCK, DSH_EMPTY, DSH_END, DSH_OTHER_SERVER, DSH_START,
        GEMINI_MD_OWNER, LEGACY_CODEX_ENV_VARS, MD_END, MD_START, TOML_ASSIGN_KEY_RE, TOML_END,
        TOML_ENV_VARS_RE, TOML_MCP_PARENT_RE, TOML_OUR_TABLE_RE, TOML_PARENT_KEY_RE,
        TOML_SECTION_HEADER, TOML_START, TOML_TOP_DOTTED_RE, _TOML_KEY, _read_json_object,
        codex_env_configured, codex_missing_env_vars, dsh_patch_root, extract_block,
        extract_managed_md, locate_toml_mcp, parse_toml_mcp_section, read_dsh_patch, read_json_mcp,
        remove_toml_ranges, replace_toml_main, restore_legacy_codex_memories, strip_block,
        toml_range_text, validate_toml_change, without_toml_markers,
    )
    from unimem.features.clients.gemini import (
        _gemini_file_text, _gemini_settings_with_integration, _gemini_skill_preflight,
        _write_gemini_file, connect_gemini, disconnect_gemini,
    )
    from unimem.features.clients.hooks import (
        _is_our_gemini_hook, _is_our_hook, _strip_our_nested_hooks, _validate_gemini_settings,
        apply_agent_hooks, desired_cursor_hooks, desired_nested_hooks, hook_selection, hook_status,
        managed_events, merge_events, remove_agent_hooks, remove_cursor_hooks, remove_nested_hooks,
    )
    from unimem.features.clients.inspection import _inspect_agent, gemini_mcp_matches, inspect_agent
    from unimem.features.clients.launchers import (
        SHIM_TARGETS, ensure_stable_shims, render_shim, resolve_python_cmd,
    )
    from unimem.features.clients.skills import (
        _sync_skills_into_dir, inspect_skills_dir, is_linked_to_hub, reconcile_skills,
        restore_skills_dir, sync_skills_into_dir,
    )
    from unimem.features.clients.state import (
        AGY_HOOK_FILES, AGY_HOOK_SCRIPT, AGY_RECALL_HOOK, AGY_REVIEW_HOOK, AGY_REVIEW_RULE,
        AGY_REVIEW_TOOLS, CURSOR_HOOK_EVENTS, CURSOR_HOOK_MARKERS, CURSOR_HOOK_SCRIPT,
        GEMINI_HOOK_EVENTS, LEGACY_STATE_DIR, LIBRARY_TEMPLATE, LOCK_FILE, MANAGED_MD_BODY,
        MEMORY_ACCESS, MEMORY_ROOT, NESTED_HOOK_EVENTS, RESTORE_DIR, SKILLS_DIR, SKILL_BACKUP_DIR,
        STATE_DIR, WRITING_POLICY, atomic_write, desired_agent_instructions, desired_mcp_args, desired_skill_entries,
        discover_hub_skills, forget_restore, integration_lock, load_restore, requires_memory_service,
        restore_record_paths, save_restore, sha256_text, skill_category,
    )
    from unimem.features.clients.writers import (
        configure_dsh, desired_json_mcp, desired_toml_block, dsh_mcp_block, edit_dsh_patch,
        inspect_dsh_patch, is_our_mcp_entry, prepare_dsh_instructions, remove_instruction_text,
        updated_toml_main,
    )
    from unimem.interfaces.arguments import _mount_description_arg, _parse_bool_flag, _session_parser
    from unimem.interfaces.cli import (
        CLI_TOOL_NAMES, _detect_cli_client, _record_cli_audit, _session_action, approve_skill_plan,
        launch_web,
    )
