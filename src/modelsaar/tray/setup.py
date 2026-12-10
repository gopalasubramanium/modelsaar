"""One-click client app setup: the headless model layer (WO 5.8; docs/tray.md section 8).

States: ``pick → preview → (confirm | cancel) → applied → (undo)``. No GUI library and no network library is
imported here; the GUI adapter only shows a ``Preview`` and calls ``confirm`` or ``cancel``.

* **Preview** gives the target app, the resolved file path, whether the file exists and a unified diff of the
  proposed change (or, for an instructions-only target, the copy-ready instructions). Every line passes
  ``clientconfig.redact`` (the ModelSaar key) and then ``security.redact`` (other key-like strings). It carries a
  token: a random nonce and the SHA-256 of the file's bytes (or ``absent``).
* **Confirm** is the only way to write, and only with the current preview's token. A stale token, or a file whose
  bytes changed since the preview, aborts; a new preview is needed. The write is ``clientconfig.apply_patch(...,
  dry_run=False)``: mode kept (a new file at 0600), a unique ``.bak-<stamp>[-n]`` backup, an atomic replace.
* **Undo** puts back the bytes that were there at confirm, with their mode, or removes the file apply created. It
  refuses if the file changed after apply. The backup file is left in place. Undo stays available for the most
  recent successful apply while another target is picked, previewed or cancelled: only another successful apply
  replaces it, and only an undo consumes it (``can_undo``, ``undo_enabled``).

The full key never appears in a preview, a result, an error or this module's ``repr``s, and nothing is logged.
"""

from __future__ import annotations

import difflib
import hashlib
import os
import secrets
import stat
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .. import clientconfig as cc
from ..security import redact as redact_secrets

PICK, PREVIEW, CANCELLED, APPLIED, UNDONE = "pick", "preview", "cancelled", "applied", "undone"
ABSENT = "absent"
# Targets whose file `apply_patch` can patch; the others are configured in the app's UI or environment.
FILE_TARGETS = tuple(c for c in cc.CLIENTS if c in ("openclaw", "opencode", "opencode-v2", "hermes", "claude-code"))
INSTRUCTION_TARGETS = tuple(c for c in cc.CLIENTS if c not in FILE_TARGETS)


class SetupError(Exception):
    """A step that cannot run: the message is already masked."""


class StalePreview(SetupError):
    """The token is not the current preview's, or the file changed since the preview: preview again."""


@dataclass(frozen=True)
class Preview:
    client: str
    path: str | None  # None for an instructions-only target
    exists: bool
    diff: str  # masked unified diff; empty for an instructions-only target or when nothing would change
    instructions: str  # masked copy-ready instructions (clientconfig.render)
    can_apply: bool
    token: str = field(repr=False)


@dataclass(frozen=True)
class Applied:
    client: str
    path: str
    backup: str | None  # None when apply created the file
    created: bool
    mode: int


@dataclass(frozen=True)
class Dialog:
    """What the GUI shows for a preview. ``default`` is the button that has focus and answers Return/Escape."""

    title: str
    body: str
    buttons: tuple[str, ...]
    default: str = "Cancel"
    # Text a "Copy" control puts on the clipboard (the copy-ready instructions). It is not a button in ``buttons``:
    # it never closes the dialog, applies nothing and is never the default.
    copy_text: str | None = None


def undo_enabled(setup: SetupController | None) -> bool:
    """Whether the GUI's "Undo the last setup" item is enabled."""
    return setup is not None and setup.can_undo


def _digest(data: bytes | None) -> str:
    return ABSENT if data is None else hashlib.sha256(data).hexdigest()


