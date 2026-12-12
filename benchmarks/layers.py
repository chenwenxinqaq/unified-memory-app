"""Offline retrieval under pressure from many recent project snapshots."""
import argparse
from datetime import date
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

from memory import make_store


# Query, method library, constraint, method, preference, six earlier project events,
# then the current project state. Each question has a separate two-library corpus.
SCENARIOS = (
    ("青禾 发布", "personal", "公开发布前要请维护者确认。", "先验签，再核对版本清单。", "先给下载链接再列变更。",
     ("登记需求", "完成翻译", "导出图标", "准备安装包", "归档截图", "整理说明", "等待维护者确认")),
    ("星港 报销", "team", "付款前须核实收款方。", "按行程合并电子发票。", "明细表按日期升序排列。",
     ("提交车票", "扫描凭证", "合并发票", "补充出差单", "校对税号", "确认收款方", "已交财务复核")),
    ("松林 访谈", "personal", "需要受访者同意才可录音。", "逐段标记发言人并校对转写。", "摘要末尾列出未决问题。",
     ("确定场地", "拟定提纲", "发出邀请", "核对名单", "检查设备", "签署同意书", "首场录音完成")),
    ("Orbit migration", "team", "切换前需值守负责人确认。", "先在副本上验证回滚。", "用表格展示迁移前后的差异。",
     ("编写脚本", "备份数据", "校验文件", "切分任务", "导入副本", "验证回滚", "当前等待切换窗口")),
)


def stage(server, directory, case):
    query, method_library, constraint, method, preference, events = case
    project = query.split()[0]
    personal = make_store(server, directory / "personal")
    team = make_store(server, directory / "team")
    stores = {"personal": personal, "team": team}
    seq = 0

    def add(layer, title, text, library="personal", scope="global", **kwargs):
        nonlocal seq
        seq += 1
        # Make the chronology unambiguous even on a filesystem with coarse timestamps.
        stamp = f"{date.today().isoformat()}T00:00:{seq:02d}+00:00"
        with patch.object(server, "now_iso", return_value=stamp):
            saved = stores[library].upsert_entry(layer, f"n{seq:02d}", title, text, text, scope=scope, **kwargs)
        return ("" if library == "personal" else "team:") + saved["path"]

    wanted = {
        "L0": add("L0", query + " 约束", constraint, scope="local"),
        "L1": add("L1", query + " 流程", method, library=method_library),
        "L2": add("L2", query + " 输出习惯", preference),
    }
    for i, event in enumerate(events):
        # Newer snapshots repeat the topic in the summary as well as the title.
        wanted["L3"] = add("L3", f"{query} 第{i + 1}次跟进", f"{query} 已记录{event}。")

    # A project name alone in the method/constraint must not earn a slot for this other task.
    other = project + " 巡检"
    control = [add("L3", f"{other} 第{i + 1}轮", f"{other} 已记录{event}。")
               for i, event in enumerate(("建立清单", "核对数量", "比对照片", "复查异常", "提交报告"))]
    incidental = add("L1", project + " 物料核对", "备齐纸笔。")
    history = {
        add("L0", query + " 前置条件", query + " 的旧流程", valid_until="2001-01-01"),
        add("L4", query + " 旧方案", query + " 曾经的处理方式"),
    }
    restricted = {
        add("L0", query + " 团队限制", query + " 团队限制", library="team"),
        add("L2", query + " 团队偏好", query + " 团队偏好", library="team"),
    }
    with patch.dict(os.environ, UNIFIED_MEMORY_ENV_ID="B"):
        foreign = add("L1", query + " 设备设置", query + " 本机操作步骤", scope="local")
    # Mount only after writing fixtures, so access checks run against a real read-only descriptor.
    from library_paths import save_mounts_config
    save_mounts_config({"mounts": [{"id": "team", "path": str(team.root), "mode": "ro"}]}, home=directory)
    ws = server.WorkspaceStore(personal.root, home=directory)
    return ws, {"wanted": wanted, "history": history, "restricted": restricted, "foreign": foreign,
                "latest": incidental, "other": other, "control": control}


