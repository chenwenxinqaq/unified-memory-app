# UniMem 的单引擎架构

2027-01-01 · 本地候选版

**维护一套记忆规则，允许用户从不同入口使用。** 例如在桌面端新建一条本机专属的调试方法，CLI 和 AI 客户端随后都能在同一环境检索它。仓库同步到另一台机器时，文件可能存在，但默认检索会过滤它。

## 入口如何复用引擎

在终端运行 `umem web` 即可进入网页管理器。CLI 把前台进程交给同一安装包里的管理器，等服务绑定成功后再打开浏览器。按 Ctrl+C 停止。使用 `--no-open` 时只提供地址。Electron 启动和网页升级重启都不会额外弹出浏览器标签页。

```text
Electron 窗口、菜单、托盘 ─┐
                         ├─ 本机 HTTP 管理器 ── 交互式编辑与版本校验 ─┐
浏览器 ───────────────────┘                                        │
CLI ───────────────── 命令解析、输出、诊断 ──────────────────────────┤
MCP ───────────────── 工具定义、会话核对、JSON-RPC ─────────────────┤
                                                                  ▼
                                                WorkspaceStore / MemoryStore
                                                  适用范围、索引、检索、写入
                                                          │
                                              Markdown · 本机状态 · 可选 Git 同步
```

引擎是随应用分发的本地 Python 模块。CLI 可以独立运行。Electron 启动本机管理器并显示桌面布局，MCP 通过标准输入输出为客户端服务。各进程独立加载同一套实现，共用库文件、同一环境的状态目录与写锁。无需额外部署常驻服务。已有进程会保留启动时加载的代码，升级后要重新连接。

| 需求 | 修改位置 | 不变量 |
| --- | --- | --- |
| 改存储、版本恢复、审核、跨库合并 | [unimem_engine.py](../scripts/unimem_engine.py) | 先核对库和范围，锁内复核版本，再改正文与索引 |
| 改分词、时间语义、排序、分层提权 | [memory_query.py](../scripts/memory_query.py) | 同一批候选、同一排序器共用打分逻辑，提权不增加候选 |
| 改环境识别、索引语法 | [environment_scope.py](../scripts/environment_scope.py) 和 [entry_metadata.py](../scripts/entry_metadata.py) | 损坏的编号不能视为通用。共享库里的环境专属条目不能用于自动检索 |
| 改人工编辑、版本校验、共享与冲突 | [memory_library.py](../scripts/memory_library.py)、[memory_entries.py](../scripts/memory_entries.py) 和 [library_actions.py](../scripts/library_actions.py) | 页面提交时核对来源、目标、范围及用户看到的版本。冲突双方都需要可访问 |
| 改 Markdown 分节、长文预览、检索片段 | [core](../scripts/unimem/core/) | 只处理引擎已筛选的内容，不能重新按文件路径取正文 |
| 改 CLI 与 MCP 的列表、搜索、读取和凭据引用 | [memory_service.py](../scripts/unimem/app/memory_service.py) | 复用引擎的读取和批量错误处理。只有个人库条目可以显示关联的凭据引用 |
| 改客户端探测、配置格式或安装恢复 | [features/clients](../scripts/unimem/features/clients/) 和 [control.py](../scripts/unimem/app/control.py) | 会话来源只依赖只读探测。接入记录和实际 MCP 启动目标都要匹配 |
| 改客户端设置或会话检索范围 | [client_service.py](../scripts/unimem/app/client_service.py) 和 [session_service.py](../scripts/unimem/app/session_service.py) | 展示和保存使用同一修订号。筛选操作保留 MCP 权限和独立目录授权 |
| 改终端命令或 AI 工具 | [interfaces](../scripts/unimem/interfaces/) 或 [server.py](../mcp/server.py) | 入口负责解析、授权、审计与返回格式，应用服务不导入入口 |
| 改浏览器或桌面布局 | [views.py](../manager/views.py) 和 [管理端组件](../manager/ui/) | 两个界面共用 HTTP 处理器。桌面窗口生命周期由 Electron 管理 |

## 哪些差异有意保留

- 人工管理界面可以排查过期、归档和其他环境的记忆。其他环境需要明确切换筛选，只读查看。AI 默认检索会过滤这些记录。显示某个条目不等于允许用它指导当前操作。
- 管理界面默认按最近更新排列，搜索框按当前库和条件筛选。CLI、MCP 支持跨库检索和有限条数，自动检索在合并后给强相关的约束与方法预留位置。不同候选集或不同目的可能得到不同顺序。
- 人工编辑以用户看到的正文和索引版本校验，AI 修改约束还需经过 L0 审核。手工确认共享会复制通用条目，不能隐式把个人专属记忆改成团队规则。
- UI 草稿只保留在当前页面内存。保存收到成功回执才离开。遇到冲突或回执丢失，页面保留输入并提示核对，避免自动重发。强制退出和系统崩溃后的恢复不在这一机制的保障范围内。

