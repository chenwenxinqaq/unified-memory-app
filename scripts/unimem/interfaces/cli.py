"""Adapt local CLI commands to backend operations and serialize results."""

import json
import os
import shlex
import subprocess
import sys
import time
from pathlib import Path

import activation_policy
import agent_quota
import async_sync
import audit_log
import client_components as profiles
import entry_fields
import environment_scope
import isolated_reader
import skills_hub
import sync_git
import vault
from library_paths import FRAMEWORK_ROOT, data_root, resolve_libraries, verify_scope_runtime

from unimem.app.control import (
    connect_agent, disconnect_agent, inspect_skills_matrix, refresh_stock_library_docs,
    resolve_targets, set_activation_mode, set_skill_enabled,
)
from unimem.app.doctor import run_doctor
from unimem.app.libraries import (
    initialize_library, mount_add, mount_list, mount_remove, mount_update, rebuild_library_index,
    setup_library_sync, sync_libraries,
)
from unimem.features.clients import state as client_state
from unimem.features.clients.catalog import MCP_SERVER, agent_specs, shim_path, stable_bin_dir
from unimem.features.clients.inspection import inspect_agent
from unimem.features.clients.launchers import ensure_stable_shims, resolve_python_cmd
from unimem.features.clients.state import MEMORY_ROOT, STATE_DIR, discover_hub_skills
from unimem.interfaces.arguments import build_parser

SCOPE_CONTRACT_VERSION = 1


CLI_TOOL_NAMES = {
    "list": "memory_list",
    "search": "memory_search",
    "read": "memory_read",
    "write": "memory_upsert",
    "lint": "memory_lint",
}


def _detect_cli_client():
    configured = os.environ.get("UNIFIED_MEMORY_CLIENT", "").strip()
    if configured:
        return audit_log.normalize_client(configured)
    if any(os.environ.get(k) for k in ("CODEX_THREAD_ID", "CODEX_SHELL", "CODEX_INTERNAL_ORIGINATOR_OVERRIDE")):
        return "Codex"
    if any(os.environ.get(k) for k in ("CLAUDECODE", "CLAUDE_CODE", "CLAUDE_CODE_ENTRYPOINT")):
        return "Claude Code"
    if any(os.environ.get(k) for k in ("CURSOR_AGENT", "CURSOR_TRACE_ID")):
        return "Cursor"
    if any(os.environ.get(k) for k in ("DSH_SESSION", "DSH_CLI")):
        return "DeepSeek Harness"
    return "CLI"


def _record_cli_audit(command, args, data, ok, ms, output_text="", error=""):
    tool = CLI_TOOL_NAMES.get(command)
    if not tool:
        return
    try:
        ev = {
            "source": "cli",
            "client": _detect_cli_client(),
            "tool": tool,
            "ok": ok,
            "ms": ms,
            "library": getattr(args, "library", None),
        }
        if command == "search":
            ev["query"] = str(getattr(args, "query", ""))[:120]
        if getattr(args, "layer", ""):
            ev["layer"] = args.layer
        if not ok:
            ev["error"] = str(error)[:160]
            audit_log.record(ev)
            return
        if output_text:
            ev["bytes"] = len(output_text.encode("utf-8"))
            ev["tokens"] = audit_log.estimate_tokens(output_text)
        if command == "search" and isinstance(data, list):
            ev["hits"] = len(data)
            ev["refs"] = [h.get("ref") for h in data[: audit_log.MAX_AUDIT_REFS] if isinstance(h, dict) and h.get("ref")]
        elif command == "list" and isinstance(data, list):
            ev["hits"] = len(data)
        elif isinstance(data, dict):
            if command == "read" and isinstance(data.get("entries"), list):
                refs = [
                    e.get("ref") or e.get("path")
                    for e in data["entries"]
                    if isinstance(e, dict) and (e.get("ref") or e.get("path"))
                ]
                ev["refs"] = refs[: audit_log.MAX_AUDIT_REFS]
                ev["hits"] = len(refs)
                libs = {e.get("library") for e in data["entries"] if isinstance(e, dict) and e.get("library")}
                if len(libs) == 1:
                    ev["library"] = next(iter(libs))
            else:
                ev["ref"] = data.get("ref") or data.get("path") or data.get("to")
                ev["library"] = data.get("library") or ev.get("library")
                if command == "write":
                    ev["action"] = data.get("status") or data.get("action")
                    if data.get("mode"):
                        ev["mode"] = data.get("mode")
                    if data.get("section_action"):
                        ev["section_action"] = data.get("section_action")
        audit_log.add_layer_metrics(ev, data)
        audit_log.record(ev)
    except Exception:
        pass


