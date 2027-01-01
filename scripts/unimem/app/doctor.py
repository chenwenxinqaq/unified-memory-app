"""Inspect the installation and run explicitly requested repairs."""

import json
import subprocess

import activation_policy
import environment_scope
import sync_git
from library_paths import resolve_libraries

from unimem.app.control import connect_agent, refresh_stock_library_docs
from unimem.app.libraries import check_library_integrity
from unimem.features.clients.catalog import MCP_SERVER, agent_specs, scan_stray_agent_memories, shim_path
from unimem.features.clients.inspection import inspect_agent
from unimem.features.clients.launchers import ensure_stable_shims, resolve_python_cmd
from unimem.features.clients.state import AGY_REVIEW_TOOLS, MEMORY_ROOT, discover_hub_skills

SCOPE_CONTRACT_VERSION = 1


def probe_mcp_environment(launcher):
    """Check the process this launcher starts, not a client's already-running connection."""
    expected = environment_scope.contract(MEMORY_ROOT)
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
    ]
    command = [str(launcher)] if launcher.is_file() else [resolve_python_cmd(), str(MCP_SERVER)]
    probe = subprocess.run(
        command + ["--memory-root", str(MEMORY_ROOT)],
        input="".join(json.dumps(request) + "\n" for request in requests),
        text=True, capture_output=True, check=True, timeout=10,
    )
    responses = {row["id"]: row["result"] for row in map(json.loads, probe.stdout.splitlines()) if "id" in row}
    actual = responses[1]["capabilities"].get("experimental", {}).get("unified_memory", {})
    if (not isinstance(actual, dict) or type(actual.get("scope_version")) is not int
            or any(actual.get(key) != value for key, value in expected.items())):
        raise ValueError("MCP 范围契约、环境编号或个人库根目录不匹配。请检查启动器和环境配置。")
    available = {tool["name"] for tool in responses[2]["tools"]}
    if not set(AGY_REVIEW_TOOLS).issubset(available):
        raise ValueError("MCP 缺少记忆读写或范围检查工具。")
    return {**expected, "notice": "仅检查本次新启动的 MCP 进程。升级后请重开客户端会话并核对 memory_libraries。"}


def run_doctor(fix=False, home=None):
    """Diagnose library integrity, mounted libraries, MCP health, skills, and agent drift."""
    updated_docs, document_issues = refresh_stock_library_docs(fix=fix)
    indexed_count, disk_count, findings = check_library_integrity(MEMORY_ROOT, allow_user_managed=True, library_id="personal")
    repaired = []

    if fix and any(f["area"] == "index" for f in findings):
        rb = sync_git.rebuild_index(MEMORY_ROOT)
        if rb["changed"]:
            repaired.append({"library": "personal", "action": "rebuild_index", "indexed_topics": rb["indexed_topics"]})
            indexed_count, disk_count, findings = check_library_integrity(
                MEMORY_ROOT, allow_user_managed=True, library_id="personal"
            )

    if updated_docs:
        repaired.append({"library": "personal", "action": "refresh_stock_docs", "changes": updated_docs})
    findings.extend({"area": "personal:instructions", "severity": "warn", "detail": issue} for issue in document_issues)
    library_reports = []
    for lib in resolve_libraries(primary_root=MEMORY_ROOT, home=home):
        lib_id = lib["id"]
        sync_cfg = lib.get("sync") or {}
        git_st = sync_git.git_status(
            lib["path"],
            remote=sync_cfg.get("remote") or "origin",
            branch=sync_cfg.get("branch") or "",
        ) if lib["path"].is_dir() else {"is_repo": False, "conflicts": []}
        if lib_id != "personal":
            if not (lib["path"] / "MEMORY.md").is_file():
                findings.append(
                    {"area": f"{lib_id}:mount", "severity": "error", "detail": f"Mounted library missing MEMORY.md: {lib['path']}"}
                )
                lib_indexed, lib_disk = 0, 0
            else:
                lib_indexed, lib_disk, lib_findings = check_library_integrity(
                    lib["path"],
                    allow_user_managed=lib["allow_user_managed"],
                    library_id=lib_id,
                )
                if fix and lib["mode"] == "rw" and any(f["area"] == f"{lib_id}:index" for f in lib_findings):
                    rb = sync_git.rebuild_index(lib["path"])
                    if rb["changed"]:
                        repaired.append({"library": lib_id, "action": "rebuild_index", "indexed_topics": rb["indexed_topics"]})
                        lib_indexed, lib_disk, lib_findings = check_library_integrity(
                            lib["path"],
                            allow_user_managed=lib["allow_user_managed"],
                            library_id=lib_id,
                        )
                findings.extend(lib_findings)
        else:
            lib_indexed, lib_disk = indexed_count, disk_count

        library_reports.append(
            {
                "id": lib_id,
                "label": lib["label"],
                "role": lib["role"],
                "mode": lib["mode"],
                "layers": list(lib["layers"]),
                "path": str(lib["path"]),
                "indexed_topics": lib_indexed,
                "disk_topics": lib_disk,
                "git": git_st,
            }
        )

    if fix:
        ensure_stable_shims()
    launcher = shim_path("umem-mcp")
    if not launcher.is_file():
        findings.append({"area": "launcher", "severity": "warn",
                         "detail": f"stable launcher missing: {launcher} (run `memoryctl connect all` or `doctor --fix`)"})
    mcp_environment = None
    try:
        mcp_environment = probe_mcp_environment(launcher)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as exc:
        findings.append({"area": "mcp", "severity": "error", "detail": f"MCP probe failed: {exc}"})

    specs = agent_specs(home=home)
    agent_reports = []
    for agent_id, spec in specs.items():
        report = inspect_agent(agent_id, spec)
        if report["state"] in {"drifted", "partial"}:
            if fix and report.get("enrolled") and not report.get("blocked") and "modified" not in {
                c["state"] for c in report["components"].values()
            }:
                try:
                    res = connect_agent(agent_id, spec)
                    repaired.append({"agent": agent_id, "changes": res["changes"]})
                    report = inspect_agent(agent_id, spec)
                except Exception as exc:
                    findings.append({"area": f"agent:{agent_id}", "severity": "error", "detail": str(exc)})
            if report["state"] in {"drifted", "partial"}:
                findings.append(
                    {
                        "area": f"agent:{agent_id}",
                        "severity": "warn",
                        "detail": "; ".join(report["issues"]) or report["state"],
                    }
                )
        if report["state"] == "managed" and agent_id == "codex":
            findings.extend({"area": "agent:codex", "severity": "warn", "detail": issue}
                            for issue in report["issues"] if "env_vars" in issue)
        agent_reports.append(report)

    stray = scan_stray_agent_memories(home=home, root=MEMORY_ROOT)
    if stray:
        findings.append(
            {
                "area": "stray-memory",
                "severity": "warn",
                "detail": f"Stray native client memory files found outside unified hub: {stray}",
            }
        )

    hub = discover_hub_skills()
    return {
        "ok": not any(f["severity"] == "error" for f in findings),
        "mcp_environment": mcp_environment,
        "activation_mode": activation_policy.activation_mode(),
        "indexed_topics": indexed_count,
        "disk_topics": disk_count,
        "total_skills": len(hub),
        "enabled_skills": sum(s["enabled"] for s in hub),
        "stray_memories": stray,
        "findings": findings,
        "repaired": repaired,
        "libraries": library_reports,
        "agents": agent_reports,
    }
