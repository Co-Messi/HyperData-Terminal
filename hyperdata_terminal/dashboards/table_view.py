"""A table you can move through: cursor, sorting, coin filter, scrolling.

Subclasses say where rows come from and what the columns are. The cursor
follows the selected ROW, not the line number, so it stays on the same
position while live data reorders the table under it.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from rich import box
from rich.console import Group, RenderableType
from rich.table import Table
from rich.text import Text

SELECTED_STYLE = "bold on grey27"


@dataclass(frozen=True)
class Column:
    title: str
    cell: Callable[[Any], Text]
    width: int
    justify: str = "right"
    min_terminal: int = 0      # hidden on terminals narrower than this


@dataclass(frozen=True)
class Sort:
    label: str
    key: Callable[[Any], Any]
    descending: bool = True


def filter_coin(rows: list, coin: str) -> list:
    """Rows of one coin: the exact name if any row has it, else by prefix."""
    if not coin:
        return rows
    coin = coin.upper()
    return ([r for r in rows if r.symbol.upper() == coin]
            or [r for r in rows if r.symbol.upper().startswith(coin)])


class TableView:
    columns: tuple[Column, ...] = ()
    sorts: tuple[Sort, ...] = ()
    empty = "Nothing to show yet."
    enter_hint = ""
    filters_by_coin, charts_one_coin = True, False

    def __init__(self, app) -> None:
        self.app = app
        self.hub = app.hub
        self.sort_index = 0
        self._selected_id: Any = None      # None = follow the top row
        self._selected_index = 0
        self._offset = 0
        self._page = 10
        self._shown: list = []             # rows as last drawn
        self._shown_for: tuple | None = None   # (coin, sort) they were built for

    # ── For subclasses ───────────────────────────────────────────

    def rows(self) -> list:
        raise NotImplementedError

    def row_id(self, row) -> Any:
        raise NotImplementedError

    def summary(self, rows: list, width: int) -> Text | None:
        return None

    def open(self, row) -> None:
        """Enter was pressed on `row`."""

    # ── Keys ─────────────────────────────────────────────────────

    @property
    def hints(self) -> str:
        parts = ["↑↓ move"]
        if self.enter_hint:
            parts.append(f"enter {self.enter_hint}")
        if len(self.sorts) > 1:
            parts.append(f"s sort: {self.sorts[self.sort_index].label}")
        return "  ".join(parts)

    def handle(self, key: str) -> bool:
        # Keys can arrive faster than redraws ("2" then "down" at once): act on
        # the rows this view and filter will show, not on what was there before.
        if self._shown_for != (self.app.coin, self.sort_index):
            self._update_rows()
        step = {"up": -1, "k": -1, "down": 1, "j": 1, "pageup": -self._page, "pagedown": self._page,
                "home": -len(self._shown), "g": -len(self._shown), "end": len(self._shown), "G": len(self._shown)}
        if key in step:
            self._move(step[key])
        elif key == "enter" and self._shown:
            self.open(self._shown[self._selected_index])
        elif key == "s" and self.sorts:
            self.sort_index = (self.sort_index + 1) % len(self.sorts)
            self.reset_cursor()
        else:
            return False
        return True

    def reset_cursor(self) -> None:
        self._selected_id = None
        self._selected_index = self._offset = 0

    def _move(self, delta: int) -> None:
        if not self._shown:
            return
        i = max(0, min(len(self._shown) - 1, self._selected_index + delta))
        self._selected_index = i
        self._selected_id = self.row_id(self._shown[i]) if i else None

    # ── Drawing ──────────────────────────────────────────────────

    def _update_rows(self) -> None:
        rows = filter_coin(self.rows(), self.app.coin)
        if self.sorts:
            sort = self.sorts[self.sort_index]
            rows = sorted(rows, key=sort.key, reverse=sort.descending)
        self._shown = rows
        self._shown_for = (self.app.coin, self.sort_index)
        if self._selected_id is None:
            self._selected_index = 0
            return
        for i, row in enumerate(rows):
            if self.row_id(row) == self._selected_id:
                self._selected_index = i
                return
        # The row is gone (closed position): stay where it was.
        self._selected_index = max(0, min(self._selected_index, len(rows) - 1))
        self._selected_id = self.row_id(rows[self._selected_index]) if rows and self._selected_index else None

    def render(self, width: int, height: int) -> RenderableType:
        self._update_rows()
        rows = self._shown
        summary = self.summary(rows, width)
        if summary is not None:
            summary.no_wrap, summary.overflow = True, "ellipsis"
        summary_lines = summary.plain.count("\n") + 1 if summary is not None else 0
        # Table header and its rule, plus the "12-34 of 900" line.
        self._page = page = max(1, height - summary_lines - 3)
        if not rows:
            coin = self.app.coin
            note = Text(f"  No {coin.upper()} here right now. Esc clears the filter." if coin else f"  {self.empty}",
                        style="yellow")
            return Group(summary, Text(""), note) if summary is not None else Group(Text(""), note)

        self._offset = max(self._selected_index - page + 1, min(self._offset, self._selected_index))
        self._offset = max(0, min(self._offset, len(rows) - page))

        table = Table(box=box.SIMPLE_HEAD, show_edge=False, expand=True, padding=(0, 1, 0, 0),
                      header_style="bold bright_white", border_style="grey42")
        table.add_column("", width=1)
        columns = [c for c in self.columns if width >= c.min_terminal]
        for c in columns:
            table.add_column(c.title, justify=c.justify, min_width=c.width, no_wrap=True)
        for i, row in enumerate(rows[self._offset:self._offset + page], self._offset):
            selected = i == self._selected_index
            table.add_row(Text("▸" if selected else ""), *(c.cell(row) for c in columns),
                          style=SELECTED_STYLE if selected else "")
        last = min(len(rows), self._offset + page)
        position = Text(f"  {self._offset + 1}-{last} of {len(rows):,}", style="dim")
        return Group(*([summary] if summary is not None else []), table, position)
