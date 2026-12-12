"""Measure raw session retrieval, one isolated LongMemEval-S haystack per question."""
import argparse
from collections import defaultdict
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import tempfile
import time


def scores(samples):
    n = len(samples)
    return {
        "questions": n,
        **{f"hit@{k}": round(sum(bool(set(top[:k]) & gold) for top, gold in samples) / n, 4)
           for k in (1, 3, 5, 10)},
        "mrr@10": round(sum(next((1 / i for i, ref in enumerate(top, 1) if ref in gold), 0)
                            for top, gold in samples) / n, 4),
        "all_evidence@5": round(sum(gold.issubset(top[:5]) for top, gold in samples) / n, 4),
    }


def stage(root, row):
    """Use positional names. Dataset IDs can contain the literal prefix 'answer_'."""
    ids = row["haystack_session_ids"]
    sessions = row["haystack_sessions"]
    dates = row["haystack_dates"]
    wanted = set(row["answer_session_ids"])
    if not wanted or not wanted.issubset(ids) or len(ids) != len(sessions) or len(ids) != len(dates):
        raise ValueError(f"Invalid evidence for {row['question_id']}")
    paths = {}
    (root / "methods").mkdir()
    index = ["# Memory", "## L1"]
    for i, (sid, date, turns) in enumerate(zip(ids, dates, sessions)):
        name = f"s{i:05d}"
        ref = f"methods/{name}.md"
        paths[ref] = sid
        # Keep ties deterministic without using the benchmark label, query or answer.
        lines = ["---", f"name: {name}", "type: reference", "updated_at: 2000-01-01",
                 "created_at: 2000-01-01", "---", f"# {name}", date]
        for turn in turns:
            lines.append(f"{turn['role']}: {turn['content']}")
        content = "\n".join(lines[:7]) + "\n\n" + "\n\n".join(lines[7:]) + "\n"
        (root / ref).write_text(content, encoding="utf-8")
        index.append(f"- [{name}]({ref})")
    (root / "MEMORY.md").write_text("\n".join(index), encoding="utf-8")
    return paths, wanted


def run(rows, store_class, rankers, limit):
    samples = {r: defaultdict(list) for r in rankers}
    latency = {r: [] for r in rankers}
    count = sessions = 0
    for row in rows:
        if str(row["question_id"]).endswith("_abs"):
            continue
        if limit and count >= limit:
            break
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ids, gold = stage(root, row)
            sessions += len(ids)
            store = store_class(root)
            # Rotate order to avoid always making the same ranker first.
            shift = count % len(rankers)
            for ranker in rankers[shift:] + rankers[:shift]:
                start = time.perf_counter()
                hits = store.search(row["question"], ranker=ranker, limit=10)
                latency[ranker].append(time.perf_counter() - start)
                top = [ids[x["path"]] for x in hits]
                samples[ranker][row["question_type"]].append((top, gold))
            count += 1
    if not count:
        raise ValueError("No answerable questions")
    return {
        "questions": count, "sessions": sessions,
        "rankers": {ranker: {
            **scores([pair for pairs in groups.values() for pair in pairs]),
            "search_seconds": round(sum(latency[ranker]), 3),
            "groups": {name: scores(pairs) for name, pairs in sorted(groups.items())},
        } for ranker, groups in samples.items()},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", required=True, type=Path)
    parser.add_argument("--source", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--rankers", nargs="+", choices=("legacy", "hybrid", "bm25f"),
                        default=["legacy", "hybrid", "bm25f"])
    parser.add_argument("--limit", type=int, default=0, help="First N answerable questions, 0 runs all")
    args = parser.parse_args()
    if args.limit < 0 or len(set(args.rankers)) != len(args.rankers):
        parser.error("Use distinct rankers and a nonnegative limit")
    data = args.data.read_bytes()
    digest = sha256(data).hexdigest()
    rows = json.loads(data)
    del data
    with tempfile.TemporaryDirectory() as home:
        os.environ.update(HOME=home, UNIFIED_MEMORY_STATE_DIR=home + "/state", UNIFIED_MEMORY_ENV_ID="bench",
                          UNIFIED_MEMORY_CONFIG_DIR=home + "/config", UNIFIED_MEMORY_ROOT=home + "/unused",
                          UNIFIED_MEMORY_DISABLE_APP_FALLBACK="1")
        sys.path.insert(0, str(args.source.resolve() / "mcp"))
        from server import MemoryStore
        report = run(rows, MemoryStore, args.rankers, args.limit)
    report.update(dataset_sha256=digest, protocol="raw sessions per question, no QA",
                  excluded_abstentions=sum(str(r["question_id"]).endswith("_abs") for r in rows))
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
