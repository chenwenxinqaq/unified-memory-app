import { query } from '../shared/dom.js';
import { syncChips } from '../shared/sync.js';
import { importButton } from '../shared/import.js';
import { t } from './i18n.js';
import { activation, sessionCard } from './sessions.js';
export { sessionCard };

const hooks = items => items.filter(k => ['start','prompt','checkpoint','stop'].includes(k));

function components({components:parts, editor}, {h}) {
  const names = {instructions:t('rules'), mcp:t('mcp'), skill:'Skills', hooks:t('hooks')};
  return ['instructions','hooks','mcp','skill'].filter(k => parts[k]).map(k => {
    const {state, linked, total} = parts[k];
    const warning = ['drifted','modified','conflict','symlink'].includes(state);
    const chip = (variant, ...text) => h('span', 'chip-' + variant, text);
    if (k === 'hooks' && editor.paused) {
      if (state === 'managed') return chip('ok', t('hooksOff'));
      return warning ? chip('warn', t('hooksPending')) : chip('off', t('hooksNone'));
    }
    const label = names[k];
    const suffix = total == null ? '' : ' (' + (linked ?? 0) + '/' + total + ')';
    if (state === 'managed') return chip('ok', '✓ ', label, suffix);
    if (warning) return chip('warn', t('warn', label), suffix);
    return chip('off', t(state === 'off' ? 'off' : 'missing', label));
  });
}

function combination({editor, eligible}, defaultsError, {h}) {
  const {selection, defaults, enrolled, paused, paths} = editor;
  if (!enrolled) return eligible && !defaults.length && !defaultsError && h('span', 'client-combination', t('unsupported'));
  const labels = {mcp:'MCP', instructions:t('instructions'), skill:'Skills'};
  const parts = Object.keys(labels).filter(k => selection.includes(k)).map(k => labels[k]);
  const n = hooks(selection).length;
  if (paths.hooks) parts.push(!n ? t('noHooks') : paused ? t('paused') : t('hooksCount', n));
  if (selection.includes('quiet')) parts.push(t('quiet'));
  const custom = defaults.length && (defaults.length !== selection.length || selection.some(k => !defaults.includes(k)));
  return [h('span', 'client-combination', parts.flatMap((v,i) => i ? [' · ', v] : [v])),
    !!custom && h('span', 'client-custom', t('custom'))];
}

function agentCard(a, data, ui, base) {
  const {h, post, button, link} = ui;
  const {id, priority, recent, pending} = a;
  const managed = a.state === 'managed';
  const review = priority === 0;
  const active = managed || review;
  const batch = data.selectable.length > 1 && data.selectable.includes(id);
  const name = h('strong', null, a.name);
  const badge = managed ? 'managed' : review ? 'drifted' : priority === 1 ? 'detected' : 'unmanaged';
  const plain = badge === 'unmanaged' || (managed && !recent);
  const control = (op, label, style, secondary = false) => post('/agent#feedback', {...base, target:id, op},
    secondary ? 'intent-secondary' : '', button(t(label), 'btn btn-' + style + ' btn-compact'));
  return h('li', {class:'agent-item intent-row', 'data-agent':id, 'data-state':a.state, 'data-pending':pending},
    h('div', 'agent-info',
      h('div', 'agent-name-row', batch ? h('label', 'checkbox-row',
        h('input', {type:'checkbox', form:'connect-selected', name:'include_' + id, value:1, checked:true}), name) : name,
      h('span', plain ? 'status-pill' : 'status-pill status-pill-' + badge, t(badge),
        managed && [' · ', t(recent ? 'recent' : 'inactive')])),
      combination(a, data.defaults_error, ui),
      h('details', 'stray-files', h('summary', null, t('details')), h('div', 'check-chips', components(a, ui))),
      !!a.issues.length && h('p', 'agent-issue', a.issues.join('；'))),
    h('div', 'agent-btns' + (managed && !pending ? ' intent-actions' : ''),
      managed ? control('connect','reconnect','ghost',true)
        : review ? control('connect','update','warn') : control('connect','connect','primary'),
      active && control('disconnect','disconnect','danger-ghost',true),
      a.automatic && importButton(ui, base.csrf, id),
      a.inbox && link(query({view:'memory_import', client:id}, '#detail-title'),
        [t(a.automatic ? 'inbox' : 'import'), pending ? ' (' + pending + ')' : ''],
        'btn btn-ghost btn-compact' + (pending ? '' : ' intent-secondary'))));
}

