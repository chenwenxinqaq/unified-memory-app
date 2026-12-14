"""Query planning and ranking shared by library browsing and automated retrieval."""

from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from functools import lru_cache
import math
import os
import re

SCOPE_CONTRACT_VERSION = 1

CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]{2,}")
# Chinese has no spaces, so queries are matched by overlapping bigrams. These
# function particles carry no topic, and bigrams that straddle one (的打 in
# 桌面版的打包) match unrelated entries while pushing up the number of bigrams a
# real match has to reach. Only particles that do not appear inside technical
# compounds are listed: 地/得/在/对/过 are excluded because 地址, 得到, 在线,
# 对齐, 过期 are real terms in these libraries.
CJK_PARTICLE_RE = re.compile(r"[的吗呢吧嘛呀啦啊哦哈]+")
# Pronouns, particles and common question words must not provide the
# additional evidence required for a weak natural-language match.
QUESTION_FILLER = frozenset("我你他她它哪个把谁啥吗的么了着时候这是否能怎么")
PROCEDURE_SUFFIXES = ("步骤", "方法", "流程")
PREFERENCE_CUE_RE = re.compile(r"偏好|喜好|习惯|口吻|\bprefer(?:ences?|red)?\b", re.IGNORECASE)
ALNUM_RUN_RE = re.compile(r"[a-z0-9_.-]{2,}")
WORD_RUN_RE = re.compile(r"[a-z0-9](?:[a-z0-9_.-]*[a-z0-9])?")
WORD_PART_RE = re.compile(r"[a-z0-9]+")
QUERY_STOP_WORDS = frozenset(
    "a an and are as at be by for from in is it of on or that the this to was were with".split()
)
QUERY_IDENTIFIER_RE = re.compile(r"(?=[a-z0-9_.-]*[a-z])(?=[a-z0-9_.-]*[0-9])[a-z0-9_.-]+")
CARD_LABEL_RE = re.compile(r"(?<![a-z0-9])([a-z])\s+卡(?![a-z0-9])")
CARD_TERM_RE = re.compile(r"[a-z]卡")
# BM25F field weights: a match in the entry name or title says more than one in the body.
BM25F_FIELDS = (("name", 3.0), ("title", 3.0), ("description", 2.0), ("body", 1.0))
BM25_K1 = 1.2
HYBRID_BM25_WEIGHT = 3.0
BM25_B = 0.75
# "legacy" (fixed field points) is the default. On a 40-query hand-labeled set
# (2026-11-24) it ranks the right entry first in 39 cases; BM25F adds nothing
# there and demotes the right entry on vague queries, because IDF rewards a
# single rare term and length normalization favors very short entries.
# "hybrid"/"bm25f" stay available for experiments via UNIFIED_MEMORY_SEARCH_RANKER.
SEARCH_RANKERS = ("legacy", "hybrid", "bm25f")
DEFAULT_SEARCH_LIBRARY = "*"
TEMPORAL_CUE_RE = re.compile(
    r"(?P<today>今天|今日|(?<![\w.-])today(?![\w-]|\.\w))|(?P<yesterday>昨天|昨日)|(?P<week>本周|这周)|"
    r"刚刚|刚才|最近|最新|近期|(?<![\w.-])(?:recent|latest)(?![\w-]|\.\w)",
    re.IGNORECASE,
)
TEMPORAL_STOP_RE = re.compile(
    r"做了什么|干了什么|改了什么|写了什么|有什么|有哪些|"
    r"的?(?:进展|动态|工作|项目|记忆|记录|更新|写入)+(?=\s|$)|(?<![\w.-])(?:work|what)(?![\w-]|\.\w)",
    re.IGNORECASE,
)


def cjk_chunks(cjk_run):
    """Split a Chinese run at function particles, keeping pieces of 2+ chars."""
    return [part for part in CJK_PARTICLE_RE.split(cjk_run) if len(part) > 1]


