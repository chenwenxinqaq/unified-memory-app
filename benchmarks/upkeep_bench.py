"""Benchmark in-process upkeep summaries and selected diffs on synthetic libraries."""
import argparse
from datetime import datetime
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from time import perf_counter
from unittest.mock import patch


def fixture(engine, root, size):
    """One duplicate per 100 entries, common vocabulary, distinct topic terms."""
    root.mkdir()
    for folder in (*engine.LAYER_DIRS.values(), "user-managed"):
        (root / folder).mkdir()
    stamp = datetime.now().astimezone().isoformat()
    index = ["# Benchmark", "", "## L0", "", "## L1"]
    for i in range(size):
        slug = f"guide-{i:05d}"
        topic = i - 1 if i % 100 == 1 else i
        title = f"部署手册 service{topic} region{topic}"
        desc = f"版本核对 pipeline{topic} runner{topic} checklist{topic} component{topic} build{topic}"
        body = f"# {title}\n\n{desc}\n\n" + f"- 服务 {i} 在测试环境完成验证。\n" * 8
        content = engine.format_topic_markdown(slug, desc, "reference", stamp, stamp, body, title=title,
                                               verified_at=stamp[:10])
        path = f"methods/{slug}.md"
        (root / path).write_text(content, encoding="utf-8")
        index.append(engine.index_line(title, path, desc))
    (root / "MEMORY.md").write_text("\n".join(index + ["", "## L2", "", "## L3", "", "## L4", ""]),
                                    encoding="utf-8")
    return engine.MemoryStore(root)


def measure(size, source):
    with tempfile.TemporaryDirectory(prefix="umem-upkeep-") as tmp:
        for name in list(os.environ):
            if name.startswith("UNIFIED_MEMORY_"):
                del os.environ[name]
        root = Path(tmp) / "library"
        os.environ.update(HOME=tmp, UNIFIED_MEMORY_ROOT=str(root), UNIFIED_MEMORY_STATE_DIR=str(Path(tmp) / "state"),
                          UNIFIED_MEMORY_ENV_ID="synthetic-benchmark")
        sys.path.insert(0, str(source / "scripts"))
        import unimem_engine as engine
        import upkeep
        store = fixture(engine, root, size)
        calls = 0
        real = upkeep.memory_lint.find_duplicate_pairs

        def instrument(*args, **kwargs):
            nonlocal calls
            calls += 1
            return real(*args, **kwargs)

        def timed(operation):
            start = perf_counter()
            value = operation()
            return value, round((perf_counter() - start) * 1000, 3)

        def summaries():
            return upkeep.suggestion_summaries(store, audit_home=tmp)

        with patch.object(upkeep.memory_lint, "find_duplicate_pairs", instrument):
            rows, cold = timed(summaries)
            assert len(rows) == sum(i % 100 == 1 for i in range(size))
            assert all(row["kind"] == "merge_duplicate" and "diff" not in row for row in rows)
            assert calls == 1
            timings = [timed(summaries)[1] for _ in range(10)]
            rescans = calls - 1
            assert rescans == 0
            index = store.index_path
            index.write_text(index.read_text(encoding="utf-8") + "\n", encoding="utf-8")
            refreshed, refresh = timed(summaries)
            assert calls == 2 and refreshed == rows
            detail, selected = timed(lambda: upkeep.suggestion_detail(store, rows[0]["id"], audit_home=tmp))
            assert detail["diff"] and detail["fingerprint"] == rows[0]["fingerprint"]
        try:
            import resource
            rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            peak = round(rss / (1024**2 if sys.platform == "darwin" else 1024), 2)
        except ImportError:
            peak = None
        return dict(entries=size, suggestions=len(rows), cold_ms=cold, warm_summary_p95_ms=sorted(timings)[
            math.ceil(0.95 * len(timings)) - 1], additional_scans_for_10_hits=rescans,
            index_refresh_ms=refresh, selected_diff_ms=selected, peak_process_rss_mib=peak)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path(__file__).resolve().parent.parent)
    parser.add_argument("--sizes", nargs="+", type=int, default=[100, 1000, 5000])
    parser.add_argument("--child", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.child:
        print(json.dumps(measure(args.child, args.source.resolve())))
        return
    if not (args.source / "scripts/upkeep.py").is_file() or min(args.sizes) < 2:
        parser.error("Provide a UniMem source root and sizes of at least two entries.")
    rows = [json.loads(subprocess.check_output(
        [sys.executable, "-B", __file__, "--source", str(args.source), "--child", str(size)], text=True,
    )) for size in args.sizes]
    print(json.dumps({"metric": "upkeep summaries only (excludes UI, search, and network)", "results": rows}, indent=2))


if __name__ == "__main__":
    main()
