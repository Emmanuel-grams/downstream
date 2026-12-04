"""The small window that stays on top of the others, to drop links on: it shows how far the downloads are, opens Downstream when
it's clicked, and can be dragged anywhere."""

from __future__ import annotations

import logging
import tkinter as tk
from typing import TYPE_CHECKING

from .. import APP_NAME, taskbar, winapi
from ..i18n import tr
from ..util import human_speed
from .drops import DropTarget
from .widgets import Tooltip

if TYPE_CHECKING:
    from .main_window import App

log = logging.getLogger(__name__)

SIZE = 84  # of 96ths of an inch
NEAR = 4  # pixels the pointer may move in a click


def place(saved: str, size: int, areas) -> tuple[int, int] | None:
    """Where it was, if that's still on a screen. areas(x, y): the work area there."""
    try:
        x, y = (int(v) for v in saved.split(","))
    except ValueError:
        return None
    area = areas(x + size // 2, y + size // 2)
    if area is None:
        return None
    return max(area[0], min(x, area[2] - size)), max(area[1], min(y, area[3] - size))


class DropWindow(tk.Toplevel):
    def __init__(self, app: "App"):
        super().__init__(app.root)
        self.app, self.theme = app, app.theme
        self.withdraw()
        self.title(APP_NAME)
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        px, c = self.theme.px, self.theme.c
        self.size = px(SIZE)
        self.canvas = tk.Canvas(self, width=self.size, height=self.size, bg=c["surface2"], highlightthickness=max(1, px(1)),
                                highlightbackground=c["border"], bd=0, cursor="hand2")
        self.canvas.pack()
        mid = self.size // 2
        self._icon = self._make_icon(px(34))
        self.canvas.create_image(mid, px(34), image=self._icon)
        self._text = self.canvas.create_text(mid, px(62), text="", fill=c["muted"], font=self.theme.fonts["small"])
        bar, edge = max(3, px(4)), px(10)
        y = self.size - px(12)
        self._edge, self._bar = edge, (y, y + bar)
        self.canvas.create_rectangle(edge, y, self.size - edge, y + bar, fill=c.get("track", c["border"]), width=0, tags="track")
        self._done = self.canvas.create_rectangle(edge, y, edge, y + bar, fill=c.get("grad_b", c["accent"]) if self.theme.modern
                                                  else c["accent"], width=0)
        self._tip = Tooltip(self.canvas, lambda: tr("Drop links here. Click to open {app}.", app=APP_NAME), self.theme)
        self.drop: DropTarget | None = None
        self._from: tuple[int, int, int, int] | None = None
        self._moved = False
        self._hidden = False
        for sequence, run in (("<Button-1>", self._press), ("<B1-Motion>", self._move), ("<ButtonRelease-1>", self._release),
                              ("<Button-3>", self._menu)):
            self.canvas.bind(sequence, run)
        area = winapi.monitor_work_area(0, 0) or (0, 0, self.winfo_screenwidth(), self.winfo_screenheight())
        at = place(app.settings.drop_at, self.size, winapi.monitor_work_area) or \
            (area[2] - self.size - px(28), area[3] - self.size - px(28))
        self.geometry(f"+{at[0]}+{at[1]}")
        self.update_idletasks()
        self.deiconify()
        if self.theme.modern_layout:
            winapi.set_round_corners(self)
        if winapi.IS_WINDOWS:
            self.drop = DropTarget(winapi.top_window(self.winfo_id()))
        self.show_progress()

    def _make_icon(self, size: int):
        if self.theme.modern_layout:
            from .modern import logo_image

            return logo_image(self, size)
        from .images import app_icon

        return app_icon(self, size, self.theme.c["accent"], self.theme.c["surface2"])

    # ---- what it shows

    def show_progress(self) -> None:
        manager = self.app.manager
        state, done = taskbar.progress(list(manager.tasks))
        speed = manager.total_speed()
        text = human_speed(speed) if speed else tr("Paused") if state == taskbar.PAUSED else tr("Drop links")
        if self.canvas.itemcget(self._text, "text") != text:
            self.canvas.itemconfigure(self._text, text=text)
        y0, y1 = self._bar
        wide = self.size - 2 * self._edge
        self.canvas.coords(self._done, self._edge, y0, self._edge + round(wide * done), y1)
        self.canvas.itemconfigure(self._done, state="normal" if done > 0 else "hidden")
        hide = winapi.busy_screen()  # (not over a game, a film or a presentation)
        if hide != self._hidden:
            self._hidden = hide
            (self.withdraw if hide else self.deiconify)()

    def over(self, on: bool) -> None:
        """Something that can be dropped is above it."""
        c = self.theme.c
        self.canvas.configure(highlightbackground=c["accent"] if on else c["border"], bg=c["hover"] if on else c["surface2"])

    # ---- the mouse

    def _press(self, event):
        self._from = (event.x_root, event.y_root, self.winfo_x(), self.winfo_y())
        self._moved = False

    def _move(self, event):
        if self._from is None:
            return
        dx, dy = event.x_root - self._from[0], event.y_root - self._from[1]
        if self._moved or abs(dx) > NEAR or abs(dy) > NEAR:
            self._moved = True
            self.geometry(f"+{self._from[2] + dx}+{self._from[3] + dy}")

    def _release(self, _event):
        if self._from is None:
            return
        self._from = None
        if self._moved:
            at = place(f"{self.winfo_x()},{self.winfo_y()}", self.size, winapi.monitor_work_area) or (self.winfo_x(), self.winfo_y())
            self.geometry(f"+{at[0]}+{at[1]}")
            self.app.settings.drop_at = f"{at[0]},{at[1]}"
            self.app._save_settings()
        else:
            self.app.bring_to_front()

    def _menu(self, event):
        app = self.app
        m = self.theme.make_menu(self)
        m.add_command(label=tr("Open {app}", app=APP_NAME), command=app.bring_to_front)
        m.add_command(label=tr("Add download…"), command=lambda: (app.bring_to_front(), app.add_from_clipboard()))
        m.add_separator()
        m.add_command(label=tr("Pause all"), command=app.pause_all)
        m.add_command(label=tr("Resume all"), command=app.manager.resume_all)
        m.add_separator()
        m.add_command(label=tr("Hide this window"), command=lambda: app.set_drop_window(False))
        m.popup(event.x_root, event.y_root)

    def close(self) -> None:
        if self.drop is not None:
            self.drop.close()
            self.drop = None
        if self.winfo_exists():
            self.destroy()
