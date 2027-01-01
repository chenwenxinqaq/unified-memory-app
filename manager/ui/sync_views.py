"""Shared copy dialog. Conflict and mount pages are native modules."""

from html import escape
import json

from ui.constants import LAYERS
from library_actions import mount_revision, share_target
from library_paths import ALL_LAYERS, data_root
from markdown_render import hidden, query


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
