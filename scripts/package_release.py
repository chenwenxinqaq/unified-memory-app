"""Build a source distribution using an explicit list of public framework files."""

import argparse
from io import BytesIO
from hashlib import sha256
import tarfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile
from tempfile import NamedTemporaryFile

from library_paths import FRAMEWORK_ROOT, package_runtime_files


PUBLIC_FILES = (
    ".gitignore",
    "VERSION",
    "bin/umem",
    "desktop/licenses/dugite-LICENSE.md",
    "desktop/licenses/git-COPYING",
    "desktop/licenses/gcm-LICENSE",
    "desktop/icon.svg",
    "desktop/tray.svg",
    "desktop/main.cjs",
    "desktop/preload.cjs",
    "desktop/updater.cjs",
    "desktop/updater.test.cjs",
    "desktop/package.json",
    "desktop/package-lock.json",
    "desktop/package.mjs",
    "desktop/sync_cli.py",
    "desktop/runtime.mjs",
    "desktop/umem-python",
    "manager/desktop.html",
    "LICENSE",
    "README.md",
    "requirements-vault.txt",
    "docs/vault.md",
    "docs/environment-scope.md",
    "docs/session-evidence.md",
    "docs/engine.md",
    "docs/metadata.md",
    "docs/layer-retrieval.md",
    "docs/images/desktop-list.png",
    "docs/images/desktop-search.png",
    "docs/images/desktop-read.png",
    "docs/images/desktop-filters.png",
    "docs/images/desktop-new.png",
    "docs/images/desktop-list-en.png",
    "docs/images/desktop-search-en.png",
    "docs/images/desktop-read-en.png",
    "docs/images/desktop-filters-en.png",
    "docs/images/desktop-new-en.png",
    "manager/js/dialogs.js",
    "manager/js/editor.js",
    "manager/js/preview.js",
    "manager/js/library.js",
    "manager/js/palette.js",
    "manager/js/platform.js",
    "manager/js/sync.js",
    "manager/js/updater.js",
    "manager/js/reading-position.js",
    "manager/js/en.js",
    "manager/js/language.js",
    "manager/styles/plans.css",
    "manager/styles/motion.css",
    "manager/js/activity/health.js",
    "manager/js/activity/i18n.js",
    "manager/js/activity/main.js",
    "manager/js/activity/trend.js",
    "manager/js/activity/usage.js",
    "manager/js/activity/view.js",
    "manager/js/clients/changes.js",
    "manager/js/clients/components.js",
    "manager/js/clients/dialog.js",
    "manager/js/clients/filters.js",
    "manager/js/clients/i18n.js",
    "manager/js/clients/main.js",
    "manager/js/clients/sessions.js",
    "manager/js/clients/setup-i18n.js",
    "manager/js/clients/view.js",
    "manager/js/conflicts/i18n.js",
    "manager/js/conflicts/main.js",
    "manager/js/conflicts/view.js",
    "manager/js/inbox/i18n.js",
    "manager/js/inbox/main.js",
    "manager/js/inbox/view.js",
    "manager/js/library/empty.js",
    "manager/js/library/filters.js",
    "manager/js/library/i18n.js",
    "manager/js/library/list.js",
    "manager/js/library/overview.js",
    "manager/js/library/rows.js",
    "manager/js/library/view.js",
    "manager/js/library/workbench.js",
    "manager/js/quotas/charts.js",
    "manager/js/quotas/controls.js",
    "manager/js/quotas/format.js",
    "manager/js/quotas/i18n.js",
    "manager/js/quotas/main.js",
    "manager/js/quotas/plans.js",
    "manager/js/quotas/view.js",
    "manager/js/reader/actions.js",
    "manager/js/reader/history.js",
    "manager/js/reader/inspector.js",
    "manager/js/reader/main.js",
    "manager/js/reader/outline.js",
    "manager/js/reader/view.js",
    "manager/js/review/actions.js",
    "manager/js/review/controller.js",
    "manager/js/review/i18n.js",
    "manager/js/review/main.js",
    "manager/js/review/proposal.js",
    "manager/js/review/view.js",
    "manager/js/rules/main.js",
    "manager/js/rules/view.js",
    "manager/js/share/i18n.js",
    "manager/js/share/setup.js",
    "manager/js/share/view.js",
    "manager/js/shared/clipboard.js",
    "manager/js/shared/detail.js",
    "manager/js/shared/diff.js",
    "manager/js/shared/dom.js",
    "manager/js/shared/drafts.js",
    "manager/js/shared/format.js",
    "manager/js/shared/forms.js",
    "manager/js/shared/i18n.js",
    "manager/js/shared/import.js",
    "manager/js/shared/layers.js",
    "manager/js/shared/legacy-forms.js",
    "manager/js/shared/markdown.js",
    "manager/js/shared/messages.js",
    "manager/js/shared/page.js",
    "manager/js/shared/reference.js",
    "manager/js/shared/search.js",
    "manager/js/shared/signals.js",
    "manager/js/shared/sync.js",
    "manager/js/shared/time.js",
    "manager/js/skills/i18n.js",
    "manager/js/skills/main.js",
    "manager/js/skills/view.js",
    "manager/js/sync/forms.js",
    "manager/js/sync/i18n.js",
    "manager/js/sync/main.js",
    "manager/js/sync/view.js",
    "manager/js/upkeep/i18n.js",
    "manager/js/upkeep/main.js",
    "manager/js/upkeep/view.js",
    "manager/js/vault/i18n.js",
    "manager/js/vault/main.js",
    "manager/js/vault/settings.js",
    "manager/js/vault/view.js",
    "manager/manager.py",
    "manager/markdown_render.py",
    "manager/page.html",
    "manager/workbench.html",
    "manager/styles/components.css",
    "manager/styles/desktop.css",
    "manager/styles/editor-focus.css",
    "manager/styles/library.css",
    "manager/styles/layout.css",
    "manager/styles/prose.css",
    "manager/styles/tokens.css",
    "manager/styles/bento.css",
    "manager/styles/views.css",
    "manager/styles/feed.css",
    "manager/styles/sync.css",
    "manager/styles/usage.css",
    "manager/styles/palette.css",
    "manager/styles/workbench.css",
    "manager/styles/review.css",
    "manager/styles/memory-list.css",
    "manager/styles/inspector.css",
    "manager/styles/quotas.css",
    "manager/ui/__init__.py",
    "manager/ui/chrome.py",
    "manager/styles/chrome.css",
    "manager/styles/documents.css",
    "manager/styles/panels.css",
    "manager/styles/catalog.css",
    "manager/styles/clients.css",
    "manager/styles/activity.css",
    "manager/styles/sharing.css",
    "manager/styles/approvals.css",
    "manager/styles/illustrations.css",
    "manager/styles/forms.css",
    "manager/styles/transitions.css",
    "manager/js/appearance.js",
    "manager/js/chrome.js",
    "manager/js/panels.js",
    "manager/js/writing.js",
    "manager/js/illustrations.js",
    "manager/ui/pages.py",
    "manager/ui/assets.py",
    "manager/ui/constants.py",
    "manager/ui/editor.py",
    "manager/ui/navigation.py",
    "manager/ui/workbench.py",
    "manager/ui/skills.py",
    "manager/ui/quotas.py",
    "manager/views.py",
    "mcp/server.py",
    "scripts/library_paths.py",
    "scripts/vault.py",
    "scripts/unimem_engine.py",
    "scripts/memory_entries.py",
    "scripts/memory_library.py",
    "scripts/library_actions.py",
    "scripts/memory_query.py",
    "scripts/activation_policy.py",
    "scripts/client_components.py",
    "scripts/agent_quota.py",
    "scripts/session_access.py",
    "scripts/session_formats.py",
    "scripts/session_index.py",
    "scripts/session_sources.py",
    "scripts/session_zstd.cjs",
    "scripts/session_recall.py",
    "scripts/entry_fields.py",
    "scripts/entry_metadata.py",
    "scripts/environment_scope.py",
    "scripts/runtime_scope.json",
    "scripts/runtime_packages.json",
    *package_runtime_files(FRAMEWORK_ROOT),
    "scripts/l0_guard.py",
    "scripts/isolated_reader.py",
    "scripts/memory_import.py",
    "scripts/memory_lint.py",
    "scripts/memoryctl.py",
    "scripts/cli_updater.py",
    "scripts/package_release.py",
    "scripts/sync_git.py",
    "scripts/sync_scope.py",
    "scripts/async_sync.py",
    "scripts/audit_log.py",
    "scripts/antigravity_hook.py",
    "scripts/cursor_hook.py",
    "scripts/secret_guard.py",
    "scripts/skills_hub.py",
    "scripts/upkeep.py",
    "skills/unified-memory/SKILL.md",
    "templates/entry.md",
    "templates/incident.md",
    "templates/library.md",
    "templates/project.md",
    "tests/native_page.py",
    "tests/native_page.mjs",
    "tests/test_public_framework.py",
    "tests/test_desktop_cli.py",
)

