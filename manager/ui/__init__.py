"""Allow both the manager and direct imports of ui.* to resolve the local services."""

from pathlib import Path
import sys

APP = Path(__file__).resolve().parent.parent
ROOT_DIR = APP.parent
if str(ROOT_DIR / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT_DIR / "scripts"))
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))
