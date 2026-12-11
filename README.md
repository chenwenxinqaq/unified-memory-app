# Unified Memory

Local Markdown memory for AI coding agents. Claude Code, Codex, Cursor, WorkBuddy, Gemini CLI, Antigravity and DeepSeek Harness read and write the same library through a local MCP server. Entries are plain Markdown files in five layers (L0 constraints, L1 methods, L2 preferences, L3 project snapshots, L4 archive). You can search them in Chinese or English, edit them in the desktop app, and sync them through your own Git repository. Nothing leaves your machine unless you set up sync. The desktop app only asks GitHub for the latest release tag once a day; you can turn this off in the app menu.

![Unified Memory desktop app](docs/images/demo.gif)

### Quick start (macOS, Apple silicon)

1. Download `Unified-Memory-macOS-arm64.zip` from the [latest release](https://github.com/chenwenxinqaq/unified-memory-app/releases/latest), unzip it and move **Unified Memory.app** to Applications.
2. Open the app. It creates your personal library at `~/UnifiedMemory`.
3. Open 客户端接入 (Clients), click 接入 (Connect) for each agent you use, then restart that agent and ask it to "search my memory with Unified Memory".

On Linux, or without the desktop app, use `unified-memory-cli.tar.gz` from the same release (Python 3.9+ and Git, see below). The desktop UI is currently Chinese only.

| Search | Entry detail |
| --- | --- |
| ![Search](docs/images/search.png) | ![Detail](docs/images/detail.png) |
| **Read/write activity** | **Client setup** |
| ![Activity](docs/images/activity.png) | ![Clients](docs/images/clients.png) |

Screenshots use a demo library with sample entries.

## 中文说明

用一套 Markdown 记忆库为 Claude Code、Codex、Cursor、WorkBuddy、Gemini CLI、Antigravity 和 DeepSeek Harness 提供上下文。框架包含本地 MCP 服务、中文全文与时间检索、Web 编辑和归档、技能管理、客户端接入与配置恢复。需要 macOS 或 Linux、Python 3.9 以上，仅使用标准库。

## 桌面版和命令行版

macOS 桌面版使用 Electron。Apple 芯片发行包为 `Unified-Memory-macOS-arm64.zip`。先将解压出的 **Unified Memory.app** 移到用户的 Applications 目录，再打开。应用内置 Python、Git 和 Git Credential Manager，首次打开会初始化个人库。侧栏提供记忆检索、技能、读写动态、客户端接入和共享同步。在「客户端接入」里可以选择要配置的客户端。

独立命令行包为 `unified-memory-cli.tar.gz`，适用于有 Python 3.9+ 和 Git 的 macOS / Linux。解压到固定目录后运行：

```sh
cd unified-memory-cli
./bin/umem init
./bin/umem list
./bin/umem search "部署"
./bin/umem doctor
./bin/umem upgrade --check
```

`umem read` 接受上一条结果的 `ref`。`umem write --help` 给出写入所需字段，可用 `--body` 或 `--body-file -` 传入 Markdown。独立安装的 CLI 包可随时运行 `umem version` 查看版本、运行 `umem upgrade` 经 SHA-256 校验与自检后原地原子升级（桌面版自带的 CLI 或 Git 源码仓库会被自动保护，避免误覆盖）。把 `bin/umem` 链接到 PATH 中的个人 bin 目录即可从任何目录调用。独立使用 CLI 时，GitHub HTTPS 浏览器登录需要可在 PATH 中找到的 Git Credential Manager，或已安装到 Applications 的桌面版。已有 Git 凭据也可继续使用。

网页管理端右上角的「检查更新」可以查看可用版本。独立 CLI 安装可以在网页确认升级，校验完成后，管理端会以原端口重新启动，页面会在连上新版后刷新。Git 源码和桌面应用按各自的方式升级。

桌面版会常驻 macOS 菜单栏：关闭窗口不会退出，菜单栏图标可打开读写动态、共享与同步，并提供「开机自动启动」开关（首次打开会询问一次）。

### 稳定入口

客户端的 MCP 与 Hook 配置不会直接指向源码目录或 `.app` 包内部，而是指向固定启动器 `~/Library/Application Support/Unified Memory/bin/`（Linux 为 `~/.local/share/unified-memory/bin/`）下的 `umem-mcp`、`umem-hook`、`umem`。启动器由 `memoryctl connect`、桌面版每次启动或 `memoryctl install-shims` 自动刷新；应用被移动或升级后，若记录的运行时已消失，启动器会回退到 `~/Applications`、`/Applications` 里的应用包，仍找不到则明确报错而不是静默失效。旧版直接写入 python 与 `server.py` 路径的配置会被识别为「待同步」，点「同步」即可迁移。

CLI、桌面版、Web 管理器以及 MCP 和 Hook 均可通过进程环境变量 `UNIFIED_MEMORY_ROOT` 指定个人记忆库目录，默认使用 `~/UnifiedMemory`。请使用绝对路径，并在启动应用或客户端前设置该变量。从终端执行的 `export` 只影响从该终端启动的进程。

客户端通过稳定启动器运行 MCP 和 Hook 时，环境变量优先于接入时保存的路径。去掉变量后，客户端会继续使用接入时保存的目录。要让接入规则和本地技能链接也指向新库，可用相同环境重新同步客户端。Codex 接入会配置 MCP 转发 `UNIFIED_MEMORY_ROOT`，如果已自定义 `env_vars`，请确保其中包含该变量名。

桌面窗口单独分配回环端口，原有的 8765 网页可以继续使用。已有 CLI 源码安装的用户，可在 macOS 的 `~/Library/Application Support/Unified Memory/backend.json` 配置 `framework` 和 `python` 两个绝对路径，让应用沿用同一份已升级的源码和解释器；新安装默认使用包内运行时。

### 本地构建

在 Apple 芯片 Mac 上用 Node.js 22.12+、npm、Python 3 和 macOS 命令行工具构建。源码开发使用 `cd desktop && npm ci && npm start`。在同一目录运行 `npm run package` 可生成桌面 ZIP 及 `.sha256` 校验文件。构建脚本校验 Python 和 [Dugite Native v2.56.1](https://github.com/desktop/dugite-native/tree/v2.56.1) 发行包的 SHA-256，首次构建需要联网。Dugite 提供 Git 和 [Git Credential Manager](https://github.com/git-ecosystem/git-credential-manager/tree/v2.9.1)，许可证位于应用的 `Contents/Resources/licenses`。另可提供同架构的可迁移运行时目录 `UMEM_PYTHON_DIST`。桌面产物为本地 ad-hoc 签名；正式面向公众分发还需 Developer ID 签名和 Apple 公证。

桌面版内置应用内更新器（不使用会拒绝 ad-hoc 签名的 Squirrel.Mac）：打包后的应用每天检查一次 GitHub 最新版本（支持 ETag 缓存与网页发布页降级，避免 60 次/小时的 API 限流）；发现新版后可在窗口顶部更新条或菜单栏一键下载，自动校验 SHA-256、`CFBundleIdentifier`、版本号、`codesign --verify --deep --strict` 与内嵌运行环境，并在退出后原子替换当前 `.app`（异常自动回滚）、重启并运行 `umem doctor --fix` 刷新启动器与客户端规则。若应用运行在只读磁盘镜像、App Translocation 隔离路径或无写权限目录，会自动提示原因并提供发布页手动下载入口。可在应用菜单关闭「自动检查更新」，或随时点「检查更新…」。

在仓库根目录运行 `python3 scripts/package_release.py --cli` 单独生成 CLI 包。两个发行包都位于 `dist/`。分发内容来自公开文件清单。

## 框架与数据

本仓库保存程序、空模板、通用记忆技能和合成数据测试。使用者的索引、条目和运行状态保存在单独的数据目录。可将同一份代码与不同的数据目录配合使用。

| 公开源码 | 每位使用者的私有数据目录 |
| --- | --- |
| `mcp/`、`manager/`、`scripts/` | `MEMORY.md` 和 L0–L4 五个条目目录 |
| `templates/`、内置的 `skills/unified-memory/` | `user-managed/` 和使用者自己的 `skills/` |
| `tests/` 及其虚构样本 | 本机运行状态位于 `~/.local/state/unified-memory/`（锁、回收站、恢复信息），不污染记忆仓库 |

## 从空库开始

在源码目录运行。使用默认目录时可以省略 `export`。要使用自定义目录，先将 `UNIFIED_MEMORY_ROOT` 指向仓库之外的路径。

```sh
export UNIFIED_MEMORY_ROOT="$HOME/my-private-memory"
python3 scripts/memoryctl.py init
python3 scripts/memoryctl.py doctor
python3 manager/manager.py
```

打开 http://127.0.0.1:8765/ ，新建一条 L1 方法并搜索标题。初始化可重复执行，已存在的索引和技能会保留。导入已有同格式库时直接指定其根目录，运行 doctor 检查索引。

## Agent 如何决定写什么

公开版的写入规约位于 [空库模板的 §0](templates/library.md)。它规定何时保存、何时跳过、如何选择 L0–L4、怎样合并已有主题，以及何时撤回或归档旧结论。`init` 把规约和三份条目模板放进新库。`connect` 将同一份公开规约写入 Claude Code、Codex、Gemini CLI 和 Antigravity 各自的接入指令。Cursor 通过全局 MCP 配置和本地技能目录接入。接入时只读取公开模板，个人索引和正文留在私有库。

从早期公开版升级时，在原数据目录配置下重跑 `init` 补齐缺少的模板，再对已接入的客户端重跑 `connect` 并重开会话。新规约随客户端指令生效，已有私有索引和自定义模板会保留。

## 接入客户端

### 导入客户端已有记忆

打开「客户端接入」，在客户端对应行使用「一键导入记忆」或「待确认与导入」。接入保留客户端自己的记忆设置。旧版本曾关闭 Codex 记忆时，「同步」可恢复仍由旧版管理的设置。

| 客户端 | 导入来源 |
| --- | --- |
| Codex | 自动读取 v1/v2 本地会话记忆和摘要，按会话去重。仅保留汇总时可导入汇总。 |
| Claude Code | 自动读取本机各项目的 Auto Memory，以及用户设置中指定的 `autoMemoryDirectory`。 |
| Gemini CLI | 选择记忆文件或粘贴原文；不自动扫描会话或 `GEMINI.md` 指令。 |
| Antigravity | 自动读取本机 Antigravity 和 Antigravity IDE 的 `knowledge/` Markdown。 |
| Cursor | 粘贴「设置 → Rules」里保存的记忆，或选择想导入的 `.mdc` 文件。 |
| WorkBuddy | 粘贴「设置 → 记忆与进化」的内容，或选择工作空间的 `MEMORY.md`。 |
| DeepSeek Harness | 选择已有的记忆文件或粘贴内容，审核后归层。 |

表中客户端都可导入 UTF-8 的 Markdown 或纯文本。待确认的副本留在本机，支持按来源搜索。核对原文并选定 L0–L4 后，点「确认归入所选层」写入个人库。此时该条才进入普通搜索和个人库 Git 同步。

命令行可以运行 `umem import-memory codex`、`umem import-memory claude` 或 `umem import-memory antigravity` 扫描本机。选择文件时用 `umem import-memory gemini --file memory.md`，客户端名称可换成表中任意一项对应的 `codex`、`claude`、`cursor`、`workbuddy`、`gemini`、`antigravity` 或 `deepseek`。归层在管理页完成。

### Gemini CLI

打开「客户端接入」，在 Gemini CLI 卡片点「接入」，或运行：

```sh
umem connect gemini --dry-run
umem connect gemini
gemini mcp list
```

接入将 `mcpServers.unified-memory` 合并到用户级 `~/.gemini/settings.json`，服务命令使用本机稳定启动器，参数指向当前选定的私有记忆库。默认在 `~/.gemini/GEMINI.md` 中加入托管指令块；如果设置了 `context.fileName`，会沿用其中安全的用户级指令文件名，不修改该设置或覆盖已有正文。遇到不安全或无法安全选择的指令路径时，接入会拒绝写入。启用的统一技能链接到 `~/.gemini/skills/`。

同一份 `settings.json` 中合并 Gemini CLI 的四个 Hooks：`SessionStart` 注入简短记忆上下文，`BeforeAgent` 记录本轮开始，`AfterTool` 记录工具活动并在必要时提醒阶段沉淀，`AfterAgent` 提醒复查本轮是否有值得保存的结论。已有设置、其他 MCP 服务和其他 Hooks 保留；已有信任策略、MCP 启用状态、Skills 与 Hooks 禁用设置不会被自动改成启用。配置存在不代表客户端已经允许加载，需要时请在 Gemini CLI 中按自己的选择启用。

重新打开 Gemini CLI 后，`gemini mcp list` 可以验证本地服务连接，不发起模型请求，也不需要模型 API Key。确认 `unified-memory` 已连接后，在新会话请求「用 Unified Memory 搜索我的记忆」，可在应用「读写动态」中核对 `Gemini CLI` 的实际调用。模型会话本身仍需要正常的 Gemini CLI 认证。

Gemini CLI 与 Antigravity 独立接入：前者使用 `~/.gemini/settings.json`、用户级指令和 `~/.gemini/skills/`，后者继续使用 `~/.gemini/config/plugins/unified-memory/` 插件目录。连接、同步或断开其中一个不会清理另一个的配置。需要解除 Gemini CLI 接入时，使用同一数据目录运行 `umem disconnect gemini`，或从其卡片断开；只移除托管内容并恢复备份，不删除私有记忆库。

Antigravity 的 Unified Memory 服务器注册在全局 MCP 列表，提前加载 `memory_libraries`、`memory_search`、`memory_read` 和 `memory_upsert` 供模型直接调用。插件的 `PreInvocation` Hook 会在新问题涉及既有项目、历史决定或个人偏好时，通过本地 MCP 搜索一次，并给模型提供最多三个可核对的条目引用。`Stop` Hook 在用户明确要求记住或设定长期偏好时发起记忆复盘，也会复盘有至少三次已完成的相关工具调用、且包含编辑、命令或网页检索的轮次。简短问答和明确要求跳过记忆的轮次直接结束。复盘写入通过 `memory_upsert`。复盘期间的文件写入和终端命令会被拦截，MCP 调用失败时模型报告未保存。

### DeepSeek Harness

在「客户端接入」的 DeepSeek Harness 卡片点「接入」，或运行 `umem connect deepseek`。应用通过官方 `@deepseek-ai/dsh-mcp-client` 把本地记忆服务加到 `~/.dsh/cordis.patch.yml`，已有插件配置会保留。Harness 使用自定义 `DSH_HOME` 时，请用同一个环境变量运行 `umem connect deepseek` 和 `umem disconnect deepseek`。重启 Harness 后，在新会话输入「用 Unified Memory 搜索我的记忆」，回到「读写动态」核对调用。可从同一卡片断开。 [DeepSeek Harness 官方记忆 MCP 指南](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/user/guide/mcp-memory.zh.md)

### Claude Desktop

使用 Claude 桌面版（包括标准版 `Claude` 与 `Claude-3p`）时，打开 Unified Memory 的「客户端接入」，在 Claude Desktop 一行点「接入」，或运行 `umem connect claude-desktop`。应用会将 `unified-memory` 合并到 `claude_desktop_config.json`（macOS 自动识别 `~/Library/Application Support/Claude/` 或 `Claude-3p/`，也可用 `CLAUDE_DESKTOP_CONFIG` 显式指定路径），已有配置会保留。重启 Claude Desktop 后，在新会话中即可使用 Unified Memory，可从同一行断开。

### WorkBuddy 和其他客户端

使用腾讯 WorkBuddy 桌面版时，打开 Unified Memory 的「客户端接入」，在 WorkBuddy 一行点「接入」。应用将 `unified_memory` 合并到用户级 `~/.workbuddy/mcp.json`，其他项目也能使用。命令行等价操作为 `umem connect workbuddy`。在 WorkBuddy 会话中输入「用 unified_memory 搜索我的记忆」，即可在「读写动态」核对实际调用。可从同一行断开。[WorkBuddy 官方 MCP 配置说明](https://www.codebuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/MCP-Guide)

以下以 Codex 为例。接入会更新该客户端的指令与 MCP 配置，命令指向本机的稳定启动器，参数指向当前选定的数据目录。客户端重新启动后能继续找到该库。

```sh
python3 scripts/memoryctl.py connect codex --dry-run
python3 scripts/memoryctl.py connect codex
```

需要解除接入时，在相同数据目录配置下运行 `python3 scripts/memoryctl.py disconnect codex`。更换数据目录时先解除旧接入。自己的技能放在数据目录的 `skills/<名称>/SKILL.md`，可通过管理页或 CLI 启用、停用和同步。

技能使用的共享文档也可以留在私有库。例如在 `skills/resources.json` 写入 `{"report-helper": ["shared-guides"]}`，并在 `skills/shared-guides/` 放置文档。启用 report-helper 时，客户端会同步挂载该资源目录。多个技能可以引用同一资源。

当客户端未全量挂载技能库或技能来自共享库/其他设备时，可通过 MCP 工具 `memory_skills`（`search` / `list` / `read` / `install`）或 CLI `umem skill search` / `umem skill install` 按需发现并加载/安装合适技能。在自动激活模式下，客户端 Hook 会在用户提问高置信命中未安装技能时主动提示模型先向用户说明用途并询问是否安装或仅本次临时加载：仅本次临时加载通过 `read` 读入上下文；永久安装默认先返回只读安装计划，必须在用户明确同意后传 `confirm=true`（CLI 传 `--yes`）才会落盘，且不会覆盖已有独立技能目录。

## 多设备与团队共享（Git 同步与多库挂载）

支持将个人库绑定到私有 Git 仓库（GitHub / Gitee / 自建 Gitea 等）实现多设备同步，同时按库挂载只读（`ro`）或共写（`rw`）的团队共享库。共享库默认仅开放 `L1 / L3 / L4`，不会改写本机 `L0` 红线与 `L2` 个人偏好。

`memory_search` 和 `umem search` 默认搜索个人库和已挂载的可用共享库。只搜个人库时，MCP 可传 `library="personal"`，CLI 可传 `--library personal`。也可以指定共享库的挂载 ID。

**第一次用桌面版同步 GitHub**

- 备份自己的记忆时，在「共享与同步 → 个人主库跨设备同步」粘贴自己有写权限的仓库 HTTPS 地址，点「连接并同步」。已绑定的库点「立即同步」。首次需要凭据时，按系统浏览器的 GitHub 授权提示操作，回到应用看结果。后续同步可复用 macOS 钥匙串中的凭据。新设备上的默认空库也能直接接入自己已有的远端记忆库。
- 加入已有团队库时，先用自己的 GitHub 账号接受仓库邀请，再到「挂载新的共享记忆库」粘贴团队仓库 HTTPS 地址，选择只读或共写。应用将它克隆到独立目录，个人记忆仍在个人库中。向团队仓库推送需要 GitHub 写权限。
- 想先确认能否访问，可以先「仅保存地址」，再点库卡片上的「连接 GitHub（仅验证）」。这一步只读取远端引用。

```sh
# 1. 为个人主库绑定私有 Git 远端并同步
python3 scripts/memoryctl.py sync setup personal --remote-url https://github.com/you/my-memory.git
python3 scripts/memoryctl.py sync run personal

# 2. 挂载团队共享库（支持自动克隆，按需选 ro 或 rw）
python3 scripts/memoryctl.py mount add team-kb --path ~/UnifiedMemory-Team --label "研发共享库" --mode rw --git git@gitee.com:team/memory-kb.git
python3 scripts/memoryctl.py sync run all
```

也可以直接在 Web 管理页顶部点击「共享与同步」图形化配置远端、增删共享库，或在条目页一键将个人记忆分享到共享库；多端同时改同一篇条目时，系统会保留冲突副本并在管理页提供行级 Diff 对比与一键合并。

## 验证与分发

运行 `python3 -m unittest discover -s tests -v`。回归测试在临时目录生成样本，并为客户端配置使用独立的临时 HOME。

发布源码仓库或从该仓库打包。备份个人记忆时备份数据目录。模板中写入示范格式，测试中使用虚构数据。

运行 `python3 scripts/package_release.py` 生成 `unified-memory-starter.zip`。打包脚本仅从源码根目录逐个读取清单中的文件，新增公开组件时同步更新清单。

## 许可证

本项目以 MIT 许可证发布，见 `LICENSE`。随桌面应用分发的 Git 和 Git Credential Manager 沿用各自的许可证，见 `desktop/licenses/`。


### 按需使用统一记忆（仅 skill 模式）

在控制 App 的「客户端接入」页，将「统一记忆启用方式」切换为「仅 skill 模式」。设置只作用于本机，会同步更新已接入客户端的受管规则、移除自动记忆 hooks，并保留 MCP 工具和技能分发；新接入客户端也沿用该设置。切换后重启客户端或打开新会话，以刷新缓存的规则、技能描述和 MCP 提示。

仅 skill 模式下，普通任务不会自动搜索、读取、写入记忆或提醒沉淀。只有用户手动调用 `unified-memory` 技能，或明确要求「使用统一记忆 / 统一内存 / Unified Memory」时，才在当前请求内按技能和 `MEMORY.md` §0 使用记忆。其他技能调用不会启用统一记忆。Git 同步与控制 App 中的主动操作仍可使用。

CLI：`umem activation` 查看设置；`umem activation skill-only` 开启；`umem activation automatic` 恢复自动模式。已有安装默认保持自动模式。客户端同步失败时保留所选模式并列出失败项，可再次执行命令重试；不自动接入尚未配置的客户端。

此开关控制集成规则、hooks 和工具提示，不是按用户原话鉴权的存储访问控制。MCP 不掌握完整用户意图；明确调用后的读写工具仍正常工作。
