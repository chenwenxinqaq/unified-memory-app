"""Run UniMem's offline benchmark suite and save machine-readable and Markdown reports."""
import argparse
import json
from pathlib import Path
import subprocess
import sys


HERE = Path(__file__).resolve().parent
DATASETS = ("queries", "holdout", "validation")


def evaluate(source, output, dataset_file):
    def run(script, label, *args):
        data = json.loads(subprocess.check_output(
            [sys.executable, "-B", str(HERE / script), "--source", str(source), *args]))
        (output / f"{label}.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return data

    output.mkdir(parents=True, exist_ok=True)
    result = {name: run("memory.py", name, "--dataset", name) for name in DATASETS}
    result["near_miss"] = run("memory.py", "near_miss", "--dataset", "near_miss")
    result["sync"] = run("sync.py", "sync")
    result["layers"] = run("layers.py", "layers")
    if dataset_file:
        result["longmemeval"] = run("longmemeval.py", "longmemeval", "--data", str(dataset_file))
    return result


def summary(reports):
    lines = ["# UniMem 离线评测", "", "## 功能与同步", "",
             "| 版本 | 功能检查 | 同步场景 |", "| --- | --- | --- |"]
    for version, report in reports.items():
        sample, sync = report["queries"], report["sync"]
        lines.append(f"| {version} | {sample['passed']}/{sample['total']} | "
                     f"{sync['runs'] - sync['failures']}/{sync['runs']} |")
    lines += ["", "## 中文短记忆", "",
              "关键词和问句均统计前五条中包含指定记忆的比例。负例列表示不相关问题返回了任意结果的次数。"
              "耗时为进程内热缓存检索，单位为毫秒。", "",
              "| 版本 | 样本 | 排序 | 关键词 | 问句 | 负例误命中 | p50 | p95 |",
              "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for name in DATASETS:
        for version, report in reports.items():
            for ranker, data in report[name]["rankers"].items():
                neg = data.get("negatives")
                count = f"{len(neg['false_hits'])}/{neg['queries']}" if neg else "—"
                lines.append(f"| {version} | {name} | {ranker} | {data['keywords']['hit@5']:.1%} | "
                             f"{data['natural']['hit@5']:.1%} | {count} | {data['p50_ms']} | {data['p95_ms']} |")
    lines += ["", "## 相同主题但缺少答案", "",
              "另设 20 道有答案的问句和 20 道同主题、缺少关键事实的问题。"
              "括号里的建议数是总数中仅靠弱匹配补充的部分。返回候选不代表能够回答。", "",
              "| 版本 | 排序 | 关键词前五 | 问句前五（建议） | 缺答案仍返回候选（建议） |",
              "| --- | --- | ---: | ---: | ---: |"]
    for version, report in reports.items():
        for ranker, data in report["near_miss"]["rankers"].items():
            keyword, natural, neg = data["keywords"], data["natural"], data["negatives"]
            lines.append(f"| {version} | {ranker} | {keyword['hit@5']:.1%} | "
                         f"{natural['queries'] - len(natural['misses'])}/{natural['queries']} "
                         f"（{natural['suggestion_hits@5']}） | {len(neg['false_hits'])}/{neg['queries']} "
                         f"（{len(neg['suggestions_only'])}） |")
    lines += ["", "## 分层检索压力测试", "",
              "合成样本中 L0 至 L3 各有一条指定目标。L3 要求找到当前快照，前五找全要求四条都在。"
              "错占指同一项目的另一任务前五出现无关条目。只测检索，未测助手是否采纳。", "",
              "| 版本 | 排序 | L0 前三 | L1 前三 | L2 前五 | L3 首位 | 前五找全 | 错占 |",
              "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for version, report in reports.items():
        for ranker, data in report["layers"]["rankers"].items():
            hits = data["hits"]
            counts = [hits["3"]["L0"], hits["3"]["L1"], hits["5"]["L2"], data["project@1"],
                      data["complete@5"], data["off_topic@5"]]
            cells = " | ".join(f"{count}/{data['questions']}" for count in counts)
            lines.append(f"| {version} | {ranker} | {cells} |")
    for version, report in reports.items():
        failed = report["layers"]["failures"]
        lines += ["", f"{version}分层行为检查失败 {len(failed)} 项，详见 layers.json。" if failed
                  else f"{version}分层行为检查全部通过。"]
    if "longmemeval" in reports["当前"]:
        lines += ["", "## LongMemEval 原始会话检索", "",
                  "每道题只检索自己的历史，排除不应回答的问题。未测试答案生成。", "",
                  "| 版本 | 排序 | 题数 | 前一命中 | 前五命中 | 前五找全 | MRR@10 |",
                  "| --- | --- | --- | --- | --- | --- | --- |"]
        for version, report in reports.items():
            for ranker, data in report["longmemeval"]["rankers"].items():
                lines.append(f"| {version} | {ranker} | {data['questions']} | {data['hit@1']:.2%} | "
                             f"{data['hit@5']:.2%} | {data['all_evidence@5']:.2%} | {data['mrr@10']} |")
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=HERE.parent / "dist/benchmark")
    parser.add_argument("--baseline", type=Path, help="Optional trusted UniMem source directory")
    parser.add_argument("--longmemeval", type=Path, help="Optional local LongMemEval JSON")
    args = parser.parse_args()
    if args.longmemeval and not args.longmemeval.is_file():
        parser.error("Local dataset not found")
    versions = [("基线", "before", args.baseline), ("当前", "after", HERE.parent)]
    reports = {}
    for label, directory, source in versions:
        if source:
            reports[label] = evaluate(source.resolve(), args.output / directory, args.longmemeval)
    path = args.output / "REPORT.md"
    path.write_text(summary(reports), encoding="utf-8")
    print(path)
    current = reports["当前"]
    if (current["sync"]["failures"] or current["layers"]["failures"]
            or any(not all(current[key]["checks"].values()) for key in (*DATASETS, "near_miss"))):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
