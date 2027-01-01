import { labels } from './i18n.js';

const t = labels({
  title:['类别','Category'], L0:['操作约束','Constraints'], L1:['可复用方法','Reusable methods'],
  L2:['协作偏好','Preferences'], L3:['项目状态','Project status'], L4:['事故归档','Incident archive'],
});

export const layerTitle = layer => t(layer);

export function layerOptions({h}, layers, selected, prefix = 'layer-opt-') {
  const value = layers.includes(selected) ? selected : layers[0];
  return h('fieldset', 'choice-fieldset', h('legend', null, t('title')),
    h('div', 'radio-cards', layers.map(key => h('span', 'radio-pill',
      h('input', {type:'radio', id:prefix+key, name:'layer', value:key, checked:key === value, required:true}),
      h('label', {for:prefix+key}, h('span', 'layer-badge layer-' + key, key), ' ', layerTitle(key))))));
}

const short = labels({
  L0:['约束','Constraints'], L1:['方法','Methods'], L2:['偏好','Preferences'],
  L3:['项目','Projects'], L4:['归档','Archive'],
});
export const shortLayer = layer => short(layer);