# Development tools travel with the source archive, outside the installed runtime.
BENCHMARK_FILES = (
    "tests/test_backend_services.py",
    "tests/test_vault.py",
    "docs/blueprint.md",
    "docs/images/unimem-architecture.png",
    "benchmarks/README.md",
    "benchmarks/run.py",
    "benchmarks/ui.py",
    "benchmarks/ui.cjs",
    "benchmarks/session_ui.cjs",
    "benchmarks/quotas_ui.cjs",
    "tests/test_engine_parity.py",
    "tests/test_entry_fields.py",
    "tests/test_metadata_rollout.py",
    "tests/test_web_command.py",
    "tests/test_search_parity.py",
    "tests/test_search_ranking.py",
    "tests/test_search_snippets.py",
    "tests/test_read_sections.py",
    "tests/test_entry_cache.py",
    "tests/test_environment_recall.py",
    "docs/agent-memory-design.md",
    "scripts/search_eval.py",
    "tests/test_alias_recall.py",
    "benchmarks/upkeep_bench.py",
    "benchmarks/reviews.py",
    "benchmarks/reviews.cjs",
    "benchmarks/aliases.py",
    "benchmarks/alias_cases/source.json",
    "benchmarks/alias_cases/terms.json",
    "benchmarks/alias_cases/questions.json",
    "benchmarks/alias_cases/freeze.json",
    "tests/test_search_resilience.py",
    "tests/test_layer_retrieval.py",
    "tests/test_environment_navigation.py",
    "tests/test_environment_hooks.py",
    "tests/test_skills_hub.py",
    "tests/test_skill_navigation.py",
    "tests/test_gemini_hooks.py",
    "tests/test_gemini_integration.py",
    "tests/test_gemini_ui.py",
    "tests/test_client_components.py",
    "tests/test_activation_mode.py",
    "tests/test_sync_scope.py",
    "tests/test_sync_security.py",
    "tests/test_workbench.py",
    "tests/test_workspace_signals.py",
    "tests/test_workspace_ui.py",
    "tests/quotas.test.mjs",
    "tests/pages.test.mjs",
    "tests/test_memory_column.py",
    "tests/test_inspector.py",
    "tests/test_editor_focus.py",
    "tests/test_library_actions.py",
    "tests/test_l0_index_revision.py",
    "tests/test_move_rollback.py",
    "benchmarks/memory.py",
    "benchmarks/longmemeval.py",
    "benchmarks/layers.py",
    "benchmarks/sync.py",
    "benchmarks/queries.json",
    "benchmarks/holdout.json",
    "benchmarks/validation.json",
    "benchmarks/near_miss.json",
    "tests/test_memory_benchmark.py",
    "tests/test_session_recall.py",
    "tests/test_session_index.py",
    "tests/test_session_interfaces.py",
    "tests/test_session_web.py",
    "benchmarks/session_fixtures.py",
    "benchmarks/session_load.py",
    "benchmarks/session_cross.py",
    "benchmarks/impact/README.md",
    "benchmarks/impact/data/collisions.sha256",
    "benchmarks/impact/data/extended.sha256",
    "benchmarks/impact/data/locked.sha256",
    "benchmarks/impact/data/projects.sha256",
    "benchmarks/impact/data/temporal.sha256",
    "benchmarks/impact/run/model.json",
    "benchmarks/impact/snapshot.zip",
    "benchmarks/impact/src/attribution.py",
    "benchmarks/impact/src/bench.py",
    "benchmarks/impact/src/calibrate.py",
    "benchmarks/impact/src/collisions.py",
    "benchmarks/impact/src/cost_detail.py",
    "benchmarks/impact/src/engine.py",
    "benchmarks/impact/src/export.py",
    "benchmarks/impact/src/extended.py",
    "benchmarks/impact/src/infer.py",
    "benchmarks/impact/src/projects.py",
    "benchmarks/impact/src/replay.py",
    "benchmarks/impact/src/requirements.lock",
    "benchmarks/impact/src/run_model.py",
    "benchmarks/impact/src/speed_worker.py",
    "benchmarks/impact/src/stats.py",
    "benchmarks/impact/src/taskset.py",
    "benchmarks/impact/src/temporal.py",
    "benchmarks/impact/src/test_design.py",
    "benchmarks/impact/src/verify.py",
    "benchmarks/impact/src/view.css",
    "benchmarks/impact/src/view.html",
    "benchmarks/impact/src/view.js",
    "tests/test_impact_replay.py",
    "benchmarks/quality.py",
    "benchmarks/quality_cases.py",
    "benchmarks/quality_view.html",
    "benchmarks/quality_v1.json",
    "benchmarks/session_cases.json",
    "tests/test_quality_gate.py",
    "tests/test_layer_benchmark.py",
    "tests/test_sync_benchmark.py",
)


