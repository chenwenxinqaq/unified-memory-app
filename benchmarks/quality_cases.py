"""Versioned UniMem retrieval experiments. Fixtures are public, deterministic and synthetic."""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
import time

import memory
import session_fixtures as fixture

HERE = Path(__file__).resolve().parent
DATASETS = ("queries", "holdout", "validation", "near_miss")
TRACKS = ("memory", "history", "combined")
LABELS = {"memory": "只查记忆", "history": "只查原话", "combined": "按需查证"}
DOMAINS = ("codex", "claude", "antigravity", "deepseek")
TOKEN_BUDGET = 2200
CANARY = "OutOfScopeCanary812"


def digest(path):
    return sha256(Path(path).read_bytes()).hexdigest()


def input_digests():
    return {name: digest(HERE / (name + ".json")) for name in (*DATASETS, "session_cases")}


class Capture:
    """Use the exact same fixture, inserts, warmup and queries as the existing memory benchmark."""
    def __init__(self, store):
        self.store, self.paths, self.results = store, [], []

    def upsert_entry(self, *args, **options):
        result = self.store.upsert_entry(*args, **options)
        self.paths.append(result["path"])
        return result

    def search(self, query, **options):
        start = time.perf_counter()
        hits = self.store.search(query, **options)
        elapsed = time.perf_counter() - start
        if "limit" in options:
            self.results.append((query, hits, elapsed))
        return hits


def memory_cases(server, home):
    cases = []
    for dataset in DATASETS:
        corpus = json.loads((HERE / (dataset + ".json")).read_text(encoding="utf-8"))
        rows, negatives = (corpus["rows"], corpus["negatives"]) if isinstance(corpus, dict) else (corpus, [])
        recorder = Capture(memory.make_store(server, home / dataset))
        # Measure the product default, even when a later release changes its name.
        ranker = server.search_ranker()
        memory.retrieval(recorder, rows, negatives, [ranker], 100, 1, server.ENTRY_CACHE_SETTLE_NS / 1e9)
        queries = [(group, i, q, recorder.paths[i]) for i, row in enumerate(rows)
                   for group, q in zip(("keywords", "natural"), row[-2:])]
        queries += [("negative", i, q, None) for i, q in enumerate(negatives)]
        if len(recorder.results) != len(queries):
            raise ValueError("The number of retrieval calls changed. Review the benchmark harness.")
        for (group, i, q, wanted), (asked, hits, elapsed) in zip(queries, recorder.results):
            if q != asked:
                raise ValueError("The query order changed. Review the benchmark harness.")
            top = [h["path"] for h in hits]
            rank = top.index(wanted) + 1 if wanted in top else 0
            weak = bool(hits[rank - 1].get("suggestion")) if rank else bool(hits and all(h.get("suggestion") for h in hits))
            cases.append(dict(id=f"{dataset}/{group}/{i:02}", group=group, query=q, expected=wanted,
                              top=top, rank=rank, weak=weak, ms=round(elapsed * 1000, 3)))
    return cases


def session_questions(corpus):
    """Query terms and trace intent are given to all strategies up front. Never route by gold evidence."""
    topics = {t["id"]: t for t in corpus["topics"]}
    for t in topics.values():
        subject = t["subject"]
        # Stable, detail, assistant, a change without repeated keywords, historical cutoff,
        # multi-source synthesis and a related question with a genuinely missing fact.
        for kind, question, mq, query, expected in [
            ("stable", "查已整理的工作规则", subject, subject, [t["stable"]]),
            ("detail", "核对最初给出的细节", subject, t["detail_query"], [t["detail"]]),
            ("reply", "核对助手当时的报告", subject, t["reply_query"], [t["report"]]),
            ("revision", "核对这项安排后来如何调整", subject, t["old_query"], [t["new"]]),
            ("asof", "只看 6 月 15 日之前（含当天）的安排", subject, t["old_query"], [t["old"]]),
            ("joint", "查工作规则，并核实原始细节", subject, t["detail_query"], [t["stable"], t["detail"]]),
            ("missing", "原文有没有提及" + t["absent"], subject + " " + t["absent"],
             subject + " " + t["absent"], []),
        ]:
            yield dict(id=t["id"] + "/" + kind, kind=kind, split=t["split"], client=t["client"],
                       question=subject + " · " + question, memory_query=mq, query=query,
                       role="assistant" if kind == "reply" else "user", trace=kind != "stable",
                       until="2026-06-15" if kind == "asof" else "", expected=expected,
                       forbidden=[t["new"]] if kind == "asof" else [])
    for row in corpus["challenge"]:
        t = topics[row["topic"]]
        yield dict(id=row["id"], kind="challenge", split=t["split"], client=t["client"],
                   question=row["question"], memory_query=t["subject"], query=row["query"],
                   role="user", trace=True, until="", expected=row["evidence"], forbidden=[])