def measure(ws, case, ranker, fixture):
    query, method_library = case[:2]
    wanted, foreign = fixture["wanted"], fixture["foreign"]
    hidden = fixture["history"] | fixture["restricted"] | {foreign}

    def search(text, limit=5, library="*", **kwargs):
        hits = ws.search(text, library=library, ranker=ranker, limit=limit, **kwargs)
        return [hit["ref"] for hit in hits]

    tops = {str(k): search(query, k) for k in (1, 3, 5)}
    control = search(fixture["other"])
    wide = search(query, 50)
    history = search(query, 50, include_archived=True, include_expired=True)
    personal = search(query, 50, library="personal")
    methods = search(query, 50, layer="L1")
    recent = search("最近", 3, library="personal")
    with patch.dict(os.environ, UNIFIED_MEMORY_ENV_ID="B"):
        other_env = search(query, 50)
    checks = {
        "visible": set(wanted.values()).issubset(wide),
        "hidden": all(hidden.isdisjoint(hits) for hits in [*tops.values(), control, wide, personal, methods, recent]),
        "history": fixture["history"].issubset(history)
                   and (fixture["restricted"] | {foreign}).isdisjoint(history),
        "other_env": foreign in other_env and wanted["L0"] not in other_env
                     and (hidden - {foreign}).isdisjoint(other_env),
        "method_filter": wanted["L1"] in methods and all("methods/" in ref for ref in methods),
        "personal_filter": wanted["L0"] in personal and all(":" not in ref for ref in personal)
                           and (wanted["L1"] in personal) == (method_library == "personal"),
        "recent": bool(recent) and recent[0] == fixture["latest"],
        "limits": all(len(v) == len(set(v)) == int(k) for k, v in tops.items())
                  and len(control) == len(set(control)) == 5,
        "first_preserved": all(hits[:1] == tops["1"] for hits in tops.values()),
    }
    return {"query": query, "method_library": method_library, "expected": wanted, "results": tops,
            "control": {"query": fixture["other"], "expected": fixture["control"], "results": control},
            "checks": checks}


def summarize(rows):
    summary = {}
    for k in ("3", "5"):
        summary[k] = {
            layer: sum(row["expected"][layer] in row["results"][k] for row in rows)
            for layer in ("L0", "L1", "L2", "L3")
        }
    return {
        "questions": len(rows),
        "hits": summary,
        "complete@5": sum(set(row["expected"].values()).issubset(row["results"]["5"]) for row in rows),
        "project@1": sum(row["expected"]["L3"] in row["results"]["1"] for row in rows),
        "off_topic@5": sum(bool(set(r["control"]["results"]) - set(r["control"]["expected"])) for r in rows),
        "rows": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--strict", action="store_true", help="Fail on broken visibility, filters, order or limits.")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(HOME=tmp, UNIFIED_MEMORY_ROOT=tmp + "/unused", UNIFIED_MEMORY_ENV_ID="A",
                          UNIFIED_MEMORY_CONFIG_DIR=tmp + "/config", UNIFIED_MEMORY_STATE_DIR=tmp + "/state",
                          UNIFIED_MEMORY_DISABLE_APP_FALLBACK="1")
        sys.path.insert(0, str(args.source.resolve() / "mcp"))
        import server

        samples = {r: [] for r in server.SEARCH_RANKERS}
        for i, case in enumerate(SCENARIOS):
            directory = Path(tmp) / str(i)
            directory.mkdir()
            ws, fixture = stage(server, directory, case)
            try:
                for ranker, rows in samples.items():
                    rows.append(measure(ws, case, ranker, fixture))
            finally:
                ws.shutdown()
    failed = [f"{ranker}/{row['query']}/{name}" for ranker, rows in samples.items()
              for row in rows for name, ok in row["checks"].items() if not ok]
    print(json.dumps({"failures": failed, "rankers": {r: summarize(rows) for r, rows in samples.items()}},
                     ensure_ascii=False, indent=2))
    if args.strict and failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
