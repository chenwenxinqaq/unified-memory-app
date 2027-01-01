# 查证项目会话

需要核对最初的约定、交付日或后续更正时，Agent 可以调用 `session_search` 查找本机历史对话，再用 `session_read` 核对上下文。普通记忆检索和自动复盘不会因此查询会话。

## 设置范围与来源

在个人工作台打开「客户端接入 → 历史会话回查」。旧的「会话查证」链接也会跳到这里。这里管理授权和索引，实际查询通过 Agent 或命令行完成。

**如果没有保存过会话回查设置，升级后也会默认允许 Agent 通过 MCP 跨项目检索已接入来源。** 旧版保存的目录授权、仅 CLI 权限和明确的关闭记录继续有效。可用 `umem session status` 核对当前范围和来源。

| 范围 | 可用的项目与默认搜索对象 |
| --- | --- |
| 跨所有项目（未设置时默认） | 所选来源中未排除的既有和未来项目。默认搜用户与助手的发言，按会话呈现 |
| 仅当前项目 | 只搜工作目录与 Agent 启动目录一致的对话，默认搜用户发言。切换工作目录后可检索新目录 |
| 关闭回查 | 停用会话检索和回读工具，撤销全局及独立目录授权。原始对话保留 |

**跟随已接入客户端**默认只使用本机已接入 UniMem MCP 的受支持来源。支持 Codex、Antigravity、Claude Code 和 DeepSeek Harness。首次检索后仍会跟随接入和断开的变化。无来源时暂停检索。选择「手动选择」可以单独指定允许检索的来源，包括没有接入 MCP 的来源。仅安装了客户端或仅同步独立技能不会自动开放其对话。

跟随模式会核对本机接入记录和客户端当前的 MCP 启动配置。如果在客户端中直接移除 UniMem 服务，旧接入记录不会继续开放该来源。旧版本接入后尚未同步模板的客户端，只要仍配置着本机 UniMem 启动器或兼容的直接启动命令，就能继续使用。

**来源决定可检索谁的对话。** 例如仅选 Codex 来源，其他有权限的本机 MCP 客户端也可检索到 Codex 片段。片段可能发给模型或保存在调用方的会话中。请确认这些应用可以处理所选来源的对话。历史内容不能授予新的操作权限。

在「来源、排除目录与索引」按行填写绝对路径，排除目录及其子目录。跨项目范围根据原生项目元数据确定归属，不根据正文猜测。已搬迁项目需要同时排除旧路径与路径别名。首次跨项目检索会分批建立本机增量索引，也可以点「更新索引」。保存设置不会扫描对话。

### 旧授权与命令行配置

旧版本已保存的来源列表继续作为手动选择，避免推断用户是否主动勾选了全部来源。旧的指定目录授权保留各自的目录身份、来源和 MCP 权限。保存来源与排除项不会把仅 CLI 的授权改成 MCP 授权。多个独立目录可通过命令行逐个修改。指定目录只接受获准的规范路径和目录身份，父子目录、其他 Git 工作树不会自动获得这项授权。

在界面主动切换全局范围或执行 `umem session mode` 会替换独立目录授权。选择跨项目或当前项目会启用 MCP。按需选择以下命令执行。

```sh
umem session status
umem session mode all --follow-connected
umem session mode project --source codex
umem session mode off
```

`status` 不扫描对话。查看 `mode`、`follow_connected`、`sources`、`allow_mcp` 和各项 `projects` 可确认实际范围。跨项目与指定目录授权可以并存。使用 `enable --project` 给现有跨项目设置添加目录授权时，原有的跨项目来源、排除项和索引继续生效。跨项目排除项也会暂停相应目录的独立访问。使用 `disable --all-projects` 可只撤销跨项目授权，保留独立授权。


## 命令行

跨项目示例中包含一项排除规则，开启后立即对之后新增的项目生效。下面只给本机手动查询授权。

```sh
umem session enable --all-projects --source codex --source claude --exclude "$HOME/private"
umem session index
umem session search "青禾手册" --all-projects
umem session read "$REF" --all-projects --follow-up
umem session disable --all-projects
```

`index` 每次处理一批。检查 `coverage.pending` 确认待处理数量。只把 `search` 返回的 `project_id` 传给 `--project-id` 可缩小跨项目查询范围。

单项目操作可在有权查阅的项目目录内运行。用 `umem session status` 可以查看本机授权，不扫描对话。以下例子使用当前物理工作目录。

```sh
umem session status
umem session enable --project "$(pwd -P)" --source codex --source claude
umem session search "青禾手册 封面" --role user --limit 5
umem session search "样例文件" --role assistant --since 2026-06-01 --until 2026-06-15
umem session read "$REF" --before 1 --after 2 --follow-up
umem session disable --project "$(pwd -P)"
```

把上一条搜索结果中的 `ref` 赋给 `REF`。未指定范围时，命令行优先使用当前目录的独立授权，其余情况遵循全局设置。可用 `--project` 或 `--all-projects` 明确本次范围。`enable` 重新设置这个项目的全部来源和 MCP 权限，旧定位立即失效。目录已移动或删除时，仍可用 `status` 给出的旧路径撤销。命令行参数可能出现在终端历史或进程列表里，请勿在查询中输入敏感值。

