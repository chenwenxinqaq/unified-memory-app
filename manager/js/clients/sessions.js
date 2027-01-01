import { labels } from '../shared/i18n.js';

const t = labels({
  title:['历史会话回查','Session search'],
  description:['供 Agent 通过 MCP（session_search / session_read）按需核对本机历史对话，不影响普通记忆检索',
    'Agents can check local conversations via MCP (session_search / session_read). Regular memory search is unaffected.'],
  foreign:['设置来自其他环境。请明确选择本机范围。','Settings came from another environment. Choose a local scope.'],
  cliOnly:['全局检索仅 CLI 可用。切换到任一检索范围将启用 MCP。','Global search is CLI-only. Choosing a search scope will enable MCP.'],
  connect:['暂无已接入的来源。接入客户端或手动选择来源后才能检索。','Connect a client or select sources manually to start searching.'],
  replace:['切换全局范围会替换指定目录的独立授权。','Changing global scope will replace per-directory permissions.'],
  cli:['仅 CLI','CLI only'], inactive:['未生效','Inactive'], directories:['指定目录','Directories'],
  all:['跨所有项目','All projects'], project:['仅当前项目','Current project only'], off:['关闭回查','Off'],
  allHint:['Agent 可跨项目检索已选客户端的历史对话，无需手动添加目录。','Search conversations across projects for selected clients. No directories to add.'],
  projectHint:['只允许检索 Agent 当前工作目录内的历史对话，不跨项目。','Limit conversation search to the current working directory.'],
  offHint:['停用 session_search 与 session_read，不向 Agent 暴露会话检索工具。','Disable session_search and session_read and hide them from agents.'],
  default:['默认生效','Default'], active:['当前生效','Active'], change:['点击切换','Switch'],
  enable:['启用 MCP','Enable MCP'], waiting:['等待接入','Waiting for clients'],
  indexed:['已索引 {0} 个项目 · {1} 份会话','Indexed {0} projects · {1} sessions'],
  onDemand:['首次跨项目搜索时自动按需建立本地索引','A local index is created on your first cross-project search.'],
  update:['更新索引','Update index'], settings:['来源设置','Source settings'], follow:['跟随已接入客户端','Follow connected clients'],
  manual:['手动选择','Choose manually'], none:['暂无已接入的来源','No connected sources'],
  exclude:['排除目录','Excluded directories'], paths:['可选，每行一个绝对路径（含子目录）','Optional. One absolute path per line, including subdirectories.'],
  sources:['允许检索的客户端来源','Allowed client sources'], save:['保存来源','Save sources'],
  apply:['保存来源与排除项','Save sources and exclusions'], useCli:['请用 CLI 逐个修改指定目录的授权。','Use the CLI to edit individual directory permissions.'],
  grants:['指定目录与来源','Directories and sources'], advanced:['来源、排除目录与索引','Sources, exclusions and index'],
  activation:['统一记忆启用方式','Memory activation'],
  allClients:['作用于本机所有已接入客户端，切换后请重启客户端或新建会话','Applies to all connected clients on this device. Restart them or start a new session.'],
  automatic:['自动记忆','Automatic memory'], automaticHint:['对话中按需查找历史记忆，保存可复用的重要结论。','Look up memories as needed and save reusable conclusions.'],
  'skill-only':['仅 skill 模式','Skill only'], 'skill-onlyHint':['仅在你明确要求或手动调用 unified-memory 技能时使用记忆。','Use memory only on explicit request or when you invoke the unified-memory skill.'],
});

const sessionPath = '/agent#session-search-settings';

function modeCard(ui, action, fields, name, active, badge, enable = false) {
  const {h, post, button} = ui;
  const content = [h('div', 'mode-card-top', h('strong', null, t(name)),
    h('span', 'mode-card-badge', t(badge || (active ? 'active' : 'change')))), h('p', null, t(name + 'Hint'))];
  return post(action, fields, '', button(content, active ? 'mode-card is-active' : 'mode-card',
    {'aria-pressed':String(active), disabled:active && !enable}));
}

export function activation({library, mode}, ui, csrf) {
  const {h} = ui;
  return h('section', {class:'ops-callout ops-callout-info', 'aria-label':t('activation')},
    h('div', 'activation-head', h('strong', null, t('activation')), h('span', 'act-meta', t('allClients'))),
    h('div', 'mode-cards', ['automatic','skill-only'].map(name => modeCard(ui, '/agent#feedback',
      {csrf, library, tab:'', target:'all', op:'activation', activation_mode:name}, name, mode === name))));
}

