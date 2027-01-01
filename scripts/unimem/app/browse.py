"""Request-local memory search and faceted counts shared by Web and Desktop."""

from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from itertools import chain
from pathlib import Path

import environment_scope
import unimem_engine as engine
from memory_entries import LAYERS, STATES, InvalidEntry

SCOPE_CONTRACT_VERSION = 1
SOURCES = {"all": "全部来源", "index": "现有记忆", "user": "用户管理"}


@dataclass(frozen=True)
class MemoryFilters:
    q: str = ""
    layer: str = ""
    status: str = "active"
    source: str = "all"
    window: str = ""
    sort_by: str = ""
    env: str = ""
    layout: str = ""
    lens: str = ""

    @classmethod
    def parse(cls, fields):
        """Accept only local list options, never a redirect URL or a library selector."""
        result = cls(fields.get("q", "").strip()[:120], fields.get("layer", ""),
                     fields.get("status", "active"), fields.get("source", "all"),
                     fields.get("window", ""), fields.get("sort", ""), fields.get("env", ""),
                     fields.get("layout", ""), fields.get("lens", ""))
        if ((result.layer and result.layer not in LAYERS)
                or result.status not in STATES or result.source not in SOURCES
                or result.window not in {"", "7d", "expired"}
                or result.env not in {"", "local", "global", "other"}
                or result.layout not in {"", "layer", "time"}
                or result.lens not in {"", "attention", "hits"}
                or result.sort_by not in {"", "updated", "created", "index", "hits"}):
            raise InvalidEntry("筛选条件无效。")
        return result

    def page_args(self):
        return dict(q=self.q, layer=self.layer, status=self.status, source=self.source,
                    window=self.window, sort_by=self.sort_by, env=self.env, layout=self.layout, lens=self.lens)

    def accepts(self, item, library, current):
        return item.layer in library.allowed_layers and environment_scope.matches(
            item.environment_id, role=library.role, current=current, view=self.env,
        )

    @property
    def order(self):
        if not self.q and self.lens == "hits" and self.layout != "time" and not self.sort_by:
            return "hits"
        return self.sort_by or ("relevance" if self.q and self.layout != "time" else "updated")

    def params(self, **changes):
        fields = dict(q=self.q, layer=self.layer, status=self.status, source=self.source,
                      window=self.window, sort=self.sort_by, env=self.env, layout=self.layout, lens=self.lens)
        fields.update(changes)
        defaults = {"status": "active", "source": "all"}
        return {k: v for k, v in fields.items() if v and v != defaults.get(k)}


class VisibleTopicLinks:
    """Resolve only referenced rows when a detail view skipped full enrichment."""

    def __init__(self, library, topics, filters, current):
        self.library = library
        self.topics = topics
        self.filters = filters
        self.current = current
        self.cache = {}
        self.notes = {}

    def note_visible(self, name):
        """Check referenced notes once per request without retaining their bodies."""
        if name not in self.notes:
            try:
                note = self.library.read(name)
            except (ValueError, OSError):
                self.notes[name] = False
            else:
                self.notes[name] = self.filters.accepts(note, self.library, self.current)
        return self.notes[name]

    def __contains__(self, path):
        if path not in self.cache:
            item = self.topics.get(path)
            if item and not item.search_fields:
                try:
                    item = self.library.read_topic(path, self.topics)
                except (ValueError, OSError):
                    item = None
            self.cache[path] = item if item and self.filters.accepts(item, self.library, self.current) else None
        return self.cache[path] is not None

    def __getitem__(self, path):
        if path not in self:
            raise KeyError(path)
        return self.cache[path]


def query_plan(q):
    """Split a search box query the way MCP search does.

    Returns ``(has_temporal_cue, pure_temporal, raw_terms, subtokens, procedure_variants)``.
    """
    plan = engine.plan_query(q)
    return plan.temporal, plan.pure_temporal, plan.terms, plan.subtokens, plan.variants


