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
