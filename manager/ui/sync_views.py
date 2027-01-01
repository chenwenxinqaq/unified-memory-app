"""Multi-library sync status strip, Git Sync Hub, conflict diff/merge, and share dialog."""

import difflib
from html import escape
import json

from ui.constants import LAYERS
from library_actions import conflict_preview, mount_revision, share_target
from library_paths import ALL_LAYERS, data_root
import sync_git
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