def _read(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _text(data: bytes | None) -> str:
    """The file as ``apply_patch`` reads it (``read_text``: UTF-8, universal newlines)."""
    if data is None:
        return ""
    return data.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")


class SetupController:
    def __init__(self, target_for: Callable[[str], cc.ClientTarget]) -> None:
        """``target_for(client)`` builds the ``ClientTarget`` for one app (it reads the API key file only for
        ``claude-code``); it is called at preview and again at confirm, never logged."""
        self._target_for = target_for
        self.state = PICK
        self.client: str | None = None
        self.preview_: Preview | None = None
        self._expected: str | None = None  # file digest at preview
        self._path: Path | None = None
        self._original: bytes | None = None  # bytes at confirm, for undo
        self._original_mode: int | None = None
        self._written: str | None = None  # digest of the bytes apply wrote
        self.applied: Applied | None = None

    @property
    def can_undo(self) -> bool:
        """An undo is pending for the most recent successful apply, whatever the flow is doing now."""
        return self.applied is not None and self._written is not None

    def __repr__(self) -> str:
        return f"SetupController(state={self.state!r}, client={self.client!r})"

    # -- masking ------------------------------------------------------------------------------------- #
    @staticmethod
    def _mask(text: str, t: cc.ClientTarget) -> str:
        return redact_secrets(cc.redact(text, t))

    def _fail(self, message: str, t: cc.ClientTarget | None, kind: type[SetupError] = SetupError) -> SetupError:
        return kind(self._mask(message, t) if t is not None else redact_secrets(message))

    # -- steps ---------------------------------------------------------------------------------------- #
    def pick(self, client: str) -> None:
        if client not in cc.CLIENTS:
            raise SetupError(f"unknown client; choose one of {', '.join(cc.CLIENTS)}")
        self.state, self.client, self.preview_, self._expected = PICK, client, None, None

    def preview(self, path: Path | str | None = None) -> Preview:
        if self.client is None:
            raise SetupError("pick a client app first")
        client = self.client
        t = self._target_for(client)
        instructions = self._mask(cc.render(client, t), t)
        if client not in FILE_TARGETS:
            p = Preview(client, None, False, "", instructions, False, "none:" + secrets.token_hex(16))
            self.state, self.preview_, self._path, self._expected = PREVIEW, p, None, None
            return p
        target = Path(os.path.abspath(Path(path) if path is not None else cc.default_path(client)))  # type: ignore[arg-type]
        before = _read(target)
        try:
            res = cc.apply_patch(client, t, target, dry_run=True)
        except (ValueError, UnicodeDecodeError) as e:
            raise self._fail(f"cannot prepare {target}: {e}", t) from None
        if _read(target) != before:
            raise self._fail(f"{target} changed while the preview was prepared; preview again", t, StalePreview)
        diff = "".join(difflib.unified_diff(
            _text(before).splitlines(keepends=True), res["after"].splitlines(keepends=True),
            fromfile=str(target) if before is not None else "/dev/null", tofile=f"{target} (proposed)",
        ))
        diff = "".join(self._mask(line, t) for line in diff.splitlines(keepends=True))
        digest = _digest(before)
        p = Preview(client, str(target), before is not None, diff, instructions, bool(res["changed"]),
                    f"{secrets.token_hex(16)}:{digest}")
        self.state, self.preview_, self._path, self._expected = PREVIEW, p, target, digest
        return p

    def dialog(self) -> Dialog:
        """The preview as the GUI shows it: Cancel always present and focused; Apply only when it can apply."""
        p = self.preview_
        if p is None or self.state != PREVIEW:
            raise SetupError("no preview to show")
        if not p.can_apply:
            if p.path is None:
                return Dialog(f"Set up {p.client}", p.instructions, ("Cancel",), copy_text=p.instructions)
            return Dialog(f"Set up {p.client}", f"{p.path} is already up to date; nothing to apply.", ("Cancel",))
        head = f"{'Patch' if p.exists else 'Create'} {p.path}\n\n"
        return Dialog(f"Set up {p.client}", head + p.diff, ("Cancel", "Apply"))

    def cancel(self) -> None:
        """Back out of a preview: nothing is written."""
        if self.state == PREVIEW:
            self.state, self.preview_, self._expected = CANCELLED, None, None

    def confirm(self, token: str) -> Applied:
        p = self.preview_
        if self.state != PREVIEW or p is None or not secrets.compare_digest(str(token), p.token):
            raise StalePreview("this preview is no longer current; preview again")
        if not p.can_apply or self._path is None or self.client is None:
            raise SetupError(f"{p.client} is set up by following the instructions; nothing is written")
        client, path = self.client, self._path
        # One use per token: whatever happens next, a new preview is needed for another attempt.
        self.state, self.preview_ = PICK, None
        t = self._target_for(client)
        original = _read(path)
        if _digest(original) != self._expected:
            raise self._fail(f"{path} changed since the preview; preview again", t, StalePreview)
        mode = stat.S_IMODE(path.stat().st_mode) if original is not None else None
        try:
            res = cc.apply_patch(client, t, path, dry_run=False)
        except (ValueError, OSError) as e:
            raise self._fail(f"cannot apply to {path} ({type(e).__name__}): {e}", t) from None
        if not res["applied"]:
            raise self._fail(f"{path} needed no change", t)
        self._original, self._original_mode = original, mode
        self._written = _digest(_read(path))
        self.applied = Applied(client, str(path), res["backup"], original is None, int(res["mode"]))
        self.state = APPLIED
        return self.applied

    def undo(self) -> str:
        """Put the file back as it was at confirm. Returns a masked one-line summary."""
        a = self.applied
        if not self.can_undo or a is None:
            raise SetupError("nothing to undo")
        path = Path(a.path)
        if _digest(_read(path)) != self._written:
            raise SetupError(f"{path} changed after setup; not undone (the backup is {a.backup or 'not needed: the file was new'})")
        if self._original is None:
            path.unlink()
            message = f"removed {path}, which setup had created"
        else:
            tmp = path.with_name(path.name + f".undo-{secrets.token_hex(4)}")
            mode = self._original_mode if self._original_mode is not None else 0o600
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
            try:
                with os.fdopen(fd, "wb") as f:
                    f.write(self._original)
                    f.flush()
                    os.fsync(f.fileno())
                os.chmod(tmp, mode)
                os.replace(tmp, path)
            except BaseException:
                tmp.unlink(missing_ok=True)
                raise
            message = f"restored {path} as it was before setup (backup kept: {a.backup})"
        # Consumed. A pick or preview in progress for another target is left as it is; a preview of this same
        # file is now stale (its bytes changed), so its confirm aborts.
        self.applied, self._original, self._original_mode, self._written = None, None, None, None
        if self.state == APPLIED:
            self.state = UNDONE
        return redact_secrets(message)
