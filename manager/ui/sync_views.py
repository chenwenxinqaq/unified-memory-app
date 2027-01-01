"""Multi-library sync status strip, Git Sync Hub, conflict diff/merge, and share dialog."""

import difflib
from html import escape
import json

from ui.chrome import glyph
from ui.constants import LAYERS, LAYER_SHORT
from library_actions import conflict_preview, mount_revision, share_target
from library_paths import ALL_LAYERS, DESCRIPTION_LIMIT, data_root
from async_sync import is_stale_active
import sync_git
from markdown_render import hidden, query


def display_remote_url(remote_url):
    """Return a credential-free URL for HTML values and status text."""
    return sync_git.redact_remote_url(remote_url or "")


def render_library_sync_bar(library, key, token, tab=""):
    """Build compact status summary chips and quick sync action for the collapsible ops strip."""
    sync_cfg = library.sync_config or {}
    remote = sync_cfg.get("remote") or "origin"
    branch = sync_cfg.get("branch") or ""
    st = sync_git.git_status(library.root, remote=remote, branch=branch)
    async_status = library.async_sync_status() if hasattr(library, "async_sync_status") else {}
    role_badge = "个人主库" if library.role == "personal" else ("共享只读" if library.is_readonly else "团队共写")

    parts = [f'<span class="meta-chip">{role_badge}</span>']
    if sync_cfg.get("auto_push") and library.mode == "rw":
        async_state = str(async_status.get("status") or "").casefold()
        if async_state in {"pending", "running"}:
            if is_stale_active(async_status):
                parts.append('<span class="chip-warn">! 上次后台同步未完成</span>')
            else:
                parts.append('<span class="chip-ok">⟳ 后台同步中</span>')
        elif async_state == "conflict":
            parts.append('<span class="chip-warn">⚠ 后台同步有冲突</span>')
        elif async_state == "error":
            parts.append('<span class="chip-warn">! 后台同步失败</span>')
        else:
            parts.append('<span class="meta-chip">后台同步已开启</span>')
    if st.get("is_repo"):
        br_txt = st.get("branch") or "main"
        parts.append(f'<span class="meta-chip">Git: {escape(br_txt)}</span>')
        if st.get("remote_url"):
            parts.append('<span class="chip-ok">✓ 远端已配</span>')
            if st.get("behind"):
                parts.append(f'<span class="chip-warn">↓ 落后 {st["behind"]}</span>')
            if st.get("ahead"):
                parts.append(f'<span class="chip-warn">↑ 待推送 {st["ahead"]}</span>')
        else:
            parts.append('<span class="chip-off">○ 未绑远端</span>')
        if st.get("dirty_count"):
            parts.append(f'<span class="chip-warn">● {st["dirty_count"]} 未提交</span>')
    else:
        parts.append('<span class="chip-off">○ 未启用 Git</span>')

    actions = []
    conflicts = st.get("conflicts") or []
    if conflicts:
        conflict_href = query(library=key, view="conflicts") + "#detail-title"
        actions.append(
            f'<a class="btn btn-warn btn-compact" href="{escape(conflict_href)}">⚠ 处理 {len(conflicts)} 个冲突</a>'
        )
    if st.get("is_repo") and st.get("remote_url"):
        sync_label = "拉取更新" if library.is_readonly else "Git 同步"
        actions.append(
            f'<form method="post" action="/sync#feedback">'
            f'{hidden("csrf", token)}{hidden("library", key)}{hidden("tab", tab)}'
            f'{hidden("mount_revision", mount_revision(library))}'
            f'<button class="btn btn-secondary btn-compact" type="submit">{sync_label}</button>'
            f"</form>"
        )
    hub_href = query(library=key, view="sync_hub") + "#detail-title"
    actions.append(f'<a class="btn btn-ghost btn-compact" href="{escape(hub_href)}">共享与同步</a>')
    return {
        "chips": "".join(parts),
        "actions": "".join(actions),
        "conflicts": conflicts,
        "status": st,
    }