def topic_search_fields(library, topic):
    """Return the name, description and body MCP search would score for an indexed topic."""
    if topic.search_fields:
        return topic.search_fields
    try:
        resolved = (library.root / topic.path).resolve(strict=True)
        if not resolved.is_relative_to(library.root):
            raise ValueError("只能读取当前库中的 Markdown。")
        meta, body = engine.load_entry(resolved)
    except (ValueError, OSError):
        return Path(topic.path).stem, topic.description, ""
    return str(meta.get("name") or Path(topic.path).stem), str(meta.get("description") or topic.description), body


def _citations(body, topics, rows):
    shown = {item.path for _, kind, item in rows if kind == "index"}
    return [topics[path] for path in engine.cited_paths(body, topics, shown)]


def top_hit_citations(library, topics, rows, q):
    """Compatibility helper for callers that already have a list of ranked rows."""
    plan = engine.plan_query(q)
    if not plan.terms or not rows or rows[0][1] != "index":
        return []
    top = rows[0][2]
    name, description, body = topic_search_fields(library, top)
    _, matched, _ = engine.relevance(plan.terms, plan.subtokens, plan.variants, name, top.title, description, body)
    if engine.match_strength(plan.terms, matched) == "fuzzy":
        return []
    if plan.updated_window:
        topics = {path: t for path, t in topics.items() if plan.includes_update(t.updated_epoch)}
    return _citations(body, topics, rows)


def _sort(rows, order, signals=None):
    if order == "relevance":
        rows.sort(key=lambda r: (-r[0], -r[2].updated_epoch, r[2].layer, r[2].title.casefold()))
    elif order == "created":
        rows.sort(key=lambda r: (-r[2].created_epoch, -r[2].updated_epoch, r[2].layer, r[2].title.casefold()))
    elif order == "hits" and signals is not None:
        rows.sort(key=lambda r: (-signals.for_item(r[2]).hits, -r[2].updated_epoch, r[2].layer, r[2].title.casefold()))
    elif order in {"updated", "hits"}:
        rows.sort(key=lambda r: (-r[2].updated_epoch, -r[2].created_epoch, r[2].layer, r[2].title.casefold()))
    else:
        # Stable sort preserves MEMORY.md order inside a layer and interleaves notes.
        rows.sort(key=lambda r: r[2].layer)