def build_query_features(query):
    """Extract whitespace terms plus CJK bigrams/subtokens for partial phrase recall."""
    words = CARD_LABEL_RE.sub(r"\g<1>卡", query.casefold()).split()
    raw_terms = list(dict.fromkeys(
        word for word in words
        if word.strip(".,!?;:'\"()[]{}") not in QUERY_STOP_WORDS
        and (len(words) == 1 or len(word) > 1)
    ))
    subtokens = []
    seen = set()
    for term in raw_terms:
        for run in ALNUM_RUN_RE.findall(term):
            if run not in seen:
                seen.add(run)
                subtokens.append(run)
        for run in CJK_RUN_RE.findall(term):
            for cjk in cjk_chunks(run):
                if len(cjk) == 2:
                    if cjk not in seen:
                        seen.add(cjk)
                        subtokens.append(cjk)
                else:
                    for idx in range(len(cjk) - 1):
                        bg = cjk[idx : idx + 2]
                        if bg not in seen:
                            seen.add(bg)
                            subtokens.append(bg)
    return raw_terms, subtokens


def procedure_phrase_variants(query):
    """Keep the intact topic of a standalone Chinese procedure phrase."""
    if len(query) < 4 or not CJK_RUN_RE.fullmatch(query):
        return ()
    topic, suffix = query[:-2], query[-2:]
    if suffix not in PROCEDURE_SUFFIXES:
        return ()
    return tuple(topic + other for other in PROCEDURE_SUFFIXES if other != suffix)


def search_ranker(ranker=None):
    """Return the ranker name to use; unknown values fall back to the default."""
    chosen = (ranker or os.environ.get("UNIFIED_MEMORY_SEARCH_RANKER") or SEARCH_RANKERS[0]).strip().lower()
    return chosen if chosen in SEARCH_RANKERS else SEARCH_RANKERS[0]


def search_tokens(text_cf):
    """Split casefolded text into BM25 terms: word parts, compound words, and CJK bigrams.

    ``docker-build-cache-fix`` yields the compound plus ``docker``, ``build``...
    so a query for either form matches. Single-letter parts are dropped.
    """
    tokens = []
    for run in WORD_RUN_RE.findall(text_cf):
        parts = WORD_PART_RE.findall(run)
        if len(parts) > 1:
            tokens.append(run)
        tokens.extend(part for part in parts if len(part) > 1)
    for run in CJK_RUN_RE.findall(text_cf):
        for chunk in cjk_chunks(run):
            tokens.extend(chunk[i : i + 2] for i in range(len(chunk) - 1))
    return tokens


def bm25f_scores(docs, query_terms):
    """Score docs (dicts of casefolded field text) with BM25F over this collection.

    Field term frequencies are length-normalised per field, weighted by
    BM25F_FIELDS, summed, then saturated once per term with BM25_K1. IDF uses
    the documents passed in, so scores are comparable only within one call.
    """
    terms = list(dict.fromkeys(query_terms))
    if not docs or not terms:
        return [0.0] * len(docs)
    counted = []
    totals = {field: 0 for field, _ in BM25F_FIELDS}
    df = Counter()
    for doc in docs:
        fields = {}
        present = set()
        for field, _ in BM25F_FIELDS:
            toks = search_tokens(doc.get(field, ""))
            totals[field] += len(toks)
            counts = Counter(toks)
            fields[field] = (counts, len(toks))
            present.update(t for t in terms if t in counts)
        df.update(present)
        counted.append(fields)
    n = len(docs)
    avg = {field: (totals[field] / n) or 1.0 for field in totals}
    idf = {t: math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5)) for t in terms}
    scores = []
    for fields in counted:
        score = 0.0
        for t in terms:
            if not df[t]:
                continue
            tf = 0.0
            for field, weight in BM25F_FIELDS:
                counts, length = fields[field]
                if counts[t]:
                    tf += weight * counts[t] / (1 - BM25_B + BM25_B * length / avg[field])
            if tf:
                score += idf[t] * tf / (BM25_K1 + tf)
        scores.append(score)
    return scores


_ASCII_DIGITS = "0123456789"
_ASCII_ALNUM = "abcdefghijklmnopqrstuvwxyz" + _ASCII_DIGITS
_DECIMAL_VALUE = re.compile(r"(?<![a-z0-9.])[0-9]+\.[0-9]+(?![0-9]|\.[0-9])")