def render_share_dialog_html(token, key, topic_entry, writable_shared_libs):
    """Render native modal dialog to promote/share a personal topic into a writable shared library."""
    if not writable_shared_libs:
        return ""
    lib_options = []
    for lk, lib in writable_shared_libs:
        labels = {lyr: f"{LAYERS[lyr][0]}（{lyr}）" for lyr in ALL_LAYERS if lyr in lib.allowed_layers}
        existing = share_target(lib, topic_entry.slug)
        lib_options.append(
            f'<option value="{escape(lk)}" data-layers="{escape(json.dumps(labels, ensure_ascii=False))}" '
            f'data-mount="{mount_revision(lib)}" data-existing="{escape(json.dumps(existing, ensure_ascii=False))}">'
            f'{escape(lib.label)}</option>'
        )
    terms = "".join(
        f"<p>团队可见的{label} · {escape('、'.join(values))}</p>"
        for label, values in (("别名", topic_entry.aliases), ("关键词", topic_entry.keywords)) if values
    )
    default_lib = writable_shared_libs[0][1]
    layer_options = ['<option value="">请选择共享副本的类别</option>']
    for lyr in ALL_LAYERS:
        if lyr in default_lib.allowed_layers:
            sel = " selected" if lyr == topic_entry.layer else ""
            layer_options.append(f'<option value="{lyr}"{sel}>{escape(LAYERS[lyr][0])}（{lyr}）</option>')

    return f"""
    <dialog id="share-dialog" class="confirm-dialog share-dialog" closedby="any" aria-labelledby="share-dialog-title">
      <div class="dialog-body">
        <h2 id="share-dialog-title">分享个人记忆到共享库</h2>
        <p>将「<strong>{escape(topic_entry.title)}</strong>」复制到团队库。团队成员可查看副本，个人库原文保留。</p>
        {terms}
        <form action="/share_topic#feedback" method="post" class="share-form">
          {hidden("csrf", token)}
          {hidden("library", key)}
          {hidden("topic", topic_entry.path)}{hidden("revision", topic_entry.revision)}
          {hidden("target_mount", mount_revision(default_lib))}{hidden("target_revision", "")}
          <div class="field-group">
            <label class="field-label" for="share-target-lib">目标共享库</label>
            <select id="share-target-lib" name="target_library" required>{"".join(lib_options)}</select>
          </div>
          <div class="field-group">
            <label class="field-label" for="share-target-layer">副本类别（原文为{escape(LAYERS[topic_entry.layer][0])}）</label>
            <select id="share-target-layer" name="target_layer" data-source="{escape(topic_entry.layer)}"
                    aria-describedby="share-layer-hint" required>{"".join(layer_options)}</select>
            <p id="share-layer-hint" class="field-hint" aria-live="polite">目标库不支持原类别时，请核对内容是否适合其他类别。</p>
          </div>
          <div id="share-layer-change"><label class="checkbox-row">
            <input type="checkbox" name="confirm_layer_change" value="1">
            <span>我已确认副本适合新的类别</span>
          </label></div>
          <p class="agent-issue" id="share-existing" aria-live="polite" hidden></p>
          <div id="share-overwrite" hidden><label class="checkbox-row">
            <input type="checkbox" name="overwrite" value="1" disabled>
            <span>我已核对同名条目，确认覆盖此版本（旧版将保存在本机回收站）</span>
          </label></div>
          <div class="dialog-actions">
            <button class="btn btn-ghost" type="button" commandfor="share-dialog" command="close">取消</button>
            <button class="btn btn-primary" type="submit">确认分享</button>
          </div>
        </form>
      </div>
    </dialog>"""


