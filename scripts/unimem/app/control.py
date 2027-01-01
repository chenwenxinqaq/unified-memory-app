"""Coordinate client changes, backup, recovery and skill selection."""

import json
from contextlib import contextmanager, nullcontext
from datetime import datetime
from hashlib import sha256

import activation_policy
import client_components as profiles
import skills_hub
import sync_git
from library_paths import FRAMEWORK_ROOT, config_base_dir, library_seed_files, lock_file, unlock_file

from unimem.features.clients import state as client_state
from unimem.features.clients.antigravity import (
    _check_agy_plugin_dirs, _cleanup_legacy_agy_loose_files, configure_agy_mcp,
    desired_agy_plugin_files, install_agy_hooks, is_our_agy_mcp, reconcile_agy_rule_after_gemini,
)
from unimem.features.clients.catalog import _agent_mcp_path, agent_specs
from unimem.features.clients.formats import (
    GEMINI_MD_OWNER, TOML_SECTION_HEADER, _read_json_object, codex_env_configured,
    extract_managed_md, locate_toml_mcp, parse_toml_mcp_section, read_json_mcp, remove_toml_ranges,
    replace_toml_main, restore_legacy_codex_memories, strip_block, toml_range_text,
    validate_toml_change, without_toml_markers,
)
from unimem.features.clients.gemini import _write_gemini_file, connect_gemini, disconnect_gemini
from unimem.features.clients.hooks import (
    _validate_gemini_settings, apply_agent_hooks, merge_events, remove_agent_hooks,
)
from unimem.features.clients.inspection import inspect_agent
from unimem.features.clients.launchers import ensure_stable_shims
from unimem.features.clients.skills import reconcile_skills, restore_skills_dir
from unimem.features.clients.state import (
    AGY_HOOK_FILES, MEMORY_ROOT, STATE_DIR,
    WRITING_POLICY, atomic_write, desired_agent_instructions, desired_mcp_args, discover_hub_skills,
    forget_restore, integration_lock, load_restore, restore_record_paths, save_restore, sha256_text,
)
from unimem.features.clients.writers import (
    configure_dsh, desired_json_mcp, desired_toml_block, is_our_mcp_entry,
    remove_instruction_text, updated_toml_main,
)

SCOPE_CONTRACT_VERSION = 1


# Fingerprints of the bundled text from earlier releases. A custom skill or
# policy is reported for review, never overwritten by an upgrade.
STOCK_LIBRARY_DOCS = {
    "MEMORY.md": {
        "bfb2315b84fb12fc66cd9f0b01d0c1649fcf7b378e0f2b0d9fd5e8b3936417a9",  # v0.1.47
        "bb3e6793dbd6bf7ac62049b680360a45816595689ed1793e17eaaf310b82e7c9",  # v0.1.42
        # Stock v0.1.39 and v0.1.40–41, before the handshake clarification.
        "e277d9392c4e75022f008fd09373054f7a6f0a2a522168f7c2104a2975d854f5",
        "9ee3fc48625746d32137c6a113dac9f04d3071879f1b10adb81c011fb4d8fd44",
        # Official v0.1.34 / v0.1.35 (identical) and v0.1.36 policies.
        "25bfedb3956771a8acffc8521295a7a152a1fe714ad9c5d514b39e3388d62443",
        "c8c7637b113ab9cc34ba42ee4cfdfe14ca6fc7c86caf3629664021ce26b02957",
        "8eca7d99ba9810b97a35bde2c6d46fe8a79dc2d0d001ef86b45e848cda0ed9f8",
        "ea9ebbefcd71ea10a05c3b9c7e530f7facb11ab24e96f284c95bf20ed7a1c4a1",
        "2392af2b48ad8d91d310968ba3af5eae5d58f9a577136c961053f0a98c938933",
        "b6c3320dec92377416889bc1e1ba51a4dc042a5332b84c261784c9c14a895d5e",
        "999c5d32d9ba9304334a5b588c087586317529d7dd4325d3f504f0cd2933c65c",
        "e949c315d31294a76d9ba3ff989cce1bda0fad7cb29509063c6ad620f4835aea",
        "b2d0e4ee0280c384f897c88a8bc3b05614c71da48e3168fbaa358e3e4cb672cb",
        "76018af5c5072e4a198ed5f362b464facc6062501d7f9a46e347e8d0d847a476",
    },
    "skills/unified-memory/SKILL.md": {
        "93bf6f02c81256d5dae507623db0b07cff6f0b0024310cfb0ec4a4ae6a74e031",  # v0.1.47
        "22c95e3d4ceb69bc7eb7925157f92caca6db617476d1297e6b3dcf4381597878",  # v0.1.42
        # Stock v0.1.39 and v0.1.40–41, before the handshake clarification.
        "2ac3c5c9fdfe297d01a46f8c4700391f7da77b2c60353af0f9070add1fbc3e6a",
        "0d8492b805c7689bbb62ff13c477fe8664d1ef335ecc575d2119d793f7e96aad",
        # Official v0.1.34 / v0.1.35 (identical) and v0.1.36 skills.
        "fca169050edd7f9e39e0e029b07ee405b536a2a36f856637b19fe3c10b936ef9",
        "bd66bafa33f5aeaa0efbbbbb3dcc30596552bc8bd1cee7399fb46d04a2312cf0",
        "8d28e85417e9c43a4624cfc167bc6fed63140e0785fd28398b95240e9e4d8c74",
        "bb9c0bc95f013482eb11eb501a1f218936e8a7e4f4b622b7c582fe4181246390",
        "05ce6a857b346e7dcb71ceebaf6073c3ba494269ed1176030510d79cc802b4d8",
        "031f0cb0589d8918709eb0b5283cb4515669bfa43f732b4948160c4ce3fe6d1e",
        "5bff3d435e3e02bedec5b4a252a4308e8899dcb1c87ee64b7ae4b11a8dbfd5c1",
        "d637920a2347959264341e70011b87a2c2356d0af4f76148b2d4e42a31207243",
        "87abf7d9a0620e08491fa83221b4f5d24d4979408728f939907f6ee500593e4b",
        "a56ef27315817e8478c2b539adcc6e5c25201604dbc94d61e38caed871eb72fc",
        "c916a4746b3e71a50ade7938fd9a8b21e062196b59551e91eb4f2d29e35eb943",
        "b584ab3ecd3d579ec4f9c431341049cd0adf95206abc04d9093ecf0de389930b",
        "8b3f46e43669b66d8ff843ce019f98c3d68d59a9c83243996b3b80824358c39e",
        "df7df8eae404bf779c244a7ddce029ac7883209bb521f6cb4557675fad13158e",
    },
}


