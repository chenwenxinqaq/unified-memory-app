"""Shared UI constants, navigation icons, and path bootstrapping."""

from pathlib import Path
import sys

APP = Path(__file__).resolve().parent.parent
ROOT_DIR = APP.parent
if str(ROOT_DIR / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT_DIR / "scripts"))
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))

from memory_entries import (  # noqa: E402
    LAYERS,
    MAX_BODY_CHARS,
    MAX_DESC_CHARS,
    MAX_TITLE_CHARS,
    STATES,
    Entry,
)

LAYER_SHORT = {
    "L0": "约束",
    "L1": "方法",
    "L2": "偏好",
    "L3": "项目",
    "L4": "归档",
}
SKILL_CATS = {
    "infra": ("核心/基建", "L3", "记忆维护与技能管理"),
    "general": ("通用辅助", "L2", "使用者安装的通用技能"),
}
CUR_ATTR = ' aria-current="page"'

_EMPTY_ENTRY = Entry()

NAV_ICONS = {
    "vault": '<rect x="5" y="10" width="14" height="11" rx="2"/><path d="M8 10V7a4 4 0 018 0v3"/>',
    "library": '<path d="M5 4h11a3 3 0 013 3v13H8a3 3 0 01-3-3z"/><path d="M5 17a3 3 0 013-3h11"/>',
    "activity": '<path d="M3 12h4l3-8 4 16 3-8h4"/>',
    "sessions": '<path d="M10 18H8l-5 3V6a3 3 0 0 1 3-3h12a3 3 0 0 1 3 3v4M7 8h8M7 12h3"/><circle cx="16" cy="15" r="4"/><path d="m19 18 3 3"/>',
    "quotas": '<path d="M4 19h16"/><path d="M7 15v-4"/><path d="M12 15V6"/><path d="M17 15v-7"/>',
    "skills": '<path d="M12 3l2 6 6 2-6 2-2 6-2-6-6-2 6-2z"/>',
    "upkeep": '<path d="M9 11l3 3L22 4"/><path d="M21 12v7a2 2 0 01-2 2H5a2 2 0 01-2-2V5a2 2 0 012-2h11"/>',
    "l0_review": '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><path d="M12 8v4M12 16h.01"/>',
    "clients": '<path d="M9 2v5M15 2v5M6 7h12v4a6 6 0 01-12 0zM12 17v5"/>',
    "sync": '<path d="M4 8h13l-3-3M20 16H7l3 3"/>',
}