def literal_query_position(term, field, start=0):
    """Return the first valid offset at or after start in a casefolded field, or -1."""
    if not term:
        return -1
    if len(term) == 2 and term[1] == "卡" and CARD_TERM_RE.fullmatch(term):
        match = re.compile(rf"(?<![a-z0-9]){term[0]}\s*卡").search(field, start)
        return match.start() if match else -1
    pos = field.find(term, start)
    if pos < 0 or (term[0] not in _ASCII_ALNUM and term[-1] not in _ASCII_ALNUM):
        return pos

    # Numeric components can touch units or version markers (64ms, v8.12.3),
    # but a query must not select digits inside a longer number.
    numeric = term[0] in _ASCII_DIGITS and re.fullmatch(r"[0-9]+(?:\.[0-9]+)*", term)
    if numeric:
        left = right = _ASCII_DIGITS
    else:
        # Separators and CJK characters mark boundaries. Retain word-start
        # completion for longer English words, but keep short acronyms whole.
        left = _ASCII_ALNUM if term[0] in _ASCII_ALNUM else ""
        right = _ASCII_ALNUM if term[-1] in _ASCII_ALNUM else ""
        if len(term) >= 4 and term.isascii() and term.isalpha():
            right = ""
    while pos >= 0:
        end = pos + len(term)
        if pos == 0 or field[pos - 1] not in left:
            if end == len(field) or field[end] not in right:
                return pos
            # A shortened measurement can omit fractional digits. Do not
            # extend version components such as v8.120 or 8.120.3.
            if numeric and term.count(".") == 1 and _DECIMAL_VALUE.match(field, pos):
                return pos
        pos = field.find(term, pos + 1)
    return -1


def literal_query_match(term, field):
    return literal_query_position(term, field) >= 0


# A transport or interface alone cannot identify a named service. Keep
# single-term lookups and explicit protocol pairs searchable.
_INTERFACE_TERMS = frozenset(("ssh", "http", "https", "mcp", "api", "sdk", "cli"))


_GENERIC_OPERATIONS = frozenset(("更新", "安装", "配置", "日志", "桌面", "桌面更新"))


def _missing_target(terms, matched):
    """A transport, short number or generic operation cannot identify a named target."""
    if len(terms) != 2 or not matched:
        return False
    if len(matched) == 1 and matched[0].isdigit() and len(matched[0]) <= 2:
        return not all(t.isdigit() for t in terms)
    if not all(t in _INTERFACE_TERMS or t in _GENERIC_OPERATIONS for t in matched):
        return False
    return any(t not in matched and t not in _INTERFACE_TERMS and t.isascii() and any(ch.isalpha() for ch in t)
               for t in terms)


