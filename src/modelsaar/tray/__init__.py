"""The optional tray companion (``modelsaar-tray``; extra ``tray``). Design: ``docs/tray.md``.

WO 5.6 implements feature (a), gateway health, in two layers:

* ``health``: the pure model layer (poll state machine with backoff, health mapping, tooltip, menu enablement);
* ``gui``: the thin adapter over pystray, imported only by ``main`` below after the extra was found.

``transport`` is the only network path: ``GET /admin/status`` on the loopback gateway. The decision feed (WO 5.7)
and app setup (WO 5.8) are not implemented yet.

The core never imports this package (``tests/test_core_isolation.py``), and importing it imports nothing else:
every submodule is imported inside ``main``.
"""

from __future__ import annotations

import argparse
import importlib.util
import sys
from pathlib import Path
from typing import NoReturn

EXTRA_PACKAGES = ("pystray", "PIL")
INSTALL_REMEDY = "the tray companion needs the optional extra: pip install 'modelsaar[tray]'"
EXTRA_BROKEN = "the optional extra `tray` is installed but its GUI library could not be loaded"


def missing_extra() -> list[str]:
    """The extra's packages that are not installed. Looks them up without importing them."""
    return [name for name in EXTRA_PACKAGES if importlib.util.find_spec(name) is None]


def _fail(message: str) -> NoReturn:
    print(f"modelsaar-tray: {message}", file=sys.stderr)
    sys.exit(2)


def client_target(cfg, base: str, client: str):  # type: ignore[no-untyped-def]
    """The ``ClientTarget`` for one app (WO 5.8), as ``modelsaar client-config`` builds it, with the ``auto`` alias.
    Only ``claude-code`` reads the API key (it is written into that app's settings file and masked everywhere
    else); ``cursor`` and ``cline`` get the key file's path only."""
    from ..clientconfig import ClientTarget
    from ..config import read_keys

    t = ClientTarget(gateway_url=base)
    key_file = cfg.resolve(cfg.server.api_keys_file)
    if client == "claude-code":
        try:
            keys = read_keys(key_file)
        except OSError as e:
            from .setup import SetupError

            raise SetupError(f"cannot read the API key file ({type(e).__name__}); check server.api_keys_file") from None
        t.api_key, t.api_key_file = (keys[0] if keys else None), str(key_file)
    elif client in ("cursor", "cline"):
        t.api_key_file = str(key_file)
    return t


def main(argv: list[str] | None = None) -> NoReturn:
    missing = missing_extra()
    if missing:
        _fail(f"{INSTALL_REMEDY} (missing: {', '.join(missing)})")
    parser = argparse.ArgumentParser(prog="modelsaar-tray", description="ModelSaar tray companion: gateway health.")
    parser.add_argument("--config", help="path to config.yaml (default: $MODELSAAR_CONFIG or ~/.modelsaar/config.yaml)")
    args = parser.parse_args(argv)

    from ..config import default_config_path, load_config, read_keys
    from ..localaddr import local_url
    from .health import Poller
    from .setup import SetupController
    from .transport import LoopbackTransport, NotLoopback, loopback_base

    path = Path(args.config) if args.config else default_config_path()
    try:
        cfg = load_config(path)
    except FileNotFoundError:
        _fail(f"config not found at {path}; run `modelsaar init` first (or pass --config)")
    except Exception as e:  # the type only: a validation message can quote the file's values
        _fail(f"invalid config {path} ({type(e).__name__}); run `modelsaar config validate`")
    try:
        base = loopback_base(local_url(cfg))
    except NotLoopback as e:
        _fail(str(e))

    try:
        # Only the configured admin key file is read. On an error only the exception's type is shown: its message
        # can quote the path or the file, and nothing of the file may reach the output.
        keys = read_keys(cfg.resolve(cfg.server.admin_key_file))
    except OSError as e:
        _fail(f"cannot read the admin key file ({type(e).__name__}); check server.admin_key_file and its permissions")

    try:
        from . import gui
    except Exception as e:
        _fail(f"{EXTRA_BROKEN} ({type(e).__name__}); reinstall with: pip install --force-reinstall 'modelsaar[tray]'")

    poller = Poller(LoopbackTransport(base, keys[0]) if keys else None)
    app = gui.TrayApp(poller, base)
    app.setup = SetupController(lambda client: client_target(cfg, base, client))
    app.run()
    sys.exit(0)
