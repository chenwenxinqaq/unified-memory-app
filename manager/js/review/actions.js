export function action({post, button}, endpoint, fields, op, label, primary = false) {
  return post(endpoint + '#feedback', {...fields, op}, null,
    button(label, 'btn btn-' + (primary ? 'primary' : 'ghost') + ' btn-compact'));
}
