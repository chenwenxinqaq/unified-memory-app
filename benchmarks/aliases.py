"""Paired offline test of recall on a frozen, independently authored corpus.

The same MemoryStore serves both arms. The only change is the recall switch.
No question text, answers or item identifiers are included in the public report.
"""
import argparse
from collections import Counter
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import random
import subprocess
import sys
import tempfile
from time import perf_counter_ns


HERE = Path(__file__).resolve().parent
CASES = HERE / "alias_cases"
COUNTS = {"positive": 60, "missing": 30, "unrelated": 30}
ARMS = ("lexical", "expanded")
EXPANSION = {"alias", "keywords"}
DRAWS = 10_000
SEED = 20261212
ROUNDS = 5


def frozen_data():
    hashes = json.loads((CASES / "freeze.json").read_text(encoding="utf-8"))

    def load(filename):
        raw = (CASES / filename).read_bytes()
        if sha256(raw).hexdigest() != hashes[filename]:
            raise ValueError(f"Frozen input mismatch: {filename}")
        return json.loads(raw)

    source, terms, questions = (load(f"{name}.json") for name in ("source", "terms", "questions"))
    if len(source) != 76 or len(terms) != len(source) or Counter(row["kind"] for row in questions) != COUNTS:
        raise ValueError("Missing or extra corpus rows")
    for i, q in enumerate(questions):
        if not (isinstance(q["query"], str) and q["query"].strip() and isinstance(q["answer"], str)
                and type(q["id"]) is int
                and (q["id"] == -1 if q["kind"] == "unrelated" else 0 <= q["id"] < len(source))):
            raise ValueError(f"Invalid frozen question at row {i}")
    return source, terms, questions, hashes


def validate_terms(fields, terms):
    """Reject only individually invalid terms. Never rewrite, truncate or tune to a question."""
    validated, rejected = [], []
    counts = {name: Counter(rejected=0) for name in ("aliases", "keywords")}
    for i, item in enumerate(terms):
        cleaned = {}
        for key, totals in counts.items():
            accepted = []
            for j, term in enumerate(item[key]):
                totals["submitted"] += 1
                try:
                    fields.validate(key, [term])
                except ValueError as exc:
                    totals["rejected"] += 1
                    rejected.append({"source_row": i, "field": key, "term_position": j, "reason": str(exc)})
                else:
                    accepted.append(term)
            # A size violation is a fixture failure, not permission to choose a subset.
            cleaned[key] = fields.validate(key, accepted)
            totals["retained"] += len(cleaned[key])
            totals["deduplicated"] += len(accepted) - len(cleaned[key])
        validated.append(cleaned)
    return validated, {"counts": counts, "rejections": rejected}


def fixture(engine, fields, root, source, terms):
    root.mkdir()
    for folder in (*engine.LAYER_DIRS.values(), "user-managed"):
        (root / folder).mkdir()
    index = "# Benchmark\n" + "".join(f"\n## L{i}\n" for i in range(5))
    (root / "MEMORY.md").write_text(index, encoding="utf-8")
    fields.configure(root, terms=True, recall=True)
    store = engine.MemoryStore(root)
    paths = []
    for i, ((layer, title, summary), extras) in enumerate(zip(source, terms)):
        saved = store.upsert_entry(layer, f"case-{i:03d}", title, summary, summary, scope="global", **extras)
        paths.append(saved["path"])
    entries = {v["path"]: v for v in store.collect_entries()}
    if len(entries) != len(source) or set(entries) != set(paths):
        raise ValueError("Expected one visible memory for each source row")
    for path, extras in zip(paths, terms):
        if any(tuple(entries[path].get(k, ())) != v for k, v in extras.items()):
            raise ValueError("Stored metadata does not match validated inputs")
    return store, paths


def percentile(sorted_values, p):
    return sorted_values[math.ceil(p * len(sorted_values)) - 1]


