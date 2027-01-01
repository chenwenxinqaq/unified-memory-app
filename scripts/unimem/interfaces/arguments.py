"""Unified memory & skills control CLI."""

import argparse
from pathlib import Path

import activation_policy
import agent_quota
import client_components as profiles
import isolated_reader
import vault
from library_paths import ALL_LAYERS, normalize_description

from unimem.features.clients.catalog import agent_specs

SCOPE_CONTRACT_VERSION = 1


def _mount_description_arg(text):
    try:
        return normalize_description(text)
    except ValueError as exc:
        # argparse's default ValueError includes the original, possibly sensitive value.
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _parse_bool_flag(val):
    s = str(val).strip().lower()
    if s in {"1", "true", "yes", "on"}:
        return True
    if s in {"0", "false", "no", "off"}:
        return False
    raise argparse.ArgumentTypeError(f"Expected true/false, got: {val}")


def _session_parser(sub):
    from session_access import SOURCES
    parser = sub.add_parser("session", help="Manage local history search. Defaults to all projects from connected MCP clients.")
    actions = parser.add_subparsers(dest="session_cmd", required=True)
    actions.add_parser("status", help="Show current session search configuration, without scanning logs.")
    mode_cmd = actions.add_parser("mode", help="Replace per-directory grants with a global scope. All and project enable MCP.")
    mode_cmd.add_argument("scope", choices=["all", "project", "off"],
                          help="all: cross-project (default); project: current workspace only; off: disabled.")
    selection = mode_cmd.add_mutually_exclusive_group()
    selection.add_argument("--source", choices=list(SOURCES), action="append",
                           help="Manually select sources. Repeatable. Omit to keep the current policy.")
    selection.add_argument("--follow-connected", action="store_true",
                           help="Follow locally connected MCP clients as they connect or disconnect.")
    mode_cmd.add_argument("--exclude", action="append", metavar="PATH",
                          help="Exclude an absolute project directory and descendants. Repeatable.")
    enable = actions.add_parser("enable", help="Replace a directory or cross-project grant. Prior result references are invalidated.")
    def scope(command, required=False):
        group = command.add_mutually_exclusive_group(required=required)
        group.add_argument("--project", help="Exact absolute project directory.")
        group.add_argument("--all-projects", action="store_true",
                           help="Separate local grant for all existing and future projects from selected sources.")
    scope(enable, True)
    enable.add_argument("--exclude", action="append", default=[], metavar="PATH",
                        help="Exclude an absolute project directory and descendants. Repeatable, --all-projects only.")
    enable.add_argument("--source", choices=list(SOURCES), action="append", required=True, help="Repeat to authorize multiple sources.")
    enable.add_argument("--allow-mcp", action="store_true", help="Allow Agent access. With --all-projects, MCP clients from ANY launch directory can receive excerpts.")
    disable = actions.add_parser("disable", help="Revoke access and invalidate all result references for a project.")
    scope(disable, True)
    actions.add_parser("index", help="Update a bounded batch of the authorized cross-project index.")
    search = actions.add_parser("search", help="Search authorized local text, all terms required. Never put secrets in queries.")
    search.add_argument("query", help="1–6 terms, each with at least two characters.")
    search.add_argument("--source", choices=list(SOURCES))
    search.add_argument("--role", choices=["user", "assistant", "all"],
                        help="Default: both roles across projects, user for a single project.")
    search.add_argument("--project-id", help="Narrow --all-projects to one project_id returned by search.")
    search.add_argument("--since", help="First local date (YYYY-MM-DD, inclusive).")
    search.add_argument("--until", help="Last local date (YYYY-MM-DD, inclusive).")
    search.add_argument("--limit", type=int, choices=range(1, 9), default=5)
    read = actions.add_parser("read", help="Read bounded context around a search result.")
    read.add_argument("ref", help="Opaque result reference from session search.")
    read.add_argument("--before", type=int, choices=range(4), default=1)
    read.add_argument("--after", type=int, choices=range(5), default=2)
    read.add_argument("--follow-up", action="store_true", help="Also return the last later user message inside the date window.")
    for item in (search, read):
        scope(item)


