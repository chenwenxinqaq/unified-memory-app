"""Typed entries and validation rules for interactive memory editing."""

from dataclasses import dataclass, field
from hashlib import sha256
import json

import entry_fields
import environment_scope
import secret_guard
import unimem_engine as engine

SCOPE_CONTRACT_VERSION = 1

ALLOWED_LAYER_TYPES = engine.ALLOWED_LAYER_TYPES
VALID_TOPIC_TYPES = engine.VALID_TOPIC_TYPES
INDEX_LAYER = engine.INDEX_LAYER_RE
INDEX_LINK = engine.INDEX_LINK_RE

LAYERS = {
    "L0": ("操作约束", "feedback", "操作红线、只读范围与环境授权边界"),
    "L1": ("可复用方法", "reference", "经实践验证的排障、评测、验证与交付方法"),
    "L2": ("协作偏好", "feedback", "回答口径、评审顺序与个人协作习惯"),
    "L3": ("项目状态", "project", "版本、部署、基线对齐与恢复入口快照"),
    "L4": ("事故归档", "reference", "已定位根因的故障、修复措施与复验记录"),
}
STATES = {"active": "生效中", "archived": "已归档"}

MAX_TITLE_CHARS = 120
MAX_DESC_CHARS = 800
MAX_BODY_CHARS = 120_000
MAX_MARKDOWN_SIZE = 1_200_000


class InvalidEntry(ValueError):
    """An entry could not be saved or decoded."""


class StaleEntry(Exception):
    """The file was edited after this form opened."""


@dataclass(frozen=True)
class IndexedTopic:
    title: str
    description: str
    layer: str
    path: str
    created_at: str = ""
    updated_at: str = ""
    created_epoch: float = 0.0
    updated_epoch: float = 0.0
    verified_at: str = ""
    valid_until: str = ""
    environment_id: str = ""
    index_fields: tuple = field(default=(), repr=False)
    search_fields: tuple = field(default=(), repr=False)
    aliases: tuple = ()
    keywords: tuple = ()
    updated_by: str = ""


@dataclass(frozen=True)
class TopicEntry:
    path: str = ""
    slug: str = ""
    meta_name: str = ""
    title: str = ""
    description: str = ""
    file_description: str = ""
    layer: str = "L1"
    entry_type: str = "reference"
    created_at: str = ""
    updated_at: str = ""
    verified_at: str = ""
    valid_until: str = ""
    body: str = ""
    revision: str = ""
    environment_id: str = ""
    markdown: str = field(default="", repr=False)
    aliases: tuple = ()
    keywords: tuple = ()
    updated_by: str = ""


