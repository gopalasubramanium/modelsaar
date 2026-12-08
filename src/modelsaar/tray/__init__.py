"""The optional tray companion (``modelsaar-tray``; extra ``tray``). Design: ``docs/tray.md``.

WO 5.5 adds only this entry point. Gateway health lands in WO 5.6, the decision feed in WO 5.7 and app setup in
WO 5.8. The core never imports this package (``tests/test_core_isolation.py``), and this module imports no GUI
library: it only looks whether the extra is installed.
"""

from __future__ import annotations

import importlib.util
import sys
from typing import NoReturn

EXTRA_PACKAGES = ("pystray", "PIL")
INSTALL_REMEDY = "the tray companion needs the optional extra: pip install 'modelsaar[tray]'"
NOT_IMPLEMENTED = "the tray companion is designed (docs/tray.md) but not implemented yet; gateway health arrives in WO 5.6"


def missing_extra() -> list[str]:
    """The extra's packages that are not installed. Looks them up without importing them."""
    return [name for name in EXTRA_PACKAGES if importlib.util.find_spec(name) is None]


def main(argv: list[str] | None = None) -> NoReturn:
    missing = missing_extra()
    if missing:
        print(f"modelsaar-tray: {INSTALL_REMEDY} (missing: {', '.join(missing)})", file=sys.stderr)
        sys.exit(2)
    print(f"modelsaar-tray: {NOT_IMPLEMENTED}", file=sys.stderr)
    sys.exit(2)
