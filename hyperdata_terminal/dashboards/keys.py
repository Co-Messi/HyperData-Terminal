"""Single key presses from the terminal, without blocking the event loop.

Standard library only. Keys arrive as names ("up", "enter", "esc", "ctrl+u")
or as the typed character. When stdin is not a terminal (piped, CI) nothing is
read and the dashboards simply refresh.
"""
from __future__ import annotations

import asyncio
import os
import re
import signal
import sys

# What a terminal sends after ESC for the keys the dashboards use. Arrows come
# as "[A" or, in application mode, "OA".
_SEQUENCES = {
    "[A": "up", "OA": "up", "[B": "down", "OB": "down", "[C": "right", "OC": "right", "[D": "left", "OD": "left",
    "[H": "home", "OH": "home", "[1~": "home", "[7~": "home", "[F": "end", "OF": "end", "[4~": "end", "[8~": "end",
    "[5~": "pageup", "[6~": "pagedown", "[Z": "shift+tab",
}
_CONTROL = {"\r": "enter", "\n": "enter", "\t": "tab", "\x7f": "backspace", "\x08": "backspace", "\x15": "ctrl+u"}
_ESCAPE = re.compile(r"\x1b(\[[0-9;?]*[ -/]*[@-~]|O[@-~])")
_PARTIAL = re.compile(r"\x1b(\[[0-9;?]*[ -/]*|O)?\Z")

# A lone ESC byte is either the Escape key or the start of a sequence whose
# rest has not arrived yet. Wait this long before calling it the key.
ESCAPE_WAIT_SECONDS = 0.05


def decode(text: str) -> tuple[list[str], str]:
    """Split raw terminal input into key names and an unfinished remainder."""
    keys: list[str] = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "\x1b":
            m = _ESCAPE.match(text, i)
            if m:
                name = _SEQUENCES.get(m[1])
                if name:
                    keys.append(name)
                i = m.end()
                continue
            if _PARTIAL.match(text, i):
                return keys, text[i:]
            keys.append("esc")
        elif ch in _CONTROL:
            keys.append(_CONTROL[ch])
        elif ch.isprintable():
            keys.append(ch)
        i += 1
    return keys, ""


class KeyReader:
    """``with KeyReader() as keys: await keys.wait(1.0)``

    The terminal settings are restored on exit, including after an exception.
    """

    def __init__(self) -> None:
        self._ready = asyncio.Event()
        self._keys: list[str] = []
        self._pending = ""
        self._flush: asyncio.TimerHandle | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._fd: int | None = None
        self._saved = None
        self._poll: asyncio.Task | None = None
        self._handles_resume = False

    @property
    def interactive(self) -> bool:
        return self._fd is not None or self._poll is not None

    def __enter__(self) -> KeyReader:
        self._loop = asyncio.get_running_loop()
        try:
            if not sys.stdin.isatty():
                return self
        except (AttributeError, ValueError):   # closed or replaced stdin
            return self
        if os.name == "nt":
            self._poll = self._loop.create_task(self._poll_windows(), name="keys")
            return self

        import termios
        import tty

        fd = sys.stdin.fileno()
        saved = termios.tcgetattr(fd)
        # cbreak, not raw: Ctrl+C must keep sending SIGINT.
        tty.setcbreak(fd)
        self._fd, self._saved = fd, saved
        try:
            self._loop.add_reader(fd, self._on_readable)
        except OSError:
            # macOS cannot poll /dev/tty (`hyperdata < /dev/tty`): run without
            # keys, Ctrl+C still works.
            self._restore()
            return self
        except BaseException:
            self._restore()
            raise
        try:
            # After Ctrl+Z and `fg` the shell has put the terminal back in line
            # mode, where keys only arrive after Enter.
            self._loop.add_signal_handler(signal.SIGCONT, tty.setcbreak, fd)
            self._handles_resume = True
        except (RuntimeError, ValueError):   # not the main thread
            pass
        return self

    def __exit__(self, *exc) -> None:
        if self._flush:
            self._flush.cancel()
        if self._poll:
            self._poll.cancel()
        if self._handles_resume:
            self._loop.remove_signal_handler(signal.SIGCONT)
        if self._fd is not None:
            self._loop.remove_reader(self._fd)
            self._restore()

    def _restore(self) -> None:
        import termios

        termios.tcsetattr(self._fd, termios.TCSADRAIN, self._saved)
        self._fd = None

    async def wait(self, timeout: float) -> list[str]:
        """Every key pressed since the last call, or [] after `timeout`."""
        if not self._keys:
            try:
                await asyncio.wait_for(self._ready.wait(), timeout)
            except TimeoutError:
                return []
        keys, self._keys = self._keys, []
        self._ready.clear()
        return keys

    # ── Input ────────────────────────────────────────────────────

    def feed(self, text: str) -> None:
        if self._flush:
            self._flush.cancel()
            self._flush = None
        keys, self._pending = decode(self._pending + text)
        self._push(keys)
        if self._pending:
            self._flush = self._loop.call_later(ESCAPE_WAIT_SECONDS, self._flush_escape)

    def _flush_escape(self) -> None:
        self._flush = None
        self._pending = ""
        self._push(["esc"])

    def _push(self, keys: list[str]) -> None:
        if keys:
            self._keys.extend(keys)
            self._ready.set()

    def _on_readable(self) -> None:
        try:
            data = os.read(self._fd, 1024)
        except OSError:
            data = b""
        if not data:       # terminal went away: stop polling a dead descriptor
            self._loop.remove_reader(self._fd)
            return
        self.feed(data.decode(errors="ignore"))

    async def _poll_windows(self) -> None:
        import msvcrt

        names = {"H": "up", "P": "down", "M": "right", "K": "left", "G": "home", "O": "end",
                 "I": "pageup", "Q": "pagedown"}
        while True:
            while msvcrt.kbhit():
                ch = msvcrt.getwch()
                # Prefix of an arrow key, unless nothing follows: "\xe0" is also
                # the letter à, and reading again would block until the next key.
                if ch in ("\x00", "\xe0") and msvcrt.kbhit():
                    name = names.get(msvcrt.getwch())
                    self._push([name] if name else [])
                elif ch == "\x1b":
                    self._push(["esc"])
                else:
                    self._push(decode(ch)[0])
            await asyncio.sleep(0.03)