function strayFiles({stray, stray_count:n}, {h, post, button, link}, csrf) {
  if (!n) return null;
  return h('section', {class:'ops-callout ops-callout-warn', 'aria-label':t('stray')},
    h('div', 'ops-callout-head', h('div', null, h('strong', null, t('strayCount', n))),
      h('div', 'ops-callout-actions', post('/memory_import', {csrf, op:'import', client:'claude'}, '',
        button(t('importStray'), 'btn btn-warn btn-compact')),
      link(query({view:'memory_import', client:'claude'}, '#detail-title'), t('queue'), 'btn btn-ghost btn-compact'))),
    h('details', 'stray-files', h('summary', null, t('paths', n)),
      h('ul', null, stray.map(path => h('li', null, h('code', null, path))), n > stray.length && h('li', null, t('more', n - stray.length)))));
}

function defaultsForm(data, {h, fields, button}, base) {
  const {defaults, defaults_error:error, selectable, agents} = data;
  const {selection, revision} = defaults;
  const names = {mcp:'mcp', instructions:'rules', skill:'tagSkill', start:'tagStart', prompt:'tagPrompt',
    checkpoint:'tagCheckpoint', stop:selection.includes('quiet') ? 'tagQuiet' : 'tagStop'};
  const tags = selection.filter(k => k !== 'quiet').map(k => names[k]);
  if (!hooks(selection).length) tags.push('noHooks');
  else if (data.mode === 'skill-only') tags.push('paused');
  const n = selectable.length;
  const values = {...base, target:'selected', op:'apply-defaults', defaults_revision:revision};
  const targets = agents.filter(a => selectable.includes(a.id));
  for (const a of targets) values['revision_' + a.id] = a.editor.revision;
  if (n === 1) values['include_' + selectable[0]] = 1;
  const scope = n > 1 ? t('many', n) : n ? t('single', targets[0].name) : t('unavailable');
  return h('form', {id:n > 1 ? 'connect-selected' : 'client-defaults', class:'client-defaults',
    method:'post', action:'/agent#feedback', 'aria-label':t('global')}, fields(values),
    h('div', 'defaults-copy', h('strong', null, t('defaults')),
      h('div', 'defaults-tags', tags.map(tag => h('span', null, t(tag)))), h('p', null, error || scope)),
    h('div', 'defaults-actions',
      button(t('edit'), 'btn btn-secondary btn-compact', {type:'button', 'data-edit-defaults':true, disabled:!!error}),
      !!n && button(t('preview'), 'btn btn-ghost btn-compact', {type:'button', 'data-batch-editor':true, 'aria-label':t('selected')}),
      !!n && button(t('oneClick'), 'btn btn-primary btn-compact')));
}

export function render(data, ui, csrf) {
  const {h, button, post, link} = ui;
  if (data.failed) return h('div', 'agents-ribbon', h('p', 'agents-subtitle', t('sandbox'), h('code', null, 'umem web'), t('local')));
  const {agents, sync, library} = data;
  const base = {csrf, library, tab:''};
  const managed = agents.filter(a => a.state === 'managed').length;
  const issues = agents.filter(a => a.priority === 0).length;
  const removable = agents.some(a => hooks(a.editor.selection).length);
  const active = agents.filter(a => a.priority < 3);
  const others = agents.filter(a => a.priority === 3);
  const list = (rows, title) => h('ul', {class:'agents-cards', 'aria-label':t(title)}, rows.map(a => agentCard(a, data, ui, base)));
  return h('div', 'ops-flat', data.trial && h('div', 'client-sandbox', t('trial')),
    h('div', 'agents-ribbon-top', h('div', 'check-chips', syncChips(sync, ui),
      managed || issues ? h('span', 'meta-chip', t('configured', managed)) : h('span', 'chip-off', t('noSetup')),
      !!issues && h('span', 'chip-warn', t('issues', issues))),
    h('div', {class:'agents-global-actions', role:'group', 'aria-label':t('actions')},
      removable && button(t('offAll'), 'btn btn-secondary btn-compact', {type:'button', 'data-remove-hooks':true}),
      post('/doctor#feedback', base, '', button(t('doctor'), 'btn btn-secondary btn-compact')))),
    !!sync.conflicts && h('p', 'agent-issue', t('conflicts', sync.conflicts), ' ',
      link(query({library, view:'conflicts'}, '#detail-title'), t('merge'))),
    defaultsForm(data, ui, base), !!active.length && list(active, 'controls'),
    !!others.length && h('details', {class:'clients-uninstalled', open:!active.length},
      h('summary', null, h('span', null, t('undetected', others.length)), h('span', 'detail-collapse-hint', t('hand'))),
      list(others, 'other')),
    activation(data, ui, csrf), sessionCard(data, ui, csrf), strayFiles(data, ui, csrf));
}