def paired(left, right):
    """Resample differences over questions, never over the five timing repetitions."""
    deltas = [int(b) - int(a) for a, b in zip(left, right)]
    n = len(deltas)
    rng = random.Random(SEED)
    samples = sorted(sum(rng.choices(deltas, k=n)) for _ in range(DRAWS))

    def pp(count):
        return round(100 * count / n, 4)

    return {"n": n, "lexical": sum(left), "expanded": sum(right),
            "lexical_pct": pp(sum(left)), "expanded_pct": pp(sum(right)),
            "gained": deltas.count(1), "lost": deltas.count(-1), "delta_pp": pp(sum(deltas)),
            "paired_ci95_pp": [pp(percentile(samples, p)) for p in (0.025, 0.975)]}


def time_search(store, fields, questions, paths):
    """Alternate AB/BA blocks by round, with identical shuffled query order in each pair."""
    valid = set(paths)
    times = {arm: [] for arm in ARMS}
    ranks = {arm: {} for arm in ARMS}
    round_p95 = {arm: [] for arm in ARMS}
    for trial in range(ROUNDS + 1):
        indices = list(range(len(questions)))
        random.Random(SEED + trial).shuffle(indices)
        for arm in (ARMS if trial % 2 else ARMS[::-1]):
            enabled = arm == "expanded"
            fields.configure(store.root, terms=True, recall=enabled)
            settings = fields.settings(store.root)
            if not settings["terms"] or settings["recall"] is not enabled:
                raise RuntimeError("Failed to change recall settings")
            block = []
            for i in indices:
                query = questions[i]["query"]
                started = perf_counter_ns()
                results = store.search(query, limit=5)
                elapsed = (perf_counter_ns() - started) / 1_000_000
                if trial:
                    block.append(elapsed)
                found = {item["path"] for item in results}
                if len(found) != len(results) or len(found) > 5 or not found <= valid:
                    raise ValueError("Invalid result list")
                signature = []
                for item in results:
                    via = item.get("matched_via") or "lexical"
                    if via in EXPANSION and (not enabled or item.get("suggestion") is not True
                                             or item.get("match") != "fuzzy"):
                        raise ValueError("Expansion result was not a tagged weak suggestion")
                    signature.append((item["path"], via, item.get("match"), item.get("suggestion") is True))
                if ranks[arm].setdefault(i, signature) != signature:
                    raise RuntimeError("Search result changed between repetitions")
            if trial:
                times[arm].extend(block)
                round_p95[arm].append(round(percentile(sorted(block), .95), 4))
    timing = {}
    for arm in ARMS:
        values = sorted(times[arm])
        timing[arm] = {"calls": len(values), "p50_ms": round(percentile(values, .50), 4),
                       "p95_ms": round(percentile(values, .95), 4), "round_p95_ms": round_p95[arm]}
    timing["p95_ratio"] = round(timing["expanded"]["p95_ms"] / timing["lexical"]["p95_ms"], 4)
    return ranks, timing


def summarize(ranks, questions, paths):
    report = {}
    for kind in COUNTS:
        indices = [i for i, q in enumerate(questions) if q["kind"] == kind]
        groups = [[ranks[arm][i] for i in indices] for arm in ARMS]
        targets = [paths[questions[i]["id"]] if kind != "unrelated" else None for i in indices]

        def target_hits(rows, k):
            return [any(result[0] == target for result in row[:k]) for row, target in zip(rows, targets)]

        def new_paths(a, b):
            return {result[0] for result in b} - {result[0] for result in a}

        added = [new_paths(a, b) for a, b in zip(*groups)]
        sources = {arm: Counter(result[1] for row in group for result in row)
                   for arm, group in zip(ARMS, groups)}
        expanded = groups[1]
        expanded_rows = [any(result[1] in EXPANSION for result in row) for row in expanded]
        stats = {"n": len(indices), "all_top5_sources": sources,
                 "queries_with_expansion": sum(expanded_rows),
                 "expanded_despite_full_match": sum(used and any(r[2] == "full" for r in lexical)
                                                    for used, lexical in zip(expanded_rows, groups[0])),
                 "strong_top1_displaced": sum(1 for a, b in zip(*groups)
                                              if a and a[0][2] == "full" and (not b or a[0][0] != b[0][0]))}
        if kind == "positive":
            for k in (1, 5):
                stats[f"hit@{k}"] = paired(*(target_hits(group, k) for group in groups))
            stats["target_top5_sources"] = {
                arm: Counter(result[1] for row, target in zip(group, targets)
                             for result in row if result[0] == target)
                for arm, group in zip(ARMS, groups)
            }
            stats["gained_top5_sources"] = Counter(
                result[1] for row, target, new in zip(expanded, targets, added)
                for result in row if result[0] == target and target in new)
            stats["non_target_added_refs"] = sum(len(new - {target}) for target, new in zip(targets, added))
        else:
            # Any result on an unanswerable question is a conservative risk proxy.
            # A related entry in "missing" may still provide legitimate context.
            stats["any_result"] = paired(*([bool(row) for row in group] for group in groups))
            stats["any_full_match"] = paired(*([any(r[2] == "full" for r in row) for row in group]
                                              for group in groups))
            stats["queries_with_added_refs"] = sum(bool(new) for new in added)
            stats["added_refs"] = sum(map(len, added))
            stats["added_sources"] = Counter(result[1] for row, new in zip(expanded, added)
                                             for result in row if result[0] in new)
            if kind == "missing":
                stats["same_topic_added_refs"] = sum(target in new for target, new in zip(targets, added))
        report[kind] = stats
    return report