function advanced(st, ui, base) {
  const {h, post, button} = ui;
  const labels = st.source_labels;
  const follow = st.follow_connected;
  const radio = (value, checked, key) => h('label', null,
    h('input', {type:'radio', name:'session_sources', value, checked}), h('span', null, t(key)));
  const connected = st.connected.map(k => labels[k]).join(' · ');
  const sources = !st.exact && [
    h('div', {class:'session-source-mode', role:'group', 'aria-label':t('settings')},
      radio('connected', follow, 'follow'), radio('manual', !follow, 'manual')),
    h('span', 'act-meta session-connected', connected || t('none'))];
  const exclusions = !st.exact && h('label', 'session-excl-field', h('span', null, t('exclude'), ' ', h('small', null, t('paths'))),
    h('textarea', {name:'session_excluded', rows:2, maxlength:262144, spellcheck:'false', placeholder:'/Users/name/private-project'},
      st.exclusions.join('\n')));
  const boxes = Object.entries(labels).map(([k, label]) => h('label', 'session-src-chip',
    h('input', {type:'checkbox', name:'source_' + k, value:'1', checked:st.sources.includes(k)}), h('span', null, label)));
  const form = st.can_edit_filters ? post(sessionPath, {...base, op:'session-search', session_mode:st.mode,
    session_revision:st.revision, session_advanced:1}, 'session-advanced-form', sources,
    h('div', {class:'session-src-grid', role:'group', 'aria-label':t('sources')}, boxes), exclusions,
    h('div', 'session-advanced-actions', button(t(st.exact ? 'save' : 'apply'), 'btn btn-secondary btn-compact')))
    : st.exact && h('p', 'act-meta', t('useCli'));
  const index = st.mode === 'all' && st.enabled && !!st.sources.length && st.current_environment &&
    post(sessionPath, {...base, op:'session-index'}, 'session-index-row',
      h('span', 'act-meta', st.index?.files ? t('indexed', st.index.projects, st.index.files) : t('onDemand')),
      button(t('update'), 'btn btn-ghost btn-compact'));
  return h('details', 'stray-files session-advanced', h('summary', null, t(st.exact ? 'grants' : 'advanced')),
    !!st.directories.length && h('div', 'session-directories', h('strong', null, t('directories')),
      h('ul', null, st.directories.map(rule => h('li', null, h('code', null, rule.project), ' ',
        rule.sources.map(k => labels[k]).join(' · '), ' ', h('span', null, rule.allow_mcp ? 'MCP + CLI' : t('cli')),
        ' ', !rule.active && h('span', null, t('inactive')))))), form, index);
}

export function sessionCard({library, sessions:st}, ui, csrf) {
  if (!st) return null;
  const {h} = ui;
  const base = {csrf, library, tab:'', target:'all'};
  const props = {class:'ops-callout ops-callout-' + (st.error ? 'warn' : 'info'),
    id:'session-search-settings', 'aria-label':t('title')};
  const header = h('div', 'activation-head', h('strong', null, t('title')), h('span', 'act-meta', st.error || t('description')));
  if (st.error) return h('section', props, header);
  const current = st.current_environment;
  const notice = !current ? 'foreign' : st.mode === 'off' ? null : !st.exact && !st.allow_mcp ? 'cliOnly'
    : st.follow_connected && !st.sources.length ? 'connect' : null;
  const modes = ['all','project','off'].map(name => {
    const active = current && st.mode === name && !st.exact;
    const enable = active && name !== 'off' && !st.allow_mcp;
    const badge = !active ? null : enable ? 'enable' : name !== 'off' && !st.enabled ? 'waiting'
      : name === 'all' && st.default ? 'default' : null;
    return modeCard(ui, sessionPath, {...base, op:'session-search', session_mode:name, session_revision:st.revision},
      name, active, badge, enable);
  });
  return h('section', props, header, notice && h('p', 'act-meta', t(notice)),
    !!st.directories.length && h('p', 'act-meta', t('replace')),
    h('div', 'mode-cards mode-cards-3', modes), advanced(st, ui, base));
}