def score_fields(raw_terms, subtokens, name_cf, title_cf, desc_cf, body_cf, *, task_query=True):
    """Score an entry against exact query terms and fallback CJK bigrams."""
    score = 0
    matched_terms = []
    for term in raw_terms:
        hit = False
        if literal_query_match(term, name_cf) or literal_query_match(term, title_cf):
            score += 8
            hit = True
        if literal_query_match(term, desc_cf):
            score += 5
            hit = True
        if literal_query_match(term, body_cf):
            score += 2
            hit = True
        if hit:
            matched_terms.append(term)

    # One shared word in a longer query is often incidental. Require evidence
    # covering at least half of its distinct terms before returning a literal hit.
    min_terms = 1 if len(raw_terms) < 3 else (len(raw_terms) + 1) // 2
    anchored_identifier = len(matched_terms) == 1 and any(
        QUERY_IDENTIFIER_RE.fullmatch(term)
        and any(re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", field)
                for field in (name_cf, title_cf, desc_cf))
        for term in matched_terms
    )
    if len(matched_terms) >= min_terms or anchored_identifier:
        if len(matched_terms) < len(raw_terms):
            if task_query and _missing_target(raw_terms, matched_terms):
                return 0, []
            # Retain a partial that covers part of the other Chinese concept.
            if (len(raw_terms) == 2 and any(
                    CJK_RUN_RE.fullmatch(tok) and tok not in matched_terms[0]
                    and any(tok in field for field in (name_cf, title_cf, desc_cf, body_cf))
                    for tok in subtokens)):
                return score, matched_terms
            if task_query:
                # Discount weak title hits by coverage, retaining leads for follow-ups.
                score = max(1, score * len(matched_terms) ** 2 // len(raw_terms) ** 2)
            elif len(raw_terms) == 2 and not anchored_identifier:
                # Keep the existing scale for the write-side similarity threshold.
                score = max(1, score * 3 // 5)
        return score, matched_terms
    if not subtokens or subtokens == raw_terms:
        return 0, []

    sub_hits = []
    sub_score = 0
    for tok in subtokens:
        # Keep the cheap substring path for CJK bigrams only. ASCII subtokens
        # must not reintroduce an embedded identifier rejected above.
        if tok.isascii():
            heading = literal_query_match(tok, name_cf) or literal_query_match(tok, title_cf)
            description = literal_query_match(tok, desc_cf)
            body = literal_query_match(tok, body_cf)
        else:
            heading = tok in name_cf or tok in title_cf
            description = tok in desc_cf
            body = tok in body_cf
        if heading or description or body:
            sub_score += 3 * heading + 2 * description + body
            sub_hits.append(tok)

    min_required = min_terms if len(subtokens) == 1 else max(min_terms, 2, (len(subtokens) + 1) // 2)
    if len(sub_hits) >= min_required and not (task_query and _missing_target(raw_terms, sub_hits)):
        return sub_score, sub_hits
    return 0, []


def relevance(raw_terms, subtokens, procedure_variants, name, title, description, body, *, task_query=True):
    """Score one entry for a query; MCP search and the Web manager both use this.

    Returns ``(score, matched, matched_phrase)``. A score of 0 means no match.
    """
    title_cf = title.casefold()
    desc_cf = description.casefold()
    score, matched = score_fields(raw_terms, subtokens, name.casefold(), title_cf, desc_cf, body.casefold(),
                                  task_query=task_query)
    if score:
        return score, matched, ""
    # A complete variant in a title provides better evidence than
    # scattered bigrams, but is weaker than a literal title hit.
    # Do not accept a variant from a passing mention in the body.
    phrase = next((v for v in procedure_variants if v in title_cf), "")
    if phrase:
        return 4, [phrase], phrase
    # A long unsegmented question can contain more filler than topic words.
    # Admit a weak match only with four characters of independent evidence,
    # anchored in the title. A lone shared bigram and body mentions are too noisy.
    if len(raw_terms) == 1 and len(subtokens) >= 5 and all(CJK_RUN_RE.fullmatch(t) for t in subtokens):
        # Tokenization already separates clauses at punctuation. Keep those
        # boundaries, so no match is synthesized across a comma.
        evidence = [t for t in subtokens if t in title_cf or t in desc_cf]
        if any(t in title_cf for t in evidence) and len(set("".join(evidence))) >= 4:
            return min(3, len(evidence)), evidence, ""
    return 0, [], ""


def question_fallback(subtokens, raw_terms, title_cf, desc_cf):
    # A paraphrase may spell out the topic only in a summary. Require
    # independent evidence in metadata, never the body, and rank it last.
    if len(subtokens) >= 5 and len(raw_terms) <= 4:
        pairs = [t for t in subtokens if (t in title_cf or t in desc_cf)
                 and CJK_RUN_RE.fullmatch(t) and QUESTION_FILLER.isdisjoint(t)]
        if pairs:
            if len(raw_terms) == 1 and all(CJK_RUN_RE.fullmatch(t) for t in subtokens):
                if len(set("".join(pairs))) >= 4:
                    return 1, pairs, ""
                # The title may use a different word order. An intact pair
                # still needs two other characters shared with the title.
                shared = set("".join(subtokens)).intersection(title_cf) - QUESTION_FILLER
                if any(len(shared.difference(pair)) >= 2 for pair in pairs):
                    return 1, pairs, ""
            # For a mixed query require a whole non-stop word in the title.
            elif any(len(t) >= 3 and t.isascii() and t.isalpha() and t not in QUERY_STOP_WORDS
                     and re.search(rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])", title_cf)
                     for t in subtokens):
                return 1, pairs, ""
    return 0, [], ""


def apply_freshness(score, age_sec, has_temporal_cue, expired, ranker="legacy"):
    """Raise recent entries for a time-related query and lower expired ones."""
    if has_temporal_cue:
        age_sec = max(0.0, age_sec)
        if age_sec <= 86400:
            score += 1.0 if ranker == "bm25f" else 6
        elif age_sec <= 7 * 86400:
            score += 0.5 if ranker == "bm25f" else 3
    if expired:
        # Gently demote expired entries so current facts rank first while keeping history findable.
        score = round(max(0.001, score * 0.7), 3) if ranker == "bm25f" else max(1, score - 3)
    return score


def match_strength(raw_terms, matched):
    """How much of the query an entry covers: "full", "partial" or "fuzzy".

    "full" means every query word appears in the entry. "partial" means only
    some do. "fuzzy" means no whole word matched and the hit came from CJK
    bigrams, alphanumeric fragments, or a related phrase. LongMemEval
    (arXiv 2410.10813) scores abstention: when memory lacks the answer, the
    agent should say so instead of using the closest entry. Weak matches are
    the signal for that.
    """
    terms = set(raw_terms)
    whole = terms & set(matched)
    if not whole:
        return "fuzzy"
    return "full" if whole == terms else "partial"


def _layer_anchor(terms, item):
    """Require topic evidence in metadata, beyond a passing mention in body text."""
    if not terms or (len(terms) == 1 and len(terms[0]) < 4):
        return False
    if not any(ch.isalpha() for term in terms for ch in term):
        return False
    fields = tuple(item[key].casefold() for key in ("name", "title", "description"))
    for term in terms:
        if not any(ch.isalnum() for ch in term):
            return False
        if term.isascii():
            # Treat hyphens as word boundaries, but not 'git' inside 'digital'.
            pattern = rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])"
            if not any(re.search(pattern, field) for field in fields):
                return False
        elif not any(literal_query_match(term, field) for field in fields):
            return False
    return True


