"""Offline capability and latency checks on a temporary, synthetic UniMem library."""
import argparse
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import sys
import tempfile
from time import perf_counter, sleep
from unittest.mock import patch


HERE = Path(__file__).resolve().parent


def make_store(server, root):
    root.mkdir()
    for folder in (*server.LAYER_DIRS.values(), "user-managed"):
        (root / folder).mkdir()
    (root / "MEMORY.md").write_text("# Benchmark\n" + "".join(f"\n## L{i}\n" for i in range(5)), encoding="utf-8")
    return server.MemoryStore(root)


def capabilities(store, hook):
    """Pair negative checks with successful reads so an empty result cannot pass."""
    write = store.upsert_entry
    write("L1", "guide", "通用手册", "PublicGuide", "共享步骤", scope="global")
    write("L1", "device", "部署 [参考](methods/guide.md) — 本机", "LocalOnly", "LocalOnly")
    write("L2", "note", "LocalNote", "LocalOnly", "偏好", user_managed=True)
    previous = write("L1", "release", "LocalTitle", "LocalSummary", "LocalBody")
    old_index = store.index_path.read_bytes()
    write("L1", "release", "通用发布", "PublicRelease", "公开版本",
          expected_updated_at=previous["updated_at"], scope="global")
    # Replay a crash snapshot without mocking internals: global file, pre-change index.
    store.index_path.write_bytes(old_index)
    checks = {"local_positive": len(store.search("LocalOnly")) >= 2}
    with patch.dict(os.environ, UNIFIED_MEMORY_ENV_ID="B"):
        before = {p: p.read_bytes() for p in store.root.rglob("*.md")}
        checks["global_positive"] = bool(store.search("PublicGuide") and store.search("PublicRelease"))
        checks["foreign_search"] = not store.search("LocalOnly", include_expired=True, include_archived=True)
        checks["foreign_list"] = {x["path"] for x in store.list_entries()} == {"methods/guide.md", "methods/release.md"}
        batch = store.read_entries(["methods/device.md", "user-managed/note.md", "methods/guide.md"])
        checks["foreign_batch"] = [x["path"] for x in batch["entries"]] == ["methods/guide.md"]
        try:
            write("L1", "device", "错误覆盖", "malformed", "overwritten", scope="global")
        except ValueError:
            checks["foreign_write"] = before == {p: p.read_bytes() for p in store.root.rglob("*.md")}
        else:
            checks["foreign_write"] = False
        for kind, text in (("index", store.read_entry("MEMORY.md", full=True)["content"]),
                           ("hook", str(hook.index_digest(store.root)))):
            checks[kind + "_positive"] = "PublicGuide" in text
            checks[kind + "_linked_title"] = "LocalOnly" not in text
            checks[kind + "_promoted"] = "LocalTitle" not in text and "LocalSummary" not in text
        checks["promoted_metadata"] = "LocalTitle" not in str(store.search("PublicRelease"))
    write("L1", "older", "FormerPolicy", "曾用", "FormerPolicy", valid_until="2001-01-01")
    write("L1", "retired", "RetiredPolicy", "旧规则", "RetiredPolicy")
    store.archive_entry("retired")
    checks["expiration"] = (not store.search("FormerPolicy") and bool(store.search("FormerPolicy", include_expired=True)))
    checks["archive"] = (not store.search("RetiredPolicy") and bool(store.search("RetiredPolicy", include_archived=True)))
    start = write("L3", "progress", "ReleaseState", "进度", "PhaseA")
    write("L3", "progress", "ReleaseState", "新进度", "PhaseB", expected_updated_at=start["updated_at"])
    checks["update"] = not store.search("PhaseA") and bool(store.search("PhaseB"))
    try:
        write("L3", "progress", "ReleaseState", "过期写", "PhaseC", expected_updated_at=start["updated_at"])
    except ValueError:
        checks["stale_revision"] = bool(store.search("PhaseB")) and not store.search("PhaseC")
    else:
        checks["stale_revision"] = False
    return checks


def latency(values):
    ordered = sorted(values)
    return {f"p{p}_ms": round(ordered[math.ceil(len(values) * p / 100) - 1] * 1000, 3) for p in (50, 95)}


