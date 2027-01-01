export function select({h}, attrs, choices, value) {
  return h('select', attrs, choices.map(([key, text]) => h('option', {value:key, selected:key === value}, text)));
}

// Common controls for local settings forms. Give every field a stable label and hint.
export function formFields({h, button}, prefix = '') {
  function field(name, label, options = {}) {
    const {id = prefix + name, hint, rows, choices, value = '', type = 'text', ...attrs} = options;
    const common = {id, name, 'aria-describedby':hint && id + '-hint', ...attrs};
    const control = choices
      ? select({h}, common, choices, value)
      : rows ? h('textarea', {...common, rows}, value)
      : h('input', {...common, type, value});
    return h('div', 'field-group', h('label', {class:'field-label', for:id}, label), control,
      hint && h('span', {class:'field-hint', id:id+'-hint'}, hint));
  }
  const check = (name, label, checked = false, attrs) => h('label', 'checkbox-row',
    h('input', {type:'checkbox', name, value:'1', checked, ...attrs}), h('span', null, label));
  const pair = (...fields) => h('div', 'form-row-two', fields);
  const actions = (...buttons) => h('div', 'form-actions', buttons);
  const submit = (label, style = 'primary', attrs) => button(label, 'btn btn-' + style, attrs);
  return {field, check, pair, actions, submit};
}
