"""Vault fragments rendered inside Unified Memory's own navigation and theme."""
from html import escape
import json
from urllib.parse import urlencode
import vault


def enabled():
    try:
        return bool(vault.Vault().config(False).get('enabled'))
    except (ValueError, OSError):
        return False


def _link(view, key='primary', anchor=''):
    return '/?' + urlencode({'library': key, 'view': view}) + anchor


def _form(token, op, body, key='primary', return_view='vault'):
    return (f'<form method="post" action="/vault#feedback" class="hub-form" autocomplete="off">'
            f'<input type="hidden" name="csrf" value="{escape(token, quote=True)}">'
            f'<input type="hidden" name="library" value="{escape(key, quote=True)}">'
            f'<input type="hidden" name="return_view" value="{escape(return_view, quote=True)}">'
            f'<input type="hidden" name="op" value="{op}">{body}</form>')


def _field(name, label, *, value='', kind='text', required=False, placeholder='', prefix='vault'):
    ident = prefix + '-' + name
    return (f'<div class="field-group"><label class="field-label" for="{ident}">{label}</label>'
            f'<input id="{ident}" name="{name}" type="{kind}" value="{escape(value, quote=True)}"'
            f' placeholder="{escape(placeholder, quote=True)}"'
            + (' required' if required else '')
            + (' autocomplete="new-password" maxlength="4096"' if kind == 'password' else '')
            + '></div>')


def _password(prefix):
    return _field('master_password', '主密码', kind='password', required=True, prefix=prefix)


def _button(label, secondary=False):
    return f'<div class="form-actions"><button class="btn btn-{"secondary" if secondary else "primary"}" type="submit">{label}</button></div>'


def render_panel(token, key='primary', result=None):
    v = vault.Vault()
    status = v.status()
    settings = escape(_link('sync_hub', anchor='#vault-settings'))
    if key != 'primary':
        return '<p>密钥箱仅在个人统一记忆中使用。</p>'
    if not status.get('enabled'):
        return f'<p>密钥箱尚未启用。</p><a class="btn btn-primary" href="{settings}">在共享与同步中配置</a>'
    out = '<div class="sync-hub vault-panel">'
    if result is not None:
        out += ('<section class="hub-section"><h2 class="hub-section-title">本次结果</h2>'
                '<p class="field-hint">凭据只显示在本次响应中，不写入普通记忆或应用日志。查看后请离开此页。</p>'
                '<pre class="markdown-raw">' + escape(json.dumps(result, ensure_ascii=False, indent=2)) + '</pre></section>')
    out += ('<section class="hub-section"><div class="hub-toolbar"><h2 class="hub-section-title">主密码解锁 · 用完即锁定</h2>'
            f'<a class="btn btn-ghost btn-compact" href="{settings}">仓库与启用设置</a></div>'
            '<p>密钥箱是统一记忆的一部分。主密码不落盘保存、不跨会话缓存；agent 仅在当前会话尚未提供主密码时向你询问（同会话后续操作可复用）。</p>')
    if not status['initialized']:
        fields = _password('init') + _field('confirm_password', '再次输入主密码', kind='password', required=True, prefix='init') + _button('建立加密密钥箱')
        out += _form(token, 'init', fields)
    else:
        fields = ('<div class="field-group"><label class="field-label" for="vault-action">操作</label>'
                  '<select id="vault-action" name="action"><option value="list">列出条目（不显示凭据）</option>'
                  '<option value="read">读取一个条目</option><option value="put">新增或更新条目</option><option value="delete">删除一个条目</option></select></div>'
                  + _field('id', '密钥 ID', placeholder='qq-mail')
                  + _field('title', '检索名称（不填密码或账号）', placeholder='QQ 邮箱凭据')
                  + _field('entry_ref', '关联记忆条目', placeholder='methods/qq-mail-baidu-mac-access.md')
                  + '<div class="field-group"><label class="field-label" for="vault-value">凭据内容（写入时填写 JSON）</label><textarea id="vault-value" name="value" rows="5" spellcheck="false" autocomplete="off" placeholder="{}"></textarea></div>'
                  + _password('use') + _button('解锁并执行本次操作'))
        out += _form(token, 'use', fields)
    auto_on = bool(status.get('auto_sync', False))
    out += '</section><section class="hub-section"><div class="hub-toolbar"><h2 class="hub-section-title">密文跨设备同步</h2>'
    out += f'<span class="meta-chip">{"自动同步：已开启" if auto_on else "自动同步：已关闭（默认）"}</span></div>'
    out += '<p>' + ('有本地修改，等待推送。' if status['dirty'] else '本地与上次同步版本一致。') + '</p>'
    toggle_val = 'false' if auto_on else 'true'
    toggle_label = '关闭自动同步' if auto_on else '开启自动同步'
    out += _form(token, 'auto_sync', f'<input type="hidden" name="auto_sync" value="{toggle_val}">' + _button(toggle_label, True))
    out += _form(token, 'pull', _button('拉取最新版密文', True)) + _form(token, 'push', _button('推送为唯一当前版本'))
    out += '<p class="field-hint">开启自动同步后，查询/读取与写入前会自动拉取最新密文，写入后自动推送，且随 umem sync 联动；此仓库当前分支仅保留一个无父提交。</p></section>'
    if status['initialized']:
        fields = (_password('rekey') + _field('new_password', '新主密码', kind='password', required=True, prefix='rekey')
                  + _field('confirm_password', '再次输入新主密码', kind='password', required=True, prefix='rekey')
                  + _button('重新加密（随后需要推送）', True))
        out += '<details class="hub-collapse"><summary>更换主密码</summary>' + _form(token, 'rekey', fields) + '</details>'
    return out + '</div>'


def render(token, result=None, **kwargs):
    """Compatibility for fragment callers. Does not create a standalone HTML document."""
    return render_panel(token, result=result)


def action(fields):
    v, op = vault.Vault(), fields.get('op')
    if op == 'configure':
        auto_raw = fields.get('auto_sync')
        auto_flag = None if auto_raw in (None, '') else (str(auto_raw).lower() == 'true')
        return v.configure(fields.get('remote_url', ''), fields.get('path', ''), fields.get('branch', 'main'), auto_sync=auto_flag)
    if op == 'auto_sync':
        return v.set_auto_sync(str(fields.get('auto_sync', '')).lower() == 'true')
    if op == 'disable':
        return v.disable()
    if op == 'pull':
        return v.pull()
    if op == 'push':
        return v.push()
    password = fields.get('master_password', '')
    if op == 'init':
        if password != fields.get('confirm_password'):
            raise vault.VaultError('两次主密码不一致。')
        return v.initialize(password)
    if op == 'rekey':
        if fields.get('new_password') != fields.get('confirm_password'):
            raise vault.VaultError('两次新密码不一致。')
        return v.rekey(password, fields.get('new_password', ''))
    if op == 'use':
        args = {'master_password': password, 'id': fields.get('id', ''), 'entry_ref': fields.get('entry_ref', ''), 'title': fields.get('title', '')}
        verb = fields.get('action')
        if verb not in ('list', 'read', 'put', 'delete'):
            raise vault.VaultError('未知操作。')
        if verb == 'put':
            args['value'] = vault._json(fields.get('value', ''))
        return vault.mcp_call('vault_' + verb, args)
    raise vault.VaultError('未知操作。')