def refresh_stock_library_docs(*, fix=False, only=None):
    """Migrate known personal-library defaults and leave custom edits intact."""
    changed, findings = [], []
    if not (MEMORY_ROOT / "MEMORY.md").is_file():
        return changed, findings
    with sync_git._library_lock(MEMORY_ROOT) if fix else nullcontext():
        for relative, fingerprints in STOCK_LIBRARY_DOCS.items():
            if only is not None and relative != only:
                continue
            path = MEMORY_ROOT / relative
            if not path.is_file():
                continue
            if path.is_symlink() or path.resolve() != path:
                findings.append(f"Skipped linked managed document: {path}")
                continue
            try:
                original = path.read_bytes().decode("utf-8")
            except UnicodeError:
                findings.append(f"Preserved non-UTF-8 managed document: {path}")
                continue
            if relative == "MEMORY.md":
                policy, separator, index = original.partition("\n## L0 ")
                desired = WRITING_POLICY.rstrip()
                repaired = desired + "\n" + separator + index
            else:
                policy, separator = original, "\n"
                repaired = library_seed_files()[relative].read_text(encoding="utf-8")
                desired = repaired.rstrip()
            if separator and policy.rstrip() == desired:
                continue
            if not separator or sha256_text(policy.rstrip()) not in fingerprints:
                findings.append(f"Managed document has custom edits. Preserved: {path}")
            elif fix:
                atomic_write(path, repaired)
                changed.append(f"updated bundled instructions in {path}")
            else:
                findings.append(f"Bundled instructions are outdated: {path}; run umem doctor --fix")
    return changed, findings


def integration_files(aid, spec):
    paths = set(restore_record_paths(aid))
    paths.update(spec[k] for k in ("instructions", "hooks_path", "mcp_path") if k in spec)
    if aid == "claude-desktop":
        paths.add(_agent_mcp_path(aid, spec, load_restore(aid)))
    if aid == "antigravity":
        paths.update(spec["plugin_dir"] / name for name in
                     ("plugin.json", "hooks.json", "mcp_config.json", "rules/unified-memory.md", *AGY_HOOK_FILES))
        paths.add(spec["legacy_gemini_md"])
    if aid == "gemini":
        paths.add(spec["mcp_path"].parent / "config/plugins/unified-memory/rules/unified-memory.md")
        paths.add(restore_record_paths("antigravity")[0])
    return paths