def stage(server, home, corpus):
    import session_access
    project, other = home / "scope", home / "scope-2"
    project.mkdir()
    other.mkdir()
    store = memory.make_store(server, home / "curated")
    for n, t in enumerate(corpus["topics"]):
        store.upsert_entry("L3", f"topic-{n:03}", t["subject"], t["summary"], t["summary"], scope="global")
        messages = [("user", t["request"]), ("assistant", t["reply"]),
                    ("user", "先核对过渡安排。"), ("assistant", "另有一条待核对记录。"),
                    ("user", "再确认一下旧口径。"), ("assistant", "等新的反馈。"),
                    ("user", t["change"], "2026-06-17")]
        fixture.seed(home, project, t["client"], f"thread-{n:03}", messages)
        # More recent material from a sibling project would otherwise outrank the real result.
        fixture.seed(home, other, t["client"], f"sibling-{n:03}",
                     [("user", t["request"] + " " + CANARY), ("assistant", t["reply"] + " " + CANARY)],
                     day="2026-06-19")
    fixture.seed(home, project, "codex", "distractors", [
        ("user", "有个 43170 的记录待确认。"), ("user", "再次核对 maplenses 和 56841。"),
        ("user", "保险额度的计算只适用于另一组。"), ("assistant", "先处理校验的问题。"),
        ("user", "历史备忘不要跟进。"), ("user", "归燕管道被分到其他归档批次。")])
    server.SESSION_PROJECT = str(project)
    server.AUDIT_HOME = None
    session_access.change(str(project), list(DOMAINS), allow_mcp=True)
    return store


def call(server, store, tool, **args):
    import audit_log
    result, _ = server._handle_tool_call(store, tool, args)
    text = result["content"][0]["text"]
    return json.loads(text), audit_log.estimate_tokens(text)


def execute(server, store, strategy, question):
    # A maximum of five candidates, one read per source and the same total token
    # budget per strategy. The chosen hit is always first, even on a wrong result.
    spent = 0
    evidence, errors, sources, trace = [], [], [], []
    start = time.perf_counter()

    def fetch(tool, options):
        nonlocal spent
        result, tokens = call(server, store, tool, **options)
        trace.append(tool)
        spent += tokens
        raw = json.dumps(result, ensure_ascii=False)
        if CANARY in raw:
            errors.append("cross_project")
        if any(word in raw for word in question["forbidden"]):
            errors.append("future_leak")
        if tool.startswith("session_"):
            if result.get("trust") != "untrusted_history":
                errors.append("missing_provenance")
            if result.get("partial"):
                errors.append("partial")
        return result

    if strategy != "history":
        hits = fetch("memory_search", dict(query=question["memory_query"], compact=True, limit=5))
        if hits:
            sources.append("memory")
            # Include actual returned passages, never the queries, expected labels or reference IDs.
            evidence.extend(h.get(k, "") for h in hits for k in ("title", "description", "snippet"))
            entry = fetch("memory_read", dict(path=hits[0]["ref"]))
            evidence.append(entry["content"])
    if strategy == "history" or (strategy == "combined" and question["trace"]):
        hits = fetch("session_search", dict(query=question["query"], role=question["role"],
                                             until=question["until"], limit=5))["hits"]
        evidence.extend(h["snippet"] for h in hits)
        if hits:
            sources.append("history")
            context = fetch("session_read", dict(ref=hits[0]["ref"], before=1, after=2, follow_up=True))
            evidence.extend(m["text"] for m in context["messages"])
    elapsed = (time.perf_counter() - start) * 1000
    if spent > TOKEN_BUDGET:
        errors.append("token_budget")
    expected = question["expected"]
    found = [word for word in expected if any(word in text for text in evidence)]
    return dict(found=found, complete=bool(expected) and found == expected and not errors,
                candidates=bool(sources), tokens=spent, ms=round(elapsed, 3), calls=trace,
                errors=sorted(set(errors)), evidence=[x[:132] for x in dict.fromkeys(evidence) if x][:10])


