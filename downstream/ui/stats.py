"""Tools > Statistics: how much was downloaded (today, this week, this month, since the start), a chart of
the last 30 days, and a summary of the download list.

The chart is one series, so it has no legend: its title says what it shows. Bars in the theme's accent,
4 px rounded at the top and square on the baseline, a 2 px gap between them; hairline gridlines at round
sizes; the tallest day labelled; any day's figures on hover; and the same figures as a table, for reading
or for screen readers.
"""

from __future__ import annotations

import datetime as _dt
import math
import tkinter as tk
import urllib.parse
from tkinter import ttk
from typing import TYPE_CHECKING

from .. import winapi
from ..engine.task import Status
from ..util import human_size, human_speed
from .widgets import Dialog, make_button

if TYPE_CHECKING:
    from .main_window import App

DAYS = 30
_UNITS = (("B", 1), ("KB", 1024), ("MB", 1024 ** 2), ("GB", 1024 ** 3), ("TB", 1024 ** 4))
_STEPS = (1, 2, 2.5, 5, 10, 20, 25, 50, 100, 200, 250, 500)


def nice_scale(top: int, ticks: int = 3) -> tuple[float, str, int, list[float]]:
    """Round gridline values for a chart whose tallest bar is `top` bytes: (unit size, unit name, step in
    units, the tick values in units up to and past `top`)."""
    name, size = next(((n, s) for n, s in _UNITS[::-1] if top >= s), _UNITS[0])
    value = top / size
    step = next((s for s in _STEPS if s * ticks >= value), _STEPS[-1])
    count = max(1, math.ceil(value / step - 1e-9))
    return size, name, step, [step * i for i in range(count + 1)]


def _amount(n: float) -> str:
    return f"{n:g}"


def _downloads(n: int) -> str:
    return f"{n} download{'s' if n != 1 else ''}"