def client_revision(aid, spec):
    # No file contents or credentials are sent to the editor.
    digest = sha256(activation_policy.activation_mode().encode())
    paths = integration_files(aid, spec)
    # A Gemini-owned instruction can be created by the previous row of this batch.
    # It is read by Antigravity, but never removed as a legacy plugin rule.
    if aid == "antigravity":
        paths.add(config_base_dir() / "antigravity-desktop-quiet")
        legacy = spec["legacy_gemini_md"]
        if not legacy.exists() or (legacy.is_file() and GEMINI_MD_OWNER in legacy.read_text(encoding="utf-8")):
            paths.discard(legacy)
    if "skills_dir" in spec:
        paths.update((spec["skills_dir"], client_state.SKILLS_DIR, skills_hub.disabled_path(client_state.SKILLS_DIR)))
    for path in sorted(paths):
        digest.update(str(path).encode())
        try:
            stat = path.stat()
            digest.update(str((stat.st_ino, stat.st_size, stat.st_mtime_ns, path.resolve())).encode())
        except OSError as exc:
            digest.update(str(exc.errno).encode())
    return digest.hexdigest()


def client_defaults(home=None):
    """Machine-local defaults. The revision protects a saved draft and one-click enrollment."""
    path = config_base_dir(home=home) / "client-defaults.json"
    if path.is_symlink():
        raise ValueError("全局配置不能使用符号链接。")
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return {"selection": list(profiles.DEFAULT_SELECTION), "revision": "initial-start-stop-quiet-review"}
    value = json.loads(raw)
    if not isinstance(value, dict) or value.get("version") != 1:
        raise ValueError("无法识别全局配置版本。")
    return {"selection": profiles.defaults(profiles.saved_selection(value.get("selection"))), "revision": sha256(raw).hexdigest()}


def save_client_defaults(items, revision, home=None):
    selected = profiles.defaults(items)
    with integration_lock():
        if client_defaults(home)["revision"] != revision:
            raise ValueError("全局配置已变化，请刷新后再保存。")
        path = config_base_dir(home=home) / "client-defaults.json"
        atomic_write(path, json.dumps({"version": 1, "selection": selected}, indent=2) + "\n")


def client_plan(aid, spec, requested=None, *, info=None):
    info = info or inspect_agent(aid, spec)
    if info.get("blocked"):
        raise ValueError("；".join(info["issues"]))
    if requested is None:
        if info["enrolled"] and not info["selection"]:
            raise ValueError("无法确认原有接入项，请显式选择组件。")
        requested = info["selection"] or profiles.project(client_defaults()["selection"], info["supported"])
        if not requested:
            raise ValueError(f"{spec['name']} 不支持当前全局配置，请单独选择接入项。")
    selected = profiles.selection(aid, spec, requested)
    return {"id": aid, "selection": selected, "previous": info["selection"],
            "events": profiles.event_plan(aid, selected, activation_policy.skill_only()),
            "previous_events": info["observed_events"], "revision": client_revision(aid, spec),
            "current_state": info["state"], "issues": info["issues"]}


def check_revision(aid, spec, revision):
    if revision is not None and revision != client_revision(aid, spec):
        raise ValueError(f"{spec['name']} 配置已变化，请刷新后重新预览。")


@contextmanager
def config_recovery(aid, spec):
    """Rollback ordinary configuration writes. Skill swaps have their own manifest and recovery record."""
    originals = {}
    for path in integration_files(aid, spec):
        dest = path.resolve()
        if dest.is_file():
            originals[dest] = (dest.read_bytes(), dest.stat().st_mode & 0o777)
        elif not dest.exists():
            originals[dest] = (None, None)
    try:
        yield
    except Exception:
        for dest, (before, mode) in originals.items():
            if dest.is_file() and dest.read_bytes() == before:
                continue
            if before is None:
                dest.unlink(missing_ok=True)
            else:
                atomic_write(dest, before.decode("utf-8"))
                dest.chmod(mode)
        raise