def launch_web(args, parser):
    """Hand the foreground process to this installation's Web manager."""
    manager = FRAMEWORK_ROOT / "manager" / "manager.py"
    if not manager.is_file():
        parser.exit(1, "缺少网页管理组件，请重新安装完整的 UniMem。\n")
    if args.port is not None and not 0 <= args.port <= 65535:
        parser.error("--port 必须在 0 到 65535 之间。")
    try:
        primary = data_root(args.memory_root)
        if not (primary / "MEMORY.md").is_file():
            # A missing configured path may be an offline mount. Only bootstrap
            # a fresh, unconfigured default directory, never a broken symlink.
            default = Path.home() / "UnifiedMemory"
            if (args.memory_root is None and not os.environ.get("UNIFIED_MEMORY_ROOT")
                    and not os.path.lexists(default)):
                initialize_library(primary)
            else:
                parser.exit(2, f"找不到 {primary / 'MEMORY.md'}。请检查路径或挂载状态。"
                            f"如需创建新库，请运行 umem init --path {shlex.quote(str(primary))}。\n")
        command = [sys.executable, "-B", str(manager), "--memory-root", str(primary)]
        if args.also_root is not None:
            command.extend(("--also-root", str(data_root(args.also_root))))
        if args.port is not None:
            command.extend(("--port", str(args.port)))
        if not args.no_open:
            command.append("--open-browser")
        # No intermediate process. Ctrl+C and in-place upgrades stay with the server.
        os.execv(sys.executable, command)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"无法启动网页管理器：{exc}\n")


def approve_skill_plan(plan):
    """A terminal decision is deliberately separate from the MCP confirm argument."""
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        return False
    print(json.dumps(plan, ensure_ascii=True, indent=2), file=sys.stderr)
    print("共享脚本可能执行代码，软链会随源库变化。请核对上方来源、目标及文件摘要。"
          "输入 approve 确认，其他输入取消：", file=sys.stderr, end="", flush=True)
    return sys.stdin.readline().strip() == "approve"


def _session_action(args):
    import session_access
    from unimem.app import session_service

    action = args.session_cmd
    if action == "status":
        return session_access.status()
    if action == "mode":
        return session_service.switch_mode(
            args.scope, revision=None,
            sources=args.source,
            excluded=args.exclude,
            follow_connected=True if args.follow_connected else None,
        )
    if action == "index":
        return session_service.refresh_index()
    if action in ("enable", "disable") and args.project == session_access.ALL:
        raise session_access.SessionError("请用 --all-projects 明确指定跨项目范围。")
    if args.all_projects and action in ("enable", "disable"):
        if action == "disable":
            return session_access.change_all(remove=True)
        return session_access.change_all(args.source, excluded=args.exclude, allow_mcp=args.allow_mcp)
    if action == "enable":
        if args.exclude:
            raise session_access.SessionError("--exclude 仅适用于 --all-projects。")
        return session_access.change(args.project, args.source, allow_mcp=args.allow_mcp)
    if action == "disable":
        return session_access.change(args.project, remove=True)
    import session_recall
    options = {k: v for k, v in vars(args).items()
               if k not in ("command", "session_cmd", "project", "all_projects") and v is not None}
    target = session_service.local_target(args.project, all_projects=args.all_projects)
    return session_recall.call(action, target, options)