# Both delivery paths use this exact subset of the desktop framework.
CLI_FILES = tuple(name for name in PUBLIC_FILES
                  if not name.startswith(("desktop/", "tests/"))
                  and name not in {".gitignore", "scripts/package_release.py"})
CLI_STAMP = ".unimem-cli.sha256"


def cli_fingerprint(root, names=CLI_FILES):
    """Fingerprint contents and relative names, independent of tar timestamps."""
    digest = sha256()
    for name in sorted(names):
        file = root / name
        if file.resolve() != file or not file.is_file():
            raise ValueError(f"Expected a regular source file: {name}")
        digest.update(name.encode("utf-8") + b"\0" + sha256(file.read_bytes()).digest())
    return digest.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cli", action="store_true", help="Build a CLI distribution without Electron.")
    args = parser.parse_args()
    if args.cli:
        directory = FRAMEWORK_ROOT / "dist"
        directory.mkdir(exist_ok=True)
        output = directory / "unified-memory-cli.tar.gz"
        with NamedTemporaryFile(dir=directory, delete=False) as temp:
            staged = Path(temp.name)
        try:
            with tarfile.open(staged, "w:gz") as archive:
                stamp = (cli_fingerprint(FRAMEWORK_ROOT) + "\n").encode("ascii")
                for name in CLI_FILES:
                    archive.add(FRAMEWORK_ROOT / name, arcname="unified-memory-cli/" + name, recursive=False)
                info = tarfile.TarInfo("unified-memory-cli/" + CLI_STAMP)
                info.size = len(stamp)
                archive.addfile(info, BytesIO(stamp))
            staged.replace(output)
            output.chmod(0o644)
            digest = sha256(output.read_bytes()).hexdigest()
            sha_file = directory / (output.name + ".sha256")
            sha_file.write_text(f"{digest}  {output.name}\n", encoding="utf-8")
            sha_file.chmod(0o644)
        finally:
            staged.unlink(missing_ok=True)
        print(output)
        return
    output = FRAMEWORK_ROOT / "unified-memory-starter.zip"
    with NamedTemporaryFile(dir=FRAMEWORK_ROOT, delete=False) as temp:
        staged = Path(temp.name)
    try:
        with ZipFile(staged, "w", compression=ZIP_DEFLATED) as archive:
            for name in PUBLIC_FILES + BENCHMARK_FILES:
                source = FRAMEWORK_ROOT / name
                if source.resolve() != source or not source.is_file():
                    raise ValueError(f"Expected a regular source file: {name}")
                archive.write(source, "unified-memory-starter/" + name)
        staged.replace(output)
    finally:
        staged.unlink(missing_ok=True)
    print(output)


if __name__ == "__main__":
    main()