def connect_agent(agent_id, spec, dry_run=False, *, components=None, revision=None, replace_existing=False):
    if dry_run:
        return {**client_plan(agent_id, spec, components), "dry_run": True}
    with integration_lock():
        check_revision(agent_id, spec, revision)
        info = inspect_agent(agent_id, spec)
        plan = client_plan(agent_id, spec, components, info=info)
        selected = plan["selection"]
        restore = load_restore(agent_id)
        if "instructions" in info["components"] and info["components"]["instructions"]["state"] == "modified":
            raise ValueError(f"{spec['name']} 托管指令已被手动修改，请先核对。")
        if "mcp" in selected and info["components"]["mcp"]["state"] in ("drifted", "off") and (restore or not replace_existing):
            path = spec["mcp_path"]
            if spec.get("mcp_type") == "json":
                entry = read_json_mcp(path).get("mcpServers", {}).get(spec["mcp_key"])
                if entry is not None and not is_our_agy_mcp(entry):
                    raise ValueError(f"{spec['name']} 已有同名 MCP 服务，请先核对 {path}")
            elif spec.get("mcp_type") == "toml":
                loc = locate_toml_mcp(without_toml_markers(path.read_text(encoding="utf-8")), path) if path.exists() else None
                if loc and loc["main"] and not is_our_mcp_entry(*parse_toml_mcp_section(toml_range_text(loc, loc["main"]))):
                    raise ValueError(f"{spec['name']} 已有同名 MCP 服务，请先核对 {path}")
        with config_recovery(agent_id, spec) if components is not None or revision is not None else nullcontext():
            changes = []
            if (components is not None and restore and agent_id in profiles.EVENTS
                    and set(selected).intersection(profiles.BASE) == set(plan["previous"]).intersection(profiles.BASE)
                    and set(selected) != set(plan["previous"]) and info["state"] == "managed"
                    and "mcp" in selected):
                # Editing hook preferences must not re-sync unrelated rules or skills.
                restore["selection"] = selected
                if plan["events"]:
                    ensure_stable_shims()
                if agent_id == "antigravity":
                    _check_agy_plugin_dirs(spec)
                    if plan["events"]:
                        manifest = spec["plugin_dir"] / "plugin.json"
                        if not manifest.exists():
                            atomic_write(manifest, desired_agy_plugin_files(spec)["plugin.json"])
                    changes.extend(f"updated {p}" for p in install_agy_hooks(spec["plugin_dir"], restore))
                elif agent_id == "gemini":
                    path = spec["mcp_path"]
                    data = read_json_mcp(path)
                    _validate_gemini_settings(data, path)
                    merge_events(data, agent_id, plan["events"])
                    if not data.get("hooks") and not restore.get("hooks_key_existed", False):
                        data.pop("hooks", None)
                    new = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
                    _write_gemini_file(path, new)
                    restore["gemini_settings_hash"] = sha256_text(new)
                    changes.append(f"updated hooks in {path}")
                else:
                    apply_agent_hooks(agent_id, spec, restore, changes)
                save_restore(agent_id, restore)
                result = {"id": agent_id, "changes": changes or ["saved preferences"]}
            elif "mcp" not in selected:
                if "mcp" in plan["previous"]:
                    changes.extend(_disconnect_locked(agent_id, spec)["changes"])
                    restore = {}
                restore["selection"] = selected
                if agent_id == "antigravity":
                    _check_agy_plugin_dirs(spec)
                    manifest = spec["plugin_dir"] / "plugin.json"
                    if not manifest.exists():
                        atomic_write(manifest, desired_agy_plugin_files(spec)["plugin.json"])
                        restore["plugin_manifest_created"] = True
                reconcile_skills(agent_id, spec, restore, changes)
                restore["connected_at"] = datetime.now().isoformat(timespec="seconds")
                save_restore(agent_id, restore)
                result = {"id": agent_id, "changes": changes or ["already up to date"]}
            else:
                restore["selection"] = selected
                result = _connect_locked(agent_id, spec, restore)
            after = inspect_agent(agent_id, spec)
            result.update(state=after["state"], selection=selected, events=after["events"])
            if after["issues"]:
                result["issues"] = after["issues"]
            return result


