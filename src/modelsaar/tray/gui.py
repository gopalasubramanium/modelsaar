"""The thin GUI adapter (WO 5.6): draws what ``health`` decides. Imported only by ``modelsaar-tray``'s ``main``
after it found the ``tray`` extra; nothing else imports this module. Running it on a desktop is **NOT RUN**
(docs/tray.md section 4).

It holds no logic of its own beyond wiring: a background thread polls through ``Poller`` and waits
``Poller.interval`` between polls; the icon's colour, title (the tooltip) and menu follow the result. The menu opens
the admin console and the status page in the browser with the URL only (never a key) and has Quit.

Client setup (WO 5.8): ``setup`` (a ``setup.SetupController``, set by ``main``) drives a "Set up a client app"
submenu. A preview is shown in a stdlib ``tkinter`` dialog built from ``SetupController.dialog()``: Cancel has
focus and is the default, so Return, Escape and closing the window all cancel; only a click on Apply confirms.
"""

from __future__ import annotations

import threading
import webbrowser

import pystray  # the `tray` extra
from PIL import Image, ImageDraw  # the `tray` extra

from .feed import FeedView
from .health import AUTH_FAILURE, CHECKING, DEGRADED, DOWN, HEALTHY, Poller, menu_actions
from .setup import Dialog, SetupController, SetupError, undo_enabled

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
        self.setup: SetupController | None = None  # set by main (WO 5.8)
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
            pystray.MenuItem("Set up a client app", pystray.Menu(
                lambda: tuple(pystray.MenuItem(c, self._setup(c)) for c in CLIENT_ORDER)
            ), enabled=lambda _item: self.setup is not None),
            pystray.MenuItem("Undo the last setup", self._undo,
                             enabled=lambda _item: undo_enabled(self.setup)),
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

    def _setup(self, client: str):  # type: ignore[no-untyped-def]
        def run(_icon, _item) -> None:  # type: ignore[no-untyped-def]
            setup = self.setup
            if setup is None:
                return
            try:
                setup.pick(client)
                preview = setup.preview()
                if ask(setup.dialog()) == "Apply":
                    done = setup.confirm(preview.token)
                    self.icon.notify(f"{client}: applied to {done.path}" + (f" (backup {done.backup})" if done.backup else " (new file)"))
                else:
                    setup.cancel()
            except SetupError as e:  # already masked
                self.icon.notify(f"{client}: {e}")
            self.icon.update_menu()
        return run

    def _undo(self, _icon=None, _item=None) -> None:  # type: ignore[no-untyped-def]
        if self.setup is None:
            return
        try:
            self.icon.notify(self.setup.undo())
        except SetupError as e:
            self.icon.notify(str(e))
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


CLIENT_ORDER = ("openclaw", "opencode", "opencode-v2", "hermes", "claude-code", "open-webui", "cursor", "cline")


def ask(dialog: Dialog) -> str:
    """Show ``dialog`` and return the button pressed. Cancel (``dialog.default``) has focus; Return activates the
    focused button and Escape or closing the window answers the default. The text can be selected with the mouse
    and copied; when ``dialog.copy_text`` is set, a "Copy" control (never the default, never closing the dialog)
    puts it on the clipboard. Stdlib ``tkinter``, imported here only."""
    import tkinter as tk
    from tkinter import scrolledtext

    answer = {"value": dialog.default}
    root = tk.Tk()
    root.title(dialog.title)
    text = scrolledtext.ScrolledText(root, width=100, height=30, wrap="none")
    text.insert("1.0", dialog.body)
    # Read-only but still selectable and copyable: edits are refused, selection and the copy shortcuts pass.
    text.bind("<Key>", lambda e: None if (e.state & 0x4 or e.state & 0x8) and e.keysym.lower() in ("c", "a") else "break")
    text.pack(fill="both", expand=True)
    row = tk.Frame(root)
    row.pack(fill="x")
    buttons = {}
    for name in dialog.buttons:
        def press(name: str = name) -> None:
            answer["value"] = name
            root.destroy()
        b = tk.Button(row, text=name, command=press, default="active" if name == dialog.default else "normal")
        b.bind("<Return>", lambda _e, press=press: press())
        b.pack(side="right")
        buttons[name] = b
    if dialog.copy_text is not None:
        def copy() -> None:
            root.clipboard_clear()
            root.clipboard_append(dialog.copy_text or "")
        tk.Button(row, text="Copy", command=copy).pack(side="left")
    root.bind("<Escape>", lambda _e: root.destroy())
    root.protocol("WM_DELETE_WINDOW", root.destroy)
    buttons[dialog.default].focus_set()
    root.mainloop()
    return answer["value"]
