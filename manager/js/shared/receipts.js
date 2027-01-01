import { labels } from './i18n.js';

// Only known application receipts are shown. Never echo query values as notifications.
const receipts = {
  "saved":["个人手记已保存。","Note saved."],
  "topic_saved":["记忆已保存并同步更新 MEMORY.md 索引。","Memory saved and MEMORY.md updated."],
  "topic_verified":["已将该记忆标记为今日核实。","Marked as verified today."],
  "scope_local":["已设为仅本环境适用。","Available only in this environment."],
  "scope_global":["已设为跨环境通用。","Available in all environments."],
  "topic_archived":["记忆已移入 L4 事故归档并同步更新索引。","Memory moved to the L4 archive and index updated."],
  "index_saved":["MEMORY.md 规范与索引已保存。","MEMORY.md rules and index saved."],
  "deleted":["记忆条目已移除（已在本机回收站保留安全备份）。","Memory removed. A backup is in the local trash."],
  "archived":["手记已归档。","Note archived."],
  "restored":["手记已恢复生效。","Note restored."],
  "version_restored":["历史版本已恢复为当前内容（原内容已另存为新备份）。","Version restored. Previous content backed up."],
  "connected":["客户端配置已保存。请重启对应客户端，在读写动态中查看实际调用。","Client settings saved. Restart the client and check Activity for calls."],
  "claude-desktop_connected":["Claude Desktop 配置已保存。请重启 Claude Desktop 并在新会话中试用 Unified Memory。","Claude Desktop saved. Restart Claude Desktop and try Unified Memory in a new chat."],
  "workbuddy_connected":["WorkBuddy 配置已保存。如果当前会话还看不到记忆工具，请重新打开 WorkBuddy 会话。","WorkBuddy settings saved. Reopen the session if memory tools are missing."],
  "gemini_connected":["Gemini CLI 配置已保存。请重新打开 Gemini CLI，用 gemini mcp list 核对 unified-memory。已有信任、MCP 启用状态、Skills 与 Hooks 禁用设置均保留；需要使用时请按自己的选择启用。","Gemini CLI settings saved. Reopen Gemini CLI and check unified-memory with gemini mcp list. Existing trust, MCP, Skills and Hooks settings were preserved."],
  "deepseek_connected":["DeepSeek Harness 配置已保存。重启 Harness 后，在新会话中试用 Unified Memory。","DeepSeek Harness saved. Restart Harness and try Unified Memory in a new chat."],
  "defaults_saved":["全局配置已保存。已接入的客户端保持原有配置。","Defaults saved. Existing client settings are unchanged."],
  "activation_saved":["记忆启用方式已保存并同步到已接入客户端。请重启客户端或打开新会话，使规则与 MCP 提示生效。","Memory mode saved and synced to connected clients. Restart them or start a new session for the rules and MCP prompts to take effect."],
  "session_saved":["历史会话回查设置已保存。新会话或重连 MCP 后立即生效。","Session search settings saved. Takes effect in new sessions or after reconnecting MCP."],
  "session_indexed":["历史会话索引已更新。","Session search index updated."],
  "disconnected":["客户端接入已干净移除，原备份已还原。","Client disconnected. Original backup restored."],
  "doctored":["自检完成，所有可自动修复项已同步对齐。","Checks complete. Automatic repairs applied."],
  "skill_enabled":["技能已启用并同步到已连通客户端。","Skill enabled and synced to connected clients."],
  "skill_disabled":["技能已停用并从已连通客户端卸载。","Skill disabled and removed from connected clients."],
  "synced":["Git 同步完成。","Git sync complete."],
  "synced_conflicts":["已合并远端更新，发现正文冲突副本，请前往冲突对比页合并后再推送。","Remote changes merged. Resolve the conflicting copies before pushing."],
  "index_rebuilt":["MEMORY.md 索引已按磁盘条目重新生成。","MEMORY.md rebuilt from local files."],
  "remote_readable":["读取连接成功。远端仓库可访问，本次测试未上传记忆。","Remote repository accessible. No memories were uploaded."],
  "sync_setup_saved":["地址、分支和自动同步设置已保存。本次没有发起同步。","Remote, branch and automatic sync settings saved. No sync started."],
  "mount_added":["共享记忆库已挂载生效，顶栏可直接切换。","Shared library added. Select it from the library switcher."],
  "description_saved":["记忆库描述已保存。","Library description saved."],
  "mount_updated":["共享库挂载设置已更新。","Shared library settings updated."],
  "mount_removed":["已解除挂载（本地目录与文件已完整保留）。","Library unmounted. Local files and folders are intact."],
  "conflict_resolved":["冲突已解决并清理冲突副本。","Conflict resolved and duplicate removed."],
  "topic_shared":["已将该个人记忆分享到目标共享库。","Memory shared with the target library."],
  "memory_import_approved":["已将确认后的记忆归入个人记忆库。","Approved memory added to your library."],
  "import_pending":["已加入待确认列表，请核对内容和类别后再归入记忆库。","Pending review. Check the content and category before adding to your library."],
  "import_unchanged":["已找到相同内容，本次没有新增待确认记忆。","This content is already in the queue. No new items were added."],
  "l0_approved":["L0 操作约束已确认生效并写入 constraints/。","L0 rule approved and saved in constraints/."],
  "l0_rejected":["已拒绝并丢弃该条 L0 约束提案，现有约束未改动。","Proposal rejected. Existing rules are unchanged."],
  "upkeep_applied":["整理建议已应用（原内容已在本机回收站保留历史版本备份）。","Suggestion applied. The previous content is backed up in the local trash."],
  "upkeep_dismissed":["已忽略该条整理建议（条目内容变化后会重新评估）。","Suggestion dismissed. Changes to the entry will trigger another check."],
  "upkeep_reset":["已恢复所有被忽略的整理建议。","Restored all dismissed suggestions."],
  "quotas_saved":["Agent 用量设置已保存。","Usage settings saved."],
  "quotas_cleared":["本地 Agent 用量扫描缓存已清除。","Local usage cache cleared."],
  "quotas_refreshed":["已重新扫描本机各 Agent 日志。","Local agent logs scanned."],
  "vault_done":["密钥箱操作完成，密码未缓存。","Vault operation completed. The password was not cached."],
  "import_found":["找到 {0} 条 {1} 记忆，新增 {2} 条，更新 {3} 条。","Found {1} memories ({0}). Added {2}, updated {3}."],
  "import_empty":["未发现可直接导入的 {0} 记忆。可选择文件或粘贴原文。","No {0} memories available for direct import. Select a file or paste text."],
};
const message = labels(receipts);

export function receipt(value) {
  if (!value) return null;
  const [key, ...values] = Array.isArray(value) ? value : [value];
  return Object.hasOwn(receipts, key) ? message(key, ...values) : null;
}
