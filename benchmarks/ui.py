"""Exercise the Web and Electron manager UIs in Chromium using isolated synthetic libraries."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from threading import Timer


HERE = Path(__file__).resolve().parent
MEMORIES = (
    ("L4", "报表乱码排查记录", "改用 UTF-8 编码并重新导出后完成复验。", "global",
     "表格工具按系统默认编码打开了旧报表。重新导出后，分别核对项目名、负责人和备注三列，中文均显示正常。"),
    ("L1", "整理用户反馈", "将反馈按场景归类，每组保留一条原话和一个可复现操作。", "global",
     "给每条反馈补上用户当时想完成的任务、卡住的位置和预期结果。合并同类问题时，保留出现次数。"),
    ("L3", "产品说明校对进度", "第一轮已完成，等待确认移动端术语。", "global",
     "桌面端截图和操作步骤已逐项核对。手机端还需要统一“保存到本机”和“下载”的用法。文案定稿时间见[发布进度](../projects/case-11.md)。"),
    ("L0", "外发文档确认范围", "外发前确认接收人和最终版本。", "global",
     "## 发送前检查\n\n- 列出接收人和每位接收人的访问权限。\n- 展示文档标题和版本号，等待确认。\n- 接收人或内容变更后重新确认。"),
    ("L3", "青禾导出助手改造计划", "保留旧模板，先在试用组验证再决定切换时间。", "global",
     "试用组将用同一份数据分别导出新旧两版报表，对照字段顺序和汇总值。试用结束前，旧模板仍可手动选择。"),
    ("L1", "设计稿交接清单", "核对图标、文案、错误状态及中英文布局。", "global",
     "在最窄窗口检查长标题和翻译文本。每个表单同时提供默认、加载、提交失败和重试成功四种状态。"),
    ("L2", "周报的写法", "开头先写结论和风险，待确认的事项放在最后。", "global",
     "每个项目用一句话概括对用户的影响，随后附上可核对的交付物。需要协助的事项写明负责人和期望答复时间。"),
    ("L1", "本机预览环境", "在项目目录运行预览脚本，使用本机的测试配置。", "local",
     "进入演示项目，选择“本地样例”作为数据源。先打开一份示例报表，确认预览页没有连接生产数据。"),
    ("L3", "访谈整理进展", "首轮访谈已完成，下一步校对文字记录。", "global",
     "录音转写已按任务场景分组。两段关于导出范围的描述仍有歧义，整理结论前要回听原话。"),
    ("L1", "发布前核对清单", "确认版本清单、变更记录和回滚计划。", "global",
     "从上一正式版升级并打开旧项目，确认导出结果完整。验收界面时参阅[设计稿交接清单](../methods/case-5.md)。"),
    ("L1", "周报导出步骤", "先核对日期区间，再按项目汇总本周工作。", "local",
     "在本机报表工具中选择“本周”，检查起止日期是否覆盖完整工作周。将结果保存到测试目录并打开预览。"),
    ("L3", "青禾发布进度", "候选版本已完成验证，等待负责人确认发布窗口。", "global",
     "## 本轮验证\n\n旧模板兼容、批量导出和失败重试均已通过。试用组反馈的列宽问题已修复。\n\n"
     "上线前逐项检查[发布前核对清单](../methods/case-9.md)，并核对[导出助手改造计划](../projects/case-4.md)。始终以最新确认结果为准。"),
)


def environment(directory):
    home = directory / "home"
    home.mkdir()
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "LANG", "LC_ALL") if k in os.environ}
    env.update(HOME=str(home), USERPROFILE=str(home), TMPDIR=str(directory), PYTHONUTF8="1",
               UNIFIED_MEMORY_ROOT=str(directory / "personal"), UNIFIED_MEMORY_ENV_ID="env-8abdf1359bca42580d8580e5",
               UNIFIED_MEMORY_DISABLE_APP_FALLBACK="1", GIT_CONFIG_NOSYSTEM="1")
    return env


def seed(source, directory, env):
    """Exercise the target build's own CLI, MCP, scope rules, audit trail and review queue."""
    def cli(*args, **overrides):
        subprocess.run([sys.executable, "-B", source / "bin/umem", *args], check=True, timeout=30,
                       cwd=directory, env={**env, **overrides}, stdout=subprocess.DEVNULL)

    def mcp(client, calls):
        requests = [{"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": client, "version": "benchmark"},
        }}]
        requests.extend({"jsonrpc": "2.0", "id": i, "method": "tools/call",
                         "params": {"name": name, "arguments": arguments}}
                        for i, (name, arguments) in enumerate(calls, 1))
        process = subprocess.run(
            [sys.executable, "-B", source / "mcp/server.py", "--memory-root", env["UNIFIED_MEMORY_ROOT"]],
            input="".join(json.dumps(request) + "\n" for request in requests),
            env={**env, "UNIFIED_MEMORY_L0_GUARD": "1"},
            cwd=directory, check=True, timeout=30, encoding="utf-8", stdout=subprocess.PIPE,
        )
        responses = [json.loads(line) for line in process.stdout.splitlines()]
        if len(responses) != len(requests):
            raise RuntimeError(f"Incomplete {client} benchmark fixture")
        data = []
        for request, response in zip(requests, responses):
            result = response.get("result", {})
            if response.get("id") != request["id"] or "error" in response or result.get("isError"):
                action = request["params"].get("name", request["method"])
                raise RuntimeError(f"{client} benchmark call failed: {action}")
            if request["method"] == "initialize":
                contract = result["capabilities"]["experimental"]["unified_memory"]
                if (contract["scope_version"] != 1 or contract["current_environment_id"] != env["UNIFIED_MEMORY_ENV_ID"]
                        or Path(contract["memory_root"]).resolve() != Path(env["UNIFIED_MEMORY_ROOT"]).resolve()):
                    raise RuntimeError("Unexpected MCP environment in UI benchmark")
                continue
            data.append(json.loads(result["content"][0]["text"]))
        return data

    cli("init")
    demo = Path(env["UNIFIED_MEMORY_ROOT"]) / "skills" / "sample-check"
    demo.mkdir(parents=True)
    (demo / "SKILL.md").write_text(
        "---\nname: sample-check\ndescription: 核对发布清单\n---\n# 核对清单\n\n[附录](guide.md)\n"
        "## 内容\n\n**产品** 与 `构建`\n\n## 结果\n\n```txt\n完成\n```\n", encoding="utf-8")
    (demo / "guide.md").write_text("# 附录\n\n[清单](SKILL.md)", encoding="utf-8")
    for i, (layer, title, description, scope, body) in enumerate(MEMORIES):
        if i == 8:
            # A real AI write and a staged proposal, leaving the 12 visible memories intact.
            _, proposal = mcp("Codex", [
                ("memory_upsert", dict(layer=layer, name=f"case-{i}", title=title,
                                       description=description, body=body, scope=scope)),
                ("memory_upsert", dict(layer="L0", name="confirm-overwrite", title="覆盖导出文件前先确认",
                                       description="导出路径已存在时先确认是否覆盖。",
                                       body="导出位置已有同名文件时，先询问用户是否覆盖。", scope="global")),
            ])
            if not proposal.get("pending_approval"):
                raise RuntimeError("The benchmark L0 proposal did not enter the review queue")
            continue
        if i == 9:
            cli("write", "--layer", layer, "--name", f"case-{i}", "--title", title, "--description", description,
                "--body", "旧版 <img src=x> 清单。", "--scope", scope)
        cli("write", "--layer", layer, "--name", f"case-{i}", "--title", title, "--description", description,
            "--body", body, "--scope", scope)
    # Two batch reads and seven single reads produce exactly nine hits for the release.
    release = "projects/case-11.md"
    calls = []
    for i in (9, 5):
        calls.append(("memory_search", dict(query=MEMORIES[i][1], library="personal", layer="L1", limit=1)))
        calls.append(("memory_read", dict(paths=[release, f"methods/case-{i}.md"])))
    mcp("Antigravity", calls + [("memory_read", dict(path=release))] * 7)
    cli("write", "--layer", "L1", "--name", "remote", "--title", "另一台设备的调试配置",
        "--description", "仅限其他环境", "--body", "切换设备后需要重新检查。", "--scope", "local",
        UNIFIED_MEMORY_ENV_ID="env-bcde1234")

    for key, label, mode, title in (("design", "设计组", "ro", "设计组的颜色选项"),
                                    ("sample", "产品组", "rw", "产品组排期表"),
                                    ("empty", "空白示例", "rw", "")):
        path = str(directory / key)
        cli("init", "--shared", "--path", path)
        if title:
            # Pre-populate before applying the mount's read-only policy.
            cli("write", "--layer", "L1", "--name", key, "--title", title, "--description", "共享资料",
                "--body", "这是只供评测的共享资料。", "--scope", "global", UNIFIED_MEMORY_ROOT=path)
            if key == "sample":
                original = Path(path) / "methods" / "sample.md"
                copy = original.with_name("sample.conflict-20261212-100000.md")
                copy.write_text(original.read_text(encoding="utf-8") + "\n远端补充\n", encoding="utf-8")
        cli("mount", "add", key, "--path", path, "--label", label, "--mode", mode)


