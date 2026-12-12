"""Exercise L0 and upkeep review flows against isolated manager processes and synthetic libraries."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from unittest import TestCase
from unittest.mock import patch


HERE = Path(__file__).resolve().parent


def fixture(source, root, home):
    """Build the initial state through the real CLI and guarded engine."""
    import unimem_engine as engine
    import upkeep

    def cli(*args):
        subprocess.run([sys.executable, "-B", source / "bin/umem", *args], check=True, timeout=30,
                       cwd=home, stdout=subprocess.DEVNULL)

    cli("init")
    cli("init", "--shared", "--path", str(root.parent / "team"))
    shared = engine.MemoryStore(root.parent / "team", library_id="team", role="shared")
    shared.upsert_entry("L3", "stale", "设计组发布快照", "已过期的共享记录", "保留本段共享记录。",
                        valid_until="2020-06-01", scope="global")
    cli("mount", "add", "team", "--path", str(shared.root), "--label", "设计组", "--mode", "ro")
    store = engine.MemoryStore(root)
    record = store.upsert_entry("L0", "send", "文件外发检查", "确认收件人", "核对收件人。",
                                valid_until="2099-05-31", scope="local")
    store.upsert_entry("L0", "send", "文件外发检查", "确认收件人和附件", "核对收件人。\n核对附件。",
                       valid_until="2099-12-31", scope="global", expected_updated_at=record["updated_at"],
                       require_l0_approval=True, client_name="Codex")
    store.upsert_entry("L0", "delete", "清理前确认", "删除前须确认", "只在用户确认后删除。",
                       scope="local", require_l0_approval=True, client_name="Antigravity")
    store.upsert_entry("L3", "stale", "已完成的迁移", "一次性快照", "请保留这段历史记录。",
                       valid_until="2020-06-01", scope="local")
    store.upsert_entry("L1", "source", "Build workflow first", "Order verify deploy cache",
                       "Common check.\nSource command.", scope="local")
    store.upsert_entry("L1", "keep", "Build workflow second", "Order verify deploy cache",
                       "Common check.\nKeep command and verify results.", scope="local")
    check = TestCase()
    suggestions = {item["kind"]: item for item in upkeep.suggestion_summaries(store)}
    check.assertEqual(set(suggestions), {"archive_stale", "merge_duplicate"})
    check.assertEqual(suggestions["merge_duplicate"]["target_path"], "methods/keep.md")
    check.assertEqual(len(store.list_l0_proposals()), 2)
    return store, shared


def snapshot(store):
    return {name: (store.root / name).read_bytes() for name in ("projects/stale.md", "MEMORY.md")}


def verify(store, shared, shared_before, stale_before):
    """Check durable effects after both manager processes have exited."""
    import unimem_engine as engine
    import upkeep

    check = TestCase()
    root = store.root
    check.assertEqual(snapshot(shared), shared_before)
    check.assertEqual((root / "projects/stale.md").read_bytes(), stale_before)
    check.assertFalse((root / "archive/stale.md").exists())
    check.assertEqual(store.list_l0_proposals(), [])
    note = upkeep.public_morning_note(store)
    check.assertEqual(note["dismissed_count"], 1)
    check.assertEqual(note["suggestions"], [])
    meta, body = engine.parse_frontmatter((root / "constraints/send.md").read_text(encoding="utf-8"))
    check.assertFalse(meta.get("environment_id"))
    check.assertEqual(meta["valid_until"], "2099-12-31")
    check.assertEqual(body.count("核对附件。"), 1)
    check.assertNotIn("未保存", body)
    meta, body = engine.parse_frontmatter((root / "constraints/delete.md").read_text(encoding="utf-8"))
    check.assertEqual(meta["environment_id"], os.environ["UNIFIED_MEMORY_ENV_ID"])
    check.assertEqual(body.count("只在用户确认后删除。"), 1)
    check.assertFalse((root / "methods/source.md").exists())
    kept = (root / "methods/keep.md").read_text(encoding="utf-8")
    check.assertEqual(kept.count("Source command."), 1)
    check.assertEqual(kept.count("Keep command and verify results."), 1)
    check.assertIn("Source command.", (root / "archive/source.md").read_text(encoding="utf-8"))
    index = store.parse_index()
    for rel in ("constraints/send.md", "constraints/delete.md", "methods/keep.md",
                "archive/source.md", "projects/stale.md"):
        check.assertIn(rel, index)
    check.assertNotIn("methods/source.md", index)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=HERE.parent)
    parser.add_argument("--output", type=Path, default=HERE.parent / "dist/benchmark-reviews")
    parser.add_argument("--browser", type=Path, help="Chrome or Chromium executable")
    args = parser.parse_args()
    source, output = args.source.resolve(), args.output.resolve()
    sys.path[:0] = [str(HERE), str(source / "benchmarks"), str(source / "scripts")]
    import ui

    node = shutil.which("node")
    if not node:
        parser.error("Install Node.js and playwright-core. External modules can be set via NODE_PATH.")
    browser = (str(args.browser.resolve()) if args.browser else
               shutil.which("chromium") or shutil.which("chromium-browser") or shutil.which("google-chrome"))
    output.mkdir(parents=True, exist_ok=True)
    result_path = output / "reviews.json"
    result_path.write_text('{"passed":false,"error":"Run incomplete"}\n', encoding="utf-8")
    with tempfile.TemporaryDirectory(prefix="review-fixture-", dir=output) as tmp:
        env = ui.environment(Path(tmp))
        node_env = dict(env)
        for key in ("NODE_PATH", "PLAYWRIGHT_BROWSERS_PATH"):
            if key in os.environ:
                node_env[key] = os.environ[key]
        with patch.dict(os.environ, env, clear=True):
            root, home = Path(env["UNIFIED_MEMORY_ROOT"]), Path(env["HOME"])
            store, shared = fixture(source, root, home)
            shared_before = snapshot(shared)
            stale_before = (root / "projects/stale.md").read_bytes()
            with ui.manager(source, output, env, "desktop") as desktop, ui.manager(source, output, env, "web") as web:
                command = [node, HERE / "reviews.cjs", output, desktop, web, browser or ""]
                result = subprocess.run(command, cwd=home, env=node_env, timeout=150)
            if result.returncode:
                raise SystemExit(result.returncode)
            verify(store, shared, shared_before, stale_before)
    report = json.loads((output / "review-browser.json").read_text(encoding="utf-8"))
    report.update(passed=True, disk_verified=True)
    result_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(dict(passed=True, checks=len(report["checks"]), disk_verified=True)))


if __name__ == "__main__":
    main()