def render_layer_checkboxes(selected_layers, prefix="layer_"):
    boxes = []
    selected = set(selected_layers)
    for lyr in ALL_LAYERS:
        chk = " checked" if lyr in selected else ""
        boxes.append(
            f'<label class="layer-check-chip">'
            f'<input type="checkbox" name="{prefix}{lyr}" value="1"{chk}>'
            f'<span>{lyr} {LAYER_SHORT[lyr]}</span>'
            f"</label>"
        )
    return f'<div class="layer-check-row">{"".join(boxes)}</div>'


def _description_field(field_id, value="", *, local=False, personal=False):
    if local:
        label = "本机挂载说明"
        hint = "仅保存在本机。可补充空白库描述，或进一步限制本机自动分享的内容。"
    else:
        label = "记忆库描述"
        hint = "随记忆库同步。个人库接收私人内容和无法确定归属的记忆。" if personal else "随记忆库同步。请写明收录范围和例外，团队成员可见。"
    example = "例如，个人偏好、本机配置与工作记录" if personal else "例如，只收录已验证的推理优化方法，排除内部日志"
    return f"""
        <div class="field-group">
          <label class="field-label" for="{field_id}">{label}</label>
          <textarea id="{field_id}" name="description" rows="3" maxlength="{DESCRIPTION_LIMIT}"
            aria-describedby="{field_id}-hint" placeholder="{example}">{escape(value)}</textarea>
          <span class="field-hint" id="{field_id}-hint">{hint}</span>
        </div>"""


def _description_panel(item, index, nav_key, token, stamp):
    if item.get("description_error"):
        return '<p class="agent-issue">描述无效或不可读，已暂停自动选用此库。</p>'
    published = item.get("library_description", "")
    local = item.get("local_description", "")
    personal = item["id"] == "personal"
    if personal:
        fallback = "个人库接收私人内容和无法确定归属的记忆。"
    elif item["mode"] == "ro":
        fallback = "只读库不参与自动写入。"
    else:
        fallback = "尚无描述，AI 不会自动写入此库。"
    summary = f'<p translate="no">{escape(published)}</p>' if published else ""
    if local:
        summary += f'<p><strong data-ui-label>本机挂载说明</strong> · <span translate="no">{escape(local)}</span></p>'
    if not summary:
        summary = f'<p>{fallback}</p>'
    editor = ""
    if item["mode"] == "rw" and stamp:
        editor = f"""
          <details class="mount-edit-drawer">
            <summary>编辑记忆库描述</summary>
            <form method="post" action="/library_description#feedback" class="hub-inline-form">
              {hidden("csrf", token)}{hidden("library", nav_key)}{stamp}
              {hidden("previous_description", published)}
              {_description_field(f"library-description-{index}", published, personal=personal)}
              <div class="form-actions"><button type="submit" class="btn btn-primary btn-compact">保存描述</button></div>
            </form>
          </details>"""
    return f'<div class="library-description">{summary}</div>{editor}'


