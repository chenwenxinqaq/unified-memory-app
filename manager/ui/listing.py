"""Content-first memory browser. Filtering is server rendered and works without JavaScript."""

from dataclasses import dataclass
from datetime import datetime
from html import escape

from markdown_render import hidden, query
from ui.constants import CUR_ATTR, LAYERS, LAYER_SHORT
from ui.editor import _highlight_raw, entry_link, format_card_snippet, render_card_time_html
from ui.navigation import desktop_status_strip
from unimem.app.signals import environment_label


ENVIRONMENTS = {
    "": "当前可用（含通用）",
    "local": "仅此环境专属",
    "global": "跨环境通用",
    "other": "其他环境（只读）",
}
SOURCES = {"all": "全部来源", "index": "知识库", "user": "手记", "archived": "已归档手记"}
WINDOWS = {"": "全部时间", "7d": "近 7 天活跃", "expired": "已过期"}
ORDERS = {"relevance": "相关度", "updated": "最近更新", "hits": "命中次数", "created": "最近写入", "index": "类别顺序"}
SCOPES = {"": "当前可用", "local": "仅本机", "global": "通用", "other": "他机只读"}
GROUPS = {"L0": "红线", "L3": "活跃项目", "L1": "方法", "L2": "偏好", "L4": "归档"}


@dataclass(frozen=True)
class Starter:
    layer: str
    title: str
    example: str
    body: str


# Keep titles blank in the editor. Examples are not facts to save as memories.
STARTERS = {
    "method": Starter("L1", "记一条可复用方法", "例如，导出周报前怎样核对数据",
                      "## 适用条件\n\n\n## 操作步骤\n\n1. \n\n## 验证结果\n\n"),
    "project": Starter("L3", "记录项目当前状态", "例如，产品发布前还需确认哪些事项",
                       "## 当前进展\n\n\n## 依据与确认日期\n\n\n## 下一步\n\n"),
}


@dataclass(frozen=True)
class EmptyState:
    title: str
    hint: str
    action: str
    detail: str
    first_run: bool = False

    def render(self):
        # On a single-pane layout show the same starter choices under the list.
        extra = self.detail if self.first_run else ""
        return (f'<div class="library-empty"><h2>{self.title}</h2><p>{self.hint}</p>'
                f'<div>{self.action}</div></div>{extra}')


def search_box(fields, keyword, label="记忆", *, desktop=False):
    params = "".join(hidden(k, v) for k, v in fields.items() if k != "q")
    shortcut = (
        '<button type="button" class="rail-cmdk-pill" data-cmdk-trigger '
        'title="跨库快速跳转与命令面板 (⌘K)" aria-label="打开快速跳转面板">⌘K</button>'
        if desktop or label == "记忆" else ""
    )
    clear = ""
    if keyword:
        link = query(**{k: v for k, v in fields.items() if k != "q"})
        clear = f'<a class="search-clear" aria-label="清除搜索词" href="{escape(link)}">清除</a>'
    return (
        f'<form role="search" class="memory-search" action="/" method="get">{params}'
        f'<button class="search-submit" type="submit" aria-label="搜索">'
        '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
        'stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><circle cx="10" cy="10" r="7"/>'
        '<path d="m15 15 6 6"/></svg></button>'
        f'<input id="filter-q" name="q" type="search" value="{escape(keyword)}" maxlength="120" '
        f'placeholder="搜索{label}…" aria-label="搜索{label}" autocomplete="off" spellcheck="false">'
        f'{clear}{shortcut}</form>'
    )