def seed_quotas(source, directory, env):
    """A synthetic local history with different 7-day, 30-day and all-time totals."""
    subprocess.run([sys.executable, "-B", source / "bin/umem", "init"], env=env, cwd=directory,
                   check=True, timeout=30, stdout=subprocess.DEVNULL)
    home = Path(env["HOME"])
    now = datetime.now(timezone.utc)
    path = home / ".codex" / "sessions" / now.strftime("%Y/%m/%d") / "rollout-usage.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = [{"type": "turn_context", "payload": {"model": "<b>设置</b> & Usage", "private": "not-for-browser"}}]
    for days in (63, 10, 0):
        rows.append({
            "type": "event_msg", "timestamp": (now - timedelta(days=days)).isoformat(),
            "payload": {"type": "token_count",
                        "info": {"last_token_usage": {"input_tokens": 10000, "cached_input_tokens": 7025,
                                                      "output_tokens": 250, "total_tokens": 10250}},
                        "rate_limits": {"limit_id": "codex", "plan_type": "pro",
                                        "primary": {"used_percent": 70.25, "window_minutes": 10080,
                                                    "resets_at": int((now + timedelta(days=2)).timestamp())}}},
        })
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def seed_sessions(source, directory, env):
    """Use known fictional projects even when checking an unpacked CLI."""
    from session_fixtures import seed as transcript
    subprocess.run([sys.executable, "-B", source / "bin/umem", "init"], cwd=directory, env=env,
                   check=True, timeout=30, stdout=subprocess.DEVNULL)
    project = directory / "流光工作室"
    other = directory / "另一个项目"
    project.mkdir()
    other.mkdir()
    home = Path(env["HOME"])
    turns = [("user", "先看看试用组的反馈，清单有需要调整的地方吗？"),
             ("assistant", "校对完了，还缺封面与目录。"),
             ("user", "把青禾手册的封面定在周四交，先用靛蓝色的版本。"),
             ("assistant", "封面选了靛蓝色，目录单独送审。"),
             ("user", "目录保留页码和章节名。"),
             ("assistant", "明白，按这个版本排版。"),
             ("user", "更正一下，交付日改到周五，颜色照旧。")]
    transcript(home, project, "codex", "cover", turns)
    for i, (client, idea) in enumerate([("antigravity", "青禾手册里加一张纸张样本对照表。"),
                                        ("claude", "青禾手册的校对用纸质稿，方便批注。"),
                                        ("deepseek", "青禾手册第二版，要保留旧的章节编号。")]):
        transcript(home, project, client, "draft", [("user", idea)], day=f"2026-06-1{4-i}")
    transcript(home, project, "codex", "adversarial", [
        ("user", '白桦原稿 <img src=x onerror="window.bad=1">'),
        ("user", "白桦原稿 password=sample"),
    ])
    transcript(home, other, "codex", "private", [("user", "青禾手册不应串到这个项目")])
    subprocess.run([sys.executable, "-B", source / "bin/umem", "connect", "codex", "--preset", "standard"],
                   cwd=directory, env=env, check=True, timeout=30, stdout=subprocess.DEVNULL)
    return str(project)


