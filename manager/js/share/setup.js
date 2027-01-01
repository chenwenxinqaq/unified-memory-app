import { createView } from '../shared/dom.js';
import { choice, existingHint, layerChoices } from './view.js';
import { t } from './i18n.js';

export function setupShare(root, {targets, layer:source}, {ui, signal}) {
  const form = root.querySelector('.share-form');
  const {target_library:library, target_layer:layer, confirm_layer_change:change, overwrite} = form.elements;
  const target = () => targets.find(option => option.key === library.value);
  const hint = form.querySelector('#share-layer-hint');
  const existing = form.querySelector('#share-existing');
  function update(reset) {
    const selected = target();
    const state = choice(selected, source, layer.value);
    form.elements.target_mount.value = selected.mount;
    form.elements.target_revision.value = state.revision;
    if (reset) change.checked = overwrite.checked = false;
    change.disabled = !state.changed;
    change.required = state.changed;
    overwrite.disabled = !state.replace;
    overwrite.required = state.replace;
    form.querySelector('#share-layer-change').hidden = !state.changed;
    form.querySelector('#share-overwrite').hidden = !state.replace;
    form.querySelector('[type=submit]').disabled = !!state.blocked || !state.layer;
    hint.textContent = ui.text(t(state.hint));
    existing.hidden = !state.blocked && !state.replace;
    existing.replaceChildren(...existingHint(createView(), selected, state));
  }
  function select(reset = true) {
    const selected = target();
    const {layer:value} = choice(selected, source, reset ? undefined : layer.value);
    layer.replaceChildren(...layerChoices(createView(), selected.layers, value).flat());
    update(reset);
  }
  library.onchange = () => select();
  layer.onchange = () => update(true);
  form.closest('dialog').addEventListener('close', () => select(), {signal});
  window.addEventListener('pageshow', e => { if (e.persisted) select(); }, {signal});
  document.addEventListener('umem:languagechange', () => select(false), {signal});
  select();
}
