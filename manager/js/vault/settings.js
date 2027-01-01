import { query } from '../shared/dom.js';
import { formFields } from '../shared/forms.js';
import { labels } from '../shared/i18n.js';

export const t = labels({
  title:['私有密钥箱','Private vault'], personal:['密钥箱属于个人统一记忆。','The vault belongs to your personal library.'],
  open:['前往个人库设置','Go to personal settings'], error:['配置无法读取，请通过 CLI 检查。','Cannot read the configuration. Check it with the CLI.'],
  enabled:['已启用','Enabled'], disabled:['未启用','Disabled'],
  intro:['为统一记忆关联一个专用私有仓库后启用。凭据通过密钥 ID 与记忆条目关联，整个密钥箱使用主密码加密。',
    'Connect a dedicated private repository to enable the vault. IDs link secrets to memories. A master password encrypts the entire vault.'],
  repo:['密钥箱仓库','Vault repository'], manage:['管理密钥箱','Manage vault'], path:['本机目录：','Local folder '],
  on:['自动同步：已开启','Automatic sync on'], off:['自动同步：已关闭（默认）','Automatic sync off (default)'],
  storage:['独立仓库只存密文，当前分支仅保留一个最新版提交。','The separate repository only stores encrypted data. Its current branch retains only the latest commit.'],
  stop:['关闭自动同步','Turn off automatic sync'], start:['开启自动同步（读写与 umem sync 自动同步密文）','Sync encrypted data automatically on access and umem sync'],
  disable:['停用密钥箱（保留数据）','Disable vault and keep its data'], url:['密钥箱私有 Git 仓库','Private vault Git repository'],
  directory:['独立本地目录（绝对路径）','Separate local folder (absolute path)'], branch:['分支','Branch'],
  auto:['自动同步密文（可选，默认关闭）','Automatic encrypted sync (optional, off by default)'],
  manual:['关闭（手动拉取/推送）','Off (pull and push manually)'],
  automatic:['开启（读写与 umem sync 自动拉取/推送密文）','On (sync encrypted data on access and umem sync)'],
  connect:['连接仓库并启用密钥箱','Connect repository and enable vault'],
});

export function vaultForm({h, fields}, csrf, destination) {
  return (op, ...children) => h('form', {method:'post', action:'/vault#feedback', class:'hub-form', autocomplete:'off'},
    fields({csrf, library:'primary', return_view:destination, op}), children);
}

export function settings(data, ui, csrf) {
  const {h, link, fields} = ui;
  const {field, submit, actions} = formFields(ui, 'vault-');
  const form = vaultForm(ui, csrf, 'sync_hub');
  const heading = h('h2', 'hub-section-title', t('title'));
  const base = {class:'hub-section', id:'vault-settings'};
  if (!data.personal) return h('section', base, heading, h('p', null, t('personal')),
    link(query({library:'primary', view:'sync_hub'}, '#vault-settings'), t('open'), 'btn btn-secondary'));
  if (data.failed) return h('section', base, heading, h('p', 'message error', t('error')));
  const {enabled, remote, path, branch, auto} = data;
  return h('section', base,
    h('div', 'hub-toolbar', heading, h('span', 'meta-chip', t(enabled ? 'enabled' : 'disabled'))),
    h('p', 'field-hint', t('intro')),
    enabled ? [
      h('article', 'hub-card', h('div', 'hub-card-head', h('h3', null, t('repo')),
        link(query({library:'primary',view:'vault'}), t('manage'), 'btn btn-primary btn-compact')),
      h('p', 'hub-card-path', remote), h('p', 'hub-card-path', t('path'), h('code', null, path)),
      h('p', 'field-hint', h('span', 'meta-chip', t(auto ? 'on' : 'off')), ' ', t('storage'))),
      form('auto_sync', fields({auto_sync:!auto}), actions(submit(t(auto ? 'stop' : 'start'),'secondary'))),
      form('disable', actions(submit(t('disable'),'secondary'))),
    ] : form('configure',
      field('remote_url', t('url'), {value:remote, required:true, placeholder:'git@github.com:you/vault.git'}),
      field('path', t('directory'), {value:path, required:true}),
      field('branch', t('branch'), {value:branch, required:true}),
      field('auto_sync', t('auto'), {value:'false', choices:[['false',t('manual')],['true',t('automatic')]]}),
      actions(submit(t('connect')))));
}