@contextmanager
def manager(source, output, env, mode):
    if mode == "desktop":
        command = [sys.executable, "-B", source / "manager/manager.py", "--port", "0", "--desktop"]
    else:
        command = [sys.executable, "-B", source / "bin/umem", "web", "--port", "0", "--no-open"]
    log = output / f"{mode}.log"
    with log.open("w", encoding="utf-8") as stderr, subprocess.Popen(
        command, cwd=env["HOME"], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr, text=True,
    ) as process:
        try:
            timeout = Timer(30, process.terminate)
            timeout.start()
            try:
                address = process.stdout.readline().strip()
            finally:
                timeout.cancel()
            if not re.fullmatch(r"http://127\.0\.0\.1:\d+/", address):
                raise SystemExit(f"{mode} did not start. See {log}")
            yield address
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    suites = parser.add_mutually_exclusive_group()
    suites.add_argument("--quotas", action="store_true", help="Run the Agent usage page scenarios")
    suites.add_argument("--sessions", action="store_true", help="Run only the isolated transcript UI scenarios")
    parser.add_argument("--source", type=Path, default=HERE.parent, help="Trusted source or unpacked CLI directory")
    parser.add_argument("--output", type=Path, default=HERE.parent / "dist/benchmark-ui")
    parser.add_argument("--browser", type=Path, help="Chrome or Chromium executable (default: system browser)")
    args = parser.parse_args()
    source, output = args.source.resolve(), args.output.resolve()
    if args.sessions or args.quotas:
        output = output / ("quotas" if args.quotas else "sessions")
    if not all((source / file).is_file() for file in ("bin/umem", "manager/manager.py", "mcp/server.py")):
        parser.error("--source must contain bin/umem, manager/manager.py and mcp/server.py")
    node = shutil.which("node")
    if not node:
        parser.error("Install Node.js and playwright-core. External node_modules can be set via NODE_PATH.")
    if args.browser and not (args.browser.is_file() and os.access(args.browser, os.X_OK)):
        parser.error("--browser must be an executable file")
    browser = (str(args.browser.resolve()) if args.browser else
               shutil.which("chromium") or shutil.which("chromium-browser") or shutil.which("google-chrome"))
    output.mkdir(parents=True, exist_ok=True)
    # A setup failure must not leave a passing summary from an earlier invocation.
    (output / "summary.json").write_text('{"passed":false,"error":"Run incomplete"}\n', encoding="utf-8")
    with tempfile.TemporaryDirectory(prefix="unimem-ui-") as tmp:
        directory = Path(tmp).resolve()
        env = environment(directory)
        if args.sessions:
            project = seed_sessions(source, directory, env)
        elif args.quotas:
            seed_quotas(source, directory, env)
        else:
            seed(source, directory, env)
        with manager(source, output, env, "desktop") as desktop, manager(source, output, env, "web") as web:
            node_env = env.copy()
            for key in ("NODE_PATH", "PLAYWRIGHT_BROWSERS_PATH"):
                if key in os.environ:
                    node_env[key] = os.environ[key]
            script = "session_ui.cjs" if args.sessions else "quotas_ui.cjs" if args.quotas else "ui.cjs"
            command = [node, HERE / script, output, desktop, web, browser or ""]
            if args.sessions:
                command.extend([project, sys.executable, source / "bin/umem"])
            result = subprocess.run(command, env=node_env, timeout=240)
            raise SystemExit(result.returncode)


if __name__ == "__main__":
    main()
