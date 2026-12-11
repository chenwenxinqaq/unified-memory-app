---
name: unified-memory
description: 使用或维护统一记忆的 L0–L4 记忆库；是否自动启用由当前客户端的本机激活模式决定。
---

遵循当前客户端接入指令中的本机激活模式。自动模式按接入指令和记忆库 §0 判断何时使用；仅 skill 模式下，只有用户手动调用本技能或明确要求使用统一记忆时，才为当前任务启用。调用其他技能不算授权，后续任务不自动沿用。未确认本机模式时，不主动读写记忆。

使用客户端接入指令指定的私有库。通过 `memory_read` 读取 `MEMORY.md` 的 §0，按其中的触发条件、分层和写作要求维护条目。MCP 不可用时从同一目录读取 Markdown。

独立的绘图、翻译、改写等请求可直接处理。任务依赖记忆时，检索少量具体主题词。遇到专项流程、部署运维或外部工具接入且本客户端尚未安装对应技能时，用 `memory_skills(action="search", query="<关键词>", only_uninstalled=true)` 查统一记忆技能库；命中后先简要说明用途并询问用户是否安装或仅本次临时加载——仅本次临时加载调用 `memory_skills(action="read", slug="<slug>")`，永久安装则在获同意后调用 `memory_skills(action="install", slug="<slug>", confirm=true)`（切勿未经确认静默安装）。

先用 `memory_search` 查相关主题；工具支持时，初查用 `compact=true`，按返回的 `ref` 用 `memory_read`（单篇用 `path`，多篇用 `paths` 一次批量读）核对原文；浏览目录用 `memory_list(compact=true, limit=25)` 控制上下文占用。问题涉及多个事实时，`see_also` 只是待读线索；若只找到一部分，用缺失主题的关键词另搜（可先取 3 条），不要拿一条命中回答整题。长条目先 `outline=true` 看小节、再 `section=` 读需要的那节。写入前核对已有条目和证据，沿用同主题的名称。给已有条目补充带日期的新进展、踩坑或决策时，优先用 `memory_upsert(mode="append")` 增量追加，或用 `section="<小节标题>"` 原地更新/追加单个小节（均可省略 `title`/`description`），无需重读重写整篇；重构或修订整篇旧结论时再用默认 `mode="replace"` 写完整正文并回传 `expected_updated_at`。正文不含 frontmatter 和一级标题，二者由服务端生成；指向另一篇时写 `methods/xxx.md` 这样的库内路径，读的时候会返回 `links` 和 `backlinks`；返回 `related` 说明可能撞上同主题条目，返回 `content_warning` 说明这次删掉了大段内容，可用 `memory_history` 和 `memory_restore` 找回上一版。可用 `memory_read` 查阅 `templates/entry.md`、`templates/project.md` 或 `templates/incident.md`。

事实一经核实就写，长任务每完成一个关键排查或决策就顺手记录，不必攒到最后；事故等根因定位后归档。最终回复前按 §0 再检查一次，命中写入条件就先保存。仅在用户明确要求时修改 `user-managed/`。