def run(source):
    sys.path.insert(0, str(source / "scripts"))
    import entry_fields
    import unimem_engine as engine

    memories, raw_terms, questions, hashes = frozen_data()
    terms, validation = validate_terms(entry_fields, raw_terms)
    store, paths = fixture(engine, entry_fields, Path(os.environ["UNIFIED_MEMORY_ROOT"]), memories, terms)
    ranks, timing = time_search(store, entry_fields, questions, paths)
    return {"corpus_sha256": hashes, "engine_sha256": sha256(Path(engine.__file__).read_bytes()).hexdigest(),
            "protocol": {"visible_entries": len(paths), "questions": COUNTS, "rounds": ROUNDS,
                         "seed": SEED, "bootstrap_draws": DRAWS, "ranker": engine.search_ranker(None),
                         "latency": "Warm MemoryStore.search only. Alternating paired blocks after one warm-up.",
                         "unit": "One query, paired by row. Deltas and CIs in percentage points.",
                         "negative_proxy": "Retrieval-only risk includes related context on unanswerable queries."},
            "validation": validation, "scores": summarize(ranks, questions, paths),
            "timing": timing}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=HERE.parent)
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    source = args.source.resolve()
    if not (source / "scripts" / "entry_fields.py").is_file():
        parser.error("Pass a UniMem checkout with metadata support via --source.")
    if args.worker:
        if os.environ.get("UNIMEM_SYNTHETIC_WORKER") != "aliases":
            parser.error("Use the public benchmark entry point.")
        print(json.dumps(run(source), ensure_ascii=False, indent=2))
        return
    with tempfile.TemporaryDirectory(prefix="umem-alias-bench-") as tmp:
        root = Path(tmp)
        env = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "WINDIR") if key in os.environ}
        env.update(HOME=tmp, USERPROFILE=tmp, APPDATA=tmp, LOCALAPPDATA=tmp,
                   TMPDIR=tmp, TEMP=tmp, TMP=tmp, XDG_CONFIG_HOME=tmp, XDG_DATA_HOME=tmp, XDG_STATE_HOME=tmp,
                   UNIFIED_MEMORY_ROOT=str(root / "library"), UNIFIED_MEMORY_STATE_DIR=str(root / "state"),
                   UNIFIED_MEMORY_ENV_ID="bench-only", UNIMEM_SYNTHETIC_WORKER="aliases",
                   GIT_CONFIG_NOSYSTEM="1", PYTHONHASHSEED="0", PYTHONUTF8="1", PYTHONNOUSERSITE="1")
        cmd = [sys.executable, "-B", "-s", str(Path(__file__).resolve()), "--source", str(source), "--worker"]
        return subprocess.run(cmd, env=env, cwd=root).returncode


if __name__ == "__main__":
    raise SystemExit(main())