class Listing:
    def __init__(self, key, filters, results, current, now, topic_path="", note_name="", *, signals=None):
        self.results = results
        self.filters = filters
        self.key = key
        self.current = current
        self.now = now or datetime.now().astimezone()
        self.signals = signals
        self.selected = {"topic": topic_path, "entry": note_name}
        self.groups = self._groups()
        self.first_item = self.groups[0][1][0] if self.groups else None
        self.html = self._render()

    def _groups(self):
        # Preserve the scorer's order inside each group and in an ungrouped search.
        rows = [(kind, item) for _, kind, item in self.results.rows]
        flat = not self.filters.layout and (self.filters.q or self.filters.order == "hits")
        if self.signals is None or self.filters.layout == "time" or flat:
            return [("", rows)] if rows else []
        groups = {layer: [] for layer in GROUPS}
        for kind, item in rows:
            groups[item.layer].append((kind, item))
        return [(layer, items) for layer, items in groups.items() if items]

    def select(self, kind, item):
        self.selected = {"entry": item.name} if kind == "user" else {"topic": item.path}
        self.html = self._render()

    def _render(self):
        sections = []
        if self.results.fuzzy_only and not self.results.matched_via:
            sections.append('<p class="scope-explanation">以下记忆只匹配了部分字词，请打开原文核对。</p>')
        for layer, items in self.groups:
            rows = "".join(self._row(kind, item, layer) for kind, item in items)
            listing = f'<ul class="entry-list memory-rows" role="list">{rows}</ul>'
            if layer:
                listing = (
                    f'<section class="memory-group" aria-labelledby="group-{layer}">'
                    f'<h2 id="group-{layer}"><span class="layer-badge layer-{layer}">{layer}</span>'
                    f'{GROUPS[layer]}<span class="memory-group-count">{len(items)}</span></h2>{listing}</section>'
                )
            sections.append(listing)
        if self.results.cited and self.first_item:
            links = "、".join(
                f'<a href="{escape(self.url(topic=t.path))}">{escape(t.title)}</a>' for t in self.results.cited
            )
            label = "首条结果还引用了" if self.first_item[1] is self.results.rows[0][2] else "相关引用"
            sections.append(f'<p class="see-also">{label} {links}</p>')
        return "".join(sections)

    def _row(self, kind, item, group):
        user = kind == "user"
        field, key = ("entry", item.name) if user else ("topic", item.path)
        selected = key == self.selected.get(field)
        href = self.url(**{field: key})
        terms = self.results.terms
        if self.signals is None:
            return entry_link(item, href, user, selected, sort_by=self.filters.order,
                              now_dt=self.now, highlight_terms=terms, role=self.results.role)

        layer = "" if group else (
            f'<span class="layer-badge layer-{item.layer}" title="{GROUPS[item.layer]}">{item.layer}</span>'
        )
        time = render_card_time_html(item.created_at, item.updated_at, self.filters.order, self.now)
        summary = (f'<p class="entry-desc">{format_card_snippet(item.description, terms)}</p>'
                   if item.description else "")
        notes = []
        if user:
            notes.append('<span>手记</span>')
        if item.environment_id:
            env = escape(item.environment_id)
            if self.results.role == "personal" and item.environment_id == self.current:
                notes.append(f'<span class="memory-local" title="环境编号 {env}">仅本机</span>')
            else:
                notes.append(f'<span class="memory-remote" title="环境编号 {env}">'
                             f'{escape(environment_label(item.environment_id))} · 只读</span>')
        via = self.results.matched_via.get(id(item))
        if via:
            label = "别名" if via == "alias" else "关键词"
            notes.append(f'<span class="memory-signal">{label}建议 · 需核对原文</span>')
        signal = self.signals.for_item(item)
        if self.filters.lens == "attention" and signal.needs_review and signal.expiration:
            notes.append('<span class="memory-signal attention">AI 新写入 · 待核实</span>')
        if signal.label:
            state = " attention" if signal.attention else ""
            notes.append(f'<span class="memory-signal{state}">{escape(signal.label)}</span>')
        if signal.needs_review and (not signal.expiration or self.filters.lens == "attention"):
            notes.append('<small>已生效，写入 7 天后提醒消失</small>')
        meta = f'<div class="memory-notes">{"".join(notes)}</div>' if notes else ""
        return (
            f'<li><a class="entry-link" href="{escape(href)}#detail-title"{CUR_ATTR if selected else ""}>'
            f'<div class="memory-row-title">{layer}<strong class="entry-title" title="{escape(item.title)}">'
            f'{_highlight_raw(item.title, terms)}</strong>{time}</div>{summary}{meta}</a></li>'
        )

    def url(self, **changes):
        return query(library=self.key, **self.filters.params(**changes))

    def _link(self, text, active=False, count=None, *, aria_label="", **changes):
        tally = "" if count is None else f'<span>{int(count)}</span>'
        aria = f' aria-label="{escape(aria_label)}"' if aria_label else ""
        return (f'<a href="{escape(self.url(**changes))}"{CUR_ATTR if active else ""}{aria}>'
                f'{escape(text)}{tally}</a>')

    @property
    def active(self):
        f = self.filters
        if f.env:
            yield ENVIRONMENTS[f.env], dict(env="")
        if f.layer:
            yield LAYER_SHORT[f.layer], dict(layer="")
        if f.window:
            yield WINDOWS[f.window], dict(window="")
        if f.status == "archived" or f.source != "all":
            label = SOURCES["archived" if f.status == "archived" else f.source]
            yield label, dict(source="all", status="active")

    def _scopes(self, library, labels):
        links = []
        env = self.filters.env
        for value, label in labels.items():
            if value == "local" and library.role != "personal" and env != value:
                continue
            reset = f"{label}，移除筛选 {ENVIRONMENTS[env]}" if not value and env else ""
            links.append(self._link(label, env == value, env=value, aria_label=reset))
        return "".join(links)

    def _facets(self, library, *, with_scopes=True):
        f, r = self.filters, self.results
        layers = self._link("全部类别", not f.layer, r.layers[""], layer="")
        for layer in LAYERS:
            if layer in library.allowed_layers:
                label = "知识库归档" if layer == "L4" else LAYER_SHORT[layer]
                layers += self._link(f"{label} · {layer}", f.layer == layer, r.layers[layer], layer=layer)
        windows = "".join(self._link(label, f.window == k, r.windows[k], window=k)
                          for k, label in WINDOWS.items()
                          if k != "expired" or r.windows[k] or f.window == k)
        sources = ""
        for source, label in SOURCES.items():
            archived = source == "archived"
            active = f.status == "archived" if archived else f.status == "active" and f.source == source
            sources += self._link(label, active, r.sources[source],
                                  source="user" if archived else source, status="archived" if archived else "active")
        groups = [("类别", layers), ("时间", windows)]
        if with_scopes:
            groups.insert(0, ("适用环境", self._scopes(library, ENVIRONMENTS)))
        if library.role == "personal" or r.notes or r.archived or f.source != "all" or f.status != "active":
            groups.append(("来源", sources))
        return "".join(
            f'<nav aria-label="{title}" class="facet-row"><b>{title}</b><div>{links}</div></nav>'
            for title, links in groups
        ) + f'<small>当前环境编号　<code>{escape(self.current or "")}</code></small>'

    def _layout_links(self):
        f = self.filters
        grouped = f.layout == "layer" or (not f.layout and not f.q and f.order != "hits")
        chronological = f.layout == "time" or (not f.layout and f.q and f.order in {"updated", "created"})
        layer = self._link("按层", grouped, layout="layer")
        time_sort = "created" if f.order == "created" else ("updated" if f.q else "")
        time = self._link("时间流", chronological, layout="time", sort=time_sort)
        return f'<nav class="memory-view-switch" aria-label="列表视图">{layer}{time}</nav>'

    def _sort_links(self, column):
        f = self.filters
        links = []
        for order, label in ORDERS.items():
            if order == "relevance" and not f.q:
                continue
            changes = {"sort": "" if order == "relevance" else order}
            if column and order in {"relevance", "hits"}:
                changes["layout"] = ""
            elif column and order == "index":
                changes["layout"] = "layer"
            links.append(self._link(label, f.order == order, **changes))
        return "".join(links)

    def _reset(self):
        return self.url(layer="", window="", env="", status="active", source="all")

    def controls(self, library, *, desktop=False, column=False):
        f = self.filters
        selected = [(label, changes) for label, changes in self.active if not column or "env" not in changes]
        sort = self._sort_links(column)
        record = search_box(dict(library=self.key, **f.params()), f.q, desktop=desktop)
        count = f" · {len(selected)}" if selected else ""
        badges = ""
        if selected:
            chips = "".join(
                f'<a href="{escape(self.url(**changes))}" aria-label="移除筛选 {escape(label)}">{escape(label)} ×</a>'
                for label, changes in selected
            )
            clear = self._reset()
            badges = (f'<nav aria-label="已选条件" class="applied-filters">{chips}'
                      f'<a class="filters-clear" href="{escape(clear)}">清除筛选</a></nav>')
        if f.env == "other":
            badges += '<p class="scope-explanation">其他环境的记忆只读，不参与本机 AI 检索。</p>'
        header = ""
        if column:
            header = (record + '<nav class="memory-scopes" aria-label="适用环境">'
                      + self._scopes(library, SCOPES) + '</nav>')
            record = self._layout_links()
        return f"""{header}
          <div class="library-tools">
            {record}
            <details class="library-pop" name="library-tools">
              <summary><svg width="16" height="16" viewBox="0 0 20 20" stroke="currentColor" fill="none"
                stroke-width="1.5" stroke-linecap="round" aria-hidden="true"><path d="M2 6h4m4 0h8M2 14h9m4 0h3"/>
                <circle cx="8" cy="6" r="2"/><circle cx="13" cy="14" r="2"/></svg>筛选{count}</summary>
              <div class="library-popover facets">{self._facets(library, with_scopes=not column)}</div>
            </details>
            <details class="library-pop order-pop" name="library-tools">
              <summary>{ORDERS[f.order]}<span aria-hidden="true">⌄</span></summary>
              <nav aria-label="排序方式" class="library-popover orders">{sort}</nav>
            </details>
          </div>{badges}"""

    def _starters(self, library):
        allowed = getattr(library, "allowed_layers", LAYERS)
        cards = []
        for key, starter in STARTERS.items():
            if starter.layer not in allowed:
                continue
            href = escape(self.url(view="new", starter=key))
            cards.append(
                f'<a class="wb-starter" href="{href}">'
                f'<span class="layer-badge layer-{starter.layer}">{starter.layer}</span>'
                f'<strong>{starter.title}</strong><small>{starter.example}</small></a>'
            )
        heading = "从模板起草" if cards else "写一条清晰的记忆"
        scope = ("默认仅当前环境可用。保存前可以改为跨环境通用。"
                 if library.role == "personal" else "共享库的记忆跨环境通用。保存前需确认适用于其他环境。")
        return (f'<section class="wb-starters"><h2>{heading}</h2>{"".join(cards)}'
                f'<p>{scope}</p></section>')

    def empty_state(self, library, unreadable=False):
        f = self.filters
        first_run = False
        if unreadable:
            title, hint = "暂时无法显示记忆", "未能完整读取当前库。请检查文件或挂载后重试。"
            action = self._link("重新读取")
            detail = "读取未完成，暂时无法判断是否有匹配的记忆。"
        elif f.env:
            title = {"local": "没有匹配的本环境专属记忆", "global": "没有匹配的通用记忆",
                     "other": "没有匹配的其他环境记忆"}[f.env]
            hint = {"local": "此筛选不含通用记忆。旧版未标记环境的记忆按通用处理。",
                    "global": "此筛选不含仅在当前环境使用的记忆。",
                    "other": "查看其他环境不会切换当前设备的环境编号。"}[f.env]
            action = self._link("查看当前可用的记忆", env="")
            detail = "切回当前可用，可同时查看通用和本机专属的记忆。"
        elif any(self.active):
            title, hint = "没有符合筛选条件的记忆", "可以移除部分条件，或保留关键词重新搜索。"
            target = self._reset()
            action = f'<a href="{escape(target)}">清除筛选</a>'
            detail = "调整类别、时间或来源，匹配的记忆会显示在这里。"
        elif f.q:
            title, hint = "没找到相关记忆", "试试项目名或操作关键词。"
            action = self._link("清除搜索词", q="")
            detail = "缩短搜索词，或试试记忆标题中的关键词。"
        elif self.signals is not None and f.lens:
            if f.lens == "attention":
                title, hint = "暂无待关注的记忆", "当前没有需要你处理的事项。"
                detail = "已处理完毕。新提案、待核实记忆和同步问题会出现在这里。"
            else:
                title, hint = "暂无命中记录", "近 7 天没有记录到 AI 客户端成功检索或读取本库记忆。"
                detail = "一次请求对同一条记忆只计一次命中。命中不代表 AI 已经采纳。"
            action = self._link("查看全部记忆", lens="")
        elif self.results.archived:
            title, hint = "当前没有活跃记忆", "你还可以查看之前归档的手记。"
            action = self._link("查看已归档手记", source="user", status="archived")
            detail = "已归档的手记保留在原库中，可以切换来源查看。"
        elif library.is_readonly:
            title, hint = "当前库暂无可用记忆", "这是只读库。请切换记忆库，或联系维护者。"
            action = self._link("共享与同步", view="sync_hub")
            detail = "当前挂载只允许阅读。维护者更新内容后，可同步查看。"
        else:
            first_run = True
            title, hint = "还没有可用的记忆", "写下结论和适用条件，方便 AI 下次找到。"
            action = f'<a class="btn wb-compose" href="{escape(self.url(view="new"))}" data-new-memory>新建第一条记忆</a>'
            detail = self._starters(library)
            if library.role == "personal":
                action += f'<a class="btn btn-secondary" href="{escape(self.url(view="clients"))}">接入客户端</a>'
        return EmptyState(title, hint, action, detail, first_run)

    def empty(self, library, unreadable=False):
        return self.empty_state(library, unreadable).render()

    def column(self, library, *, desktop=False, leading="", trailing="", empty_state=None):
        content = leading + self.html + trailing
        if not content:
            content = (empty_state or self.empty_state(library)).render()
        return (
            '<section class="memory-column" aria-label="记忆列表">'
            f'<div class="memory-column-controls">{self.controls(library, desktop=desktop, column=True)}</div>'
            f'<div class="memory-column-results">{content}</div></section>'
        )

    def desktop(self, library, health):
        signal = desktop_status_strip(self.key, library, health) if health else ""
        return f'<section class="memory-browser">{self.controls(library, desktop=True)}{signal}{self.html}</section>'