def build_parser():
    parser = argparse.ArgumentParser(prog="umem", description=__doc__,
                                     epilog="Run 'umem web' to open the local memory library in your browser.")
    sub = parser.add_subparsers(dest="command", required=True)
    vault.add_cli(sub)

    web = sub.add_parser("web", help="Open the local Web manager in your browser.",
                         description="Start the local Web manager. Press Ctrl+C to stop.")
    web.add_argument("--no-open", action="store_true", help="Print the URL without opening a browser.")
    web.add_argument("--port", type=int, help="Local port (default: 8765 or a free port if busy, 0: automatic).")
    web.add_argument("--memory-root", type=Path, help="Use another personal library for this session.")
    web.add_argument("--also-root", type=Path, help="Show an additional local library in the switcher.")

    for command, help_text in (("list", "List memory entries."), ("search", "Search memory entries."),
                               ("read", "Read one memory by path or library:path."),
                               ("write", "Create or update a Markdown memory entry.")):
        item = sub.add_parser(command, help=help_text)
        item.add_argument("--library", default=None, help="Library ID (defaults to personal for writes).")
        if command in {"list", "search"}:
            item.add_argument("--layer", choices=ALL_LAYERS, default="")
            item.add_argument("--archived", action="store_true", help="Include archived entries and L4 archive/.")
            item.add_argument("--include-expired", action="store_true", help="Include entries past valid_until.")
        if command == "list":
            item.add_argument("--sort", choices=("updated", "created", "layer"), default="updated")
            item.add_argument("--limit", type=int, default=0, help="Optional max entries to return (0 = all).")
            item.add_argument("--compact", action="store_true", help="Omit duplicate routing/bookkeeping fields.")
        if command == "search":
            item.add_argument("query")
            item.add_argument("--limit", type=int, default=10)
            item.add_argument("--compact", action="store_true", help="Omit duplicate routing/bookkeeping fields.")
        if command == "read":
            item.add_argument("paths", nargs="+", help="One or more relative paths (optionally prefixed with '<library>:').")
            item.add_argument("--section", default="", help="Read only this '## ' section.")
            item.add_argument("--outline", action="store_true", help="Return only the intro and section outline.")
            item.add_argument("--full", action="store_true", help="Return complete files, including long entries.")
            item.add_argument("--start-line", type=int, help="First line (1-based, including frontmatter). Requires --end-line.")
            item.add_argument("--end-line", type=int, help="Last line (inclusive). Requires --start-line.")
            item.add_argument("--query", default="", help="Focused lookup or summary prompt for isolated-session preprocessing of oversized entries.")
            item.add_argument("--mode", choices=isolated_reader.READ_MODES, default="auto",
                              help="Read mode: auto (gate/distill >threshold), extract, summary, or raw (verbatim).")
        if command == "write":
            item.add_argument("--layer", choices=ALL_LAYERS, required=True)
            item.add_argument("--name", required=True)
            item.add_argument("--title", default="", help="Single-line title (required for new entries; optional when updating/appending).")
            item.add_argument("--description", default="", help="Concise retrieval cue (optional when updating/appending).")
            item.add_argument("--scope", choices=("local", "global"),
                              help="New memories default to local. Select global for portable content, including updates.")
            item.add_argument("--expected-updated-at", default="", help="Version from read, required to change scope.")
            item.add_argument("--append", action="store_true", help="Append body to an existing entry without replacing it.")
            item.add_argument("--section", default="", help="Target a single '## ' section to replace, append, or create in place.")
            for key, spelling in (("aliases", "alias"), ("keywords", "keyword")):
                group = item.add_mutually_exclusive_group()
                group.add_argument(f"--{spelling}", dest=key, action="append",
                                   help=f"Set {key}, repeat once for each term. Omit to preserve.")
                group.add_argument(f"--clear-{key}", dest=key, action="store_const", const=[],
                                   help=f"Explicitly remove all {key}.")
            item.add_argument("--verified-at", default=None, help="Optional YYYY-MM-DD verification date (empty string clears).")
            item.add_argument("--valid-until", default=None, help="Optional YYYY-MM-DD expiration date (empty string clears).")
            item.add_argument("--body", default=None, help="Inline UTF-8 Markdown body text (alternative to --body-file).")
            item.add_argument("--body-file", default=None, help="UTF-8 Markdown file, or - for standard input.")

    metadata = sub.add_parser("metadata", help="Inspect or change this device's per-library metadata switches.",
                              description="Enable writes only after upgrading every writer, including other devices and running MCP processes.")
    metadata.add_argument("--library", default="personal", help="One library ID (default personal).")
    for key, help_text in (("attribution", "Record the source of content edits"),
                           ("terms", "Allow explicit alias and keyword updates"),
                           ("recall", "Enable experimental retrieval suggestions")):
        metadata.add_argument(f"--{key}", choices=("on", "off"), help=help_text)

    p_environment = sub.add_parser("environment", help="Show the active environment ID and how it was selected.")
    p_environment.add_argument("--review", action="store_true", help="List portable entries with machine-specific hints without changing them.")
    p_init = sub.add_parser("init", help="Initialize an empty private or shared library.")
    p_init.add_argument("--path", help="Optional target library path (defaults to UNIFIED_MEMORY_ROOT).")
    p_init.add_argument("--shared", action="store_true", help="Initialize as a shared library (no personal skills/user-managed).")

    sub.add_parser("install-shims", help="Create or refresh the stable launchers client configs point at.")
    sub.add_parser("import-codex", help="Copy Codex memories into the local review queue.")
    p_import = sub.add_parser("import-memory", help="Add existing client memories to the local review queue.")
    p_import.add_argument("client", choices=tuple(agent_specs()))
    p_import.add_argument("--file", type=Path, help="A UTF-8 memory file to import.")
    sub.add_parser("interface", help="Emit machine-readable paths and capabilities.")

    p_rb = sub.add_parser("rebuild-index", help="Deterministically rebuild MEMORY.md index from disk entries.")
    p_rb.add_argument("target", nargs="?", default="personal", help="Library id ('personal', mount id, or 'all').")

    p_mount = sub.add_parser("mount", help="Manage mounted shared memory libraries.")
    mount_sub = p_mount.add_subparsers(dest="mount_cmd", required=True)
    mount_sub.add_parser("list", help="List personal and mounted libraries with sync status.")
    p_madd = mount_sub.add_parser("add", help="Mount a local or Git-backed shared library.")
    p_madd.add_argument("id", help="Mount identifier (e.g. team-kb).")
    p_madd.add_argument("--path", required=True, help="Local directory for the mounted library.")
    p_madd.add_argument("--description", default="", type=_mount_description_arg,
                        help="Local AI write scope for this mount (up to 400 characters).")
    p_madd.add_argument("--label", default="", help="Human-readable label shown in UI.")
    p_madd.add_argument("--mode", choices=("ro", "rw"), default="ro", help="Access mode: ro (read-only) or rw (read-write).")
    p_madd.add_argument("--layers", default="", help="Comma-separated allowed layers (default for shared: L1,L3,L4).")
    p_madd.add_argument("--git", default="", dest="git_url", help="Optional Git remote URL (GitHub/Gitee/self-hosted Git).")
    p_madd.add_argument("--remote", default="origin", help="Git remote name (default: origin).")
    p_madd.add_argument("--branch", default="", help="Git branch name.")
    p_madd.add_argument("--auto-commit", type=_parse_bool_flag, default=True, help="Auto-commit writes on rw Git mounts.")
    p_madd.add_argument(
        "--auto-push",
        type=_parse_bool_flag,
        default=False,
        help="Debounced background pull/push after successful writes on rw Git mounts.",
    )
    p_madd.add_argument("--role", choices=("shared", "personal"), default="shared", help="Library role.")

    p_mupd = mount_sub.add_parser("update", help="Update an existing mount configuration.")
    p_mupd.add_argument("id")
    p_mupd.add_argument("--description", default=None, type=_mount_description_arg,
                        help="Local AI write scope for this mount (up to 400 characters).")
    p_mupd.add_argument("--label", default=None)
    p_mupd.add_argument("--mode", choices=("ro", "rw"), default=None)
    p_mupd.add_argument("--layers", default=None)
    p_mupd.add_argument("--enabled", type=_parse_bool_flag, default=None)
    p_mupd.add_argument("--git", default=None, dest="remote_url")
    p_mupd.add_argument("--remote", default=None)
    p_mupd.add_argument("--branch", default=None)
    p_mupd.add_argument("--auto-commit", type=_parse_bool_flag, default=None)
    p_mupd.add_argument(
        "--auto-push",
        type=_parse_bool_flag,
        default=None,
        help="Enable or disable debounced background pull/push after writes.",
    )

    p_mrm = mount_sub.add_parser("remove", help="Unmount a shared library (keeps local files intact).")
    p_mrm.add_argument("id")

    p_sync = sub.add_parser("sync", help="Configure or execute Git sync across personal and mounted libraries.")
    sync_sub = p_sync.add_subparsers(dest="sync_cmd", required=True)
    p_srun = sync_sub.add_parser(
        "run", help="Pull and push Git-backed libraries.",
        epilog="Exit codes: 0 completed or skipped, 1 any failure, 2 unresolved conflicts without other failures.",
    )
    p_srun.add_argument("target", nargs="?", default="all", help="Library id ('personal', mount id, or 'all').")
    p_srun.add_argument("--pull-only", action="store_true")
    p_srun.add_argument("--push-only", action="store_true")

    p_sstat = sync_sub.add_parser("status", help="Inspect local Git sync status without hitting network.")
    p_sstat.add_argument("target", nargs="?", default="all")

    p_ssetup = sync_sub.add_parser("setup", help="Initialize Git and attach a remote URL to a library.")
    p_ssetup.add_argument("library", nargs="?", default="personal", help="Library id (default: personal).")
    p_ssetup.add_argument("--remote-url", required=True, help="Git remote URL (GitHub/Gitee/self-hosted Git).")
    p_ssetup.add_argument("--remote", default="origin")
    p_ssetup.add_argument("--branch", default="main")
    p_ssetup.add_argument("--auto-commit", type=_parse_bool_flag, default=True)
    p_ssetup.add_argument("--auto-push", type=_parse_bool_flag, default=False)

    p_mode = sub.add_parser("activation", help="Inspect or set automatic / skill-only memory activation.")
    p_mode.add_argument("mode", nargs="?", choices=activation_policy.MODES)

    p_agent = sub.add_parser("agent", help="Inspect or manage agent integrations.")
    agent_sub = p_agent.add_subparsers(dest="agent_cmd", required=True)
    agent_sub.add_parser("list", help="Inspect detected agents and integration states.")

    p_skill = sub.add_parser("skill", help="Inspect, search, install, update, uninstall, enable, or disable skills.")
    skill_sub = p_skill.add_subparsers(dest="skill_cmd", required=True)
    skill_sub.add_parser("list", help="List all skills in the unified hub and per-agent link status.")
    p_ssearch = skill_sub.add_parser("search", help="Search hub skills across personal and mounted libraries.")
    p_ssearch.add_argument("query", help="Task keywords or skill name.")
    p_ssearch.add_argument("--client", default="", help="Check install state for this client (claude/codex/cursor/antigravity/gemini/deepseek).")
    p_ssearch.add_argument("--workspace", default="", help="Optional workspace path to check .agents/skills.")
    p_ssearch.add_argument("--library", default="*", help="Target library id ('*' for all available libraries).")
    p_ssearch.add_argument("--uninstalled", action="store_true", help="Return only skills not yet installed in the target client.")
    p_ssearch.add_argument("--limit", type=int, default=5, help="Max results to return.")
    for action in ("install", "update", "uninstall"):
        p_sinst = skill_sub.add_parser(action, help=f"Preview or {action} a skill in a client or workspace.")
        p_sinst.add_argument("slug", help="Skill folder slug.")
        p_sinst.add_argument("--client", default="", help="Target client (claude/codex/cursor/antigravity/gemini/deepseek).")
        p_sinst.add_argument("--scope", choices=("client", "workspace"), default="client", help="Install into client global skills or workspace .agents/skills.")
        p_sinst.add_argument("--workspace", default="", help="Workspace path (required when --scope workspace).")
        p_sinst.add_argument("--library", default="", help="Source library id (defaults to personal or unique match).")
        p_sinst.add_argument("--mode", choices=("auto", "symlink", "copy"), default="auto", help="Install mode.")
        p_sinst.add_argument("--overwrite", action="store_true", help="Replace an existing standalone skill directory.")
        p_sinst.add_argument("--yes", action="store_true", help="Confirm operation (omit for dry-run plan).")
    p_sen = skill_sub.add_parser("enable", help="Enable a skill (folder name or 'all') and sync connected agents.")
    p_sen.add_argument("folder")
    p_sdis = skill_sub.add_parser("disable", help="Disable a skill (folder name) and unlink from connected agents.")
    p_sdis.add_argument("folder")
    for toggle in (p_sen, p_sdis):
        toggle.add_argument("--client", default="", help="Only change this client's local setting.")

    p_conn = sub.add_parser("connect", help=f"Connect an agent ({', '.join(agent_specs())}, detected, or all).")
    p_conn.add_argument("target", nargs="?", default="all")
    p_conn.add_argument("--dry-run", action="store_true")
    p_conn.add_argument("--replace-existing", action="store_true", help="Explicitly back up and replace a conflicting server on first connection.")
    options = p_conn.add_mutually_exclusive_group()
    options.add_argument("--preset", choices=("standard", "full", "mcp"), help="New connections use global defaults. Choose standard to disable hooks.")
    options.add_argument("--components", help="Comma-separated selection: " + ", ".join(profiles.ORDER))

    p_disc = sub.add_parser("disconnect", help="Cleanly remove unified-memory integration from an agent.")
    p_disc.add_argument("target", nargs="?", default="all")
    p_disc.add_argument("--force", action="store_true", help="Remove even if managed blocks were manually edited.")

    p_doc = sub.add_parser("doctor", help="Diagnose index, MCP server, skills, and agent integration drift.")
    p_doc.add_argument("--fix", action="store_true", help="Automatically reconcile drifted/partial integrations.")
    p_doc.add_argument("--json", action="store_true", help="Emit JSON output.")
    p_usage = sub.add_parser("usage", help="Report how much memory context clients received and used.")
    p_usage.add_argument("--days", type=float, default=7, help="Look back this many days (default 7).")

    _session_parser(sub)
    p_reader = sub.add_parser("reader", help="Inspect or configure isolated-session preprocessing for oversized memory reads.")
    reader_sub = p_reader.add_subparsers(dest="reader_cmd", required=True)
    reader_sub.add_parser("status", help="Show long-read gate threshold, detected backends, and cache statistics.")
    p_rcfg = reader_sub.add_parser("config", help="Update ~/.config/unified-memory/reader.json settings.")
    p_rcfg.add_argument("--enabled", type=_parse_bool_flag, default=None, help="Enable or disable the long-read gate.")
    p_rcfg.add_argument("--threshold", type=int, default=None, help="Character threshold for gating/distilling long reads (default 8000).")
    p_rcfg.add_argument("--mode", choices=isolated_reader.ALLOWED_MODES, default=None, help="hybrid, server, client, or off.")
    p_rcfg.add_argument("--backend", choices=isolated_reader.ALLOWED_BACKENDS, default=None, help="auto, agy, codex, claude, gemini, http, command, or none.")
    p_rcfg.add_argument("--fallback", default=None, help="Comma-separated fallback backends (or empty string to clear).")
    p_rcfg.add_argument("--model", default=None, help="Optional explicit model name (empty string reuses current client model).")
    p_rcfg.add_argument("--timeout", type=int, default=None, help="Timeout in seconds for isolated-session preprocessing.")
    p_rcfg.add_argument("--max-output", type=int, default=None, help="Maximum characters for distilled output.")
    p_rcfg.add_argument("--cache", type=_parse_bool_flag, default=None, help="Enable or disable content-hash distillation cache.")
    p_rcfg.add_argument("--http-api-base", default=None, help="OpenAI-compatible API base URL for http backend.")
    p_rcfg.add_argument("--http-model", default=None, help="Model name for http backend.")
    p_rcfg.add_argument("--http-api-key-env", default=None, help="Environment variable holding the API key for http backend.")
    reader_sub.add_parser("clear-cache", help="Clear cached isolated-session distillation outputs.")

    p_quota = sub.add_parser("quota", help="Inspect local usage and quota snapshots. Foreground AGY queries are configured in the workbench.")
    quota_sub = p_quota.add_subparsers(dest="quota_cmd", required=True)
    p_q_status = quota_sub.add_parser("status", help="Show local agent token usage and local quota snapshots.")
    p_q_status.add_argument("--refresh", action="store_true", help="Rescan modified local agent logs before showing status.")
    p_q_status.add_argument("--days", type=int, choices=list(agent_quota.ALLOWED_LOOKBACK_DAYS), help="Override lookback window (7, 30, or 0 for all).")
    p_q_status.add_argument("--provider", choices=list(agent_quota.PROVIDER_ORDER), help="Limit output to one agent.")
    p_q_status.add_argument("--json", action="store_true", help="Emit JSON output.")
    p_q_enable = quota_sub.add_parser("enable", help="Enable local agent usage monitoring (globally and optionally for one agent).")
    p_q_enable.add_argument("provider", nargs="?", choices=list(agent_quota.PROVIDER_ORDER), help="Optional specific agent to enable.")
    p_q_disable = quota_sub.add_parser("disable", help="Disable local agent usage monitoring (globally or for one agent).")
    p_q_disable.add_argument("provider", nargs="?", choices=list(agent_quota.PROVIDER_ORDER), help="Optional specific agent to disable.")
    quota_sub.add_parser("clear", help="Delete local incremental scan cache.")

    p_lint = sub.add_parser("lint", help="Report consolidation problems: index drift, stale snapshots, duplicate topics.")
    p_lint.add_argument("--library", default="personal", help="Library id, or '*' for every mounted library.")
    p_lint.add_argument("--stale-days", type=int, default=90, help="Flag L3 snapshots older than this (default 90).")

    p_l0 = sub.add_parser("l0", help="Review, approve, or reject pending AI-proposed L0 constraints.")
    l0_sub = p_l0.add_subparsers(dest="l0_cmd", required=True)
    l0_sub.add_parser("list", help="List pending L0 constraint proposals waiting for human confirmation.")
    p_l0_app = l0_sub.add_parser("approve", help="Approve one pending L0 proposal and write it to constraints/.")
    p_l0_app.add_argument("proposal_id", help="Proposal id (e.g. l0-...).")
    p_l0_rej = l0_sub.add_parser("reject", help="Reject and discard one pending L0 proposal.")
    p_l0_rej.add_argument("proposal_id", help="Proposal id (e.g. l0-...).")

    p_upkeep = sub.add_parser("upkeep", help="Generate or apply Sleep-time Upkeep / Morning Note suggestions.")
    upkeep_sub = p_upkeep.add_subparsers(dest="upkeep_cmd", required=True)
    p_up_rep = upkeep_sub.add_parser("report", help="Generate the Morning Note JSON with merge/archive/trim suggestions.")
    p_up_rep.add_argument("--library", default="personal", help="Target library id (defaults to personal).")
    p_up_rep.add_argument("--stale-days", type=int, default=90, help="Flag L3 snapshots older than this many days.")
    p_up_rep.add_argument("--all", action="store_true", help="Include previously dismissed suggestions.")
    p_up_app = upkeep_sub.add_parser("apply", help="Apply one suggestion from the Morning Note.")
    p_up_app.add_argument("suggestion_id", help="Suggestion id (e.g. upkeep-merge-...).")
    p_up_app.add_argument("--library", default="personal", help="Target library id (defaults to personal).")
    p_up_app.add_argument("--stale-days", type=int, default=90, help="Stale-snapshot threshold used when resolving the suggestion.")
    p_up_dis = upkeep_sub.add_parser("dismiss", help="Dismiss one suggestion until its underlying files change.")
    p_up_dis.add_argument("suggestion_id", help="Suggestion id.")
    p_up_dis.add_argument("--library", default="personal", help="Target library id (defaults to personal).")
    p_up_dis.add_argument("--fingerprint", default="", help="Optional content fingerprint from report.")
    p_up_rst = upkeep_sub.add_parser("reset", help="Clear dismissed suggestions so they appear again.")
    p_up_rst.add_argument("suggestion_id", nargs="?", default="", help="Optional single suggestion id (omit to clear all).")
    p_up_rst.add_argument("--library", default="personal", help="Target library id (defaults to personal).")

    sub.add_parser("version", help="Print the installed Unified Memory version and runtime location.")
    p_upg = sub.add_parser("upgrade", help="Check for or apply verified standalone CLI upgrades from GitHub Releases.")
    p_upg.add_argument("--check", action="store_true", help="Only check for a newer release without modifying files.")
    p_upg.add_argument("--force", action="store_true", help="Reinstall even if the current version matches latest.")
    return parser
