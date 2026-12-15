"""Independent speed and ranking controls for all-project evidence. Synthetic HOME only."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import date, timedelta
import json
import math
import os
from pathlib import Path
import statistics
import sys
import tempfile
import time
from unittest.mock import patch

import session_fixtures as fixture

ROOT = Path(__file__).resolve().parents[1]
TOPICS = ("云杉", "银杏", "墨竹", "乌桕", "水杉", "海棠", "芦苇", "桔梗", "山茶", "白桦", "秋枫", "北松")
FIRST = date(2026, 5, 12)


def p95(values):
    return sorted(values)[math.ceil(.95 * len(values)) - 1]


def dump(data):
    return json.dumps(data, separators=(",", ":"), ensure_ascii=False)


def make_cases(home, clients):
    """Freeze inputs before either ranker runs. No text from real clients is used."""
    cases = []
    for n, topic in enumerate(TOPICS):
        client, second = clients[n % 4], clients[(n+1) % 4]
        code = f"Q{217+n}"
        project = f"原始设计{n:02}"
        initial, correction = f"批次{100+n}", f"批次{200+n}"
        day, later, newest = ((FIRST + timedelta(days=n+i)).isoformat() for i in (0, 2, 5))
        turns = [("user", f"{topic} {code} 的首批选哪一个？", day),
                 ("assistant", f"试印比较过了，{topic} {code} 采用{initial}。", day),
                 ("user", "那封面保持现状。", day),
                 ("assistant", "行，先检查目录。", day),
                 ("user", "装订方式呢？", day),
                 ("assistant", "继续用线装。", day),
                 ("user", f"更正，交付给{correction}。", later)]
        fixture.seed(home, home/project, client, f"main{n}", turns)
        # A recent pasted recap, a live question, an identifier sharing a prefix
        # and an excluded copy should not displace the two-speaker decision.
        fixture.seed(home, home/"手册", second, f"paste{n}",
                     [("user", f"{code} {topic} 的周报索引。{topic} {code} 还需复查。" + "摘要" * 480, newest)])
        fixture.seed(home, home/"问题", client, f"echo{n}", [("user", f"{topic} {code} 最后怎么定的？", newest)])
        fixture.seed(home, home/"一字之差", client, f"prefix{n}", [("assistant", f"{topic} {code}0 与此无关。", newest)])
        fixture.seed(home, home/"忽略"/"子目录", second, f"excluded{n}", [("user", f"不得召回 {code}", newest)])
        fixture.seed(home, home/"另一本手册", second, f"single{n}",
                     [("assistant", f"{code} 的字体是仿宋。", newest)])
        cases.extend([
            (f"correction-{n}", {"query": code}, project, [initial, correction], []),
            (f"short-{n}", {"query": topic}, project, [initial, correction], []),
            (f"date-{n}", {"query": code, "until": day}, project, [initial], [correction]),
            (f"source-{n}", {"query": f"{topic} {code}", "source": client}, project, [initial], []),
            (f"single-{n}", {"query": f"{code} 字体", "role": "assistant"}, "另一本手册", ["仿宋"], []),
            (f"absent-{n}", {"query": f"{code} 发票"}, None, [], []),
            (f"boundary-{n}", {"query": code + "0"}, "一字之差", ["与此无关"], []),
            (f"excluded-{n}", {"query": f"{code} 不得召回"}, None, [], []),
        ])
    return cases


@contextmanager
def linear_candidates():
    """Replace only candidate discovery. Identical exact matcher, filters, selection and ranking."""
    import session_index as index
    from session_sources import Scan

    def lookup(grant, home, *, source="", **kwargs):
        scan = Scan(grant, home)
        files = scan.files((source,) if source else grant.sources)
        return [(item, None, {}, False) for item in files], {}, scan.warnings
    with patch.object(index, "lookup", lookup), patch.object(index, "verify", lambda scan, pair: scan.messages(pair[0])):
        yield


@contextmanager
def literal_order(query):
    """Replace only the final ordering, leaving indexed candidates and representative turns fixed."""
    import session_recall as recall
    terms = recall._normalize(query).split()

    def rank(groups, limit):
        def score(hit):
            text = recall._normalize(hit["snippet"])
            return sum(text.count(term) for term in terms), hit["timestamp"], hit["ref"]
        return sorted((hit for _, hit in groups), key=score, reverse=True)[:limit]
    with patch.object(recall, "_diversify", rank):
        yield


def exercise(home, args, read=True):
    import session_recall as recall
    import audit_log
    result = recall.call("search", str(home/"unrelated"), args, mcp=True, home=home)
    if result["partial"]:
        raise AssertionError("unexpected partial result")
    data, costs = [], [audit_log.estimate_tokens(dump(result))]
    for hit in result["hits"][:1 if read else 0]:
        context = recall.call("read", str(home/"unrelated"), {"ref": hit["ref"], "follow_up": True}, mcp=True, home=home)
        if context["partial"] or context["project_id"] != hit["project_id"]:
            raise AssertionError("unverifiable context")
        data.append(context)
        costs.append(audit_log.estimate_tokens(dump(context)))
    return result["hits"], dump(data), sum(costs)


def quality(home):
    import session_access as access
    import session_index as index
    cases = make_cases(home, list(access.SOURCES))
    access.change_all(tuple(access.SOURCES), allow_mcp=True, excluded=[str(home/"忽略")], home=home)
    coverage = index.refresh(home)
    if coverage["partial"]:
        raise AssertionError("incomplete evaluation fixture")
    rows, errors = [], []
    for name, args, expected, required, forbidden in cases:
        with literal_order(args["query"]):
            plain = exercise(home, args)
        ranked = exercise(home, args)
        row = {"id": name, "answerable": expected is not None}
        if {h["ref"] for h in plain[0]} != {h["ref"] for h in ranked[0]}:
            errors.append(name + ": candidate pool changed")
        for label, (hits, context, cost) in (("literal", plain), ("ranked", ranked)):
            leaked = any(s in context + dump(hits) for s in ["不得召回", *forbidden])
            correct = bool(hits and hits[0]["project"] == expected and all(t in context for t in required))
            if expected is None:
                correct = not hits
            row[label] = {"correct": correct, "tokens": cost, "hits": len(hits)}
            if leaked or cost > 2200:
                errors.append(f"{name}: {label} privacy or size")
        if not row["ranked"]["correct"]:
            errors.append(name + ": evidence or abstention")
        rows.append(row)
    summary = {}
    for lane in ("literal", "ranked"):
        gold = [r[lane] for r in rows if r["answerable"]]
        negatives = [r[lane] for r in rows if not r["answerable"]]
        summary[lane] = {"correct_top1_evidence": sum(r["correct"] for r in gold), "answerable": len(gold),
                         "negative_hits": sum(bool(r["hits"]) for r in negatives), "negatives": len(negatives),
                         "tokens_p95": p95([r[lane]["tokens"] for r in rows])}
    if summary["ranked"]["tokens_p95"] > 1100:
        errors.append("token regression: ranked p95 exceeds the frozen allowance")
    return {"summary": summary, "cases": rows, "errors": errors}


def adversarial(home):
    """A strong two-speaker hit can be stale, and a relevant candidate need not answer the question."""
    import session_access as access
    import session_index as index
    import session_recall as recall
    clients = list(access.SOURCES)
    for n, topic in enumerate(TOPICS):
        key = f"B{78+n}"
        fixture.seed(home, home/"设计", clients[n%4], f"dialogue{n}", [
            ("user", f"{topic} {key} 是否通过？"), ("assistant", f"{key} 通过第一轮，计划六月交付。")])
        for copy in range(5):
            fixture.seed(home, home/"周报", clients[(n+copy)%4], f"copies{n}-{copy}", [
                ("assistant", f"{key} {topic} 摘录第{copy}版。", "2026-06-29")])
        fixture.seed(home, home/"验收", clients[(n+2)%4], f"correction{n}", [
            ("user", f"更正 {key}，交期改到七月。", "2026-06-18")])
    access.change_all(clients, allow_mcp=True, home=home)
    if index.refresh(home)["partial"]:
        raise AssertionError("incomplete stress fixture")
    rows, errors = [], []
    for n, topic in enumerate(TOPICS):
        key = f"B{78+n}"
        def search(query):
            result = recall.call("search", str(home/"unknown"), {"query": query}, mcp=True, home=home)
            if result["partial"]:
                raise AssertionError("stress result was partial")
            return result["hits"]
        with literal_order(key):
            plain = search(key)
        ranked = search(key)
        def pair(hits, k):
            return {"验收", "设计"} <= {h["project"] for h in hits[:k]}
        # Deliberately underspecified retrieval for an unanswerable question
        # about price. Count candidates, not hallucinations or model answers.
        partial_query = search(topic)
        exact_query = search(topic+" 价格")
        rows.append(dict(id=f"cross-{n}", literal_pair_at_5=pair(plain, 5),
                         ranked_pair_at_5=pair(ranked, 5), ranked_pair_at_3=pair(ranked, 3),
                         missing_fact_candidates=bool(partial_query), exact_missing_hits=bool(exact_query)))
        if not pair(ranked, 3) or exact_query:
            errors.append(f"cross-{n}: missing correction or spurious exact match")
    return dict(cases=rows, errors=errors, summary={k:sum(r[k] for r in rows) for k in rows[0] if k!="id"})


def speed(home, files, repeats):
    import session_access as access
    import session_index as index
    import session_recall as recall
    # Stable labels but changing project and file placement. Nothing larger than the
    # linear scan budget, so early truncation cannot give either side a speedup.
    queries = ["R512", "潮间带", "侧栏 R513", "没有这句话"]
    total = 0
    for n in range(files):
        project = home / f"展览{n%23}"
        turns = [("user", f"第{n}页，复核校样。"), ("assistant", "字号没有改动。")]
        if n in (1, files//3, files-1):
            turns.extend([("user", "潮间带 R512 准备好了吗？"), ("assistant", "R512 已送印。")])
        if n == files//2:
            turns.append(("assistant", "侧栏 R513 等待复核。"))
        path = fixture.seed(home, project, "codex", f"page{n}", turns)
        with path.open("a", encoding="utf8") as stream:
            stream.write(dump({"type": "response_item", "payload": {"type": "function_call_output",
                                                                     "output": "x" * 98304}}) + "\n")
            for j in range(18):
                stream.write(dump(fixture.codex("assistant" if j%2 else "user",
                                                f"版面留白调整 第{n}页 · 第{j}轮",
                                                fixture.stamp("2026-06-16", j))) + "\n")
        total += path.stat().st_size
    access.change_all(["codex"], allow_mcp=True, home=home)
    t0 = time.perf_counter()
    coverage = index.refresh(home)
    cold = round((time.perf_counter()-t0)*1000, 2)
    if coverage["partial"] or coverage["coverage"]["checked"] != files:
        raise AssertionError("cold build incomplete")
    durations = {"linear": [], "indexed": []}
    errors = []
    for repeat in range(repeats):
        for query in queries:
            results = {}
            for label in (("linear", "indexed") if repeat % 2 == 0 else ("indexed", "linear")):
                start = time.perf_counter()
                def run():
                    return recall.call("search", str(home/"unrelated"), {"query": query}, mcp=True, home=home)
                if label == "linear":
                    with linear_candidates():
                        data = run()
                else:
                    data = run()
                durations[label].append(round((time.perf_counter()-start)*1000, 3))
                if data["partial"] or (label == "indexed" and data["coverage"]["updated"]):
                    errors.append(label + ": incomplete or rebuilt")
                results[label] = data["hits"]
            if results["linear"] != results["indexed"] or bool(results["indexed"]) != (query != queries[-1]):
                errors.append("non-equivalent results")
    metrics = {label: {"median_ms":round(statistics.median(times), 2), "p95_ms":p95(times),
                       "calls":len(times)} for label, times in durations.items()}
    return {"errors":errors, "files":files, "mib":round(total/2**20, 2), "cold_index_ms":cold,
            "measured":metrics, "samples_ms":durations}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT/"dist"/"session-cross")
    parser.add_argument("--source", type=Path, default=ROOT)
    parser.add_argument("--files", type=int, default=120)
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args()
    if not 12 <= args.files <= 500 or not 1 <= args.repeats <= 20:
        parser.error("expected 12–500 files, 1–20 repeats")
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / "results.json"
    json_path.write_text('{"passed":false,"error":"incomplete"}\n', encoding="utf8")
    sys.path.insert(0, str(args.source.resolve()/"scripts"))
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        os.environ.update(HOME=str(root), USERPROFILE=str(root), UNIFIED_MEMORY_ENV_ID="cross-fixture",
                          UNIFIED_MEMORY_ORIGIN="client", UNIFIED_MEMORY_ROOT=str(root/"library"),
                          UNIFIED_MEMORY_CONFIG_DIR=str(root/"config"), UNIFIED_MEMORY_STATE_DIR=str(root/"state"),
                          UNIFIED_MEMORY_DISABLE_APP_FALLBACK="1")
        result = dict(quality=quality(root/"quality"), adversarial=adversarial(root/"adversarial"),
                      speed=speed(root/"speed", args.files, args.repeats))
    result.update(passed=not any(section["errors"] for section in result.values()), python=sys.version.split()[0])
    json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2)+"\n", encoding="utf8")
    print("ranking", result["quality"]["summary"])
    print("stress", result["adversarial"]["summary"])
    print("speed", result["speed"]["measured"], "cold_ms", result["speed"]["cold_index_ms"])
    if not result["passed"]:
        for name in ("quality", "adversarial", "speed"):
            print(name, result[name]["errors"][:8])
        raise SystemExit(1)


if __name__ == "__main__":
    main()