class MemoryResults:
    """Score each candidate once. Each count ignores just its own filter dimension."""

    def __init__(self, library, topics, entries, filters, now=None, *, signals=None):
        self.role = library.role
        self.rows = []
        self.cited = []
        self.fuzzy_only = True
        self.layers = Counter()
        self.windows = Counter()
        self.sources = Counter()
        self.total = self.recent = self.expired = self.notes = self.archived = 0
        now = now or datetime.now().astimezone()
        cutoff = now.timestamp() - 7 * 86400
        plan = engine.plan_query(filters.q, today=now.date())
        self.terms = tuple(plan.terms)
        strong_hits = set()
        self.matched_via = {}
        term_matches, strengths = {}, {}
        retrieval = (engine.RetrievalTerms(getattr(library, "root", None), plan)
                     if plan.text and filters.env != "other" and filters.status == "active" else None)

        def candidates():
            return chain((("index", t) for t in topics.values()), (("user", e) for e in entries))

        def fields(kind, item):
            name, desc, body = (topic_search_fields(library, item) if kind == "index"
                                else (item.name, item.description, item.body))
            return name, item.title, desc, body

        def dimensions(kind, item):
            archived = kind == "user" and item.status == "archived"
            recent = not archived and item.layer != "L4" and item.updated_epoch >= cutoff
            expired = not archived and item.layer != "L4" and engine.is_date_expired(
                item.valid_until, today=now.date()
            )
            in_layer = not filters.layer or item.layer == filters.layer
            in_window = (not filters.window or (filters.window == "7d" and recent)
                         or (filters.window == "expired" and expired))
            in_source = (archived == (filters.status == "archived")
                         and filters.source in ("", "all", kind))
            return archived, recent, expired, in_layer, in_window, in_source

        def count(kind, archived, recent, expired):
            # The summary cards describe the library, including out-of-window rows.
            self.total += not archived
            self.notes += kind == "user" and not archived
            self.archived += archived
            self.recent += recent
            self.expired += expired

        if plan.updated_window:
            # Filter before fallback, corpus scoring and citation expansion, as in the engine.
            for kind, item in candidates():
                if not plan.includes_update(item.updated_epoch):
                    count(kind, *dimensions(kind, item)[:3])
            topics = {path: t for path, t in topics.items() if plan.includes_update(t.updated_epoch)}
            entries = [e for e in entries if plan.includes_update(e.updated_epoch)]

        scorer = engine.SearchScorer(
            plan, (fields(k, item) for k, item in candidates()),
            selected=(all(dimensions(k, item)[3:]) for k, item in candidates()),
        )

        def add(pos, kind, item):
            archived, recent, expired, in_layer, in_window, in_source = dimensions(kind, item)
            count(kind, archived, recent, expired)

            if plan.pure_temporal and not filters.layer and item.layer == "L4":
                return
            score = (7 if expired else 10) if plan.pure_temporal else 1
            fuzzy = False
            if plan.text:
                score, matched, _, _ = scorer.score(pos, fields(kind, item), now.timestamp() - item.updated_epoch, expired)
                selected = in_source and in_layer and in_window
                if selected and retrieval and not expired and item.layer != "L4":
                    via = retrieval.match(item.aliases, item.keywords, item.title, item.description)
                    if via:
                        term_matches[id(item)] = via
                if not score and id(item) not in term_matches:
                    return
                strength = "fuzzy" if scorer.suggestions_only else engine.match_strength(plan.terms, matched)
                if selected:
                    strengths[id(item)] = strength
                fuzzy = strength == "fuzzy"
                if not fuzzy and kind == "index" and plan.terms:
                    strong_hits.add(item.path)

            if in_layer and in_window:
                self.sources["archived" if archived else kind] += 1
                self.sources["all"] += not archived
            if in_source and in_layer:
                self.windows[""] += 1
                self.windows["7d"] += recent
                self.windows["expired"] += expired
            if in_source and in_window:
                self.layers[""] += 1
                self.layers[item.layer] += 1
                if in_layer:
                    self.fuzzy_only = self.fuzzy_only and fuzzy
                    self.rows.append((score, kind, item))

        for pos, (kind, item) in enumerate(candidates()):
            add(pos, kind, item)
        if term_matches:
            _sort(self.rows, "relevance")
            ranked = [dict(row=row, match=strengths[id(row[2])], suggestion=scorer.suggestions_only,
                           _term_only=not row[0], _via=term_matches.get(id(row[2]), "")) for row in self.rows]
            self.rows = []
            self.fuzzy_only = True
            for hit in engine.supplemental_results(ranked):
                score, kind, item = hit["row"]
                self.rows.append(hit["row"])
                self.fuzzy_only &= hit["match"] == "fuzzy"
                if hit.get("matched_via"):
                    self.matched_via[id(item)] = hit["matched_via"]
                    if kind == "index":
                        strong_hits.discard(item.path)
            # Facets already count the ordinary rows. Remove vetoed placeholders.
            for hit in ranked:
                score, kind, item = hit["row"]
                if not score and not hit.get("matched_via"):
                    self.layers[""] -= 1
                    self.layers[item.layer] -= 1
                    self.windows[""] -= 1
                    self.windows["7d"] -= item.updated_epoch >= cutoff
                    self.sources["all"] -= 1
                    self.sources[kind] -= 1
        if not term_matches or filters.order != "relevance":
            _sort(self.rows, filters.order, signals)
        self.fuzzy_only = bool(self.rows) and self.fuzzy_only
        if self.rows and self.rows[0][1] == "index" and self.rows[0][2].path in strong_hits:
            _, _, body = topic_search_fields(library, self.rows[0][2])
            self.cited = _citations(body, topics, self.rows)


def filter_and_score(library, topics, entries, q, layer, status, source, window="", sort_by=""):
    """Return the original (score, kind, entry) tuples for console integrations."""
    filters = MemoryFilters(q.strip(), layer, status, source or "all", window, sort_by)
    current = environment_scope.current_environment_id()
    topics = {p: t for p, t in topics.items() if filters.accepts(t, library, current)}
    entries = [e for e in entries if filters.accepts(e, library, current)]
    return MemoryResults(library, topics, entries, filters).rows