def _connect_locked(agent_id, spec, restore):
    changes = []
    selected = restore["selection"]
    if agent_id == "gemini":
        result = connect_gemini(spec, restore)
        reconcile_agy_rule_after_gemini(result["changes"])
        return result
    for changed in ensure_stable_shims():
        changes.append(f"wrote launcher {changed}")
    if spec.get("mode") == "agy_plugin":
        _check_agy_plugin_dirs(spec)
        pdir = spec["plugin_dir"]
        expected = desired_agy_plugin_files(spec)
        rule = pdir / "rules/unified-memory.md"
        if rule.is_symlink():
            raise ValueError(f"Antigravity 插件规则是符号链接：{rule}")
        if rule.is_file() and restore.get("agy_rule_hash"):
            current_rule = rule.read_text(encoding="utf-8")
            if current_rule != expected["rules/unified-memory.md"] and sha256_text(current_rule) != restore["agy_rule_hash"]:
                raise ValueError(f"Antigravity 插件规则已有手工修改，请核对后再接入：{rule}")
        hooks_path = pdir / "hooks.json"
        if hooks_path.exists():
            _read_json_object(hooks_path, "Antigravity hooks 配置")
        configure_agy_mcp(spec, changes, connect=True)
        if "instructions" not in selected:
            expected.pop("rules/unified-memory.md")
            if restore.pop("agy_rule_hash", None) and rule.exists():
                rule.unlink()
                changes.append(f"removed {rule}")
        if not ({"instructions", "skill"} & set(selected) or set(profiles.HOOKS) & set(selected)):
            expected.pop("plugin.json")
        for rel, content in expected.items():
            dest = pdir / rel
            if not dest.is_file() or dest.read_text(encoding="utf-8") != content:
                atomic_write(dest, content)
                changes.append(f"wrote {dest}")
        # Persist rule ownership before later config operations can fail.
        if "instructions" in selected:
            restore["agy_rule_hash"] = sha256_text(expected["rules/unified-memory.md"])
        save_restore(agent_id, restore)
        changes.extend(f"wrote {path}" for path in install_agy_hooks(pdir, restore))
        reconcile_skills(agent_id, spec, restore, changes)
        if "instructions" in selected:
            _cleanup_legacy_agy_loose_files(spec, changes)
        restore["connected_at"] = datetime.now().isoformat(timespec="seconds")
        save_restore(agent_id, restore)
        return {"id": agent_id, "changes": changes or ["already up to date"]}

    inst_path = spec.get("instructions")
    mcp_path = _agent_mcp_path(agent_id, spec, restore)

    if spec.get("mode") == "dsh_patch":
        configure_dsh(spec, restore, changes, connect=True)
    elif inst_path is not None and "instructions" not in selected:
        if restore.get("instructions_block_hash") and inst_path.is_file():
            if inst_path.is_symlink():
                raise ValueError(f"指令是符号链接：{inst_path}")
            current = inst_path.read_text(encoding="utf-8")
            parsed = extract_managed_md(current, inst_path)
            if parsed:
                _write_gemini_file(inst_path, remove_instruction_text(parsed, restore, current))
                changes.append(f"removed managed block from {inst_path}")
        for key in ("instructions_existed", "instructions_backup", "instructions_block_hash"):
            restore.pop(key, None)
    elif inst_path is not None:
        if inst_path.is_symlink():
            raise RuntimeError(f"{inst_path} is a symlink; remove or convert it to a regular file first.")
        existed_before = inst_path.is_file()
        orig_text = inst_path.read_text(encoding="utf-8") if existed_before else ""
        if "instructions_existed" not in restore:
            restore["instructions_existed"] = existed_before
            if existed_before:
                restore["instructions_backup"] = orig_text

        working_text = orig_text
        parsed = extract_managed_md(working_text, inst_path)
        if parsed is None:
            prefix = working_text.rstrip("\n")
            new_text = f"{prefix}\n\n{desired_agent_instructions(agent_id)}\n" if prefix else f"{desired_agent_instructions(agent_id)}\n"
            if new_text != orig_text:
                atomic_write(inst_path, new_text)
                changes.append(f"injected managed block into {inst_path}")
        else:
            rebuilt = parsed[0] + desired_agent_instructions(agent_id) + parsed[2]
            if rebuilt != orig_text:
                atomic_write(inst_path, rebuilt)
                changes.append(f"updated managed block in {inst_path}")
        restore["instructions_block_hash"] = sha256_text(desired_agent_instructions(agent_id))

    # 2. MCP config
    if spec.get("mcp_type") == "json":
        data = read_json_mcp(mcp_path)
        if agent_id in {"workbuddy", "claude-desktop"} and "mcp_had_previous" not in restore:
            restore["mcp_file_existed"] = mcp_path.exists()
            restore["mcp_servers_existed"] = "mcpServers" in data
        if agent_id == "claude-desktop":
            restore["mcp_path"] = str(mcp_path)
        servers = data.setdefault("mcpServers", {})
        desired = desired_json_mcp(spec)
        if "mcp_had_previous" not in restore:
            if spec["mcp_key"] in servers and not (agent_id == "cursor" and servers[spec["mcp_key"]] == desired):
                restore["mcp_had_previous"] = True
                restore["previous_mcp"] = servers[spec["mcp_key"]]
            else:
                restore["mcp_had_previous"] = False
            save_restore(agent_id, restore)  # Preserve the pre-connect entry before replacing it.
        if servers.get(spec["mcp_key"]) != desired:
            servers[spec["mcp_key"]] = desired
            atomic_write(mcp_path.resolve(), json.dumps(data, ensure_ascii=False, indent=2) + "\n")
            changes.append(f"updated mcpServers.{spec['mcp_key']} in {mcp_path}")
    elif spec.get("mcp_type") == "toml":
        toml_text = mcp_path.read_text(encoding="utf-8") if mcp_path.is_file() else ""
        orig_toml = toml_text
        toml_text = restore_legacy_codex_memories(toml_text, restore)
        if toml_text != orig_toml:
            changes.append(f"restored the previous Codex memory setting in {mcp_path}")
        restore.pop("previous_codex_features_memories", None)

        block = desired_toml_block()
        exp_cmd, exp_args = desired_mcp_args()
        toml_text = without_toml_markers(toml_text)
        loc = locate_toml_mcp(toml_text, mcp_path)
        if loc is None or loc["main"] is None:
            prefix = toml_text.rstrip("\n")
            toml_text = f"{prefix}\n\n{block}\n" if prefix else f"{block}\n"
            changes.append(f"added {TOML_SECTION_HEADER} to {mcp_path}")
        else:
            main_text = toml_range_text(loc, loc["main"])
            cur_cmd, cur_args = parse_toml_mcp_section(main_text)
            if "toml_had_previous" not in restore and cur_cmd and not is_our_mcp_entry(cur_cmd, cur_args):
                restore["toml_had_previous"] = True
                restore["previous_toml_section"] = main_text.rstrip("\n")
            if cur_cmd != exp_cmd or cur_args != exp_args or not codex_env_configured(main_text):
                toml_text = replace_toml_main(loc, updated_toml_main(main_text, exp_cmd, exp_args))
                changes.append(f"updated {TOML_SECTION_HEADER} in {mcp_path}")
        if toml_text != orig_toml:
            validate_toml_change(orig_toml, toml_text, mcp_path)
            atomic_write(mcp_path, toml_text)
        restore["expected_mcp_cmd"] = exp_cmd
        restore["expected_mcp_args"] = exp_args

    # 2b. Deterministic client hooks (session context + post-turn write check)
    if spec.get("hooks_path") is not None:
        apply_agent_hooks(agent_id, spec, restore, changes)

    reconcile_skills(agent_id, spec, restore, changes)

    restore["connected_at"] = datetime.now().isoformat(timespec="seconds")
    save_restore(agent_id, restore)

    return {"id": agent_id, "state": "managed", "changes": changes or ["already up to date"]}