def _task_results(ranked, limit, query):
    """Keep the best answer, then surface one strong match per other role.

    Apply once, after merging libraries. Never change scores or admit a new hit.
    Compare fixed field points, not library-specific BM25 IDFs. The prefix is
    independent of the requested budget (clients commonly read just 3 hits).
    """
    if not ranked:
        return []
    first = ranked[0]
    # A mount can explicitly expose L0/L2. A shared hit is only reference
    # material and must never consume the personal constraint/preference slot.
    covered = first.get("layer")
    if covered in ("L0", "L2") and (first.get("library") != "personal" or first.get("trust") != "personal"):
        covered = None
    best = {}
    if limit > 1:
        for index, hit in enumerate(ranked):
            layer = hit.get("layer")
            if layer == covered or layer in best or not hit.get("_anchor"):
                continue
            if hit["_legacy_score"] * 2 < first["_legacy_score"]:
                continue
            best[layer] = index
    # In a three-hit client a preference question should have room for the
    # preference itself, even when there is also a matching procedure.
    roles = ("L0", "L2", "L1", "L3") if PREFERENCE_CUE_RE.search(query) else ("L0", "L1", "L2", "L3")
    priority = [best[layer] for layer in roles if layer in best]
    order = [0, *priority]
    order.extend(i for i in range(1, min(limit, len(ranked))) if i not in priority)
    selected = []
    for position, index in enumerate(order[:limit]):
        hit = ranked[index]
        if index > position:
            hit["promoted"] = True
        for key in ("_anchor", "_updated_epoch", "_legacy_score"):
            hit.pop(key, None)
        selected.append(hit)
    return selected


@dataclass(frozen=True)
class QueryPlan:
    temporal: bool
    pure_temporal: bool
    text: str
    terms: list
    subtokens: list
    variants: tuple
    updated_window: tuple = ()

    def includes_update(self, epoch):
        return not self.updated_window or self.updated_window[0] <= epoch < self.updated_window[1]


def _updated_window(period, today):
    """Half-open local calendar interval for modification time, independent of body dates."""
    if period == "week":
        start = today - timedelta(days=today.weekday())
        end = start + timedelta(days=7)
    else:
        start = today - timedelta(days=1) if period == "yesterday" else today
        end = start + timedelta(days=1)
    # Resolve each midnight separately. Local days can be 23 or 25 hours.
    return tuple(datetime.combine(day, datetime.min.time()).timestamp() for day in (start, end))


def plan_query(query, *, today=None):
    """Strip recency cues once so the console and agent use identical term boundaries."""
    text = query.strip()
    cues = list(TEMPORAL_CUE_RE.finditer(text))
    periods = {cue.lastgroup for cue in cues if cue.lastgroup}
    # A comparison such as "昨天 今天 发布" is not a single calendar filter.
    # Preserve its search terms instead of silently picking a date or listing everything.
    temporal = bool(cues) and len(periods) <= 1
    window = ()
    if temporal:
        if periods:
            window = _updated_window(next(iter(periods)), today or date.today())
        text = TEMPORAL_CUE_RE.sub(" ", text).strip(" \t\n\r。！？?!.,，;；:：…").removeprefix("的")
        text = TEMPORAL_STOP_RE.sub(" ", text).strip()
    terms, subtokens = build_query_features(text)
    return QueryPlan(temporal, temporal and not text, text, terms, subtokens, procedure_phrase_variants(text), window)