- 每次输入 1 至 6 个关键词，每个至少含两个汉字、字母或数字，总长度最多 128 字符。空格表示同一条消息须同时包含这些词。英文大小写与全半角会归一化，英文词和编号按边界匹配。只提供字面搜索，不推断近义词。
- 每次返回最多 8 条匹配。前后文默认取前 1 条、后 2 条，最多前 3 条、后 4 条，跳过已过滤的轮次。`--follow-up` 在需要时额外取同一文件、同一日期范围内的最后一条后续用户消息。中间可能仍有其他修改，也可能命中当前对话中重复的问句。
- 搜索和回读共用同一日期窗口，两端都包含，按本机时区计算。超长命中截取约 1,400 字符，分散的关键词用 `[…]` 标出不连续处。上下文每条最多约 460 字符。文件改写、被替换、定位失效时需重新查询。

## 允许 Agent 查证

`session_search` 和 `session_read` 是只读工具，不提供授权或任意文件访问。客户端列表在授权后可能需要重连。仅允许指定目录时，MCP 启动目录必须完全一致。开启跨项目 MCP 时，检索默认覆盖所选来源中所有未排除项目，当前目录命中不会阻止其他项目进入候选。调用参数无法扩大范围。Hook 及不匹配的环境编号不能使用这些工具。

下面的命令会替换此前的跨项目来源、排除列表和 MCP 设置。请根据需要保留原排除项。

```sh
umem session enable --all-projects --source codex --source antigravity --source claude --source deepseek --allow-mcp --exclude "$HOME/private"
```

Agent 可以围绕「先前为什么推迟交付」使用 `session_search(query="青禾手册", limit=5)`，然后对相关的 `ref` 调用 `session_read(ref=..., follow_up=true)` 核对依据。必要时用结果中的 `project_id`、来源、日期或发言人缩小搜索。每个会话或连续工作目录段只展示一条代表消息，`turns_hit` 是该段的匹配轮数，`turns_capped` 表示已截断。多轮交流优先，尽量让不同项目同时出现。命中只是线索，缺少所需事实时应说明证据不足。普通记忆搜索、复盘 Hook、自动注入不自动查日志。查询结果不自动写回记忆。

权限仅控制 Unified Memory 的接口，能够运行本机命令的程序仍受操作系统权限控制。

## 本机数据与覆盖边界

| 来源 | 支持的记录与限制 |
| --- | --- |
| `codex` | 本机 `.codex/sessions` 下含项目头的 JSONL。排除重复事件、系统提示、复盘提示和工具输出。 |
| `claude` | `.claude/projects` 下带匹配工作目录与角色的 JSONL。跨项目时按连续工作目录分段，即使后来切回原目录也不拼接上下文。跳过侧链、压缩摘要和工具结果。 |
| `antigravity` | 桌面端、CLI、IDE 的本机 transcript。只读检查配套 SQLite 元数据，要求工作区指向唯一且一致的项目。不支持没有可靠归属、存在待写入日志或不兼容的记录。 |
| `deepseek` | `.dsh/sessions` 中有项目头的原始或 Zstd 压缩 JSONL。压缩记录依赖可用的解码器。 |

桌面版、随包 MCP 和标准安装的 macOS 独立 CLI 可以使用桌面版自带的 Electron 运行时解码 DSH。独立 CLI 和 MCP 可使用 Python 3.14+ 自带的 Zstd，或显式设置 `UNIFIED_MEMORY_ZSTD_NODE` 为可信且支持 `zstdDecompressSync` 的 Node 可执行文件绝对路径。缺少解码能力时跳过压缩记录并提示。不会临时安装工具或下载会话。

单项目按需扫描，每次预算为 6 秒、600 个文件、160 MiB。跨项目搜索先用最多约 4 秒更新一批变化，手动更新每批最多约 25 秒，每批至多 600 份变更和 160 MiB。再从原文件核对候选。另有目录遍历、单行、行数和解压额度。超限、无法确认工作区、文件边读边变等情况可能出现 `partial: true`。缩小来源再查，必要时在客户端核对原始记录。日期过滤限制展示范围，不保证绕过扫描上限。即使没有告警，也可能因为缺少日志、格式不支持、授权范围或过滤规则而找不到证据。

本机授权和签名密钥保存在配置目录的 `session_access.json` 中，默认位于 `~/.config/unified-memory/`，也遵循自定义配置目录和 XDG 设置。配置应放在同步目录之外。授权绑定本机环境编号。指定项目还绑定目录身份。查询、引用与正文不进入会话工具审计。MCP 可记录工具名、成功与否、调用次数、耗时、大小等统计。工作台通过本机 POST 保存设置和更新索引，不在页面显示会话正文。

跨项目使用 SQLite FTS5 无正文索引，默认在 `~/.local/state/unified-memory/session-search/`，遵循自定义状态目录。保存带密钥的检索词和消息指纹、角色、时间、偏移与文件校验信息。不会保存完整消息或明文项目路径。指纹和元数据仍然敏感，不能当匿名数据分享。原文件删除或变化后旧索引不能直接提供片段，下次刷新会更新或移除相应记录。索引上限为 512 MiB。请勿将配置和状态目录放入同步库。

只提取支持的用户和助手文本，跳过常见凭据、系统包装、工具输出和思考字段。过滤可能漏掉自定义敏感信息，也可能误排普通文字。对话仍可能包含个人信息、文件位置或代码。请只选择你有权限查阅的来源，尤其要谨慎对待跨应用的 MCP 权限。

## 如何复测

在源码目录执行 `python3 -B benchmarks/quality.py`。另有 `benchmarks/session_cross.py` 的跨项目速度和排序对照、`benchmarks/session_load.py` 的压力场景和 `benchmarks/ui.py --sessions` 的浏览器测试。所有测试用临时目录与合成会话。逐题门槛、双版本对照和已有漏检详见[评测说明](../benchmarks/README.md)。