def retrieval(store, rows, negatives, rankers, noise, repeats, settle):
    queries = []
    for i, (layer, title, summary, short, natural) in enumerate(rows):
        saved = store.upsert_entry(layer, f"case-{i:03d}", title, summary, summary, scope="global")
        queries.extend([(short, saved["path"], "keywords"), (natural, saved["path"], "natural")])
    # Fixed distractors overlap query terms but describe unrelated work.
    terms = ("Git", "Python", "周报", "蓝松", "镜像", "PostgreSQL", "审批", "导出", "发布", "生产", "缓存", "备份")
    for i in range(noise):
        term = terms[i % len(terms)]
        store.upsert_entry("L3", f"log-{i:04d}", f"{term} 会议 {i}", f"第 {i} 次例会",
                           f"讨论 {term} 值班安排与会议地点。", scope="global")
    # Let the store's normal cache settle for every ranker, including the first.
    sleep(settle)
    report = {}
    for ranker in rankers:
        store.search("预热", ranker=ranker)
        times, ranks = [], {"keywords": [], "natural": []}
        suggested = {group: 0 for group in ranks}
        for trial in range(repeats):
            for query, gold, group in queries:
                start = perf_counter()
                hits = store.search(query, limit=5, ranker=ranker)
                times.append(perf_counter() - start)
                if trial == 0:
                    rank = next((i for i, h in enumerate(hits, 1) if h["path"] == gold), None)
                    ranks[group].append(rank)
                    if rank and hits[rank - 1].get("suggestion"):
                        suggested[group] += 1
        report[ranker] = {"calls": len(times), **latency(times)}
        if negatives:
            wrong, weak = [], []
            for q in negatives:
                hits = store.search(q, limit=5, ranker=ranker)
                if hits:
                    wrong.append(q)
                    if all(h.get("suggestion") for h in hits):
                        weak.append(q)
            report[ranker]["negatives"] = {"queries": len(negatives), "false_hits": wrong,
                                            "suggestions_only": weak}
        for group, found in ranks.items():
            report[ranker][group] = {
                "queries": len(found), "hit@1": found.count(1) / len(found),
                "hit@5": sum(r is not None for r in found) / len(found),
                "suggestion_hits@5": suggested[group],
                "misses": [q for (q, _, _), rank in zip((row for row in queries if row[2] == group), found) if not rank],
            }
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=HERE.parent)
    parser.add_argument("--noise", type=int, default=100, help="Extra distractor entries")
    parser.add_argument("--repeats", type=int, default=3, help="Timing repeats per query")
    parser.add_argument("--dataset", choices=("queries", "holdout", "validation", "near_miss"), default="queries")
    parser.add_argument("--strict", action="store_true", help="Exit 1 if a functional check fails")
    args = parser.parse_args()
    if args.noise < 0 or args.repeats < 1:
        parser.error("Use nonnegative noise and positive repeats")
    dataset = args.dataset + ".json"
    data = (HERE / dataset).read_bytes()
    sample = json.loads(data)
    rows, negatives = (sample["rows"], sample["negatives"]) if args.dataset != "queries" else (sample, [])
    with tempfile.TemporaryDirectory() as home:
        os.environ.update(HOME=home, UNIFIED_MEMORY_ROOT=home + "/unused", UNIFIED_MEMORY_ENV_ID="A",
                          UNIFIED_MEMORY_CONFIG_DIR=home + "/config", UNIFIED_MEMORY_STATE_DIR=home + "/state",
                          UNIFIED_MEMORY_DISABLE_APP_FALLBACK="1")
        sys.path.insert(0, str(args.source.resolve() / "mcp"))
        import server
        import cursor_hook
        checks = capabilities(make_store(server, Path(home) / "checks"), cursor_hook)
        rankers = retrieval(make_store(server, Path(home) / "search"), rows, negatives, server.SEARCH_RANKERS,
                            args.noise, args.repeats, server.ENTRY_CACHE_SETTLE_NS / 1e9)
    print(json.dumps({"dataset": dataset, "dataset_sha256": sha256(data).hexdigest(), "entries": len(rows) + args.noise,
                      "checks": checks, "passed": sum(checks.values()), "total": len(checks),
                      "rankers": rankers}, ensure_ascii=False, indent=2))
    if args.strict and not all(checks.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