# Expansion is for navigation only. Never feed it to write-side duplicate checks,
# automatic context, ID matching or the lexical ranker.
_CONCEPTS = (
    ("上线", "发布", "发版", "部署"), ("正式环境", "生产环境", "生产"),
    ("代码审查", "代码评审", "审阅", "code review", "review"),
    ("合并请求", "pull request", "pr", "merge request"),
    ("内存", "ram"), ("增长", "增加", "越来越占"), ("回退", "撤销", "撤回", "回滚"),
    ("排查", "分析", "诊断", "定位"), ("确认", "验证", "核对", "核实"),
    ("迁移", "搬家", "转移"), ("复制", "拷贝", "拷过去"), ("备份", "备援", "备存"),
    ("周报", "每周汇报", "每周报告"), ("排版", "版式", "内容顺序"),
    ("偏好", "喜欢", "习惯"), ("审批", "批准", "同意"), ("外发", "发送", "发邮件"),
    ("移动端", "手机端"), ("桌面版", "桌面端"), ("截图", "截屏"),
    ("相册", "照片", "相片", "原片"), ("笔记", "课堂记录", "课堂笔记"),
    ("颜色", "色彩", "配色"), ("网络布线", "布线", "拉线"), ("标号", "编号", "标签"),
    ("下载", "拉取"), ("目录", "文件夹", "路径"), ("表格", "excel", "电子表格"),
    ("套打", "合并打印", "邮件合并"), ("分开", "拆分", "分成"),
    ("开头", "首位", "前导"), ("合并", "整合"), ("整理", "归纳", "串起来"),
    ("组件", "模块"), ("文档", "文件"),
    ("评审", "看 pr", "审查"), ("接口", "api"), ("数据库", "postgresql", "mysql"),
    ("介绍", "说明"), ("外语", "外文"), ("印厂", "印刷", "送印"),
)


def _mentions(text, term):
    return literal_query_match(term, text) if term.isascii() else term in text


def _expansions(query):
    for group in _CONCEPTS:
        present = [word for word in group if _mentions(query, word)]
        if present:
            yield tuple(word for word in group if word not in present)


def _concept_hint(groups, tokens, title, desc):
    """At least two independent clues; one must be an expanded concept."""
    if not groups:
        return []
    metadata = title + "\n" + desc
    found = [next((t for t in group if _mentions(metadata, t)), "") for group in groups]
    expanded = [t for t in found if t]
    if not expanded:
        return []
    pairs = [t for t in tokens if CJK_RUN_RE.fullmatch(t) and QUESTION_FILLER.isdisjoint(t)
             and t in metadata and not any(t in word for word in expanded)]
    clues = list(dict.fromkeys(expanded + pairs))
    if (len(clues) >= 2 and len(set("".join(clues))) >= 4
            and (any(t in title for t in clues) or len(clues) >= 3)):
        return clues
    return []


# A topical hit alone cannot answer a question asking for a particular
# measurement or property. Require a plausible value or property in the entry.
_QUANTITY = re.compile(r"(?:多少|几)(?:个)?(毫米|厘米|公里|小时|分钟|毫秒|秒|天|周|月|年|人|元|汉字|字|行|次|克|米)?")
_NUMBER = r"[0-9０-９零一二三四五六七八九十百千万两半]"
_VALUE = re.compile(_NUMBER + r"|不限|无限|无上限|免费|未定|尚未确定")
_PROPERTY = re.compile(r"(?:周期|时长|持续时间|截止时间|保留期|费用|价格|金额|数量|尺寸|大小|额度|容量|上限|路径|目录|版本号|颜色|材料|型号|格式|码率|分辨率|优惠券|有效期|手续费|到期日|折扣|利率|税率|单价|积分|克重|轴体)")
_ALTERNATE_VALUES = {
    "颜色": r"色|红|绿|蓝|黄|紫|黑|白|青|灰|橙|#[0-9a-f]{3,8}",
    "目录": r"路径|文件夹|/[^ ]+|[a-z]:\\", "路径": r"目录|文件夹|/[^ ]+|[a-z]:\\",
    "持续时间": r"时长|秒|分钟|小时|毫秒|\d+ms", "周期": r"每[年月周日天]|每隔|按[年月周日天]",
    "价格": r"元|￥|美元|免费|售价|单价", "金额": r"元|￥|美元|免费",
    "尺寸": r"厘米|毫米|像素|\d+\s*[x×]|\d+\s*(?:cm|mm|px)",
}


