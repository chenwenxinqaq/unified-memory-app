# UniMem 的单引擎架构

2026-12-12 · 本地候选版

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
| 改终端命令或 AI 工具 | [memoryctl.py](../scripts/memoryctl.py) 或 [server.py](../mcp/server.py) | 解析参数和返回结果，不另外实现记忆读写 |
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

涉及环境契约的模块应登记到 `scripts/runtime_scope.json`。新增运行文件还需进入 `scripts/package_release.py` 的发行清单。版本号相同也要核对实际打包内容，避免源码测试通过但安装包缺少模块。