def render_sync_hub_html(token, key, libraries, agent_home=None):
    """Render graphical Multi-Library Mount & Git Sync Hub management view."""
    from unimem.app.libraries import mount_config_revision, mount_list

    config_stamp = hidden("config_revision", mount_config_revision(home=agent_home))
    all_libs = mount_list(home=agent_home)
    personal_info = next((item for item in all_libs if item["id"] == "personal"), None)
    personal_sync = (personal_info or {}).get("sync") or {}
    personal_git = (personal_info or {}).get("git") or {}
    personal_remote = display_remote_url(
        personal_sync.get("remote_url") or personal_git.get("remote_url") or ""
    )
    personal_branch = personal_sync.get("branch") or personal_git.get("branch") or "main"
    personal_auto_commit = personal_sync.get("auto_commit", True)
    personal_auto_push = personal_sync.get("auto_push", False)

    cards = []
    for index, item in enumerate(all_libs):
        # mount_list also keeps configuration-level diagnostics that do not have a
        # usable mount id (for example, a malformed top-level mounts.json file).
        # Render those as a normal unavailable card instead of letting html.escape(None)
        # abort the whole sync hub.
        lid = item.get("id") or "unavailable"
        nav_key = "primary" if lid == "personal" else lid
        if not item.get("available", True):
            issue = item.get("issue") or {}
            reason = issue.get("message") or "记忆库目录不可用。"
            label = item.get("label") or lid
            status = issue.get("code") or "unavailable"
            cards.append(
                f"""
          <article class="hub-card hub-card-unavailable">
            <div class="hub-card-head">
              <div>
                <strong>{escape(label)}</strong>
                <span class="hub-card-id"><code>{escape(lid)}</code></span>
              </div>
              <div class="hub-card-actions"><span class="chip-warn">! 不可用</span></div>
            </div>
            <div class="check-chips"><span class="chip-warn">配置问题：{escape(status)}</span></div>
            <p class="hub-card-path">目录：<code>{escape(str(item.get("path") or ""))}</code></p>
            <p class="agent-issue">{escape(reason)}</p>
          </article>"""
            )
            continue
        git = item.get("git") or {}
        sync_cfg = item.get("sync") or {}
        is_personal = lid == "personal"
        is_ro = item["mode"] == "ro"
        role_txt = "个人主库 · 读写" if is_personal else ("团队共享 · 只读" if is_ro else "团队共享 · 共写")
        status_chips = [
            f'<span class="meta-chip">{role_txt}</span>',
            f'<span class="meta-chip">层级: {escape("/".join(item["layers"]))}</span>',
        ]
        if not item.get("enabled", True):
            status_chips.append('<span class="chip-off">已停用</span>')
        if git.get("is_repo"):
            status_chips.append(f'<span class="meta-chip">Git: {escape(git.get("branch") or "main")}</span>')
            if git.get("remote_url"):
                status_chips.append('<span class="chip-ok">✓ 远端已绑</span>')
            else:
                status_chips.append('<span class="chip-off">○ 仅本地 Git</span>')
            if git.get("dirty_count"):
                status_chips.append(f'<span class="chip-warn">● {git["dirty_count"]} 未提交</span>')
            if git.get("ahead"):
                status_chips.append(f'<span class="chip-warn">↑ {git["ahead"]}</span>')
            if git.get("behind"):
                status_chips.append(f'<span class="chip-warn">↓ {git["behind"]}</span>')
            if git.get("conflicts"):
                status_chips.append(f'<span class="chip-warn">⚠ {len(git["conflicts"])} 冲突</span>')
        else:
            status_chips.append('<span class="chip-off">○ 未初始化 Git</span>')

        remote_line = (
            f'<p class="hub-card-path">远端：<code>{escape(display_remote_url(git.get("remote_url") or sync_cfg.get("remote_url") or ""))}</code></p>'
            if (git.get("remote_url") or sync_cfg.get("remote_url"))
            else ""
        )

        act_btns = []
        drawer_tools = []
        stamp = hidden("mount_revision", mount_revision(libraries[nav_key])) if nav_key in libraries else ""
        if git.get("conflicts") and nav_key in libraries:
            act_btns.append(
                f'<a class="btn btn-warn btn-compact" href="{escape(query(library=nav_key, view="conflicts"))}#detail-title">处理冲突</a>'
            )
        if git.get("is_repo") and git.get("remote_url") and nav_key in libraries:
            s_lbl = "拉取更新" if is_ro else "立即同步"
            act_btns.append(
                f'<form method="post" action="/sync#feedback">'
                f'{hidden("csrf", token)}{hidden("library", nav_key)}{stamp}{hidden("return_view", "sync_hub")}'
                f'<button class="btn btn-primary btn-compact" type="submit">{s_lbl}</button>'
                f"</form>"
            )
            test_label = {
                "github-browser": "测试 GitHub 连接",
                "https-credential": "测试连接（钥匙串）",
                "ssh": "测试连接（SSH）",
            }.get(sync_git.auth_method(git["remote_url"]), "测试连接")
            drawer_tools.append(
                f'<form method="post" action="/sync_test#feedback">'
                f'{hidden("csrf", token)}{hidden("library", nav_key)}{stamp}'
                f'<button class="btn btn-secondary btn-compact" type="submit">{test_label}</button></form>'
            )
        if nav_key in libraries:
            act_btns.append(f'<a class="btn btn-ghost btn-compact" href="{escape(query(library=nav_key))}">浏览条目</a>')
        if not is_ro and nav_key in libraries:
            drawer_tools.append(
                f'<form method="post" action="/rebuild_index#feedback">'
                f'{hidden("csrf", token)}{hidden("library", nav_key)}{stamp}{hidden("return_view", "sync_hub")}'
                f'<button class="btn btn-secondary btn-compact" type="submit">重建索引</button>'
                f"</form>"
            )

        tools_row = f'<div class="hub-drawer-tools">{"".join(drawer_tools)}</div>' if drawer_tools else ""
        manage_drawer = ""
        if is_personal and tools_row:
            manage_drawer = f"""
            <details class="mount-edit-drawer">
              <summary>维护工具（连接测试 / 重建索引）</summary>
              {tools_row}
            </details>"""
        elif not is_personal:
            cur_remote = display_remote_url(sync_cfg.get("remote_url") or git.get("remote_url") or "")
            cur_branch = sync_cfg.get("branch") or git.get("branch") or "main"
            ro_sel = " selected" if is_ro else ""
            rw_sel = " selected" if not is_ro else ""
            en_chk = " checked" if item.get("enabled", True) else ""
            ac_chk = " checked" if sync_cfg.get("auto_commit", True) else ""
            ap_chk = " checked" if sync_cfg.get("auto_push", False) else ""
            manage_drawer = f"""
            <details class="mount-edit-drawer">
              <summary>修改挂载与同步设置 / 维护工具</summary>
              {tools_row}
              <form method="post" action="/mount_update#feedback" class="hub-inline-form">
                {hidden("csrf", token)}{hidden("library", key)}{hidden("mount_id", lid)}{config_stamp}
                <div class="form-row-two">
                  <div class="field-group">
                    <label class="field-label" for="mount-{index}-label">显示名称</label>
                    <input type="text" name="label" id="mount-{index}-label" value="{escape(item['label'])}" required maxlength="60">
                  </div>
                  <div class="field-group">
                    <label class="field-label" for="mount-{index}-mode">协作权限</label>
                    <select name="mode" id="mount-{index}-mode">
                      <option value="ro"{ro_sel}>只读订阅（ro）</option>
                      <option value="rw"{rw_sel}>团队共写（rw）</option>
                    </select>
                  </div>
                </div>
                {_description_field(f"mount-{index}-description", item.get("local_description", ""), local=True)}
                <div class="form-row-two">
                  <div class="field-group">
                    <label class="field-label" for="mount-{index}-remote_url">Git 远端地址（可选）</label>
                    <input type="text" name="remote_url" id="mount-{index}-remote_url" value="{escape(cur_remote)}" placeholder="git@github.com:org/repo.git 或 https://...">
                  </div>
                  <div class="field-group">
                    <label class="field-label" for="mount-{index}-branch">分支</label>
                    <input type="text" name="branch" id="mount-{index}-branch" value="{escape(cur_branch)}" placeholder="main">
                  </div>
                </div>
                <div class="field-group">
                  <label class="field-label">允许生效的记忆层级</label>
                  {render_layer_checkboxes(item["layers"])}
                </div>
                <div class="checkbox-inline-group">
                  <label class="checkbox-row"><input type="checkbox" name="enabled" value="1"{en_chk}><span>启用挂载</span></label>
                  <label class="checkbox-row"><input type="checkbox" name="auto_commit" value="1"{ac_chk}><span>写入时自动本地 Git 提交</span></label>
                  <label class="checkbox-row"><input type="checkbox" name="auto_push" value="1"{ap_chk}><span>写入后自动拉取更新并上传本地改动</span></label>
                </div>
                <div class="form-actions">
                  <button class="btn btn-primary btn-compact" type="submit">保存设置</button>
                </div>
              </form>
              <form method="post" action="/mount_remove#feedback" class="mount-remove-form">
                {hidden("csrf", token)}{hidden("library", key)}{hidden("mount_id", lid)}{config_stamp}
                <button class="btn btn-danger-ghost btn-compact" type="submit">解除挂载（保留本地目录文件）</button>
              </form>
            </details>"""

        cards.append(
            f"""
          <article class="hub-card intent-row" data-access="{"personal" if is_personal else "ro" if is_ro else "rw"}">
            <div class="hub-card-head">
              <div>
                <strong>{escape(item["label"])}</strong>
                <span class="hub-card-id"><code>{escape(lid)}</code></span>
              </div>
              <div class="hub-card-actions intent-actions">{"".join(act_btns)}</div>
            </div>
            <div class="check-chips">{"".join(status_chips)}</div>
            {_description_panel(item, index, nav_key, token, stamp)}
            <details class="stray-files"><summary>查看目录与远端地址</summary>
              <p class="hub-card-path">目录：<code>{escape(item["path"])}</code></p>
              {remote_line}
            </details>
            {manage_drawer}
          </article>"""
        )

    p_ac_chk = " checked" if personal_auto_commit else ""
    p_ap_chk = " checked" if personal_auto_push else ""
    p_open = "" if personal_remote else " open"
    p_hint = "已绑定远端" if personal_remote else "尚未绑定远端仓库"
    return f"""
    <div class="sync-hub">
      <section class="hub-section" id="mounted-libraries">
        <div class="hub-toolbar"><h2 class="hub-section-title">我的记忆库（{len(all_libs)}）</h2>
          <nav aria-label="同步与挂载">
            <a class="btn btn-secondary btn-compact" href="#personal-sync">{glyph("sync",16)}跨设备同步</a>
            <a class="btn btn-primary btn-compact" href="#add-mount">{glyph("plus",16)}挂载共享库</a>
          </nav>
        </div>
        <p class="field-hint">AI 会按描述选择最具体的可写库。范围不明确时存入个人库。请勿在描述中填写凭据或隐私信息。</p>
        <div class="hub-card-list">{"".join(cards)}</div>
      </section>

      <details class="hub-collapse" id="personal-sync"{p_open}>
        <summary><span class="hub-section-title">个人主库跨设备同步</span><span class="detail-collapse-hint">{escape(p_hint)}</span></summary>
        <p class="field-hint">选择“仅当前环境”会限制 AI 在其他环境使用这条记忆。Git 同步仍会传输文件，请用私有仓库备份个人记忆。</p>
        <form method="post" action="/sync_setup#feedback" class="hub-form">
          {hidden("csrf", token)}{hidden("library", key)}{hidden("target_library", "personal")}
          <div class="form-row-two">
            <div class="field-group">
              <label class="field-label" for="p-remote-url">Git 仓库地址</label>
              <input id="p-remote-url" type="text" name="remote_url" value="{escape(personal_remote)}" required
                     placeholder="https://github.com/账号/个人记忆库">
            </div>
            <div class="field-group">
              <label class="field-label" for="p-branch">分支</label>
              <input id="p-branch" type="text" name="branch" value="{escape(personal_branch)}" placeholder="main">
            </div>
          </div>
          <label class="checkbox-row">
            <input type="checkbox" name="auto_commit" value="1"{p_ac_chk}>
            <span>记忆修改后，自动保存本地 Git 版本</span>
          </label>
          <label class="checkbox-row">
            <input type="checkbox" name="auto_push" value="1"{p_ap_chk}>
            <span>以后每次写入后，自动拉取远端更新并上传本地改动</span>
          </label>
          <div class="form-actions">
            <button class="btn btn-ghost" type="submit">保存设置，暂不同步</button>
            <button class="btn btn-primary" type="submit" name="after_save" value="sync">连接并同步</button>
          </div>
        </form>
      </details>

      <details class="hub-collapse" id="add-mount">
        <summary><span class="hub-section-title">挂载新的共享记忆库</span><span class="detail-collapse-hint">从团队 Git 仓库或本地目录订阅或共写</span></summary>
        <form method="post" action="/mount_add#feedback" class="hub-form">
          {hidden("csrf", token)}{hidden("library", key)}
          <div class="field-group">
            <label class="field-label" for="m-git">团队仓库地址（HTTPS 或 SSH）</label>
            <input id="m-git" type="text" name="git_url" placeholder="https://github.com/团队/记忆库 或 https://用户名@gitee.com/团队/记忆库">
          </div>
          <div class="field-group">
            <label class="field-label" for="m-mode">权限模式</label>
            <select id="m-mode" name="mode">
              <option value="ro">只读订阅</option><option value="rw">团队共写</option>
            </select>
          </div>
          {_description_field("m-description", local=True)}
          <details><summary>库名称、目录与分支</summary>
          <div class="form-row-two">
            <div class="field-group">
              <label class="field-label" for="m-id">库标识 ID（英文短名）</label>
              <input id="m-id" type="text" name="mount_id" pattern="[a-z0-9][a-z0-9_-]{{0,39}}" placeholder="默认从仓库地址生成">
            </div>
            <div class="field-group">
              <label class="field-label" for="m-label">显示名称</label>
              <input id="m-label" type="text" name="label" maxlength="60" placeholder="默认使用仓库名称">
            </div>
          </div>
          <div class="form-row-two">
            <div class="field-group">
              <label class="field-label" for="m-path">本地保存目录（挂载本地库时必填）</label>
              <input id="m-path" type="text" name="path" placeholder="默认保存在 ~/UnifiedMemory-Shared 下">
            </div>
            <div class="field-group">
              <label class="field-label" for="m-branch">分支</label>
              <input id="m-branch" type="text" name="branch" placeholder="使用远端默认分支">
            </div>
          </div>
          </details>
          <div class="field-group">
            <label class="field-label">允许生效的记忆层级（推荐保持默认以保护个人红线与偏好）</label>
            {render_layer_checkboxes(["L1", "L3", "L4"])}
          </div>
          <label class="checkbox-row">
            <input type="checkbox" name="auto_commit" value="1" checked>
            <span>共写模式下写入后自动在本地 Git 提交</span>
          </label>
          <label class="checkbox-row">
            <input type="checkbox" name="auto_push" value="1">
            <span>共写模式下每次写入后，自动拉取远端更新并上传本地改动</span>
          </label>
          <div class="form-actions">
            <button class="btn btn-primary" type="submit">挂载共享库</button>
          </div>
        </form>
      </details>
    </div>"""