def set_activation_mode(mode, home=None):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    with (STATE_DIR / "activation.lock").open("a+", encoding="utf-8") as handle:
        lock_file(handle.fileno())
        try:
            return _set_activation_mode(mode, home=home)
        finally:
            unlock_file(handle.fileno())


def _set_activation_mode(mode, home=None):
    # Capture targets before changing expected templates. Do not connect new clients.
    targets, errors = [], []
    for aid, spec in agent_specs(home=home).items():
        if any(path.is_file() for path in restore_record_paths(aid)):
            targets.append((aid, spec))
            continue
        try:
            components = inspect_agent(aid, spec)["components"]
        except (OSError, ValueError, RuntimeError) as exc:
            errors.append({"id": aid, "error": str(exc)})
            continue
        # Missing hooks count as compliant in skill-only mode, not as enrollment.
        # An unrelated MCP entry may be drifted; do not take it over implicitly.
        if any(components.get(name, {}).get("state") == "managed" for name in ("mcp", "instructions")):
            targets.append((aid, spec))
    with integration_lock():
        activation_policy.save_activation_mode(mode)
    results = []
    try:
        refresh_stock_library_docs(fix=True, only="skills/unified-memory/SKILL.md")
    except (OSError, ValueError, RuntimeError) as exc:
        errors.append({"id": "library-skill", "error": str(exc)})
    for aid, spec in targets:
        try:
            results.append(connect_agent(aid, spec))
        except (OSError, ValueError, RuntimeError) as exc:
            errors.append({"id": aid, "error": str(exc)})
    # Retain the requested policy if a client fails. Hooks/MCP consult it live.
    return {"mode": mode, "results": results, "errors": errors,
            "restart_required": True}


def disconnect_agent(agent_id, spec, force=False, *, revision=None):
    with integration_lock():
        check_revision(agent_id, spec, revision)
        with config_recovery(agent_id, spec) if revision is not None else nullcontext():
            return _disconnect_locked(agent_id, spec, force)


