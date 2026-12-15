"""Personal-only transcript verification panel. Initial render never opens a log."""
from html import escape
import json

from ui.chrome import glyph
import environment_scope
import session_access


def render(token, home=None):
    try:
        state = session_access.status(home)
    except session_access.SessionError as exc:
        return f'<div class="message error" role="alert">{escape(str(exc))}</div>'
    sources = "".join(
        f'<label class="ev-source"><input type="checkbox" name="source" value="{key}">'
        f'<span data-source-icon="{key}"></span>{escape(label)}</label>'
        for key, label in session_access.SOURCES.items()
    )
    data = escape(json.dumps(state, ensure_ascii=False))
    return f'''<section class="evidence" id="session-evidence" data-state="{data}"
          data-csrf="{escape(token)}" data-environment="{escape(environment_scope.current_environment_id())}">
      <div class="ev-header" id="ev-header" hidden>
        <div class="ev-scope">
          {glyph("folder", 18)}<select id="ev-project" aria-label="已授权项目"></select>
          <span class="ev-badge" id="ev-access"></span>
        </div>
        <div class="ev-actions">
          <button class="btn btn-secondary btn-compact" id="ev-manage" aria-controls="ev-settings" aria-expanded="false" type="button">{glyph("preferences", 16)}管理访问</button>
          <button class="btn btn-ghost btn-compact" id="ev-add" type="button">{glyph("plus", 16)}添加项目</button>
        </div>
      </div>
      <div id="ev-feedback" class="ev-feedback" role="status" aria-live="polite" hidden></div>
      <div id="ev-settings" class="ev-settings" hidden>
        <form id="ev-grant" method="post" autocomplete="off">
          <div class="ev-section-title"><h2 id="ev-grant-title">选择要查证的项目</h2>
            <span class="ev-badge" id="ev-off">{glyph("shield", 14)}默认关闭</span></div>
          <label class="ev-field"><span>项目目录</span>
            <span class="ev-directory"><input type="text" id="ev-path" maxlength="2048" placeholder="输入项目文件夹的绝对路径" spellcheck="false" required>
            <button class="btn btn-secondary" id="ev-pick" type="button" hidden>选择文件夹</button></span>
          </label>
          <p class="ev-help">只查工作目录完全一致的会话。无法确认所属项目的记录会跳过。</p>
          <fieldset><legend>允许读取的本机来源</legend><div class="ev-sources">{sources}</div></fieldset>
          <label class="ev-consent"><input type="checkbox" id="ev-mcp">
            <span><strong>允许 Agent 通过 MCP 查证</strong>
            <small>若开启，从此项目目录启动的 MCP 客户端也可读取片段，内容可能随对话发送给所用模型。工具列表可能需要重连后更新。</small></span>
          </label>
          <div class="ev-form-actions">
            <button type="button" class="btn btn-danger-ghost" id="ev-revoke" hidden>撤销访问</button>
            <button type="button" class="btn btn-secondary" id="ev-cancel" hidden>取消</button>
            <button type="submit" class="btn btn-primary" id="ev-save">开启本机查证</button>
          </div>
        </form>
        <aside class="ev-notes">
          <svg class="ev-art" width="194" height="102" viewBox="0 0 194 102" fill="none" aria-hidden="true">
            <path d="M12 83h167M30 28h48m-24-12v60m67-53v55" stroke="currentColor" opacity=".18" stroke-dasharray="3 4"/>
            <rect x="32" y="13" width="98" height="61" rx="9" fill="var(--primary-soft)" stroke="var(--primary-border)"/>
            <path d="M44 27h46m-46 8h69" stroke="currentColor" stroke-opacity=".55" stroke-width="3" stroke-linecap="round"/>
            <path d="M66 46q0-8 8-8h80q8 0 8 8v28q0 8-8 8h-8v9l-14-9H74q-8 0-8-8Z" fill="var(--surface)" stroke="currentColor" stroke-width="1.5"/>
            <path d="M80 55h33m-33 9h50" stroke="currentColor" stroke-width="3" stroke-linecap="round" opacity=".65"/>
            <circle cx="147" cy="50" r="15" stroke="currentColor" stroke-width="3" fill="var(--primary-soft)"/>
            <path d="m158 61 12 12" stroke="currentColor" stroke-width="4" stroke-linecap="round"/>
          </svg>
          <h2>需要时，回到原话</h2>
          <p>从当时的一句话找起，对照前后文和后续修改。历史消息不能作为新的操作授权。</p>
          <ul><li>{glyph("search",16)}提交搜索后才读取</li><li>{glyph("eye",16)}仅显示用户和助手文本</li>
          <li>{glyph("shield",16)}不建立持久索引，不同步到记忆库</li></ul>
          <small>常见凭据会被过滤，仍请只选择允许查阅的项目与客户端。</small>
        </aside>
      </div>
      <div id="ev-find" hidden>
        <form id="ev-search" method="post" autocomplete="off">
          <div class="ev-searchbar"><div>{glyph("search",20)}
            <input type="search" aria-label="搜索会话原话" id="ev-query" required maxlength="128" spellcheck="false" placeholder="输入原话或关键词，用空格组合">
          </div><button type="submit" class="btn btn-primary" id="ev-submit">查找原话</button></div>
          <button type="button" id="ev-filter-toggle" class="btn btn-ghost btn-compact"
                  aria-expanded="false" aria-controls="ev-filters">筛选条件 · 用户</button>
          <div class="ev-filters" id="ev-filters">
            <label>来源<select id="ev-source"></select></label>
            <label>发言人<select id="ev-role"><option value="user">用户</option><option value="assistant">助手</option><option value="all">全部</option></select></label>
            <label>从<input type="date" id="ev-since" aria-label="开始日期"></label>
            <label>至<input type="date" id="ev-until" aria-label="结束日期"></label>
          </div>
          <button type="button" class="btn btn-ghost btn-compact" id="ev-clear">清空</button>
        </form>
        <div id="ev-warnings" class="ev-feedback ev-warning" role="status" hidden></div>
        <div class="ev-empty" id="ev-empty" role="status">
          <span class="ev-glyph">{glyph("search",24)}</span>
          <h2 id="ev-empty-title">从记得的一句话找起</h2>
          <p id="ev-empty-text">可以搜两个字的短词、命令或版本号。多个关键词须出现在同一条消息里。</p>
        </div>
        <div class="ev-board" id="ev-board" hidden>
          <div class="ev-matches"><div class="ev-section-title"><h2 id="ev-count"></h2><small>时间倒序</small></div>
            <nav id="ev-hits" aria-label="会话匹配片段"></nav></div>
          <section class="ev-reader" aria-labelledby="ev-reader-title">
            <div class="ev-section-title">
              <button id="ev-back" type="button" class="btn btn-ghost btn-compact" aria-label="返回匹配列表">{glyph("return",16)}列表</button>
              <h2 id="ev-reader-title" tabindex="-1">原话与上下文</h2>
              <button id="ev-more" type="button" class="btn btn-secondary btn-compact" hidden>展开更多</button></div>
            <div id="ev-thread" aria-live="polite"></div>
            <p class="ev-caveat">{glyph("clock",15)}原话仅作历史证据。请核对后续更正与当前状态。</p>
          </section>
        </div>
        <small class="ev-foot">{glyph("shield",15)}仅在本机按需读取，已排除系统提示与工具记录。日期按本地时间计算。</small>
      </div>
      <noscript>请启用 JavaScript 以管理本机项目授权和查阅会话。</noscript>
    </section>'''
