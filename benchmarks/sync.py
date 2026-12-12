"""Exercise real local Git clones. Only product sync calls contribute to latency."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
from statistics import median
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch


def git(root, *args):
    return subprocess.check_output(["git", *args], cwd=root, stderr=subprocess.PIPE,
                                   text=True, timeout=20).strip()


def commit(root):
    git(root, "add", "--all")
    git(root, "commit", "-qm", "benchmark revision")


def head(root):
    return git(root, "rev-parse", "HEAD")


def exercise(case, root, source, server, elapsed):
    driver = server.sync_git
    a, b, remote = (root / name for name in ("A", "B", "remote.git"))
    git(root, "init", "--bare", "-b", "main", str(remote))
    git(root, "clone", str(remote), str(a))
    (a / ".gitignore").write_text(driver.DEFAULT_GITIGNORE)
    (a / "MEMORY.md").write_text("# Test\n" + "".join(f"\n## L{i} Notes\n" for i in range(5)))

    def write(clone, name, body, layer="L1", **kwargs):
        os.environ["UNIFIED_MEMORY_ENV_ID"] = clone.name
        return server.MemoryStore(clone).upsert_entry(
            layer, name, "Syncbench " + name, "Syncbench", body, **kwargs)

    skill = Path("skills/unified-memory/SKILL.md")
    if case == "R7":
        (a / skill).parent.mkdir(parents=True)
        (a / skill).write_text("bundled\n")
    elif case == "R13":
        note = Path("user-managed/note.md")
        write(a, "note", "base", "L2", user_managed=True, scope="global")
        original = (a / note).read_bytes()
    else:
        names = ["common"] if case == "independent" else ["move", "rebind"]
        for name in names:
            write(a, name, "base", scope="global")
    commit(a)
    git(a, "push", "origin", "main")
    git(root, "clone", str(remote), str(b))

    if case == "independent":
        def local_write(clone):
            subprocess.run([sys.executable, "-B", str(source / "scripts/memoryctl.py"), "write",
                            "--layer", "L1", "--name", "only-" + clone.name, "--title", "Syncbench " + clone.name,
                            "--body", "exclusive-" + clone.name], cwd=root, check=True, capture_output=True,
                           env=dict(os.environ, UNIFIED_MEMORY_ROOT=str(clone), UNIFIED_MEMORY_ENV_ID=clone.name),
                           timeout=20)
        with ThreadPoolExecutor(2) as pool:
            list(pool.map(local_write, (a, b)))
    elif case == "R6":
        for clone in (a, b):
            for name in names:
                write(clone, name, "edit-" + clone.name, scope="global")
    elif case == "R7":
        for clone in (a, b):
            (clone / skill).write_text("skill-" + clone.name + "\n")
    else:
        write(a, "note", "base", "L0", user_managed=True, scope="global")
        write(b, "note", "edit-B", "L2", user_managed=True, scope="global")
    commit(a)
    commit(b)
    git(b, "push", "origin", "main")
    before, upstream = head(a), head(remote)
    if case in {"R6", "R7"}:
        paths = [str(skill)] if case == "R7" else [f"methods/{name}.md" for name in names]
        remote_data = {path: (b / path).read_bytes() for path in paths}

    def sync(clone):
        os.environ["UNIFIED_MEMORY_ENV_ID"] = clone.name
        start = time.perf_counter()
        try:
            return driver.sync(clone, pull_only=clone == b, browser_login=False)
        finally:
            elapsed.append(time.perf_counter() - start)

    def converged():
        return sync(b)["status"] == "ok" and head(a) == head(b) == head(remote)

    result = sync(a)
    if case == "independent":
        checks = {"converged": result["status"] == "ok" and converged()}
        for clone, other in ((a, b), (b, a)):
            os.environ["UNIFIED_MEMORY_ENV_ID"] = clone.name
            hits = server.MemoryStore(clone).search("Syncbench")
            visible = {hit["path"] for hit in hits}
            expected = {"methods/common.md", f"methods/only-{clone.name}.md"}
            foreign = f"methods/only-{other.name}.md"
            checks[f"recall_{clone.name}"] = expected <= visible
            checks[f"isolated_{clone.name}"] = ((clone / foreign).is_file() and foreign not in str(hits)
                                                and "exclusive-" + other.name not in str(hits))
        return checks

    blocked = result["push"] is None and head(remote) == upstream
    if case == "R13":
        checks = {"blocked": blocked and result["status"] == "scope_conflict" and head(a) == before,
                  "recovered": False}
        if checks["blocked"]:
            # Save the moved note separately, then restore the original key to its base.
            write(a, "note-A", "base", "L0", user_managed=True)
            (a / note).write_bytes(original)
            commit(a)
            checks["recovered"] = (sync(a)["status"] == "ok" and converged()
                                   and "edit-B" in (a / note).read_text()
                                   and (b / "user-managed/note-A.md").is_file())
        return checks

    checks = {"blocked": blocked and result["status"] == "needs_manual_merge", "recovered": False}
    if not checks["blocked"]:
        return checks
    copies = {row["original"]: row["remote_copy"] for row in result["pull"]["conflicts"]}
    checks["preserved"] = (copies.keys() == remote_data.keys()
                           and all((a / copies[path]).read_bytes() == data for path, data in remote_data.items()))
    if case == "R6":
        store = server.MemoryStore(a)
        version = store.read_entry("methods/rebind.md")["updated_at"]
        for name, action in (("move", lambda: store.archive_entry("move")),
                             ("rebind", lambda: write(a, "rebind", "new", scope="local", expected_updated_at=version))):
            path = a / f"methods/{name}.md"
            previous = path.read_bytes()
            try:
                action()
                checks[name + "_blocked"] = False
            except ValueError:
                checks[name + "_blocked"] = path.is_file() and path.read_bytes() == previous
    else:
        checks["visible"] = copies.get(str(skill)) in driver.find_conflict_files(a)
        retry = sync(a)
        checks["retry_blocked"] = (retry["status"] == "needs_manual_merge" and retry["push"] is None
                                   and head(remote) == upstream)
    # Do not perform a recovery write after an unsafe merge or a missing copy.
    if all(checks[k] for k in checks if k != "recovered"):
        for copy in copies.values():
            driver.resolve_conflict(a, copy, "use_remote")
        checks["recovered"] = (sync(a)["status"] == "ok" and converged()
                               and all((a / path).read_bytes() == data for path, data in remote_data.items()))
    return checks


def run(source, rounds, home):
    sys.path.insert(0, str(source / "mcp"))
    import server

    cases = {}
    total = 0.0
    for name in ("independent", "R6", "R7", "R13"):
        elapsed, first, passed, failures = [], [], Counter(), 0
        for _ in range(rounds):
            with tempfile.TemporaryDirectory(dir=home) as sandbox:
                start = len(elapsed)
                checks = exercise(name, Path(sandbox), source, server, elapsed)
                first.append(elapsed[start])
            passed.update({key: int(value) for key, value in checks.items()})
            failures += not all(checks.values())
        total += sum(elapsed)
        cases[name] = dict(failures=failures, passed_checks=passed, sync_calls=len(elapsed),
                           first_sync_ms_median=round(median(first) * 1000, 2),
                           median_sync_ms=round(median(elapsed) * 1000, 2))
    return dict(rounds=rounds, runs=rounds * len(cases), failures=sum(c["failures"] for c in cases.values()),
                sync_calls=sum(c["sync_calls"] for c in cases.values()), sync_seconds=round(total, 3), cases=cases)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--rounds", type=int, default=3)
    args = parser.parse_args()
    source = args.source.resolve()
    if args.rounds < 1 or not (source / "mcp/server.py").is_file():
        parser.error("Specify a positive round count and a UniMem source directory")
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp).resolve()
        with patch.dict(os.environ, clear=True, PATH=os.environ.get("PATH", os.defpath), HOME=str(home),
                        GIT_ALLOW_PROTOCOL="file", GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                        GIT_TERMINAL_PROMPT="0", GIT_AUTHOR_NAME="Benchmark", GIT_COMMITTER_NAME="Benchmark",
                        GIT_AUTHOR_EMAIL="bench@example.org", GIT_COMMITTER_EMAIL="bench@example.org",
                        UNIFIED_MEMORY_DISABLE_APP_FALLBACK="1", UNIFIED_MEMORY_ROOT=str(home / "unused"),
                        UNIFIED_MEMORY_CONFIG_DIR=str(home / "config"), UNIFIED_MEMORY_STATE_DIR=str(home / "state")):
            print(json.dumps(run(source, args.rounds, home), indent=2))


if __name__ == "__main__":
    main()
