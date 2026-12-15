"""Optional repeatable local scan workloads. Only fictional, generated Codex-shaped data."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import argparse
import json
import os
from pathlib import Path
import statistics
import sys
import tempfile
import time

import session_fixtures as fixture

# shape, file count, target KiB of filler per file, one matching workspace in N, expected partial.
SCENARIOS = [
    ("tool", 384, 320, 4, False),
    ("assistant", 96, 128, 1, False),
    ("user", 96, 128, 1, False),
    ("both", 96, 128, 1, False),
    ("common", 32, 128, 1, False),
    ("one-long", 1, 4096, 1, False),
    ("moved", 32, 128, 1, False),
    ("file-cap", 720, 64, 2, True),
    ("byte-cap", 96, 2048, 1, True),
]
START = datetime(2026, 6, 11, tzinfo=timezone.utc)


def encode(row):
    return json.dumps(row, ensure_ascii=False).encode() + b"\n"


def filler(shape, kib):
    if shape in ("tool", "file-cap", "byte-cap"):
        line = encode(dict(type="response_item", payload=dict(type="function_call_output", output="禁用" + "X" * 65400)))
        return line * max(1, (kib * 1024) // len(line))
    roles = ("assistant", "user") if shape == "both" else ("assistant" if shape == "assistant" else "user",)
    body = "项目笔记在工作区里，稍后再来检查。这里保留一段虚构的文字，演示一般对话中的检索情况。" * 5
    if shape in ("common", "one-long", "moved"):
        body = "海报终稿 " + body
    data = bytearray()
    for i in range(10000):
        data.extend(encode(fixture.codex(roles[i % len(roles)], body, (START + timedelta(seconds=i)).isoformat())))
        if len(data) >= kib * 1024:
            break
    return bytes(data)


def measure(home, repeats, shape, count, kib, stride, partial):
    import session_access
    import session_recall
    project, other = home / "paper", home / "paperwork"
    project.mkdir()
    other.mkdir()
    session_access.change(str(project), ["codex"], home=home)
    bg = filler(shape, kib)
    written = 0
    for index in range(count):
        sibling = index % stride != 0
        path = fixture.seed(home, other if sibling else project, "codex", f"{index:04d}", [])
        # "moved" has the most recent turns in the oldest files.
        stamp = (START + timedelta(days=1, seconds=index)).isoformat()
        text = f"海报终稿 {index} " + ("禁用" if sibling else "定在周五。")
        with path.open("ab") as stream:
            stream.write(bg)
            stream.write(encode(fixture.codex("user", text, stamp)))
            stream.write(encode(fixture.codex("user", "海报终稿 password=omitted", stamp)))
        modified = 1700000000 + (-index if shape == "moved" else index)
        os.utime(path, (modified, modified))
        written += path.stat().st_size
    search_ms, read_ms, signatures, errors = [], [], [], set()
    role = "all" if shape == "both" else "user"
    expected = [f"海报终稿 {i} 定在周五。" for i in reversed(range(0, count, stride))][:5]
    if shape == "one-long":
        expected += ["海报终稿 "] * 4
    for _ in range(repeats):
        start = time.perf_counter()
        result = session_recall.search(str(project), "海报终稿", home=home, limit=5, role=role)
        search_ms.append(round((time.perf_counter() - start) * 1000, 2))
        if result["partial"] != partial:
            errors.add("partial")
        hits = result["hits"]
        snippets = [h["snippet"] for h in hits]
        ranked = (snippets == expected if shape != "one-long"
                  else all(text.startswith(prefix) for text, prefix in zip(snippets, expected)))
        if len(hits) != 5 or not result["has_more"] or not ranked:
            errors.add("coverage")
        if not hits:
            continue
        start = time.perf_counter()
        data = session_recall.read(str(project), hits[0]["ref"], home=home, follow_up=True)
        read_ms.append(round((time.perf_counter() - start) * 1000, 2))
        if data["later_user"] or any(h["later_user"] != (shape == "one-long" and i > 0) for i, h in enumerate(hits)):
            errors.add("unsafe_later_turn")
        texts = [m["text"] for m in data["messages"]]
        if snippets[0] not in texts or any("禁用" in x or "password" in x for x in snippets + texts):
            errors.add("evidence")
        signatures.append(sha256(json.dumps([snippets, texts]).encode()).hexdigest())
    if len(set(signatures)) != 1:
        errors.add("unstable")
    return dict(shape=shape, mib=round(written / 2**20, 2), files=count, role=role,
                expect_partial=partial, errors=sorted(errors), signatures=signatures,
                search_ms=search_ms, read_ms=read_ms)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output", type=Path, default=Path("dist/session-load"))
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--scenario", action="append", choices=[s[0] for s in SCENARIOS])
    args = parser.parse_args()
    if not 1 <= args.repeats <= 20:
        parser.error("--repeats must be 1–20")
    source, out = args.source.resolve(), args.output.resolve()
    if not (source / "scripts/session_recall.py").is_file():
        parser.error("--source must provide scripts/session_recall.py")
    out.mkdir(parents=True, exist_ok=True)
    target = out / "results.json"
    target.write_text('{"passed":false,"error":"incomplete"}\n')
    sys.path.insert(0, str(source / "scripts"))
    rows = []
    for spec in SCENARIOS:
        if args.scenario and spec[0] not in args.scenario:
            continue
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            os.environ.update(HOME=str(home), USERPROFILE=str(home), UNIFIED_MEMORY_ENV_ID="session-load-test",
                              UNIFIED_MEMORY_ROOT=str(home / "memory"), UNIFIED_MEMORY_DISABLE_APP_FALLBACK="1")
            row = measure(home, args.repeats, *spec)
            rows.append(row)
            read = statistics.median(row["read_ms"]) if row["read_ms"] else 0
            print(f"{row['shape']:10} {row['mib']:7} MiB   median search {statistics.median(row['search_ms']):8.2f} ms"
                  f"   read {read:7.2f} ms   {row['errors'] or 'ok'}", flush=True)
    passed = not any(row["errors"] for row in rows)
    report = dict(passed=passed, python=sys.version.split()[0], repeats=args.repeats, rows=rows)
    target.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