class StatsDialog(Dialog):
    def __init__(self, app: "App"):
        super().__init__(app.root, app.theme, "Statistics", modal=False)
        self.app = app
        theme, px, c, f = app.theme, app.theme.px, app.theme.c, app.theme.fonts
        usage = app.manager.usage
        today = winapi.local_now().date()
        self.today = today
        self.days = usage.days(today, DAYS)  # [(day, bytes, files)], oldest first
        b = self.body
        ttk.Label(b, text="Statistics", style="Title.TLabel").pack(anchor="w")
        ttk.Label(b, text="What Downstream has downloaded, by Windows' clock.", style="Muted.TLabel").pack(
            anchor="w", pady=(px(2), px(14)))

        # ---- the totals, as figures
        tiles = ttk.Frame(b)
        tiles.pack(fill="x")
        first = usage.first_day()
        periods = [("Today", today, today), ("Last 7 days", today - _dt.timedelta(days=6), today),
                   ("This month", today.replace(day=1), today)]
        periods.append((f"Since {first:%B} {first.day}, {first.year}" if first else "Since the start", first or today,
                        today))
        self.tiles: dict[str, tuple[ttk.Label, ttk.Label]] = {}
        value_font = (f["title"].actual("family"), f["title"].actual("size") + 2, "bold")
        for i, (label, start, end) in enumerate(periods):
            nbytes, files = usage.between(start, end)
            if theme.modern:  # four even cards across the window
                tiles.columnconfigure(i, weight=1, uniform="tiles")
                tile = tk.Frame(tiles, bg=c["surface"], highlightthickness=1, highlightbackground=c["border"],
                                padx=px(14), pady=px(10))
                tile.grid(row=0, column=i, sticky="nsew", padx=(px(3 * i), px(9 - 3 * i)))  # 12 between, all as wide
                small, value_style = "SurfaceSmall.TLabel", {"style": "SurfacePage.TLabel"}
            else:
                tile = ttk.Frame(tiles)
                tile.grid(row=0, column=i, sticky="w", padx=(0, px(28)))
                small, value_style = "Small.TLabel", {"font": value_font}
            ttk.Label(tile, text=label, style=small).pack(anchor="w")
            value = ttk.Label(tile, text=human_size(nbytes), **value_style)
            value.pack(anchor="w")
            sub = ttk.Label(tile, text=_downloads(files), style=small)
            sub.pack(anchor="w")
            self.tiles[label] = (value, sub)

        # ---- the last 30 days
        head = ttk.Frame(b)
        head.pack(fill="x", pady=(px(18), px(6)))
        ttk.Label(head, text=f"Downloaded each day, the last {DAYS} days", style="Bold.TLabel").pack(side="left")
        self.view_button = make_button(head, text="Show as a table", style="Link.TButton", command=self._toggle)
        self.view_button.pack(side="right")
        self.chart_box = ttk.Frame(b)
        self.chart_box.pack(fill="x")
        self.canvas = tk.Canvas(self.chart_box, width=px(660), height=px(200), bg=c["bg"], highlightthickness=0,
                                bd=0)
        self.canvas.pack(fill="x")
        self.table = ttk.Treeview(self.chart_box, columns=("day", "bytes", "files"), show="headings", height=8)
        for col, title, width in (("day", "Day", 200), ("bytes", "Downloaded", 160), ("files", "Downloads", 120)):
            self.table.heading(col, text=title, anchor="w")
            self.table.column(col, width=px(width))
        for day, nbytes, files in reversed(self.days):
            self.table.insert("", "end", values=(f"{day:%a}, {day:%b} {day.day}", human_size(nbytes), files))
        self._bars: list[tuple[int, int, list[int]]] = []  # (x0, x1, item ids) for each day
        self._hover: int | None = None
        self._draw()
        self.canvas.bind("<Motion>", self._motion)
        self.canvas.bind("<Leave>", lambda e: self._point(None))

        # ---- the download list
        ttk.Label(b, text="In your list", style="Bold.TLabel").pack(anchor="w", pady=(px(18), px(4)))
        self.list_lines = [ttk.Label(b, text=line, justify="left") for line in self._list_summary()]
        for label in self.list_lines:
            label.pack(anchor="w", pady=px(1))

        buttons = ttk.Frame(b)
        buttons.pack(anchor="e", pady=(px(16), 0))
        make_button(buttons, text="Close", style="Accent.TButton", command=self.cancel).pack(side="left")
        self.show()

    # ---- the chart

    def _draw(self):
        cv, px, c, f = self.canvas, self.theme.px, self.theme.c, self.theme.fonts
        cv.delete("all")
        cv.update_idletasks()
        width, height = max(cv.winfo_width(), int(cv.cget("width"))), int(cv.cget("height"))
        left, right, top, bottom = px(64), px(8), px(22), px(24)
        plot_w, plot_h = width - left - right, height - top - bottom
        base = top + plot_h
        biggest = max(n for _, n, _ in self.days)
        self._bars = []
        if not biggest:
            cv.create_line(left, base, left + plot_w, base, fill=c["border"])
            cv.create_text(left + plot_w / 2, top + plot_h / 2, text=f"Nothing downloaded in the last {DAYS} days",
                           fill=c["muted"], font=f["small"])
            return
        unit, name, step, ticks = nice_scale(biggest)
        scale_top = ticks[-1] * unit
        for value in ticks:  # gridlines: hairlines, recessive, at round sizes
            y = base - value * unit / scale_top * plot_h
            cv.create_line(left, round(y), left + plot_w, round(y), fill=c["border"])
            cv.create_text(left - px(8), y, text=f"{_amount(value)} {name}" if value else "0", anchor="e",
                           fill=c["muted"], font=f["small"])
        slot = plot_w / DAYS
        bar_w = max(2, min(px(24), int(slot) - px(2)))  # thin; the rest of the slot is air (and the 2 px gap)
        radius = min(px(4), bar_w // 2)
        tallest = max(range(DAYS), key=lambda i: self.days[i][1])
        for i, (day, nbytes, _) in enumerate(self.days):
            x0 = round(left + i * slot + (slot - bar_w) / 2)
            x1 = x0 + bar_w
            items = []
            if nbytes:
                h = max(px(2), nbytes / scale_top * plot_h)
                items = self._column(x0, x1, round(base - h), round(base), radius, c["accent"])
            self._bars.append((round(left + i * slot), round(left + (i + 1) * slot), items))
            if i == DAYS - 1 or (DAYS - 1 - i) % 7 == 0:  # the day under every 7th bar, back from today
                cv.create_text((x0 + x1) / 2, base + px(12), text="Today" if i == DAYS - 1 else f"{day:%b} {day.day}",
                               fill=c["muted"], font=f["small"])
            if i == tallest:  # the one figure on the chart: the biggest day
                cv.create_text((x0 + x1) / 2, round(base - h) - px(9), text=human_size(nbytes), fill=c["text"],
                               font=f["small"])
        self._tip = (cv.create_rectangle(0, 0, 0, 0, fill=c["surface"], outline=c["border"], state="hidden"),
                     cv.create_text(0, 0, text="", fill=c["text"], font=f["small"], anchor="nw", state="hidden"))

    def _column(self, x0, x1, y0, y1, r, color) -> list[int]:
        """A bar: rounded at the top (its data end), square on the baseline."""
        cv = self.canvas
        if y1 - y0 <= r or r < 2:
            return [cv.create_rectangle(x0, y0, x1, y1, fill=color, width=0)]
        return [cv.create_rectangle(x0, y0 + r, x1, y1, fill=color, width=0),
                cv.create_rectangle(x0 + r, y0, x1 - r, y0 + r, fill=color, width=0),
                cv.create_arc(x0, y0, x0 + 2 * r, y0 + 2 * r, start=90, extent=90, fill=color, outline=""),
                cv.create_arc(x1 - 2 * r, y0, x1, y0 + 2 * r, start=0, extent=90, fill=color, outline="")]

    def _motion(self, event):
        index = next((i for i, (a, b, _) in enumerate(self._bars) if a <= event.x < b), None)
        self._point(index)

    def _point(self, index: int | None):
        """Light the day under the pointer and show its figures (the whole column is the target, not just
        the bar)."""
        if index == self._hover or not self._bars:
            return
        cv, c, px = self.canvas, self.theme.c, self.theme.px
        if self._hover is not None:
            for item in self._bars[self._hover][2]:
                cv.itemconfigure(item, fill=c["accent"])
        self._hover = index
        box, text = self._tip
        if index is None:
            cv.itemconfigure(box, state="hidden")
            cv.itemconfigure(text, state="hidden")
            return
        for item in self._bars[index][2]:
            cv.itemconfigure(item, fill=c["accent_hover"])
        day, nbytes, files = self.days[index]
        cv.itemconfigure(text, text=f"{day:%a}, {day:%b} {day.day}\n{human_size(nbytes)} · {_downloads(files)}",
                         state="normal")
        x0, x1, _ = self._bars[index]
        tx0, ty0, tx1, ty1 = cv.bbox(text)
        w, h = tx1 - tx0 + 2 * px(8), ty1 - ty0 + 2 * px(6)
        x = min(max(0, (x0 + x1) / 2 - w / 2), int(cv.cget("width")) - w)
        cv.coords(box, x, px(2), x + w, px(2) + h)
        cv.coords(text, x + px(8), px(2) + px(6))
        cv.itemconfigure(box, state="normal")
        cv.tag_raise(box)
        cv.tag_raise(text)

    def _toggle(self):
        if self.canvas.winfo_ismapped():
            self.canvas.pack_forget()
            self.table.pack(fill="x")
            self.view_button.configure(text="Show as a chart")
        else:
            self.table.pack_forget()
            self.canvas.pack(fill="x")
            self.view_button.configure(text="Show as a table")

    # ---- the list

    def _list_summary(self) -> list[str]:
        with self.app.manager.lock:
            tasks = list(self.app.manager.tasks)
        done = [t for t in tasks if t.status == Status.COMPLETED]
        failed = sum(1 for t in tasks if t.status == Status.FAILED)
        waiting = sum(1 for t in tasks if t.status in (Status.QUEUED, Status.PAUSED))
        lines = [f"{len(done)} finished · {failed} failed · {waiting} waiting or paused"]
        total = sum(t.size or 0 for t in done)
        seconds = sum(t.active_seconds for t in done)
        if done:
            line = f"Finished downloads: {human_size(total)}"
            if seconds > 1:
                line += f", at {human_speed(total / seconds)} on average"
            lines.append(line)
            sites: dict[str, list[int]] = {}
            for t in done:
                host = (urllib.parse.urlsplit(t.final_url or t.url).hostname or "").lower()
                if host:
                    entry = sites.setdefault(host.removeprefix("www."), [0, 0])
                    entry[0] += t.size or 0
                    entry[1] += 1
            top = sorted(sites.items(), key=lambda kv: kv[1][0], reverse=True)[:3]
            if top:
                lines.append("Most from: " + ", ".join(f"{host} ({human_size(n)}, {k})" for host, (n, k) in top))
        return lines
