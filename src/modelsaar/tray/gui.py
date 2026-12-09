"""The thin GUI adapter (WO 5.6): draws what ``health`` decides. Imported only by ``modelsaar-tray``'s ``main``
after it found the ``tray`` extra; nothing else imports this module. Running it on a desktop is **NOT RUN**
(docs/tray.md section 4).

It holds no logic of its own beyond wiring: a background thread polls through ``Poller`` and waits
``Poller.interval`` between polls; the icon's colour, title (the tooltip) and menu follow the result. The menu opens
the admin console and the status page in the browser with the URL only (never a key) and has Quit.
"""

from __future__ import annotations

import threading
import webbrowser

import pystray  # the `tray` extra
from PIL import Image, ImageDraw  # the `tray` extra

from .feed import FeedView
from .health import AUTH_FAILURE, CHECKING, DEGRADED, DOWN, HEALTHY, Poller, menu_actions

COLOURS = {
    CHECKING: (128, 128, 128),
    HEALTHY: (46, 160, 67),
    DEGRADED: (219, 154, 4),
    DOWN: (207, 34, 46),
    AUTH_FAILURE: (130, 80, 223),
}
CONSOLE_PATH = "/admin/ui"
STATUS_PAGE_PATH = "/admin/ui/classic"


def icon_image(state: str, size: int = 64) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ImageDraw.Draw(img).ellipse((4, 4, size - 4, size - 4), fill=COLOURS.get(state, COLOURS[CHECKING]))
    return img


class TrayApp:
    def __init__(self, poller: Poller, base_url: str, gateway_is_loopback: bool = True) -> None:
        self.poller = poller
        # The decision feed (WO 5.7) uses the same loopback transport, polled only while the gateway answers.
        self.feed = FeedView(poller.transport)
        self.base_url = base_url
        self.loopback = gateway_is_loopback
        self._stop = threading.Event()
        health = poller.health
        self.icon = pystray.Icon("modelsaar", icon_image(health.state), health.tooltip(), menu=self._menu())

    def _enabled(self, action: str):  # type: ignore[no-untyped-def]
        return lambda _item: menu_actions(self.poller.health, self.loopback)[action]

    def _menu(self) -> pystray.Menu:
        return pystray.Menu(
            pystray.MenuItem(lambda _item: self.poller.health.tooltip(), None, enabled=False),
            pystray.MenuItem("Why these models answered", pystray.Menu(
                lambda: tuple(pystray.MenuItem(line, None, enabled=False) for line in self.feed.render())
            )),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Open admin console", self._open(CONSOLE_PATH), enabled=self._enabled("open_console")),
            pystray.MenuItem("Open status page", self._open(STATUS_PAGE_PATH), enabled=self._enabled("open_status")),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit", self.quit, enabled=self._enabled("quit")),
        )

    def _open(self, path: str):  # type: ignore[no-untyped-def]
        return lambda _icon, _item: webbrowser.open(self.base_url + path)

    def refresh(self) -> None:
        health = self.poller.poll()
        if health.state in (HEALTHY, DEGRADED):
            self.feed.poll()
        self.icon.icon = icon_image(health.state)
        self.icon.title = health.tooltip()
        self.icon.update_menu()

    def _loop(self, icon: pystray.Icon) -> None:
        icon.visible = True
        while not self._stop.is_set():
            self.refresh()
            self._stop.wait(self.poller.interval)

    def quit(self, _icon=None, _item=None) -> None:  # type: ignore[no-untyped-def]
        self._stop.set()
        self.icon.stop()

    def run(self) -> None:
        self.icon.run(setup=self._loop)
