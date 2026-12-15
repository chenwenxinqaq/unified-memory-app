"""Offline, case-by-case release gates for curated memory and project transcript evidence."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile

import quality_cases as suite

HERE = Path(__file__).resolve().parent
BASELINE = HERE / "quality_v1.json"
SCHEMA = 1
# A lost answer must not be hidden by an unrelated improvement. Missing negative
# evidence ("") is distinct from a previously surfaced, explicitly weak lead.
LANES = ("memory", "sessions")
REQUIRED_CHECKS = ("default_off", "separate_mcp_permission", "no_caller_path", "unauthorized_source",
                   "no_sibling_grant", "positive_and_no_leak", "no_secret_in_context", "signed_ref",
                   "revoked", "no_replay", "deleted")


def serialize(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def write_json(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def write_snapshot(path, data):
    # Keep the reviewed fixture diff to a single line per changed question.
    data = dict(data)
    cases = data.pop("cases")
    lines = [json.dumps(data, ensure_ascii=False, indent=2).removesuffix("\n}") + ',', '  "cases": {']
    for i, (lane, rows) in enumerate(cases.items()):
        if i:
            lines[-1] += ","
        lines.append('    "' + lane + '": {')
        lines.append(",\n".join("      " + serialize(k) + ": " + serialize(v) for k, v in rows.items()))
        lines.append("    }")
    path.write_text("\n".join(lines + ["  }", "}", ""]), encoding="utf-8")


def percentile(values, q):
    values = sorted(values)
    return values[math.ceil(len(values) * q) - 1] if values else 0


def check_inputs(sessions):
    raw = [{k: v for k, v in row.items() if k != "results"} for row in sessions]
    return sha256(serialize(raw).encode()).hexdigest()


def snapshot(results):
    """A separate candidate for human comparison. Running never updates the tracked baseline."""
    data = dict(schema=SCHEMA, version=results["version"], inputs=suite.input_digests(), cases={})
    if "memory" in results:
        data["cases"]["memory"] = {
            row["id"]: [row["rank"], len(row["top"]), int(row["weak"])] for row in results["memory"]}
    if "sessions" in results:
        data["inputs"]["questions"] = check_inputs(results["sessions"])
        data["cases"]["sessions"] = {
            row["id"]: [[int(row["results"][key]["complete"]), int(row["results"][key]["candidates"]),
                         [i for i, value in enumerate(row["expected"]) if value in row["results"][key]["found"]]]
                        for key in suite.TRACKS] for row in results["sessions"]}
        data["token_p95"] = {key: percentile([r["results"][key]["tokens"] for r in results["sessions"]], .95)
                             for key in suite.TRACKS}
    return data


def compare(results, baseline):
    current = snapshot(results)
    regressions, gains = [], []

    def add(case, reason, expected, actual, *, better=False):
        (gains if better else regressions).append(dict(id=case, reason=reason, expected=expected, actual=actual))

    if baseline.get("schema") != SCHEMA:
        add("baseline", "基线格式不兼容", SCHEMA, baseline.get("schema"))
        return regressions, gains
    if "sessions" in results:
        for key in REQUIRED_CHECKS:
            if results.get("isolation", {}).get(key) is not True:
                add("safety/" + key, "隔离或隐私检查失败", True, False)
    for name, value in current["inputs"].items():
        if ("sessions" not in results and name == "session_cases") or (
                "memory" not in results and name in suite.DATASETS):
            continue
        prior = baseline.get("inputs", {}).get(name)
        if prior != value:
            add(name, "冻结题目或输入哈希变化，需单独复核", prior, value)
    for lane, rows in current["cases"].items():
        old = baseline.get("cases", {}).get(lane, {})
        if not rows or len(rows) != len(results[lane]):
            add(lane, "题集为空或存在重复 ID", len(results[lane]), len(rows))
        for cid in sorted(set(old) ^ set(rows)):
            add(cid, "用例清单变化", cid in old, cid in rows)
        for row in results[lane]:
            cid = row["id"]
            if lane == "sessions":
                for method, run in row["results"].items():
                    for error in run["errors"]:
                        add(cid + "/" + method, "硬性检查失败", "通过", error)
            if cid not in old:
                continue
            if lane == "memory":
                rank, n, weak = rows[cid]
                was, count, previous_weak = old[cid]
                if row["expected"] is not None:
                    if (rank or 6) != (was or 6):
                        add(cid, "指定证据名次", was or "未命中", rank or "未命中",
                            better=(rank or 6) < (was or 6))
                    if rank and was and weak != previous_weak:
                        add(cid, "证据是否降为弱提示", bool(previous_weak), bool(weak), better=not weak)
                else:
                    if n != count:
                        add(cid, "无答案题的候选数", count, n, better=n < count)
                    if n and count and weak != previous_weak:
                        add(cid, "无答案题的候选是否仅为弱提示", bool(previous_weak), bool(weak), better=bool(weak))
            else:
                for j, method in enumerate(suite.TRACKS):
                    detail = cid + "/" + method
                    complete, candidate, found = rows[cid][j]
                    prior, returned, saved = old[cid][j]
                    if row["expected"]:
                        if complete != prior or found != saved:
                            add(detail, "已找到的证据序号", saved, found,
                                better=complete >= prior and set(saved).issubset(found))
                    elif candidate != returned:
                        add(detail, "无答案题仍有候选", bool(returned), bool(candidate), better=not candidate)
    for method, tokens in current.get("token_p95", {}).items():
        prior = baseline.get("token_p95", {}).get(method, 0)
        # Both conditions must be exceeded. Small formatting changes should not block a PR.
        if tokens > max(prior + 40, prior * 1.15):
            add(method, "返回量 p95 估算 token 增长超过预算", prior, tokens)
    return regressions, gains


def compare_both(results, baseline, previous=None):
    """Protect both a fixed floor and any progress since it was frozen."""
    failures, gains = compare(results, baseline)
    if previous is None:
        return failures, gains
    # Older releases may only support the curated-memory lane. Omitted
    # lanes still run under the frozen baseline for the candidate.
    subset = {k: v for k, v in results.items() if k not in LANES or k in previous["cases"]}
    extra, better = compare(subset, previous)
    for current, additions in ((failures, extra), (gains, better)):
        known = {serialize(row) for row in current}
        current.extend({**row, "reason": "相对上版 · " + row["reason"]} for row in additions
                       if serialize(row) not in known)
    return failures, gains


def previous_snapshot(source, lanes, baseline):
    """Load the other implementation in a fresh process with the same harness and fixtures."""
    if not (source / "mcp/server.py").is_file() or not (source / "VERSION").is_file():
        raise ValueError("--against must point to a trusted Unified Memory source tree")
    supported = list(lanes)
    if "sessions" in supported and not (source / "scripts/session_recall.py").is_file():
        supported.remove("sessions")
    if not supported:
        raise ValueError("The comparison source predates session tools. Run --suite all or memory.")
    with tempfile.TemporaryDirectory(prefix="unimem-reference-") as tmp:
        command = [sys.executable, "-B", str(Path(__file__).resolve()), "--source", str(source),
                   "--suite", supported[0] if len(supported) == 1 else "all",
                   "--baseline", str(baseline), "--output", tmp]
        # A baseline failure on the *previous* version should not prevent testing a fix.
        result = subprocess.run(command, stdout=subprocess.DEVNULL, timeout=600)
        path = Path(tmp) / "candidate.json"
        if result.returncode not in (0, 1) or not path.is_file() or not (Path(tmp) / "index.html").is_file():
            raise RuntimeError("Previous-source measurement failed. No comparison was accepted.")
        prior = json.loads(path.read_bytes())
        if set(prior.get("cases", {})) != set(supported) or not all(prior["cases"].values()):
            raise RuntimeError("Incomplete comparison data")
        return prior


def summary(results):
    stats = {}
    if "memory" in results:
        rows = results["memory"]
        pos = [r for r in rows if r["expected"]]
        neg = [r for r in rows if not r["expected"]]
        stats["memory"] = dict(positive=len(pos), negative=len(neg), hit1=sum(r["rank"] == 1 for r in pos),
                               hit5=sum(bool(r["rank"]) for r in pos), noise=sum(bool(r["top"]) for r in neg),
                               weak=sum(r["weak"] for r in pos), p95_ms=percentile([r["ms"] for r in rows], .95))
    if "sessions" in results:
        stats["sessions"] = {}
        for group in ("all", "development", "holdout", "challenge", "stable", "detail", "reply",
                      "revision", "asof", "joint", "missing", *suite.DOMAINS):
            rows = [r for r in results["sessions"] if group in ("all", r["split"], r["kind"], r["client"])]
            if not rows:
                continue
            stats["sessions"][group] = {}
            for name in suite.TRACKS:
                runs = [r["results"][name] for r in rows]
                pos = [r["results"][name] for r in rows if r["expected"]]
                neg = [r["results"][name] for r in rows if not r["expected"]]
                durations = [r["ms"] for r in runs]
                tokens = [r["tokens"] for r in runs]
                stats["sessions"][group][name] = dict(
                    positive=len(pos), negative=len(neg), complete=sum(r["complete"] for r in pos),
                    noise=sum(r["candidates"] for r in neg), p50_ms=percentile(durations, .5),
                    p95_ms=percentile(durations, .95), token_p50=percentile(tokens, .5),
                    token_p95=percentile(tokens, .95), calls=sum(len(r["calls"]) for r in runs))
    return stats


def markdown(results):
    stats, changes, gains = results["summary"], results["regressions"], results["gains"]
    state = "需要复核" if changes else "通过"
    lines = [f"# UniMem 质量回归 · {state}", "",
             f"受测版本 {results['version']} · 基线 {results['baseline']} · {len(changes)} 项退化或异常 · {len(gains)} 项改善",
             "", "所有材料均为离线合成数据。度量检索及返回内容，未运行模型。"]
    for heading, events in (("退化与异常", changes), ("改善", gains)):
        if events:
            lines += ["", f"## {heading}", "", "| 用例 | 项目 | 基线 | 当前 |", "|---|---|---|---|"]
            lines.extend(f"| {item['id']} | {item['reason']} | {item['expected']} | {item['actual']} |"
                         for item in events[:80])
    if "memory" in stats:
        m = stats["memory"]
        lines += ["", "## 已整理的记忆", "", f"首位命中 {m['hit1']}/{m['positive']}，前五命中 {m['hit5']}/{m['positive']}"
                  f"（其中弱提示 {m['weak']}）。无答案仍有候选 {m['noise']}/{m['negative']}。"
                  f"检索 p95 为 {m['p95_ms']} 毫秒。"]
    if "sessions" in stats:
        passed = sum(results["isolation"].get(k) is True for k in REQUIRED_CHECKS)
        lines += ["", "## 会话证据对照", "", f"独立隐私与范围检查通过 {passed}/{len(REQUIRED_CHECKS)}。", "", "| 路径 | 证据齐全 ↑ | 无答案仍有候选 ↓ | 返回 token p50 / p95 | 毫秒 p50 / p95 | 调用数 |",
                  "|---|---:|---:|---:|---:|---:|"]
        for key, v in stats["sessions"]["all"].items():
            lines.append(f"| {suite.LABELS[key]} | {v['complete']}/{v['positive']} | {v['noise']}/{v['negative']} | "
                         f"{v['token_p50']} / {v['token_p95']} | {v['p50_ms']} / {v['p95_ms']} | {v['calls']} |")
        lines += ["", "### 各组找到全部证据的题数", "", "| 组别 | 只查记忆 | 只查原话 | 按需查证 |", "|---|---:|---:|---:|"]
        for group, row in stats["sessions"].items():
            if row["combined"]["positive"]:
                cells = [f"{row[k]['complete']}/{row[k]['positive']}" for k in suite.TRACKS]
                lines.append("| " + " | ".join([group, *cells]) + " |")
        lines += ["", "### 按需查证仍缺证据的题", ""]
        for row in results["sessions"]:
            actual = row["results"]["combined"]
            if row["expected"] and not actual["complete"]:
                missing = [e for e in row["expected"] if e not in actual["found"]]
                lines.append(f"- {row['id']}　{row['question']}　检索词 `{row['query']}`　未找到 {'、'.join(missing)}")
        lines += ["", "同一题会计入场景、分组和来源。原话与记忆的查询词、是否需要追溯均预先给定。"
                  "命中由实际返回的片段是否覆盖指定事实决定，不代表回答正确。时间为进程内观测值，"
                  "不含模型和网络。token 为本地工具返回体估算，不能用来推断账单。"]
    lines += ["", "逐题的预期证据、实际候选、返回片段和异常见 `results.json`。"
              "单次运行只生成候选快照，不会修改受版本控制的基线。", ""]
    return "\n".join(lines)


def html(results):
    template = (HERE / "quality_view.html").read_text(encoding="utf-8")
    return template.replace("DATA_JSON", serialize(results).replace("<", r"\u003c"))


def run(source, lanes):
    with tempfile.TemporaryDirectory(prefix="unimem-quality-") as tmp:
        home = Path(tmp).resolve()
        os.environ.update(HOME=str(home), UNIFIED_MEMORY_ENV_ID="quality",
                          UNIFIED_MEMORY_CONFIG_DIR=str(home / "config"), UNIFIED_MEMORY_STATE_DIR=str(home / "state"),
                          UNIFIED_MEMORY_ROOT=str(home / "unused"), UNIFIED_MEMORY_DISABLE_APP_FALLBACK="1",
                          UNIFIED_MEMORY_ORIGIN="client", PYTHONDONTWRITEBYTECODE="1")
        for key in ("UNIFIED_MEMORY_SEARCH_RANKER", "UNIFIED_MEMORY_EXPERIMENTAL_RECALL",
                    "UNIFIED_MEMORY_ZSTD_NODE", "UNIFIED_MEMORY_CLIENT"):
            os.environ.pop(key, None)
        sys.path.insert(0, str(source / "mcp"))
        import server
        results = dict(schema=SCHEMA, version=(source / "VERSION").read_text().strip(), python=platform.python_version())
        if "memory" in lanes:
            results["memory"] = suite.memory_cases(server, home)
        if "sessions" in lanes:
            results["sessions"] = suite.session_cases(server, home)
            results["isolation"] = suite.isolation_checks(server, home)
        return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=HERE.parent, help="Trusted source tree to execute.")
    parser.add_argument("--against", type=Path, help="Also guard gains over a previous trusted source tree.")
    parser.add_argument("--suite", choices=("all", *LANES), default="all")
    parser.add_argument("--baseline", type=Path, default=BASELINE, help="Read-only reference snapshot.")
    parser.add_argument("--output", type=Path, default=HERE.parent / "dist" / "quality")
    args = parser.parse_args()
    output = args.output.resolve()
    if any((output / f).resolve() in (args.baseline.resolve(), BASELINE.resolve())
           for f in ("results.json", "candidate.json", "REPORT.md", "index.html")):
        parser.error("Output must not replace a baseline.")
    baseline = json.loads(args.baseline.read_text(encoding="utf-8"))
    lanes = LANES if args.suite == "all" else (args.suite,)
    output.mkdir(parents=True, exist_ok=True)
    # A failed invocation must never leave an earlier success displayed as the current result.
    (output / "REPORT.md").write_text("# 评测尚未完成，不能判定通过。\n", encoding="utf-8")
    (output / "index.html").write_text('<meta charset="utf-8"><h1>评测尚未完成，不能判定通过。</h1>', encoding="utf-8")
    for filename in ("candidate.json", "results.json"):
        write_json(output / filename, {"status": "incomplete"})
    previous = previous_snapshot(args.against.resolve(), lanes, args.baseline.resolve()) if args.against else None
    results = run(args.source.resolve(), lanes)
    results["baseline"] = baseline["version"]
    if previous:
        count = sum(map(len, previous["cases"].values()))
        results["previous"] = previous
        results["baseline"] += f" · 上版 {previous['version']}（{count} 题）"
    results["summary"] = summary(results)
    results["regressions"], results["gains"] = compare_both(results, baseline, previous)
    report = markdown(results)
    write_json(output / "results.json", results)
    write_snapshot(output / "candidate.json", snapshot(results))
    (output / "REPORT.md").write_text(report, encoding="utf-8")
    (output / "index.html").write_text(html(results), encoding="utf-8")
    print(report)
    print(output / "REPORT.md")
    if results["regressions"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