@lru_cache(maxsize=256)
def _requested_fact(query):
    if not re.search(r"多少|多久|几(?:个|天|次|人|年|月|周|小时|分钟|秒)|哪[一位个种]|什么|如何|怎么|[?？]", query):
        return None
    quantity = _QUANTITY.search(query)
    if quantity and quantity[0] == "几" and not quantity[1]:
        quantity = None
    prop = _PROPERTY.findall(query)
    # Keep pure topic queries on the normal lexical path.
    if not quantity and not prop:
        return None
    return ((quantity[1] or "*") if quantity else "", prop[-1] if prop else "")


def _supports_fact(request, fields):
    unit, prop = request
    text = "\n".join(fields[1:]).casefold()
    if unit and not _VALUE.search(text):
        return False
    aliases = {"汉字": ("字", "字符"), "分钟": ("分", "分钟", "min"), "秒": ("秒", "ms"),
               "元": ("元", "￥", "¥"), "毫米": ("毫米", "mm"), "厘米": ("厘米", "cm"),
               "天": ("日", "天"), "人": ("位", "名", "人")}
    if unit and unit != "*" and not any(
            re.search(_NUMBER + r"\s*(?:个|余|多|来|几)?\s*" + re.escape(u), text)
            for u in aliases.get(unit, (unit,))) and not re.search(
            r"不限|无上限|免费|未定|不限制|不需要|无须|没有限制", text):
        return False
    if prop and prop not in text:
        if prop in _ALTERNATE_VALUES:
            return bool(re.search(_ALTERNATE_VALUES[prop], text))
        # Longer expressions can include qualifiers. A matching noun suffices.
        return any(prop[i:i+2] in text for i in range(len(prop)-1))
    return True


class SearchScorer:
    """One scoring policy for a visible corpus. Compute BM25F statistics only when requested."""

    def __init__(self, plan, documents, ranker=None, *, selected=None, task_query=True):
        self.plan = plan
        self.task_query = task_query
        self.ranker = search_ranker(ranker)
        self.bm25 = []
        self.matches = None
        self.suggestions_only = False
        self.request = _requested_fact(plan.text) if task_query else None
        if plan.text and self.ranker != "legacy":
            documents = list(documents)
        if (len(plan.subtokens) >= 3 and len(plan.terms) <= 4
                and any(CJK_RUN_RE.fullmatch(t) for t in plan.subtokens)):
            # The browser also scores unselected rows to populate facet counts.
            # Only a result in the active selection can suppress suggestions.
            self.matches = []
            metadata = []
            visible = iter(selected) if selected is not None else None
            found = False
            for fields in documents:
                match = relevance(plan.terms, plan.subtokens, plan.variants, *fields, task_query=self.task_query)
                if self.request and match[0] and not _supports_fact(self.request, fields):
                    match = (0, [], "")
                self.matches.append(match)
                if (visible is None or next(visible)) and match[0]:
                    found = True
                if not found:
                    metadata.append((fields[1], fields[2]))
            if not found:
                self.suggestions_only = True
                concepts = list(_expansions(plan.text.casefold())) if task_query else []
                for i, (title, desc) in enumerate(metadata):
                    if not self.matches[i][0]:
                        self.matches[i] = question_fallback(
                            plan.subtokens, plan.terms, title.casefold(), desc.casefold())
                        if not self.matches[i][0]:
                            hint = _concept_hint(concepts, plan.subtokens, title.casefold(), desc.casefold())
                            if hint:
                                self.matches[i] = 1, hint, ""
        if plan.text and self.ranker != "legacy":
            self.bm25 = bm25f_scores(
                [{key: value.casefold() for (key, _), value in zip(BM25F_FIELDS, fields)}
                 for fields in documents],
                search_tokens(plan.text.casefold()),
            )

    def score(self, position, fields, age_sec, expired):
        """Return adjusted score, matched terms, phrase and unadjusted field score."""
        plan = self.plan
        base, matched, phrase = (self.matches[position] if self.matches is not None else
                                 relevance(plan.terms, plan.subtokens, plan.variants, *fields, task_query=self.task_query))
        if not base or (self.request and not _supports_fact(self.request, fields)):
            return 0, [], "", 0
        score = base
        if self.bm25:
            if self.ranker == "hybrid":
                score = round(base + HYBRID_BM25_WEIGHT * self.bm25[position], 3)
            else:
                # A substring-only match still belongs after the exact term hits.
                score = round(self.bm25[position], 3) or 0.001
        return apply_freshness(score, age_sec, plan.temporal, expired, self.ranker), matched, phrase, base


