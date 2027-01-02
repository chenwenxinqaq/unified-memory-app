# Unified Memory

**English** · [简体中文](#中文说明)

Local Markdown memory for AI coding agents. Claude Code, Codex, Cursor, WorkBuddy, Gemini CLI, Antigravity and DeepSeek Harness read and write the same library through a local MCP server. Entries are plain Markdown files in five layers (L0 constraints, L1 methods, L2 preferences, L3 project snapshots, L4 archive). You can search them in Chinese or English, edit them in the desktop app, and sync them through your own Git repository. The library stays local unless you enable sync or share entries with an agent. The desktop app checks GitHub for updates once a day. You can disable this in the app menu. Live Antigravity quota checks use the signed-in CLI and are off by default.

![English desktop library showing a mobile usability review](docs/images/desktop-list-en.png)

### Quick start (macOS, Apple silicon)

1. Download `Unified-Memory-macOS-arm64.zip` from the [latest release](https://github.com/chenwenxinqaq/unified-memory-app/releases/latest), unzip it and move **Unified Memory.app** to Applications.
2. Open the app. It creates your personal library at `~/UnifiedMemory`.
3. To switch from Simplified Chinese to English, open **显示与快捷键** (the sliders in the upper right) and select **English** under **界面语言 · Language**.
4. Open **Clients** and click **Connect** for each agent you use. Restart the agent and ask it to "search my memory with Unified Memory".

**If 0.1.51 cannot open and mentions `backend.json`**, quit the app and replace only **Unified Memory.app** with version 0.1.52 or newer from the [latest release](https://github.com/chenwenxinqaq/unified-memory-app/releases/latest). Keep your library, Application Support folder and custom backend. If prompted, choose **Use Built-in Version** to refresh local launchers with the bundled runtime. Custom extensions may be unavailable. Your configuration is preserved and checked again on every launch, even if you remember the choice. Restart your AI clients or reconnect MCP after switching.

### Web manager

On Linux or without the desktop app, download `unified-memory-cli.tar.gz` from the same release. You’ll need Python 3.9+ and Git. Extract the archive and run `./bin/umem web` from the extracted directory. If the CLI is already installed, run `umem web`. Open the URL printed in the terminal. Press Ctrl+C to stop the server.

The web and desktop apps use the same language menu. Choose **System** to use Simplified Chinese for Chinese locales and English otherwise. Changing the language leaves your memories and drafts untouched.

In **Display & shortcuts**, choose **Classic** (default) or **Bento** under **Theme**. Both themes support automatic, light and dark color modes. The browser or desktop app remembers your choice locally.

### Choosing a library for new memories

Under **Sharing & sync**, edit a writable library’s description to explain what belongs there and what to exclude. It follows the library through Git. Use **Local scope** to narrow the description on this device or supply one when the library has none. Agents use both when choosing a single destination. Read-only and undescribed shared libraries are skipped. Private notes and ambiguous matches stay in your personal library. Existing entries stay where they are.

### Desktop screenshots

| Search | Entry detail |
| --- | --- |
| ![Search](docs/images/desktop-search-en.png) | ![Detail](docs/images/desktop-read-en.png) |
| **Filter entries** | **Create a memory** |
| ![Filters](docs/images/desktop-filters-en.png) | ![Editor](docs/images/desktop-new-en.png) |

Screenshots show an English demo library.

## 中文说明

[English](#unified-memory) · **简体中文**

用一套 Markdown 记忆库为 Claude Code、Codex、Cursor、WorkBuddy、Gemini CLI、Antigravity 和 DeepSeek Harness 提供上下文。框架包含本地 MCP 服务、中文全文与时间检索、Web 编辑和归档、技能管理、客户端接入与配置恢复。需要 macOS 或 Linux、Python 3.9 以上，仅使用标准库。

![中文桌面工作台，右侧显示移动端体验复查笔记](docs/images/desktop-list.png)

| 搜索记忆 | 查看详情 |
| --- | --- |
| ![搜索工作台相关记忆](docs/images/desktop-search.png) | ![查看图谱检索的迭代计划](docs/images/desktop-read.png) |
| **筛选记忆** | **新建记忆** |
| ![展开筛选条件](docs/images/desktop-filters.png) | ![新建记忆编辑器](docs/images/desktop-new.png) |

截图使用中文示例库。网页和桌面端均可在右上角的「显示与快捷键」中切换界面语言，记忆正文和草稿保持原样。

CLI、Web、Electron 和 MCP 共用[本地记忆引擎](docs/engine.md)。环境过滤、检索评分和写入规则集中维护。浏览器与桌面端共用管理器，桌面端另外负责窗口、托盘和系统菜单。

## 桌面版和命令行版

已安装 CLI 的用户，在任意目录运行一条命令即可打开网页管理器。

```sh
umem web
```

浏览器会自动打开。终端首行显示实际地址，服务只监听本机 `127.0.0.1`。默认端口为 8765，若被占用则自动换到空闲端口。保持终端运行，按 Ctrl+C 停止。首次使用且没有配置库路径时，会在默认目录 `~/UnifiedMemory` 不存在时创建个人库。

| 需求 | 命令 |
| --- | --- |
| 仅启动服务，自己打开地址 | `umem web --no-open` |
| 指定端口，繁忙时提示退出 | `umem web --port 9000` |
| 让系统选择空闲端口 | `umem web --port 0` |
| 临时使用另一个已有的个人库 | `umem web --memory-root "$HOME/my-private-memory"` |
| 在切换菜单中增加本地对照库 | `umem web --also-root "$HOME/another-library"` |

macOS 桌面版使用 Electron。Apple 芯片发行包为 `Unified-Memory-macOS-arm64.zip`。先将解压出的 **Unified Memory.app** 移到用户的 Applications 目录，再打开。应用内置 Python、Git 和 Git Credential Manager，首次打开会初始化个人库。

Web 和桌面版共用记忆工作台。宽屏左侧选库与视图，中间搜索，右侧检视。默认先展示 L0 约束和 L3 项目，再列出 L1 方法、L2 偏好和 L4 归档。点「时间流」按时间浏览，搜索时默认按相关度排序。窗口宽度达到 600 像素时，左侧导航可与右侧页面并排显示。点顶部的侧栏按钮可以收起或展开目录。更窄的窗口使用底部导航，点「更多」可展开完整菜单。返回列表时保留筛选条件。

- **快速抽查**　宽屏按 ↑ 或 ↓ 连续切换条目。点顶部「搜索与跳转」或按 ⌘K / Ctrl+K 可跨库查找。列表上方的搜索框只查当前列表。
- **阅读与编辑**　点正文上方的目录可跳到对应小节。打开「专注阅读」后按 Esc 退出。编辑时可切换到 Markdown 预览，空间足够时还能点「分栏」边写边看。按 ⌘S 或点保存按钮提交修改。
- **显示与快捷键**　在右上角的「界面主题」中选择经典（默认）或 Bento。两套主题都可单独设置自动、浅色或深色模式，调整列表间距和动态效果。界面支持简体中文（默认）、English 或跟随系统。跟随系统时，中文环境显示简体中文，其他环境显示英文。切换界面语言不会翻译记忆内容或改写草稿。显示偏好保存在当前浏览器或桌面端。
- **待我关注**　汇总本库待确认的 L0 提议、近 7 天 AI 新写入且尚未核实的当前版本、临近到期或已过期的记忆，以及同步问题。点开提议先核对差异，再决定是否生效。
- **AI 近期命中**　只统计近 7 天可识别的 AI 客户端成功搜索或读取本库可见条目的次数。同次调用中重复引用一条记忆只计一次。命中无法证明模型采纳了内容。左下角显示近期活跃端数，点环境编号可查看口径，Web 还会列出本地路径。
- **读写动态**　趋势图按本地日期统计最近七天的成功调用，待审批的提案尚未生效，不计入成功写入。旧日志没有环境编号时，单独展示每天成功读写的次数和有记录的用量估算。旧记录不会归给当前环境中的任何条目。已打开的 AI 客户端需要重启或重连 MCP，使用新版服务后产生的读写才带环境编号。
- **适用范围**　检视器会分别展示检索摘要、正文和关联记忆。个人库可编辑的 L1–L3 标准条目可以在属性栏切换范围，确认前先核对全文能否跨环境使用。他机记忆只读，环境编号不会阻止 Git 同步。

独立命令行包为 `unified-memory-cli.tar.gz`，适用于有 Python 3.9+ 和 Git 的 macOS / Linux。解压到固定目录后运行：

```sh
cd unified-memory-cli
./bin/umem web
```

如需直接在终端操作，可在另一个终端进入同一目录运行以下命令。

```sh
./bin/umem list
./bin/umem search "部署"
./bin/umem doctor
./bin/umem upgrade --check
```

`umem read` 接受上一条结果的 `ref`。`umem write --help` 给出写入所需字段，可用 `--body` 或 `--body-file -` 传入 Markdown。独立安装的 CLI 包可随时运行 `umem version` 查看版本、运行 `umem upgrade` 经 SHA-256 校验与自检后原地原子升级（桌面版自带的 CLI 或 Git 源码仓库会被自动保护，避免误覆盖）。把 `bin/umem` 链接到 PATH 中的个人 bin 目录即可从任何目录调用。独立使用 CLI 时，GitHub HTTPS 浏览器登录需要可在 PATH 中找到的 Git Credential Manager，或已安装到 Applications 的桌面版。已有 Git 凭据也可继续使用。

网页工作台左下角的「检查更新」可以查看可用版本。独立 CLI 安装可以在网页确认升级，校验完成后，管理端会以原端口重新启动，页面会在连上新版后刷新。Git 源码和桌面应用按各自的方式升级。

桌面版会常驻 macOS 菜单栏：关闭窗口不会退出，菜单栏图标可打开读写动态、共享与同步，并提供「开机自动启动」开关（首次打开会询问一次）。

### 桌面和独立 CLI 一起升级

从 0.1.41 起，macOS 桌面版升级后首次启动时，会把已安装的官方独立 CLI 同步到桌面当前版本。它使用已校验应用包内的同一套文件，无需再次联网。桌面启动器仍指向桌面运行时。没有独立 CLI 时不会额外安装，已有更高版本时不会降级。

应用优先检查 `~/.local/bin/umem` 或 `~/bin/umem` 指向个人主目录内的 `bin/umem` 链接，否则检查 `~/.local/opt/unified-memory-cli`。支持原版 0.1.37 至 0.1.40 以及之后带文件校验记录的独立包。源码仓库、有本地改动的目录或无法确认来源的包保持原样。其他自定义位置请自行运行 `umem upgrade`。

CLI 通过环境握手和管理端自检后才会交换目录。若桌面提示「CLI 待核对」，用 `umem version` 检查版本和实际路径，先备份本地修改。已打开的 AI 客户端仍需重连 MCP 或重启，从 0.1.42 起，独立 Web 服务检测到完整新版 CLI 后，会等同步任务和在途请求结束，再保留原端口与库路径重启。桌面端不再探测或打断 8765 端口上的其他服务。更早的网页进程没有自动重启能力，下次启动时使用新版本。

### 稳定入口

客户端的 MCP 与 Hook 配置不会直接指向源码目录或 `.app` 包内部，而是指向固定启动器 `~/Library/Application Support/Unified Memory/bin/`（Linux 为 `~/.local/share/unified-memory/bin/`）下的 `umem-mcp`、`umem-hook`、`umem`。启动器由 `memoryctl connect`、桌面版每次启动或 `memoryctl install-shims` 自动刷新；应用被移动或升级后，若记录的运行时已消失，启动器会回退到 `~/Applications`、`/Applications` 里的应用包，仍找不到则明确报错而不是静默失效。旧版直接写入 python 与 `server.py` 路径的配置会被识别为「待同步」，点「同步」即可迁移。

CLI、桌面版、Web 管理器以及 MCP 和 Hook 均可通过进程环境变量 `UNIFIED_MEMORY_ROOT` 指定个人记忆库目录，默认使用 `~/UnifiedMemory`。请使用绝对路径，并在启动应用或客户端前设置该变量。从终端执行的 `export` 只影响从该终端启动的进程。

客户端通过稳定启动器运行 MCP 和 Hook 时，环境变量优先于接入时保存的路径。去掉变量后，客户端会继续使用接入时保存的目录。要让接入规则和本地技能链接也指向新库，可用相同环境重新同步客户端。

Codex 默认向 MCP 转发 `UNIFIED_MEMORY_ROOT`、`UNIFIED_MEMORY_ENV_ID`、`UNIFIED_MEMORY_STATE_DIR`、`XDG_STATE_HOME`、`UNIFIED_MEMORY_CONFIG_DIR` 和 `XDG_CONFIG_HOME`。重新接入时会更新旧版自动生成的名单。自定义的 `env_vars` 会原样保留，运行 `umem doctor` 可查看缺失项。配置目录决定了加载哪些共享库。

Antigravity 的 Hook 会核对宿主环境和已注册的 MCP。编号、库根、状态目录或配置目录不一致时，Hook 会暂停自动注入和复盘。用 `umem doctor` 查看差异，核对 `~/.gemini/config/mcp_config.json` 中的 `env`，修正后重启客户端。

桌面窗口单独分配回环端口，原有的 8765 网页可以继续使用。已有 CLI 源码安装的用户，可在 macOS 的 `~/Library/Application Support/Unified Memory/backend.json` 配置 `framework` 和 `python` 两个绝对路径，让应用沿用同一份已升级的源码和解释器；新安装默认使用包内运行时。

**若 0.1.51 打不开并提示核对 `backend.json`**，请退出应用，直接从[发布页](https://github.com/chenwenxinqaq/unified-memory-app/releases/latest)下载 0.1.52 或更新的 Mac 包，解压后替换原来的 **Unified Memory.app**。保留记忆库、应用支持目录和自定义后端。重新打开后，若自定义后端未通过启动前校验，可选「使用内置版本」或「退出」。

内置版本使用应用随附的完整框架和 Python，会刷新本机的 CLI、MCP 和 Hook 启动器。自定义扩展可能暂时不可用。应用保留 `backend.json`，重启时优先复查自定义后端。即使勾选了记住选择，更新完整的自定义框架并重启后，兼容的配置也会自动恢复使用。请在切换后重启 AI 客户端或重连 MCP。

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
./bin/umem init
./bin/umem doctor
./bin/umem web
```

在自动打开的页面中新建一条 L1 方法并搜索标题。初始化可重复执行，已存在的索引和技能会保留。指定路径找不到库时，先检查挂载状态，确认需要新建后再运行 `umem init`。

## Agent 如何决定写什么

公开版的写入规约位于 [空库模板的 §0](templates/library.md)。它规定何时保存、何时跳过、如何选择 L0–L4、怎样合并已有主题，以及何时撤回或归档旧结论。`init` 把规约和三份条目模板放进新库。`connect` 将同一份公开规约写入 Claude Code、Codex、Gemini CLI 和 Antigravity 各自的接入指令。Cursor 通过全局 MCP 配置和本地技能目录接入。接入时只读取公开模板，个人索引和正文留在私有库。

从早期公开版升级时，在原数据目录配置下重跑 `init` 补齐缺少的模板，再对已接入的客户端重跑 `connect` 并重开会话。新规约随客户端指令生效，已有私有索引和自定义模板会保留。

## 接入客户端

**先设置全局配置，再按客户端微调。** 初始配置启用 MCP 服务、指令规则、同步 Skills、启动摘要或调用前检索、回合复盘，并在回合复盘下启用 AGY 静默复盘。默认关闭提问时推荐技能和任务中提醒。仅接入客户端支持的项目。

1. 在「客户端接入」点「编辑全局配置」，选择需要的组件并保存。配置保存在本机配置目录的 `client-defaults.json`，不会改动已接入的客户端。
2. 勾选已安装且尚未接入的客户端，点「一键接入」直接应用。系统跳过客户端不支持的组件。如果只选同步 Skills，不支持技能同步的客户端不会加入这一批。也可以点「逐个预览」先检查和调整。
3. 已接入的客户端保留独立配置。点「重新配置」单独调整，或点「套用全局配置」载入当前默认值，再预览并应用。「与全局不同」只表示选择有差异。更改全局配置不会把它们改回去。
4. 保存后重启相应客户端或新建会话。仅 skill 模式仍会暂停自动 Hook。

- 「仅 MCP」只保留受管的记忆服务。「关闭全部 Hook」只撤下 UniMem 的自动事件，保留当前规则与技能选择。也可以批量关闭多个客户端的 Hook。
- 只开回合结束复盘时，部分客户端需要额外事件计时、计数或限制复盘工具。预览会列出这些事件。关闭复盘会同时移除不再需要的辅助事件。
- 关闭 MCP 会连带关闭记忆指令和 Hook。可单独同步独立技能，跳过内置记忆技能和在 `SKILL.md` 文件头声明 `requires_unified_memory: true` 的技能。
- 关闭 Hook 后，Agent 仍可主动使用 MCP。本机「仅 skill 模式」会暂停全部已选 Hook，切回自动模式时只恢复先前选中的项目。

命令行省略选项时，已有接入沿用单独配置，首次接入使用本机全局配置。显式指定 `--preset standard` 可使用无 Hook 组合，还可选 `--preset mcp` 或 `--preset full`。用 `--components` 指定完整的目标组合，支持的项目因客户端而异。以下示例只预览，去掉 `--dry-run` 后才应用。

```sh
umem connect codex --preset mcp --dry-run
umem connect claude --components mcp,instructions,skill,start --dry-run
umem connect cursor --components mcp,stop --dry-run
umem connect gemini --components skill --dry-run
umem connect antigravity --components mcp,instructions,skill,start,stop,quiet --dry-run
```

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

选择完整接入后，同一份 `settings.json` 中会合并 Gemini CLI 的四个 Hooks：`SessionStart` 注入简短记忆上下文，`BeforeAgent` 记录本轮开始，`AfterTool` 记录工具活动并在必要时提醒阶段沉淀，`AfterAgent` 提醒复查本轮是否有值得保存的结论。已有设置、其他 MCP 服务和其他 Hooks 保留；已有信任策略、MCP 启用状态、Skills 与 Hooks 禁用设置不会被自动改成启用。配置存在不代表客户端已经允许加载，需要时请在 Gemini CLI 中按自己的选择启用。

重新打开 Gemini CLI 后，`gemini mcp list` 可以验证本地服务连接，不发起模型请求，也不需要模型 API Key。确认 `unified-memory` 已连接后，在新会话请求「用 Unified Memory 搜索我的记忆」，可在应用「读写动态」中核对 `Gemini CLI` 的实际调用。模型会话本身仍需要正常的 Gemini CLI 认证。

Gemini CLI 与 Antigravity 独立接入：前者使用 `~/.gemini/settings.json`、用户级指令和 `~/.gemini/skills/`，后者继续使用 `~/.gemini/config/plugins/unified-memory/` 插件目录。连接、同步或断开其中一个不会清理另一个的配置。需要解除 Gemini CLI 接入时，使用同一数据目录运行 `umem disconnect gemini`，或从其卡片断开；只移除托管内容并恢复备份，不删除私有记忆库。

### Antigravity 的检索和复盘

全局配置和 Antigravity 单独配置中，「AGY 静默复盘」是「回合复盘」的子项，初始均开启。关闭回合复盘会清除并禁用子项。检索与技能推荐不依赖复盘。桌面端会隐藏检索提示，静默复盘只改变复盘时机。

| 配置 | 桌面行为 |
| --- | --- |
| 调用前检索 `start` | 每轮最多检索一次，命中后附加隐藏的记忆引用 |
| 提问时推荐技能 `prompt` | 默认关闭。与检索共用 `PreInvocation`，可独立开启 |
| 回合复盘 `stop` | 关闭静默复盘时，符合条件的回合由 `Stop` 追加一轮检查 |
| AGY 静默复盘 `stop,quiet` | 满足条件后，下一次 `PreInvocation` 给模型一次隐藏提醒。`Stop` 直接放行 |

命令行中 `quiet` 必须与 `stop` 一同指定。旧版只选检索和静默的配置仍然只做检索，不会因此开启复盘。已保存的配置优先于默认值。

`SessionStart` 发生在会话开始时。`PreInvocation` 在每次调用模型前触发，一轮内可能发生多次。检索按用户轮次去重，最多提供三个记忆引用。用户明确要求记住某事、设定长期偏好，或本轮完成至少三次相关工具调用且包含编辑、命令或网页检索时，复盘才可能触发。明确要求跳过记忆时不发复盘提醒。

静默提醒无法预测哪次调用会产生最终回答。如果符合条件后没有下一次调用，或者模型没有执行检查，结束时不会追加复盘。隐藏提示仍会进入模型上下文，工具活动、权限确认和必要的失败说明仍可见。桌面和终端共用插件。终端保留原复盘时机，独立复盘期间通过 `PreToolUse` 限制工具。桌面静默复盘在原任务中进行，不会把整个任务限制为只能调用记忆工具。复盘保存仅使用 Unified Memory MCP。

同一 MCP 连接只需在首次使用、重连或环境变化时单独核对 `memory_libraries`。默认精简返回仍含个人库三项身份字段、可用性和错误，传 `compact=false` 可看完整权限和同步信息。`memory_search`、`memory_list` 与 `memory_read` 的 `scope` 明确区分 local 和 global。通用条目的增量写入也须显式传 global。

`umem usage` 的 `session_injections` 统计带上下文的会话开始和 Antigravity 轮次注入。`pre_invocation_outcomes` 单列轮次结果，未命中不计注入。排查首调等待时，按本机审计中的进程号对照 initialize、firstRequest 和工具结果，注意区分 Hook 辅助进程和客户端连接。没有请求记录时先检查客户端工具审批和连接。诊断不会给任何工具自动授权。

中文自然问句在没有常规结果时，可通过两个独立的概念线索补充弱匹配。具体数值和属性问题会过滤缺少相应证据的候选。弱匹配需核对原文，不用于自动注入或同名写入判断。

### 查证项目会话

在个人工作台「客户端接入 → 历史会话回查」选择跨所有项目、仅当前项目或关闭回查。**没有保存过回查设置时，默认允许 Agent 通过 MCP 跨项目检索，旧版升级后也适用。** 来源跟随本机已接入 UniMem MCP 的 Codex、Antigravity、Claude Code 和 DeepSeek Harness。没有可用来源时暂停检索。也可以手动选择来源、排除目录和更新本机索引。使用 `umem session status` 查看实际设置，不扫描原始对话。

旧版按目录授权及仅 CLI 的设置继续有效。保存来源不会开启 MCP。主动选择全局检索范围会启用 MCP 并替换独立目录授权。Agent 可用 `session_search` 找相关对话，再用 `session_read` 核对上下文和后续更正。所选来源的片段可能随客户端请求发给模型。原话不能作为新的操作授权。普通记忆检索不会自动查询会话。[配置和撤销说明](docs/session-evidence.md)

### Agent 用量和套餐快照

「Agent 用量」默认关闭。启用后按设置的间隔读取本地文件。「用量趋势」可查看近 7 天、近 30 天或全部记录，选择「全部」时按月汇总。「套餐额度」单独列出各客户端可用的额度读数、来源和重置时间。切换视图复用当前快照。Codex、Claude Code、DeepSeek Harness 和所有客户端的 Token 统计都只读取本机文件。CLI 的 `umem quota status` 仅读取本地日志和缓存。`umem usage` 单独统计记忆工具返回的上下文。

如需联网查询，在「Agent 用量 → 设置」同时勾选 Antigravity 和「联网查询 Antigravity 额度」。用量页可见且窗口有焦点时，首次到期即调用 [`agy usage --json`](https://antigravity.google/docs/cli/commands/usage/)，以后每 15 分钟查询一次。切到后台或离开页面后停止发起新查询，回到前台只补一次到期查询。「刷新」可手动查询，30 秒内复用结果。多个标签和本机管理器共享查询锁和冷却时间。该间隔独立于本地文件轮询。

使用已登录的 Antigravity CLI（1.5.22 或更高）当前账号，可能与桌面账号不同。只保存额度组、窗口读数和刷新状态，失败时标记并保留最近 24 小时的上次成功读数。切换账号后可清除缓存再刷新。关闭联网查询后恢复读取可选本地快照。不改动客户端状态栏，MCP 和后台任务不会触发查询。

Codex 的会话日志包含 `rate_limits`。其余三家的会话文件能统计 Token，无法据此推算套餐百分比。可选快照放在本机配置目录下的 `quota/`（默认 `~/.config/unified-memory/quota/`），可只保留下表字段。应用不会自动生成或同步这些文件。

| 文件 | 读取内容 |
| --- | --- |
| `antigravity.json` | [Antigravity 用量导出](https://antigravity.google/docs/cli/commands/usage/)的 `command.name=usage`、`command.data.groups[].name` 和 `buckets[]`，或 [CLI 状态栏](https://antigravity.google/docs/cli/statusline/) 的 `quota` 对象。只显示提供剩余比例的窗口。 |
| `claude.json` | [Claude Code 状态栏](https://code.claude.com/docs/en/statusline)中的 `rate_limits.five_hour` 和 `rate_limits.seven_day`，各含已用百分比和可选重置时间。 |
| `deepseek.json` | [DeepSeek API 余额](https://api-docs.deepseek.com/api/get-user-balance/)的 `balance_infos[]` 中的币种与总余额。该数值属于导出的 API 账号，不代表 Harness 套餐百分比。 |

仅保存需要的用量字段，避免保存完整状态栏输入、账号信息或凭据。每家只读取一个快照，切换账号时请更换或移除旧文件。按文件修改时间和可选的 ISO 8601 格式 `observed_at` 中较早的时间计算，超过 24 小时停止展示。已过重置时间的窗口不参与汇总和预警。清除扫描缓存会保留手动放入的快照。

### DeepSeek Harness

在「客户端接入」的 DeepSeek Harness 卡片点「接入」，或运行 `umem connect deepseek`。应用通过官方 `@deepseek-ai/dsh-mcp-client` 把本地记忆服务加到 `~/.dsh/cordis.patch.yml`，已有插件配置会保留。同步时在 `$DSH_HOME/AGENTS.md`（默认 `~/.dsh/AGENTS.md`）维护独立指令块，断开时移除该块。自动模式下，在新会话问「我最近在做什么」会提示模型先核对近期记忆。仅 skill 模式仍需明确启用。Harness 使用自定义 `DSH_HOME` 时，请用同一个环境变量运行 `umem connect deepseek` 和 `umem disconnect deepseek`。重启 Harness 后，在新会话输入「用 Unified Memory 搜索我的记忆」，回到「读写动态」核对调用。可从同一卡片断开。 [DeepSeek Harness 官方记忆 MCP 指南](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/user/guide/mcp-memory.zh.md)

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

### 按需安装、更新和卸载技能

用 MCP 工具 `memory_skills` 的 `list`、`search`、`read` 浏览技能。自动模式下，Hook 只推荐高置信匹配的未安装技能。仅本次使用可选择 `read`。同名技能可以用 `library` 或 CLI 的 `--library` 指定来源。使用 `trigger_keywords` 可以在 SKILL.md 的 frontmatter 中声明触发词，支持列表和以顿号或逗号分隔的短语。

```sh
umem skill search report-helper --client codex --uninstalled
umem skill install report-helper --client codex
umem skill install report-helper --client codex --yes
umem skill disable report-helper --client codex
umem skill enable report-helper --client codex
umem skill install report-helper --scope workspace --workspace "$PWD" --mode copy --yes
umem skill update report-helper --scope workspace --workspace "$PWD"
umem skill uninstall report-helper --scope workspace --workspace "$PWD" --yes
```

- `install`、`update` 和 `uninstall` 默认只预览，用户同意后用 `confirm=true` 或 CLI 的 `--yes` 执行。MCP 只允许操作当前会话客户端。安装或更新共享技能、覆盖已有目标还需要独立确认。收到 `approval_required` 时由用户在本机终端运行 `cli_argv` 中的命令，核对来源、路径与 SHA-256 后输入 `approve`。非交互调用不能批准。
- 各客户端默认软链，创建链接失败自动降级为复制。Antigravity 只挂载到 `~/.gemini/config/plugins/unified-memory/skills/`，同名旧副本需手动核对。DeepSeek 使用 `$DSH_HOME/skills`，默认 `~/.dsh/skills/`。软链会直接使用源库后续改动。冻结团队快照或需要提交到项目时使用 `--mode copy`。更新会检查源与本机内容，保留本机改动，卸载仅移除可确认归属的安装。
- 项目安装写入 `.agents/skills/`。工作区必须是进程当前目录，或由启动进程通过 `UNIFIED_MEMORY_WORKSPACES` 列出的绝对目录（macOS/Linux 用冒号分隔）。拒绝通过目录软链转移写入。
- 本机状态根目录默认是 `~/.local/state/unified-memory/`，可用 `UNIFIED_MEMORY_STATE_DIR` 指定。安装清单在 `global/.state/skill-installs.json`，开关在 `libraries/<库路径摘要>/.state/disabled.json`。首次接入或修改时沿用旧 `skills/disabled.json`，不回写旧文件。省略 `--client` 可统一设置本机各客户端。
- 自动 Git 提交只包含内置技能的 SKILL.md。自定义技能源码和资源请自行用 Git 管理。已经手动提交到记忆库分支的文件仍会随该分支推送和拉取。

## 多设备与团队共享（Git 同步与多库挂载）

支持将个人库绑定到私有 Git 仓库（GitHub / Gitee / 自建 Gitea 等）实现多设备同步，同时按库挂载只读（`ro`）或共写（`rw`）的团队共享库。共享库默认仅开放 `L1 / L3 / L4`，不会改写本机 `L0` 红线与 `L2` 个人偏好。

`memory_search` 和 `umem search` 默认搜索个人库和已挂载的可用共享库。只搜个人库时，MCP 可传 `library="personal"`，CLI 可传 `--library personal`。也可以指定共享库的挂载 ID。

### 按描述自动选择写入库

在「共享与同步」打开可写库的「编辑记忆库描述」。例如，团队库可以写“收录已复验的推理性能优化与排障方法，排除内部日志、个人路径和临时进度”。描述限 400 字，保存在库根目录的 `LIBRARY-DESCRIPTION.md`，按该库的 Git 设置同步。团队成员能看到共享库描述。

在「修改挂载与同步设置」填写「本机挂载说明」可进一步缩小范围，例如“仅限编译器的性能问题”。库本身没有描述时，本机说明可单独作为分类依据。它只保存在本机的 `mounts.json`。CLI 的 `mount add` 和 `mount update` 也接受 `--description`，传空字符串可清除本机说明。

```sh
umem mount update team-kb --description "仅收录已验证的编译器性能优化方法"
```

- AI 根据 `memory_libraries` 的描述、挂载权限和允许层级选一个库。已有同主题记忆时优先在仍适合的原库更新。多个库都匹配时选范围最具体的一个。没有唯一匹配、涉及个人信息或依赖本机环境时，留在个人库。描述只提供分类线索，不能授予权限。
- 自动写共享库仅适用于已验证、已脱敏、跨环境通用的 L1、L3、L4。只读、不可用、没有任何描述或描述冲突的共享库不参与。语义判断由 AI 完成。调用 `memory_upsert` 时传 `library`、`scope="global"` 以及所选库的 `routing_revision`，服务端在写入前核对版本。描述发生变化时重新核对，写入失败不可自行去掉版本重试。
- 旧库无需迁移，已有记忆不会自动移库。旧客户端不传 `library` 仍写个人库，明确指定共享库的原有接口继续有效。升级后重新接入并重启客户端即可加载新规则。修改挂载或同步描述后，刷新 `memory_libraries` 再做选择。

### 让本机经验只在合适的环境生效

例如在工作站上验证了“驱动降到 540 即可”，即使内容没提设备名，个人库也默认把它保存为**仅当前环境**。换到笔记本时，AI 只能检索笔记本自己的记录和跨环境通用的记录。已同步的工作站经验可在「记忆库 → 其他环境」只读查看。

| 操作 | 适用范围 |
| --- | --- |
| 新建个人记忆、手记、确认导入 | 默认仅当前环境。通用方法、跨设备偏好和通用约束可明确选「跨环境通用」 |
| 修改通用记忆 | MCP 传 `scope="global"`，CLI 传 `--scope global`，追加和局部更新同样需要确认。环境差异单独另存 |
| 改变已有记忆的范围 | 在编辑器核对整篇再保存。MCP 或 CLI 需整篇替换并带上读取时的 `updated_at`，分别使用 `expected_updated_at` 或 `--expected-updated-at` |
| 写入或分享给团队库 | 仅接受显式标为通用的记忆。自动选库不搬迁个人库原文，分享已有个人条目仍需单独操作 |

首次使用会在本机状态目录生成随机编号。同一状态目录下的客户端共用编号，默认文件为 `~/.local/state/unified-memory/global/environment-id`。复用同一用户目录的容器或多个运行环境，可为每组进程固定不同的 `UNIFIED_MEMORY_ENV_ID`，例如 `work-linux` 与 `dev-container`。编号区分大小写，以英文字母或数字开头，其余可用英文字母、数字、点、下划线、连字符，最长 64 位。

```sh
umem environment
umem environment --review
UNIFIED_MEMORY_ENV_ID=dev-container umem environment
```

`--review` 只列出通用记忆中含本机路径、内网地址等线索的候选，供人工复核。历史无编号条目仍按通用处理，不会自动改写。升级时先统一更新各个写入端并重新接入客户端，完全退出再启动。通过 `memory_libraries` 核对个人库的 `scope_version=1`、编号和库路径。SSH 到另一台机器不会自动切换本地进程的编号，应在对应环境启动工具。不要把环境编号文件随库复制。

**环境范围控制检索和写入，Git 仍会同步文件。** 持有仓库的人可以读到原始文件。旧客户端、外部编辑器和直接执行 Git 命令都可能跳过检查。详见[多环境设计与两轮评审](docs/environment-scope.md)。

[署名、别名和关键词](docs/metadata.md)按库启用，默认关闭。先升级所有写入端，避免旧端更新时丢失字段。

### 第一次用桌面版同步 GitHub

- 备份自己的记忆时，在「共享与同步 → 个人主库跨设备同步」粘贴自己有写权限的仓库 HTTPS 地址，点「连接并同步」。已绑定的库点「立即同步」。首次需要凭据时，按系统浏览器的 GitHub 授权提示操作，回到应用看结果。后续同步可复用 macOS 钥匙串中的凭据。新设备上的默认空库也能直接接入自己已有的远端记忆库。
- 加入已有团队库时，先用自己的 GitHub 账号接受仓库邀请，再到「挂载新的共享记忆库」粘贴团队仓库 HTTPS 地址，选择只读或共写。应用将它克隆到独立目录，个人记忆仍在个人库中。向团队仓库推送需要 GitHub 写权限。
- 想先确认能否访问，可以先「保存设置，暂不同步」，再点库卡片上的「连接 GitHub（仅验证）」。保存时也会记录分支、自动提交和自动推送选项。

```sh
# 1. 为个人主库绑定私有 Git 远端并同步
python3 scripts/memoryctl.py sync setup personal --remote-url https://github.com/you/my-memory.git
python3 scripts/memoryctl.py sync run personal

# 2. 挂载团队共享库（支持自动克隆，按需选 ro 或 rw）
python3 scripts/memoryctl.py mount add team-kb --path ~/UnifiedMemory-Team --label "研发共享库" --mode rw --git git@gitee.com:team/memory-kb.git
python3 scripts/memoryctl.py sync run all
```

也可以在 Web 管理页的「共享与同步」配置远端和挂载，或在条目页分享通用记忆。普通正文冲突保留冲突副本，可在管理页对比并合并。两端并发修改同一条目且范围不一致时，UniMem 会在合并前停止，保留两端版本。请先用不同名称另存各环境的独有内容，核对原条目的范围后再同步。

有未决冲突的条目需先处理副本，再归档、迁层、删除或更改适用范围。已迁层的旧冲突可以在同范围且同名原件唯一时选择保留本地。若范围已有差异，请先备份双方内容并核对冲突发生时的版本。同步命令在成功或跳过时返回 0，存在错误时返回 1，仅需人工处理冲突时返回 2。

## 用更少的上下文核对记忆

初次检索可用专名或 2–4 个主题词。对象和动作要具体。两词查询仅匹配到协议名、短数字或常见操作时，可能因缺少目标对象而返回空集。部分匹配会按覆盖程度降低得分。即使标为 `full`，也要核对原文是否真的包含答案。查“今天”“昨天”“本周”按本地修改日期筛选，周一为一周的开始。“最近”仍按新近程度排序。

`memory_search(compact=true)` 会标记超过 480 字符的摘要预览。正文命中时，`snippet` 优先保留多个关键词集中出现的位置。标题命中时会尽量带出下面的正文，片段最多 240 个字符。命中行范围会在普通和紧凑结果中返回，能识别所属二级标题时还会返回 `section`。只匹配元数据时，片段可以为空，这时没有行号。

把搜索结果的 `ref`、`start_line` 和 `end_line` 传给 `memory_read` 即可核对原文。需要更多上下文时可扩大行范围或读取整个小节。行号对应检索时的文件版本，内容更新后请重新搜索。

### 如何分段读取长文

`memory_read` 和 `umem read` 对每个文件单独判断长度。可见文本不超过 4,000 个字符时默认返回全文，超过时返回目录和条目摘要，缺少摘要时提供正文预览。摘要或预览各限 512 个字符，目录最多列出 24 个完整标题，标题合计最多 1,024 个字符。批量读取最多指定 10 篇。

| 需要的内容 | MCP 参数 | CLI 选项 |
| --- | --- | --- |
| 目录或预览 | `outline=true` | `--outline` |
| 指定小节 | `section="验证"` | `--section 验证` |
| 第 20 到 40 行 | `start_line=20, end_line=40` | `--start-line 20 --end-line 40` |
| 完整可见文本 | `full=true` | `--full` |
| 隔离提取 | `mode="extract", query="具体问题"` | `--mode extract --query "具体问题"` |
| 隔离摘要 | `mode="summary"` | `--mode summary` |

默认超过 8,000 字符时会提示按需提取，显式摘要或提取可以调用已配置的后端。用 `umem reader config --mode off` 或 `--enabled false` 停用后端和委派。关闭时请求摘要或提取会返回 `reader_disabled`，不会隐式展开全文。单次分块处理上限为 12 块，`truncated=true` 时请按 `next_line` 或章节内从 1 开始的 `next_char` 继续核对未覆盖内容。

`partial=true` 表示还有内容未返回。大纲中的 `total_lines` 是完整可见文本的行数，`outline_truncated=true` 表示目录或预览有省略。行号从 1 开始，包含文件头和首尾两行，结束行超出时读到末尾。索引先按权限和环境过滤，再计算行号。行范围和全文模式分别单独使用。整篇替换前用 `full=true` 核对完整内容，避免把预览写回。

## 检查各层记忆有没有被找到

同一项目的多条进展可能占满搜索结果。普通主题搜索保留首条，再让主题明确匹配的个人约束、方法、个人偏好和项目快照有机会排到前面。命中 `promoted: true` 表示排序提前，原始分数仍可查看。需要确认发布条件时，可以直接在个人库查 L0。

```sh
umem search "青禾 发布" --limit 5 --compact
umem search "青禾 发布" --library personal --layer L0 --compact
umem usage --days 7
```

管理页和 `usage` 按层区分返回、排名提前、读取和写入。读取还包括大纲和小节，无法据此判断助手是否照做。详见[分层检索的规则、研究依据和验证方法](docs/layer-retrieval.md)。

## 验证与分发

建议每次迭代先运行 `python3 -B benchmarks/quality.py`，打开 `dist/quality/index.html` 查看 203 道记忆题、96 道会话题和 11 项隔离检查。任一题退化或触碰硬性限制，命令都会返回非零。`--against /path/to/previous-source` 可同时核对固定基线与上版源码。使用虚构样本，不需要模型或个人会话。[评测说明](benchmarks/README.md)介绍了计分规则、误检和局限。

运行 `python3 -m unittest discover -s tests -v`。回归测试在临时目录生成样本，并为客户端配置使用独立的临时 HOME。

在源码根目录运行 `python3 -B benchmarks/run.py`，会用合成条目和本地 Git 双克隆检验环境隔离、中文检索、过期与归档处理、并发同步和冲突恢复。查看 `dist/benchmark/REPORT.md`。可选的旧版本对照、LongMemEval-S 会话检索、数据格式和指标见 [评测说明](benchmarks/README.md)。

另可运行 `python3 -B benchmarks/ui.py` 检查多库切换、小窗口和保存后回读。加 `--sessions` 单独验证会话设置迁移、来源切换、索引及撤销。需要 Node.js、playwright-core 和本机 Chrome 或 Chromium。

发布源码仓库或从该仓库打包。备份个人记忆时备份数据目录。模板中写入示范格式，测试中使用虚构数据。

运行 `python3 scripts/package_release.py` 生成 `unified-memory-starter.zip`。打包脚本仅从源码根目录逐个读取清单中的文件，新增公开组件时同步更新清单。

## 许可证

本项目以 MIT 许可证发布，见 `LICENSE`。随桌面应用分发的 Git 和 Git Credential Manager 沿用各自的许可证，见 `desktop/licenses/`。


### 按需使用统一记忆（仅 skill 模式）

在控制 App 的「客户端接入」页，将「统一记忆启用方式」切换为「仅 skill 模式」。设置只作用于本机，会同步更新已接入客户端的受管规则、移除自动记忆 hooks，并保留 MCP 工具和技能分发；新接入客户端也沿用该设置。切换后重启客户端或打开新会话，以刷新缓存的规则、技能描述和 MCP 提示。

仅 skill 模式下，普通任务不会自动搜索、读取、写入记忆或提醒沉淀。只有用户手动调用 `unified-memory` 技能，或明确要求「使用统一记忆 / 统一内存 / Unified Memory」时，才在当前请求内按技能和 `MEMORY.md` §0 使用记忆。其他技能调用不会启用统一记忆。Git 同步与控制 App 中的主动操作仍可使用。

CLI：`umem activation` 查看设置；`umem activation skill-only` 开启；`umem activation automatic` 恢复自动模式。已有安装默认保持自动模式。客户端同步失败时保留所选模式并列出失败项，可再次执行命令重试；不自动接入尚未配置的客户端。

此开关控制集成规则、hooks 和工具提示，不是按用户原话鉴权的存储访问控制。MCP 不掌握完整用户意图；明确调用后的读写工具仍正常工作。


## 可选加密密钥箱

在「共享与同步 → 私有密钥箱」配置专用私有 Git 仓库后启用，使用统一记忆原有侧栏与页面框架。凭据以主密码加密，普通记忆只通过 `vault://` 引用定位；agent 在当前会话尚未获取主密码时向用户询问（同一会话内已提供时可用于后续用户要求的密钥箱读写，无需每次重复输入），主密码不落盘、不跨会话缓存，也不从记忆、文件、日志或旧会话找回。未启用或未登记凭据时明确返回状态，不自动回退读取明文文件。

密钥箱仓库使用单个无父提交同步当前版本，普通记忆仓库的历史不变。Git 缓存及旧克隆可能保留旧密文，不能将其视为安全擦除。支持按设备可选开启密文自动同步（默认关闭，可用 `umem vault auto-sync on` 或在 Web 界面「共享与同步 / 密钥箱」中开启，开启后读写及 `umem sync` 自动拉取/推送密文）。此功能按需依赖 cryptography；配置、CLI/MCP 接口与同步边界见 [密钥箱说明](docs/vault.md)。
