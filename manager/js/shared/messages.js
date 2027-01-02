// The manager still returns plain diagnostics for CLI compatibility. Match only
// known errors at their point of use. Foreign exception details remain verbatim.
const errors = new Map([
  ['冲突内容或可用范围已变化，请刷新并重新核对。','The conflict or your access changed. Refresh and review the two copies again.'],
  ['请刷新页面后重试。','Refresh and try again.'],
  ['此页已失效，修改未提交。请保留本页，在新标签页打开同一页面，核对并保存修改。',
    'This page has expired. Your changes were not submitted. Keep this tab open. Open the same page in a new tab to review and save your changes.'],
  ['导入候选只能归入个人库。','Only a personal library can receive imported memories.'],
  ['导入原文已更新，请重新核对。','The imported text changed. Review it before importing.'],
  ['目标条目已变化，请重新核对后导入。','The target entry changed. Review it before importing.'],
  ['所选合并目标已不在索引中，请刷新后重试。','The selected entry is no longer indexed. Refresh and try again.'],
  ['记忆库已变化，请刷新后重新选择。','The library changed. Refresh and select it again.'],
  ['记忆库不存在或挂载已变化，请刷新后重新选择。','Library missing or mount changed. Reload and choose a library.'],
  ['记忆库不存在或已解除挂载，请重新选择。','Library missing or unmounted. Choose a library again.'],
  ['记忆库不存在。','Library not found.'],
  ['记忆库为只读挂载，不能执行此操作。','This action is unavailable on a read-only mount.'],
  ['保存冲突：MEMORY.md 已被其他进程更新，请先复制当前内容再刷新重开。','MEMORY.md changed in another process. Copy your edits before reloading.'],
  ['保存冲突：条目已变化或表单已提交。可复制当前输入，再从列表重新打开条目。','The entry changed or was already submitted. Copy your edits and reopen it from the list.'],
  ['保存冲突：该记忆或 MEMORY.md 索引刚刚被更新。请先复制你编辑的内容，刷新条目后再粘贴保存。','The memory or MEMORY.md changed. Copy your edits, refresh, paste and save.'],
  ['写入 MEMORY.md 失败，请检查文件权限。','Could not write MEMORY.md. Check file permissions.'],
  ['保存失败，请检查输入。','Save failed. Check your input.'],
  ['写入失败，请检查目录权限或磁盘空间。','Could not write. Check folder permissions and available space.'],
  ['写入失败。请检查目录权限或 Markdown 文件格式。','Could not write. Check folder permissions and Markdown format.'],
  ['删除冲突：该记忆刚刚被修改或已不存在，请刷新后重试。','The memory was changed or deleted. Reload and retry.'],
  ['归档冲突：该条目内容或索引刚发生变化，请刷新后再试。','Entry or index changed. Refresh before archiving.'],
  ['核实冲突：该条目内容或索引刚发生变化，请刷新后再试。','Entry or index changed. Refresh before verifying.'],
  ['请在个人库打开此页面。','Open this page in your personal library.'],
  ['请从待我关注重新选择一项。','Select an item again in Needs attention.'],
  ['请刷新后重新核对记忆库和环境编号。','Refresh and check the library and environment ID.'],
  ['条目或索引已更新，请重新核对后再切换范围。','Entry or index changed. Review again before changing scope.'],
  ['手记已变化，请刷新后重新核实。','The note changed. Refresh and verify it again.'],
  ['文件与索引中的标题或摘要不同，请先编辑并核对两处内容。','The file and index differ. Check both titles and summaries before editing.'],
  ['文件含特殊字段或首尾空格，请先核对源码后再编辑适用范围。','Check special fields and leading or trailing spaces in the source before changing scope.'],
  ['无法切换此条记忆的适用范围。','Cannot change the scope of this memory.'],
  ['无法切换范围，请重新核对记忆。','Could not change scope. Review the memory again.'],
  ['无法打开条目，请重新选择。','Cannot open this entry. Select it again.'],
  ['无法识别新条目，请刷新页面后重试。','Cannot identify the new entry. Refresh and try again.'],
  ['请选择一条记忆。','Choose a memory.'],
  ['记忆已变化，请刷新并重新核对后恢复。','The memory changed. Refresh and review before restoring.'],
  ['缺少建议编号或版本，请刷新后重试。','Suggestion ID or version missing. Refresh and try again.'],
  ['已有更新操作正在运行，请稍后重试。','An update is in progress. Try again later.'],
  ['网页管理端正在重启。','The manager is restarting.'],
  ['请先检查更新并选择版本。','Check for updates and choose a version first.'],
  ['请在桌面应用菜单中检查更新。','Check for updates from the desktop menu.'],
  ['正在同步记忆库，请在同步结束后更新。','Wait until the library finishes syncing before updating.'],
  ['正在更新 CLI，网页恢复后可重新同步。','CLI update in progress. Sync again when the manager is back.'],
  ['正在连接或同步，请完成后再修改仓库配置。','Wait for the connection check or sync before changing repository settings.'],
  ['这个库正在验证连接或同步，请待当前操作完成后重试。','This library is checking the connection or syncing. Wait and try again.'],
  ['环境范围冲突，已停止同步。','Environment scope conflict. Sync stopped.'],
  ['目标共享库不存在或未启用。','The destination library is missing or disabled.'],
  ['目标条目已变化，请重新核对后分享。','The destination changed. Review it before sharing.'],
  ['请填写 Git 仓库地址。','Enter a Git repository URL.'],
  ['请填写团队仓库地址。挂载本地库时，请在目录设置中填写库标识和路径。','Enter a team repository URL or specify a library ID and path for a local mount.'],
  ['请至少勾选一个允许生效的记忆层级。','Choose at least one memory layer.'],
  ['远端地址中的凭据已隐藏，请重新填写不带 token 的仓库地址。','Credentials hidden. Enter the repository URL without a token.'],
  ['默认保存目录已被使用。请在目录设置中选择一个空目录。','The default folder is in use. Choose an empty folder.'],
  ['请刷新页面并明确选择要修改的客户端。','Refresh and select the clients you want to change.'],
  ['技能操作或筛选条件无效。','Invalid skill action or filter.'],
  ['请在个人库管理本机技能的启用状态。','Manage local skills from the personal library.'],
  ['历史会话回查仅在个人工作台可用。','Session search is only available in the personal workspace.'],
  ['请使用页面上的表单。','Use the form on this page.'],
  ['表单无效或超出大小限制。','Invalid or oversized form.'],
  ['请求来源无效。','Invalid request origin.'],
  ['密钥箱仅在个人统一记忆中使用。','Vault is available in the personal library only.'],
  ['密钥箱操作未完成。请检查密码、条目 ID、JSON 内容及同步状态；远端若有更新，先保留本地修改再处理冲突。',
    'Vault operation incomplete. Check the password, entry ID, JSON and sync status. Preserve local edits before resolving remote changes.'],
]);

export function serverMessage(text) {
  const prefix = '操作未完成：';
  if (typeof text !== 'string') return text;
  const operation = text.startsWith(prefix);
  const detail = operation ? text.slice(prefix.length) : text;
  // Activation can succeed for some clients. Preserve each client's own diagnostic.
  const partial = '启用方式已保存，部分客户端配置待检查。';
  const translated = detail.startsWith(partial)
    ? 'Memory mode saved. Check the remaining client settings.' +
      (detail.length > partial.length ? ' ' + detail.slice(partial.length) : '')
    : errors.get(detail);
  if (!operation && !translated) return text;
  return lang => lang === 'en' ? (operation ? 'Action incomplete. ' : '') + (translated || detail) : text;
}