# These terms are a navigation hint. They never enter the ranking corpus.
_GENERIC_QUESTION = re.compile(
    r"^(?:请问|请|这个|那个|项目|什么时候|何时|怎么|如何|上线|发布|发版|日期|时间|进度|了|呢|吗|[ ?!。])+$"
)


@lru_cache(maxsize=8192)
def _normalized_term(value):
    return _alias_text(value)


def _alias_text(value):
    import entry_fields
    return entry_fields.normalize_term(value).strip(" ?!。.,，")


class RetrievalTerms:
    """Read the mount setting lazily, once, and only for entries carrying terms."""

    def __init__(self, root, plan):
        self.root = root
        self.query = "" if plan.temporal else _alias_text(plan.text)
        self.enabled = None
        self.generic = bool(_GENERIC_QUESTION.fullmatch(self.query))

    def match(self, aliases, keywords, title, description):
        if not self.query or not (aliases or keywords) or not self.root:
            return ""
        if self.enabled is None:
            import entry_fields
            self.enabled = entry_fields.settings(self.root)["recall"]
        query = self.query
        if not self.enabled or self.generic:
            return ""
        # Only a complete normalized question can supplement regular results.
        if any(query == _normalized_term(alias) for alias in aliases):
            if len(query.replace(" ", "")) >= 6:
                return "alias"
            # Short forms need a concrete anchor also present in the indexed text.
            for keyword in keywords:
                term = _normalized_term(keyword)
                if (term and term != query and term in query and not _GENERIC_QUESTION.fullmatch(term)
                        and term in _alias_text(title + " " + description)):
                    return "alias"
        if len(keywords) < 2:
            return ""
        # Two different non-overlapping anchors. One must name a subject in
        # the actual title/summary, not just appear in two user-supplied tags.
        subject = None
        spans = []
        for keyword in keywords:
            term = _normalized_term(keyword)
            if not term or term not in query or _GENERIC_QUESTION.fullmatch(term):
                continue
            if subject is None:
                subject = _alias_text(title + " " + description)
            pattern = re.escape(term)
            if term.isascii():
                pattern = r"(?<![a-z0-9])" + pattern + r"(?![a-z0-9])"
            for match in re.finditer(pattern, query):
                spans.append((term, match.start(), match.end(), bool(re.search(pattern, subject))))
        for a, start, end, anchored in spans:
            if anchored and any(a not in b and b not in a and (right <= start or left >= end)
                                for b, left, right, _ in spans):
                return "keywords"
        return ""


def supplemental_results(ranked):
    """Resolve hints once *after* merging all visible mounts, before top-k.

    Records with no lexical score are placeholders until this decision. A
    partial/fuzzy lexical match and a metadata match occupy one record.
    """
    full = any(hit.get("match") == "full" for hit in ranked)
    ordinary = any(not h.get("suggestion") and not h.get("_term_only") for h in ranked)
    primary, exact, keywords = [], [], []
    for hit in ranked:
        via = hit.pop("_via", "")
        only = hit.pop("_term_only", False)
        if via and not full and (via == "alias" or not ordinary):
            hit.update(match="fuzzy", suggestion=True, matched_via=via, _anchor=False)
            (exact if via == "alias" else keywords).append(hit)
        elif not only and not (ordinary and hit.get("suggestion")):
            primary.append(hit)
    if not exact and not keywords:
        return primary
    # Preserve the first ordinary result. A matching first result stays
    # first, even when it is itself an exact alias and needs verification.
    if ordinary and primary and primary[0] is ranked[0]:
        return [primary[0], *exact, *primary[1:]]
    return [*exact, *keywords, *primary]