def _disconnect_locked(agent_id, spec, force=False):
    changes = []
    restore = load_restore(agent_id)
    selected = restore.get("selection", profiles.ORDER)
    if "mcp" not in selected:
        if agent_id == "antigravity":
            _check_agy_plugin_dirs(spec)
        restore_skills_dir(agent_id, spec["skills_dir"], restore, changes)
        if agent_id == "antigravity" and restore.get("plugin_manifest_created"):
            manifest = spec["plugin_dir"] / "plugin.json"
            if (not manifest.is_symlink() and manifest.is_file()
                    and manifest.read_text() == desired_agy_plugin_files(spec)["plugin.json"]):
                manifest.unlink()
                for directory in (spec["skills_dir"], spec["plugin_dir"]):
                    if directory.is_dir() and not any(directory.iterdir()):
                        directory.rmdir()
        forget_restore(agent_id)
        return {"id": agent_id, "state": "unmanaged", "changes": changes}
    if agent_id == "gemini":
        result = disconnect_gemini(spec, restore, force=force)
        reconcile_agy_rule_after_gemini(result["changes"])
        return result
    if spec.get("mode") == "agy_plugin":
        _check_agy_plugin_dirs(spec)
        pdir = spec["plugin_dir"]
        rule_path = pdir / "rules" / "unified-memory.md"
        if rule_path.is_file():
            saved_hash = restore.get("agy_rule_hash")
            cur_hash = sha256_text(rule_path.read_text(encoding="utf-8"))
            if saved_hash and cur_hash != saved_hash and not force:
                raise RuntimeError(
                    f"Managed rule in {rule_path} was edited manually; reconcile or re-run with --force."
                )
        configure_agy_mcp(spec, changes, connect=False)
        if "skill" in selected:
            restore_skills_dir(agent_id, spec["skills_dir"], restore, changes)
        if pdir.exists():
            install_agy_hooks(pdir, {"selection": []})
            # Only remove known plugin files. Restored skills and other user
            # files must survive even when they are inside the plugin tree.
            files = []
            plugin = pdir / "plugin.json"
            if plugin.is_file() and plugin.read_text(encoding="utf-8") == desired_agy_plugin_files(spec)["plugin.json"]:
                files.append("plugin.json")
            if "instructions" in selected and restore.get("agy_rule_hash"):
                files.append("rules/unified-memory.md")
            if not (pdir / "hooks.json").exists():
                files.extend(rel for rel in AGY_HOOK_FILES if (pdir / rel).is_file()
                             and (pdir / rel).read_bytes() == (FRAMEWORK_ROOT / rel).read_bytes())
            for relative in files:
                (pdir / relative).unlink(missing_ok=True)
            for directory in (pdir / "scripts", pdir / "rules", spec["skills_dir"], pdir):
                if directory.is_dir() and not any(directory.iterdir()):
                    directory.rmdir()
            changes.append(f"removed Antigravity plugin {pdir}")
        _cleanup_legacy_agy_loose_files(spec, changes)
        forget_restore(agent_id)
        return {"id": agent_id, "state": "unmanaged", "changes": changes or ["nothing to remove"]}

    inst_path = spec.get("instructions")
    mcp_path = _agent_mcp_path(agent_id, spec, restore)

    if spec.get("mode") == "dsh_patch":
        configure_dsh(spec, restore, changes, connect=False, force=force)
    elif "instructions" in selected and inst_path is not None and inst_path.is_file() and not inst_path.is_symlink():
        text = inst_path.read_text(encoding="utf-8")
        parsed = extract_managed_md(text, inst_path)
        if parsed is not None:
            saved_hash = restore.get("instructions_block_hash")
            if saved_hash and sha256_text(parsed[1]) != saved_hash and not force:
                raise RuntimeError(
                    f"Managed block in {inst_path} was edited manually; reconcile or re-run with --force."
                )
            cleaned = strip_block(parsed[0], parsed[2])
            if not cleaned and not restore.get("instructions_existed", True):
                inst_path.unlink()
                changes.append(f"removed empty {inst_path}")
            else:
                atomic_write(inst_path, cleaned)
                changes.append(f"removed managed block from {inst_path}")

    if spec.get("mcp_type") == "json" and mcp_path.is_file():
        data = read_json_mcp(mcp_path)
        servers = data.get("mcpServers") or {}
        if spec["mcp_key"] in servers:
            current = servers[spec["mcp_key"]]
            if agent_id == "workbuddy":
                ours = current == desired_json_mcp(spec)
            else:
                ours = current == desired_json_mcp(spec) or (
                    isinstance(current, dict) and is_our_mcp_entry(current.get("command"), current.get("args")))
            if not ours and not force:
                if not restore:
                    return {"id": agent_id, "state": "unmanaged", "changes": ["nothing to remove"]}
                raise RuntimeError(f"{spec['name']} 的同名服务配置已更改，请先核对 {mcp_path}，或加 --force 移除")
            if restore.get("mcp_had_previous"):
                servers[spec["mcp_key"]] = restore["previous_mcp"]
                changes.append(f"restored previous mcpServers.{spec['mcp_key']} in {mcp_path}")
            else:
                del servers[spec["mcp_key"]]
                changes.append(f"removed mcpServers.{spec['mcp_key']} from {mcp_path}")
            if not servers and restore.get("mcp_servers_existed") is False:
                data.pop("mcpServers")
            if not data and restore.get("mcp_file_existed") is False:
                mcp_path.resolve().unlink()
            else:
                atomic_write(mcp_path.resolve(), json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    elif spec.get("mcp_type") == "toml" and mcp_path.is_file():
        orig_toml = mcp_path.read_text(encoding="utf-8")
        text = without_toml_markers(orig_toml)
        loc = locate_toml_mcp(text, mcp_path)
        if loc is not None and loc["main"] is not None:
            cur_cmd, cur_args = parse_toml_mcp_section(toml_range_text(loc, loc["main"]))
            exp_cmd = restore.get("expected_mcp_cmd")
            exp_args = restore.get("expected_mcp_args")
            if exp_cmd and (cur_cmd != exp_cmd or cur_args != exp_args) and not force:
                raise RuntimeError(
                    f"TOML section {TOML_SECTION_HEADER} in {mcp_path} was edited manually; reconcile or re-run with --force."
                )
            if not exp_cmd and not is_our_mcp_entry(cur_cmd, cur_args) and not force:
                # Never connected here (or the restore record is gone): the table is the user's own.
                changes.append(f"kept {TOML_SECTION_HEADER} in {mcp_path}: not written by Unified Memory")
            elif restore.get("toml_had_previous") and restore.get("previous_toml_section"):
                prev_sec = without_toml_markers(restore["previous_toml_section"]).strip()
                text = replace_toml_main(loc, prev_sec)
                changes.append(f"restored previous {TOML_SECTION_HEADER} in {mcp_path}")
            else:
                # Our table plus the subtables Codex added for it (tool approvals); nothing else.
                text = remove_toml_ranges(loc, [loc["main"], *loc["subs"]])
                changes.append(f"removed {TOML_SECTION_HEADER} from {mcp_path}")
        restored_text = restore_legacy_codex_memories(text, restore)
        if restored_text != text:
            changes.append(f"restored the previous Codex memory setting in {mcp_path}")
        text = restored_text
        if text != orig_toml:
            validate_toml_change(orig_toml, text, mcp_path)
            atomic_write(mcp_path, text)

    if spec.get("hooks_path") is not None:
        remove_agent_hooks(agent_id, spec, restore, changes)

    if "skills_dir" in spec and "skill" in selected:
        restore_skills_dir(agent_id, spec["skills_dir"], restore, changes)

    forget_restore(agent_id)

    return {"id": agent_id, "state": "unmanaged", "changes": changes or ["nothing to remove"]}


def set_skill_enabled(target_folder, enabled, home=None, client=""):
    """Enable or disable a skill (or 'all') and automatically re-sync connected agents."""
    hub = discover_hub_skills()
    known = {item["folder"] for item in hub}
    if target_folder != "all" and target_folder not in known:
        raise ValueError(f"Unknown skill '{target_folder}'.")

    cid = skills_hub.normalize_client_id(client)
    if client and not cid:
        raise ValueError(f"Unknown skill client: {client}")
    slugs = known if target_folder == "all" else {target_folder}
    if target_folder == "all" and not enabled:
        slugs.discard("unified-memory")
    with skills_hub.skill_lock():
        skills_hub.set_enabled(client_state.SKILLS_DIR, slugs, enabled, cid, reset=target_folder == "all")

    # A single on-demand skill alone does not enroll the client in MCP or hooks.
    synced_agents = []
    specs = agent_specs(home=home)
    for aid, spec in specs.items():
        if "skills_dir" not in spec or (cid and aid != cid):
            continue
        components = inspect_agent(aid, spec)["components"]
        if components["skill"]["state"] != "off" and (any(path.is_file() for path in restore_record_paths(aid)) or any(
            components.get(name, {}).get("state") == "managed" for name in ("mcp", "instructions")
        )):
            connect_agent(aid, spec)
            synced_agents.append(aid)
    return {"skill": target_folder, "enabled": enabled, "synced_agents": synced_agents}


def inspect_skills_matrix(home=None):
    """Return full list of hub skills with per-agent attachment states."""
    hub = discover_hub_skills()
    specs = agent_specs(home=home)
    out = []
    manifest = skills_hub.load_manifest()
    disabled = {aid: skills_hub.disabled_skills(client_state.SKILLS_DIR, aid) for aid in specs}
    for item in hub:
        slug = item["folder"]
        src = client_state.SKILLS_DIR / slug
        per_agent = {}
        for aid, spec in specs.items():
            if "skills_dir" not in spec:
                continue
            dest = spec["skills_dir"] / slug
            per_agent[aid] = skills_hub.inspect_entry(dest, src, manifest)
        out.append({**item, "agents": per_agent,
                    "enabled_by_client": {aid: slug not in disabled[aid] for aid in per_agent}})
    return out


def resolve_targets(target, home=None):
    """Resolve 'all', 'detected', or a specific agent id."""
    specs = agent_specs(home=home)
    if target == "all":
        return list(specs.items())
    if target == "detected":
        return [
            (aid, spec)
            for aid, spec in specs.items()
            if any(p.exists() for p in spec["detect_paths"])
        ]
    if target not in specs:
        raise SystemExit(f"Unknown agent '{target}'. Choose from: all, detected, {', '.join(specs)}")
    return [(target, specs[target])]