@dataclass(frozen=True)
class Entry:
    name: str = ""
    title: str = ""
    description: str = ""
    layer: str = "L2"
    entry_type: str = ""
    body: str = ""
    status: str = "active"
    created_at: str = ""
    updated_at: str = ""
    verified_at: str = ""
    valid_until: str = ""
    created_epoch: float = 0.0
    updated_epoch: float = 0.0
    revision: str = ""
    environment_id: str = ""
    aliases: tuple = ()
    keywords: tuple = ()
    updated_by: str = ""

    def resolved_type(self):
        allowed = ALLOWED_LAYER_TYPES.get(self.layer, {"feedback"})
        if self.entry_type in allowed:
            return self.entry_type
        return LAYERS[self.layer][1]

    def markdown(self):
        return engine.format_user_markdown(
            self.name,
            self.title,
            self.description,
            self.resolved_type(),
            self.layer,
            self.status,
            self.created_at or self.updated_at,
            self.updated_at,
            self.body,
            verified_at=self.verified_at,
            valid_until=self.valid_until,
            environment_id=self.environment_id,
            extras=entry_fields.from_entry(self),
        )

    @classmethod
    def from_file(cls, name, raw):
        text = raw.decode("utf-8").replace("\r\n", "\n")
        opening, boundary, body = text.removeprefix("---\n").partition("\n---\n")
        if not text.startswith("---\n") or not boundary:
            raise InvalidEntry("缺少条目头部。")
        fields = {}
        for line in opening.splitlines():
            key, separator, value = line.partition(":")
            if not separator or key in fields:
                raise InvalidEntry("条目头部格式无效。")
            if key in entry_fields.KEYS:
                entry_fields.decode_into(fields, key, value.strip())
            else:
                fields[key] = json.loads(value)
        required = {"name", "title", "description", "type", "layer", "status", "updated_at"}
        allowed_keys = required | {"created_at", "verified_at", "valid_until", "environment_id"}
        if not (required <= fields.keys() <= allowed_keys.union(entry_fields.KEYS)) or any(
                not isinstance(fields[k], str) for k in fields.keys() & allowed_keys):
            raise InvalidEntry("条目头部字段不匹配。")
        if fields["name"] != name or fields["layer"] not in LAYERS or fields["status"] not in STATES:
            raise InvalidEntry("条目名称、层级或状态无效。")
        entry_type = fields.pop("type")
        if entry_type not in ALLOWED_LAYER_TYPES[fields["layer"]]:
            raise InvalidEntry("条目类型与层级不匹配。")
        upd_str = fields["updated_at"]
        cre_str = fields.pop("created_at", "") or upd_str
        verified_str = fields.pop("verified_at", "").strip()
        valid_until_str = fields.pop("valid_until", "").strip()
        if "environment_id" in fields and not environment_scope.valid_id(fields["environment_id"]):
            raise InvalidEntry("条目的环境编号无效。")
        upd_dt, _ = engine.parse_timestamp(upd_str)
        cre_dt, _ = engine.parse_timestamp(cre_str)
        if cre_dt > upd_dt:
            cre_dt = upd_dt
        return cls(
            **fields,
            created_at=cre_str,
            verified_at=verified_str,
            valid_until=valid_until_str,
            created_epoch=cre_dt.timestamp(),
            updated_epoch=upd_dt.timestamp(),
            entry_type=entry_type,
            body=body.removeprefix("\n").removesuffix("\n"),
            revision=sha256(raw).hexdigest(),
        )


def parse_index_markdown(markdown):
    """Add presentation fields to the engine's canonical index rows."""
    return {path: IndexedTopic(**item) for path, item in engine.parse_index_text(markdown).items()}


def validate_common_fields(layer, title, description, body, verified_at=None, valid_until=None,
                           body_limit=MAX_BODY_CHARS):
    if layer not in LAYERS:
        raise InvalidEntry("请选择 L0–L4 中的一层。")
    if not title or len(title) > MAX_TITLE_CHARS or len(title.splitlines()) != 1:
        raise InvalidEntry(f"标题须为单行且长度为 1–{MAX_TITLE_CHARS} 个字符。")
    if "](" in title:
        raise InvalidEntry("标题中不能包含 Markdown 链接分隔符 ']('。")
    if len(description) > MAX_DESC_CHARS or len(description.splitlines()) > 1:
        raise InvalidEntry(f"检索摘要须为单行且不超过 {MAX_DESC_CHARS} 个字符。")
    if not body.strip() or len(body) > body_limit:
        raise InvalidEntry(f"正文不能为空且不超过 {MAX_BODY_CHARS:,} 个字符。")
    try:
        norm_v = "" if verified_at is None else engine.normalize_iso_date(verified_at, "verified_at")
        norm_u = "" if valid_until is None else engine.normalize_iso_date(valid_until, "valid_until")
    except ValueError as exc:
        raise InvalidEntry("核实日期和有效期截止日期须为 YYYY-MM-DD 格式。") from exc
    if norm_v and norm_u and norm_u < norm_v:
        raise InvalidEntry("有效期截止日期不能早于核实日期。")
    try:
        secret_guard.ensure_no_secrets(title, description, body)
    except ValueError as exc:
        raise InvalidEntry(str(exc)) from exc