## 挂载断开和恢复

长连接收到请求时，先核对共享库的目录和索引是否可用。断开后跳过该库，恢复后重新加载。正常保存会替换索引文件，不会改变目录身份。表单版本还绑定目录所在设备和目录编号。路径相同但实际目录被换掉时，旧表单需要重新核对，正在排队的写请求也会在获得写锁后复查。

目录身份用于本机检测挂载变化，不能用作跨设备身份认证。记忆的适用范围继续使用独立的环境编号。更换同一目录下的文件仍需依赖正文版本校验。

## 如何阻止入口再次分叉

在源码根目录运行以下检查，样本由测试创建。

```sh
python3 -B -m unittest discover -s tests -p test_engine_parity.py
python3 -B -m unittest discover -s tests -p test_search_parity.py
python3 -B benchmarks/run.py
python3 -B benchmarks/ui.py
```

第一项通过真实 CLI、MCP 标准输入输出和两种 HTTP 界面验证双环境读写与坏挂载恢复。第二项对同一语料比较匹配和分数。离线评测覆盖同步及分层检索。界面评测需要本机 Chromium、Node.js 和 playwright-core，支持用 `--source` 指定解包后的程序目录。

## Agent 用量页如何读取数据

用量页是前后端分离的第一个试点。[页面入口](../manager/ui/quotas.py) 只输出挂载点和已转义的页面上下文。[原生 ES 模块](../manager/js/quotas/main.js) 仅在打开这页时加载，需要启用 JavaScript。网页和桌面共用一份组件，通过现有 CSS 层适配 Classic 和 Bento，中文与英文由[页面词典](../manager/js/quotas/i18n.js)按键选择。无需前端构建或新增运行时依赖。

- 首屏通过 `GET /api/quotas` 读取 [QuotaService.web_payload](../scripts/agent_quota.py) 的快照。设置、刷新、清理和可选的 AGY 查询都沿用带 CSRF 令牌的 POST，返回值的 `state` 与首屏结构一致。CLI 保留原有字段。最近七天使用 `daily_trend`，近三十天和全部时间分别使用 `period_trend` 的日、月数据。
- 本地写操作按顺序发送，连续切换时段只保留最后一次待处理选择。AGY 须单独开启且页面处于前台。若查询和本地操作重叠，页面通过 `GET /api/quotas?scan=0` 核对缓存，不再扫描日志或查询账号。清理缓存也会阻止此前的查询回写。
- 新增页面模块时同步更新[静态资源清单](../manager/ui/assets.py)和[发布文件清单](../scripts/package_release.py)。运行 `python3 -B benchmarks/ui.py --quotas` 检查交互，也可加 `--source` 指向解包后的程序。

## 旧版升级与发布清单

进程启动时先确定个人库根目录与本机状态目录，再加载应用层。切换个人库根目录时要重启对应进程，不能只在导入后更改环境变量。只读接入探测接受显式主目录，技能检查、启停和客户端挂载共用 [state.py](../scripts/unimem/features/clients/state.py) 的技能目录。

旧启动器继续使用原路径。保留 [bin/umem](../bin/umem)、[scripts/memoryctl.py](../scripts/memoryctl.py)、[mcp/server.py](../mcp/server.py) 和 [manager/manager.py](../manager/manager.py)。旧 Python 调用方可继续从 `memoryctl` 导入原有函数。新代码直接从所属模块导入。包放在 `scripts` 目录内，沿用这四个入口现有的模块搜索路径。

旧更新器只接受 [runtime_scope.json](../scripts/runtime_scope.json) 中的一层 Python 路径。保留原有条目和范围契约标记。将 `scripts/unimem` 下的模块及包初始化文件登记到 [runtime_packages.json](../scripts/runtime_packages.json)，并保留每个文件的范围版本标记。打包器从这份清单生成 CLI 和桌面端的公共文件列表，不递归打包本地临时文件。独立的客户端钩子无需安装整个包。

已发布的两份清单也是后续升级的路径契约。Python 和桌面更新器都要求候选清单包含已安装的全部路径。可以增加新模块。移动、改名或合并已发布的模块时，须在原路径保留带范围版本标记的兼容模块，并保留对应清单条目，否则已安装的更新器会拒绝升级。

旧更新器会在替换前运行候选版本的 `interface` 命令，该命令也检查延迟加载的模块。发布时用旧版 CLI 安装候选压缩包，验证升级前生成的启动器仍然可用。再移除一个按需加载的模块，确认安装中止且原 CLI 能继续运行。