def render_conflicts_view_html(token, key, library):
    """Render side-by-side diff and one-click conflict resolution workbench."""
    conflicts = sync_git.find_conflict_files(library.root)
    if not conflicts:
        return (
            '<div class="empty-state-card">'
            "<h2>当前记忆库没有待处理的同步冲突</h2>"
            f'<p>当前未发现冲突副本。<a href="{escape(query(library=key))}">返回记忆库概览</a></p>'
            "</div>"
        )

    blocks = []
    skipped = 0
    for conflict_rel in conflicts:
        pair = conflict_preview(library, conflict_rel)
        if not pair:
            skipped += 1
            continue
        idx = len(blocks) + 1
        orig_rel, local_text, remote_text, revision = pair
        stamp = hidden("conflict_revision", revision)
        moved = orig_rel != sync_git.original_path_for_conflict(conflict_rel)

        diff_lines = list(
            difflib.unified_diff(
                local_text.splitlines(),
                remote_text.splitlines(),
                fromfile=f"本地当前版 ({orig_rel})",
                tofile=f"远端冲突版 ({conflict_rel})",
                lineterm="",
                n=3,
            )
        )
        diff_html_rows = []
        for line in diff_lines:
            if line.startswith("+++") or line.startswith("---"):
                cls = "diff-meta"
            elif line.startswith("@@"):
                cls = "diff-hunk"
            elif line.startswith("+"):
                cls = "diff-add"
            elif line.startswith("-"):
                cls = "diff-del"
            else:
                cls = "diff-ctx"
            diff_html_rows.append(f'<div class="diff-line {cls}">{escape(line)}</div>')
        diff_box = (
            f'<div class="diff-view">{"".join(diff_html_rows)}</div>'
            if diff_html_rows
            else '<p class="field-hint">两份文件内容完全相同，可直接点击「保留本地版本」清理冲突副本。</p>'
        )

        blocks.append(
            f"""
        <article class="conflict-card">
          <div class="conflict-card-head">
            <div>
              <strong>冲突 #{idx}：<code>{escape(orig_rel)}</code></strong>
              <p class="hub-card-path">远端副本：<code>{escape(conflict_rel)}</code></p>
            </div>
            <div class="conflict-quick-actions"{" hidden" if library.is_readonly else ""}>
              <form method="post" action="/resolve_conflict#feedback">
                {hidden("csrf", token)}{hidden("library", key)}{stamp}
                {hidden("conflict_file", conflict_rel)}{hidden("strategy", "keep_local")}
                <button class="btn btn-secondary btn-compact" type="submit">保留本地版本</button>
              </form>
              <form method="post" action="/resolve_conflict#feedback"{" hidden" if moved else ""}>
                {hidden("csrf", token)}{hidden("library", key)}{stamp}
                {hidden("conflict_file", conflict_rel)}{hidden("strategy", "use_remote")}
                <button class="btn btn-primary btn-compact" type="submit">采用远端版本</button>
              </form>
            </div>
          </div>

          <h2 class="conflict-subhead">行级差异（− 本地，+ 远端）</h2>
          {diff_box}

          <div class="conflict-columns">
            <div class="conflict-col">
              <p class="conflict-col-title">本地当前版本（{escape(orig_rel)}）</p>
              <pre class="markdown-raw conflict-pre" tabindex="0">{escape(local_text)}</pre>
            </div>
            <div class="conflict-col">
              <p class="conflict-col-title">远端同步版本（{escape(conflict_rel)}）</p>
              <pre class="markdown-raw conflict-pre" tabindex="0">{escape(remote_text)}</pre>
            </div>
          </div>

          <details class="mount-edit-drawer"{" hidden" if moved or library.is_readonly else ""}>
            <summary>手工合并两边内容后保存</summary>
            <form method="post" action="/resolve_conflict#feedback" class="edit-form hub-inline-form">
              {hidden("csrf", token)}{hidden("library", key)}{stamp}
              {hidden("conflict_file", conflict_rel)}{hidden("strategy", "custom_merge")}
              <div class="field-group">
                <label class="field-label" for="merged-{idx}">合并后的完整 Markdown（含 frontmatter）</label>
                <textarea name="merged_content" id="merged-{idx}" rows="14" required>{escape(local_text)}</textarea>
              </div>
              <div class="form-actions">
                <button class="btn btn-primary btn-compact" type="submit">保存合并结果并清除冲突</button>
              </div>
            </form>
          </details>
        </article>"""
        )

    if skipped:
        blocks.insert(0, f'<p class="agent-issue">有 {skipped} 个冲突超出当前范围或无法安全读取。'
                      '请在原环境、拥有相应类别权限的记忆库中核对。</p>')
    return f'<div class="conflict-list">{"".join(blocks)}</div>'
