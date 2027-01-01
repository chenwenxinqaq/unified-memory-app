// Header and feedback are shared by the web and desktop detail sheets.
export function detailHeader({h}, {desktop, title, badges, meta, actions}) {
  return h('div', desktop ? 'sheet-head detail-header' : 'detail-header',
    h('div', 'detail-heading-wrap', badges,
      h('h1', {class:'detail-title', id:'detail-title', tabindex:-1}, title), meta),
    h('div', desktop ? 'sheet-actions detail-actions' : 'detail-actions', actions));
}

export function feedback({h}, {error, notice}) {
  if (!error && !notice) return null;
  return h('p', {class:error ? 'message error' : 'message', id:'feedback',
    role:error ? 'alert' : 'status', tabindex:-1}, error || notice);
}