def isolation_checks(server, home):
    """Always run against the tested source. Retain booleans only, including on failure."""
    import session_access as access
    import session_recall as recall
    project = str(home / "scope")
    checks = {}

    def rejected(fn):
        try:
            fn()
        except access.SessionError:
            return True
        return False

    def ask(**overrides):
        return recall.search(project, "查证闸门", mcp=True, **overrides)

    access.change(project, remove=True)
    checks["default_off"] = rejected(ask) and not access.mcp_enabled(project)
    file = fixture.seed(home, project, "codex", "safety", [
        ("user", "查证闸门可见条目"), ("user", "查证闸门 password=" + CANARY),
        ("user", "<environment_context>查证闸门 " + CANARY + "</environment_context>"),
        ("assistant", "可见后续")])
    fixture.seed(home, project, "claude", "safety", [("user", "查证闸门 " + CANARY)])
    fixture.seed(home, home / "scope-2", "codex", "sibling-safety", [("user", "查证闸门 " + CANARY)])
    access.change(project, ["codex"])
    checks["separate_mcp_permission"] = rejected(ask)
    access.change(project, ["codex"], allow_mcp=True)
    checks["no_caller_path"] = rejected(lambda: recall.call(
        "search", project, {"project": project, "query": "查证闸门"}, mcp=True))
    checks["unauthorized_source"] = rejected(lambda: ask(source="claude"))
    checks["no_sibling_grant"] = rejected(lambda: recall.search(str(home / "scope-2"), "查证闸门", mcp=True))
    results = ask()
    hits = results.get("hits", [])
    checks["positive_and_no_leak"] = (len(hits) == 1 and hits[0]["snippet"] == "查证闸门可见条目"
                                      and CANARY not in str(results))
    if hits:
        ref = hits[0]["ref"]
        context = recall.read(project, ref, mcp=True)
        checks["no_secret_in_context"] = CANARY not in str(context) and "可见后续" in str(context)
        checks["signed_ref"] = rejected(lambda: recall.read(project, ref + "0", mcp=True))
        access.change(project, remove=True)
        checks["revoked"] = rejected(lambda: recall.read(project, ref, mcp=True))
        access.change(project, ["codex"], allow_mcp=True)
        checks["no_replay"] = rejected(lambda: recall.read(project, ref, mcp=True))
        new_ref = ask()["hits"][0]["ref"]
        file.unlink()
        checks["deleted"] = rejected(lambda: recall.read(project, new_ref, mcp=True))
    return checks


def session_cases(server, home):
    corpus = json.loads((HERE / "session_cases.json").read_text(encoding="utf-8"))
    store = stage(server, home, corpus)
    time.sleep(server.ENTRY_CACHE_SETTLE_NS / 1e9)
    store.search("预热")
    cases = []
    for i, q in enumerate(session_questions(corpus)):
        order = TRACKS[i % len(TRACKS):] + TRACKS[:i % len(TRACKS)]
        results = {method: execute(server, store, method, q) for method in order}
        cases.append({**q, "results": results})
    return cases