def main():
    parser = build_parser()
    if len(sys.argv) == 1:
        print("UniMem\n\n"
              "  umem web                 打开网页管理器\n"
              "  umem list --limit 10     查看最近的记忆\n"
              "  umem search \"部署\"       搜索记忆\n"
              "  umem environment         查看环境编号和记忆库位置\n"
              "  umem --help              查看全部命令")
        return
    args = parser.parse_args()

    if args.command == 'vault':
        try:
            print(json.dumps(vault.cli(args), ensure_ascii=False, indent=2))
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            print(json.dumps({'error': str(exc) if isinstance(exc, vault.VaultError) else 'Vault operation failed.'}), file=sys.stderr)
            raise SystemExit(1)
        return

    if args.command == "session":
        import session_access
        try:
            print(json.dumps(_session_action(args), ensure_ascii=False, indent=2))
        except session_access.SessionError as exc:
            parser.exit(1, f"{exc}\n")
        except (OSError, ValueError, RuntimeError):
            parser.exit(1, "会话查证未完成，请检查本机设置和文件权限。\n")
    elif args.command == "web":
        launch_web(args, parser)
    elif args.command == "metadata":
        from unimem_engine import WorkspaceStore
        store = None
        try:
            store = WorkspaceStore(MEMORY_ROOT)
            target = store._resolve_single_store(args.library)
            changes = {k: getattr(args, k) == "on" for k in entry_fields.SWITCHES if getattr(args, k)}
            if target.mode == "ro" and any(changes.get(k) for k in ("attribution", "terms")):
                raise ValueError("只读库不可开启署名或检索词写入。")
            if changes:
                with target.write_lock():
                    result = entry_fields.configure(target.root, **changes)
            else:
                result = entry_fields.settings(target.root)
            print(json.dumps({"library": target.library_id, **result}, ensure_ascii=False, indent=2))
        except (ValueError, OSError) as exc:
            parser.exit(1, f"{exc}\n")
        finally:
            if store is not None:
                store.shutdown()
    elif args.command in {"list", "search", "read", "write", "lint"}:
        from unimem_engine import WorkspaceStore
        from unimem.app import memory_service

        started = time.monotonic()
        scheduler = async_sync.DetachedSyncScheduler() if args.command == "write" else None
        store = None
        try:
            store = WorkspaceStore(MEMORY_ROOT, async_scheduler=scheduler, audit_client="CLI")
            if args.command in {"list", "search"}:
                # The CLI has always listed all libraries. MCP defaults to personal.
                request = dict(vars(args), library=args.library or "*", include_archived=args.archived)
                operation = memory_service.list_entries if args.command == "list" else memory_service.search
                result = operation(store, request)
            elif args.command == "lint":
                result = store.lint(stale_days=args.stale_days, library=args.library or "personal")
            elif args.command == "read":
                request = dict(vars(args), library=args.library or "")
                if len(args.paths) == 1:
                    request["path"] = request.pop("paths")[0]
                result = memory_service.read(store, request, client_name=_detect_cli_client())
            else:
                if args.body is not None and args.body_file is not None:
                    raise ValueError("Pass either --body or --body-file, not both.")
                if args.body is None and args.body_file is None:
                    raise ValueError("Provide either --body or --body-file.")
                if args.body is not None:
                    body = args.body
                else:
                    body = sys.stdin.read() if args.body_file == "-" else Path(args.body_file).read_text(encoding="utf-8")
                result = store.upsert_entry(
                    args.layer,
                    args.name,
                    args.title,
                    args.description,
                    body,
                    library=args.library or "personal",
                    scope=args.scope,
                    expected_updated_at=args.expected_updated_at,
                    aliases=args.aliases, keywords=args.keywords,
                    mode="append" if args.append else "replace",
                    section=args.section,
                    verified_at=args.verified_at,
                    valid_until=args.valid_until,
                )
                result["scope"] = "local" if result.get("environment_id") else "global"
        except (ValueError, OSError) as exc:
            elapsed_ms = int((time.monotonic() - started) * 1000)
            _record_cli_audit(args.command, args, None, False, elapsed_ms, error=str(exc))
            parser.exit(1, f"{exc}\n")
        finally:
            if store is not None:
                store.shutdown()
        output_text = json.dumps(entry_fields.public_result(result), ensure_ascii=False, indent=2)
        elapsed_ms = int((time.monotonic() - started) * 1000)
        _record_cli_audit(args.command, args, result, True, elapsed_ms, output_text=output_text)
        print(output_text)
    elif args.command == "environment":
        try:
            info = environment_scope.contract(MEMORY_ROOT)
            info["source"] = environment_scope.identity_source()
            if args.review:
                from unimem_engine import MemoryStore
                entries = MemoryStore(MEMORY_ROOT).collect_entries(include_archived=True)
                info["review"] = [
                    {"path": item["path"], "title": item["title"], "updated_at": item["updated_at"]}
                    for item in entries if not item.get("environment_id")
                    and environment_scope.has_local_hints(item["title"], item["description"], item["body"])
                ]
        except (ValueError, OSError) as exc:
            parser.exit(1, f"{exc}\n")
        print(json.dumps(info, ensure_ascii=False, indent=2))
    elif args.command == "init":
        print(json.dumps(initialize_library(target_root=args.path, shared=args.shared), ensure_ascii=False, indent=2))
    elif args.command == "rebuild-index":
        print(json.dumps(rebuild_library_index(args.target), ensure_ascii=False, indent=2))
    elif args.command == "mount":
        if args.mount_cmd == "list":
            print(json.dumps({"libraries": mount_list()}, ensure_ascii=False, indent=2))
        elif args.mount_cmd == "add":
            res = mount_add(
                args.id,
                args.path,
                label=args.label,
                description=args.description,
                mode=args.mode,
                layers=args.layers or None,
                git_url=args.git_url,
                remote=args.remote,
                branch=args.branch,
                auto_commit=args.auto_commit,
                auto_push=args.auto_push,
                role=args.role,
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
        elif args.mount_cmd == "update":
            res = mount_update(
                args.id,
                label=args.label,
                description=args.description,
                mode=args.mode,
                layers=args.layers,
                enabled=args.enabled,
                remote_url=args.remote_url,
                remote=args.remote,
                branch=args.branch,
                auto_commit=args.auto_commit,
                auto_push=args.auto_push,
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
        elif args.mount_cmd == "remove":
            print(json.dumps(mount_remove(args.id), ensure_ascii=False, indent=2))
    elif args.command == "sync":
        if args.sync_cmd == "run":
            try:
                res = sync_libraries(args.target, pull_only=args.pull_only, push_only=args.push_only)
            except (ValueError, OSError) as exc:
                parser.exit(1, f"{exc}\n")
            print(json.dumps(res, ensure_ascii=False, indent=2))
            parser.exit(sync_git.sync_exit_code(res["results"]))
        elif args.sync_cmd == "status":
            res = sync_libraries(args.target, status_only=True)
            print(json.dumps(res, ensure_ascii=False, indent=2))
        elif args.sync_cmd == "setup":
            res = setup_library_sync(
                args.library,
                remote_url=args.remote_url,
                remote=args.remote,
                branch=args.branch,
                auto_commit=args.auto_commit,
                auto_push=args.auto_push,
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
    elif args.command == "install-shims":
        print(json.dumps({"directory": str(stable_bin_dir()), "changed": ensure_stable_shims()}, ensure_ascii=False, indent=2))
    elif args.command == "interface":
        import cli_updater
        # Pre-package updaters already probe this command before replacement.
        try:
            verify_scope_runtime(FRAMEWORK_ROOT)
        except (OSError, ValueError) as exc:
            parser.exit(1, f"{exc}\n")
        hub = discover_hub_skills()
        print(
            json.dumps(
                {
                    "protocol_version": 4,
                    "version": cli_updater.current_version(),
                    "python_command": resolve_python_cmd(),
                    "capabilities": {
                        "encrypted_vault": 1,
                        "scope_version": SCOPE_CONTRACT_VERSION,
                        "web": True,
                        "marker_block_injection": True,
                        "antigravity_plugin_bundle": True,
                        "unified_skills_hub": True,
                        "section_aware_toml": True,
                        "bidirectional_index_doctor": True,
                        "reversible_disconnect": True,
                        "conflict_detection": True,
                        "externalized_local_state": True,
                        "multi_library_mounts": True,
                        "git_sync_driver": True,
                        "deterministic_index_rebuild": True,
                        "skill_only_activation": True,
                    },
                    "paths": {
                        "memory_root": str(MEMORY_ROOT),
                        "index": str(MEMORY_ROOT / "MEMORY.md"),
                        "mcp_server": str(MCP_SERVER),
                        "launcher": str(shim_path("umem-mcp")),
                        "skills_dir": str(client_state.SKILLS_DIR),
                        "state": str(STATE_DIR),
                    },
                    "skills_count": len(hub),
                    "libraries": [l["id"] for l in resolve_libraries(primary_root=MEMORY_ROOT)],
                    "agents": list(agent_specs().keys()),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    elif args.command in {"import-codex", "import-memory"}:
        from memory_import import import_memories, import_text

        if not (MEMORY_ROOT / "MEMORY.md").is_file():
            parser.error("Initialize the personal library first with umem init.")
        client = getattr(args, "client", "codex")
        source = getattr(args, "file", None)
        try:
            report = (import_text(MEMORY_ROOT, client, "", source.read_text(encoding="utf-8"), fallback_title=source.stem)
                      if source else import_memories(MEMORY_ROOT, client))
        except (ValueError, OSError) as exc:
            parser.error(str(exc))
        print(json.dumps(report, ensure_ascii=False, indent=2))
    elif args.command == "agent" and args.agent_cmd == "list":
        reports = [inspect_agent(aid, spec) for aid, spec in agent_specs().items()]
        print(json.dumps({"agents": reports}, ensure_ascii=False, indent=2))
    elif args.command == "skill":
        if args.skill_cmd == "list":
            print(json.dumps({"skills": inspect_skills_matrix()}, ensure_ascii=False, indent=2))
        elif args.skill_cmd == "search":
            hits = skills_hub.search_skills(
                MEMORY_ROOT,
                args.query,
                library=args.library,
                client=args.client or os.environ.get("UNIFIED_MEMORY_CLIENT", ""),
                workspace=args.workspace,
                only_uninstalled=args.uninstalled,
                limit=args.limit,
            )
            print(json.dumps({"skills": hits}, ensure_ascii=False, indent=2))
        elif args.skill_cmd in {"install", "update", "uninstall"}:
            res = skills_hub.change_skill(
                MEMORY_ROOT,
                args.slug,
                action=args.skill_cmd,
                approve=approve_skill_plan,
                library=args.library,
                client=args.client or os.environ.get("UNIFIED_MEMORY_CLIENT", ""),
                scope=args.scope,
                workspace=args.workspace,
                mode=args.mode,
                confirm=args.yes,
                overwrite=args.overwrite,
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
        elif args.skill_cmd == "enable":
            print(json.dumps(set_skill_enabled(args.folder, True, client=args.client), ensure_ascii=False, indent=2))
        elif args.skill_cmd == "disable":
            print(json.dumps(set_skill_enabled(args.folder, False, client=args.client), ensure_ascii=False, indent=2))
    elif args.command == "activation":
        result = set_activation_mode(args.mode) if args.mode else {"mode": activation_policy.activation_mode()}
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if result.get("errors"):
            raise SystemExit(1)
    elif args.command == "connect":
        targets = list(resolve_targets(args.target))
        requested = args.components if args.components is not None else args.preset
        if requested is not None:
            for aid, spec in targets:
                profiles.selection(aid, spec, requested)
        results = [connect_agent(aid, spec, dry_run=args.dry_run, components=requested, replace_existing=args.replace_existing) for aid, spec in targets]
        updated_docs, document_issues = refresh_stock_library_docs(fix=not args.dry_run)
        result = {"results": results}
        if updated_docs or document_issues:
            result["library_instructions"] = {"changes": updated_docs, "issues": document_issues}
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.command == "disconnect":
        results = [disconnect_agent(aid, spec, force=args.force) for aid, spec in resolve_targets(args.target)]
        print(json.dumps({"results": results}, ensure_ascii=False, indent=2))
    elif args.command == "doctor":
        report = run_doctor(fix=args.fix)
        print(json.dumps(report, ensure_ascii=False, indent=2))
    elif args.command == "usage":
        since = time.time() - args.days * 86400
        report = audit_log.usage_stats(audit_log.read_events(since=since))
        report["days"] = args.days
        print(json.dumps(report, ensure_ascii=False, indent=2))
    elif args.command == "reader":
        if args.reader_cmd == "status":
            print(json.dumps(isolated_reader.status(client_name=_detect_cli_client()), ensure_ascii=False, indent=2))
        elif args.reader_cmd == "config":
            fallbacks = None
            if args.fallback is not None:
                fallbacks = [x.strip() for x in args.fallback.split(",") if x.strip()]
            cfg = isolated_reader.update_config(
                enabled=args.enabled,
                threshold_chars=args.threshold,
                mode=args.mode,
                backend=args.backend,
                fallback_backends=fallbacks,
                model=args.model,
                timeout_sec=args.timeout,
                max_output_chars=args.max_output,
                cache_enabled=args.cache,
                http_api_base=args.http_api_base,
                http_model=args.http_model,
                http_api_key_env=args.http_api_key_env,
            )
            print(json.dumps({"ok": True, "config": cfg}, ensure_ascii=False, indent=2))
        elif args.reader_cmd == "clear-cache":
            removed = isolated_reader.clear_cache()
            print(json.dumps({"ok": True, "removed": removed}, ensure_ascii=False, indent=2))
    elif args.command == "quota":
        if args.quota_cmd == "enable":
            providers = {args.provider: True} if args.provider else None
            cfg = agent_quota.update_config(enabled=True, providers=providers)
            print(json.dumps({"ok": True, "config": cfg}, ensure_ascii=False, indent=2))
        elif args.quota_cmd == "disable":
            if args.provider:
                cfg = agent_quota.update_config(providers={args.provider: False})
            else:
                cfg = agent_quota.update_config(enabled=False)
            print(json.dumps({"ok": True, "config": cfg}, ensure_ascii=False, indent=2))
        elif args.quota_cmd == "clear":
            cleared = agent_quota.clear_cache()
            print(json.dumps({"ok": True, "cleared": cleared}, ensure_ascii=False, indent=2))
        elif args.quota_cmd == "status":
            if args.days:
                agent_quota.update_config(lookback_days=args.days)
            svc = agent_quota.QuotaService()
            data = svc.status_payload(scan=True)
            if args.provider:
                data["providers"] = [p for p in data["providers"] if p["provider"] == args.provider]
            if args.json:
                print(json.dumps(data, ensure_ascii=False, indent=2))
            else:
                cfg = data["config"]
                if not cfg["enabled"]:
                    print("Agent 用量监测当前未启用。运行 `umem quota enable` 开启。此命令只读本地用量和额度缓存。")
                else:
                    s = data["summary"]
                    w_lbl = "全部" if cfg["lookback_days"] == 0 else f"近 {cfg['lookback_days']} 天"
                    print(f"{w_lbl}合计: {s['period_tokens']:,} tokens ({s['period_turns']} 轮) | 今日: {s['today_tokens']:,} tokens")
                    for item in data["providers"]:
                        quota = item.get("quota") or {}
                        plan = f" · {quota['plan']}" if quota.get("plan") else ""
                        print(f"\n{item['display_name']}{plan} [{item['status']}]")
                        print(f"  今日: {item['today']['total_tokens']:,} tokens ({item['today']['turns']} 轮) | {w_lbl}: {item['period']['total_tokens']:,} tokens ({item['sessions_period']} 会话)")
                        if item["enabled"] and item["quota_status"]:
                            print("  " + item["quota_status"], item["quota_hint"])
                        if quota.get("source") == "agy_cli":
                            print(f"  AGY CLI 账号 · {quota['observed_at']} {item['quota_hint']}")
                        for grp in quota.get("groups") or []:
                            for w in grp.get("windows") or []:
                                reset = w.get("reset_at") or "暂未安排"
                                extra = " [已过重置时间]" if w.get("passed_reset") else ""
                                print(f"  {grp['name']} · {w['label']}: 剩余 {w['remaining_percent']:.1f}% (已用 {w['used_percent']:.1f}%) | 重置: {reset}{extra}")
    elif args.command == "l0":
        from unimem_engine import MemoryStore
        scheduler = async_sync.DetachedSyncScheduler() if args.l0_cmd == "approve" else None
        store = MemoryStore(MEMORY_ROOT, async_scheduler=scheduler)
        try:
            if args.l0_cmd == "list":
                result = {"proposals": store.list_l0_proposals()}
            elif args.l0_cmd == "approve":
                result = store.approve_l0_proposal(args.proposal_id)
            else:
                result = store.reject_l0_proposal(args.proposal_id)
        except (ValueError, OSError) as exc:
            parser.exit(1, f"{exc}\n")
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.command == "upkeep":
        from unimem_engine import WorkspaceStore
        import upkeep
        scheduler = async_sync.DetachedSyncScheduler() if args.upkeep_cmd == "apply" else None
        ws = WorkspaceStore(MEMORY_ROOT, async_scheduler=scheduler)
        try:
            store = ws._resolve_single_store(args.library or "personal")
            if args.upkeep_cmd == "report":
                result = upkeep.public_morning_note(
                    store,
                    stale_days=args.stale_days,
                    include_dismissed=args.all,
                )
            elif args.upkeep_cmd == "apply":
                result = upkeep.apply_suggestion(store, args.suggestion_id, stale_days=args.stale_days)
            elif args.upkeep_cmd == "dismiss":
                result = upkeep.dismiss_suggestion(store.root, args.suggestion_id, fingerprint=args.fingerprint)
            else:
                result = upkeep.reset_dismissed(store.root, args.suggestion_id)
        except (ValueError, OSError) as exc:
            parser.exit(1, f"{exc}\n")
        finally:
            ws.shutdown()
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.command == "version":
        import cli_updater
        info = cli_updater.inspect_install_target()
        print(
            json.dumps(
                {
                    "version": cli_updater.current_version(),
                    "install_kind": info["install_kind"],
                    "can_replace": info["can_replace"],
                    "framework_root": info["target"],
                    "python_command": resolve_python_cmd(),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    elif args.command == "upgrade":
        import cli_updater
        try:
            report = cli_updater.check_or_upgrade(apply=not args.check, force=args.force)
        except (ValueError, RuntimeError, OSError) as exc:
            parser.exit(1, f"{exc}\n")
        print(json.dumps(report, ensure_ascii=False, indent=2))
