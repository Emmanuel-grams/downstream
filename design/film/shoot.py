"""Film Downstream's own windows for the README's film (docs/film.webp): each paints itself (PrintWindow, invisible and off to the side), so nothing
else on the PC can be in the picture. Sample downloads, a throwaway home, no network.

python shoot.py <dark|grey|black|light> <modernized|legacy|modern> scene [scene...]   (grey and black: Modernized's dark shades)

The whole film, from this folder:
    python shoot.py dark modernized still add stream privacy toast run
    python shoot.py grey modernized still, light modernized still, light legacy still and dark legacy still
    python pour.py   (the logo, and its opening's layers)
    python studio.py, then open http://127.0.0.1:8791/ in a Chromium browser and run in its console:
        await ready; await poster(); await film()
film.webp and film-still.webp appear here; they go in docs/.
"""
import ctypes
import datetime
import json
import math
import os
import shutil
import struct
import sys
import time
import tkinter as tk
import zlib
from ctypes import wintypes
from pathlib import Path

HERE = Path(__file__).resolve().parent
theme_name, look, scenes = sys.argv[1], sys.argv[2], sys.argv[3:]
OUT = HERE / "frames"
OUT.mkdir(exist_ok=True)
HOME = HERE / f"home_{os.getpid()}"
HOME.mkdir()
SCALE = 1.5
(HOME / "settings.json").write_text(json.dumps({
    "server_port": 7431 + os.getpid() % 40, "download_dir": r"C:\Users\Sam\Downloads", "tray_icon": False,
    "confirm_exit": False, "clipboard_monitor": False, "proxy_mode": "none", "startup_animation": False,
    "check_updates": False, "theme": "dark" if theme_name in ("grey", "black") else theme_name, "look": look,
    "dark_shade": theme_name if theme_name in ("grey", "black") else "dark", "geometry": "1860x1030+10+10", "settings_version": 2}))
os.environ["DOWNSTREAM_HOME"] = str(HOME)
sys.path.insert(0, str(HERE.parents[1]))
from downstream import privacy, winapi  # noqa: E402
from downstream.config import Settings  # noqa: E402
from downstream.engine import DownloadManager, Status, hls, http, streams  # noqa: E402
from downstream.engine.task import DownloadTask, Segment  # noqa: E402
from downstream.ui import dialogs, main_window, widgets  # noqa: E402

user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
for f, a, r in ((user32.GetAncestor, [wintypes.HWND, wintypes.UINT], wintypes.HWND),
                (user32.GetDC, [wintypes.HWND], wintypes.HDC), (gdi32.CreateCompatibleDC, [wintypes.HDC], wintypes.HDC),
                (gdi32.CreateCompatibleBitmap, [wintypes.HDC, ctypes.c_int, ctypes.c_int], wintypes.HBITMAP),
                (gdi32.SelectObject, [wintypes.HDC, wintypes.HANDLE], wintypes.HANDLE),
                (user32.PrintWindow, [wintypes.HWND, wintypes.HDC, wintypes.UINT], wintypes.BOOL),
                (gdi32.GetDIBits, [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT, ctypes.c_void_p,
                                   ctypes.c_void_p, wintypes.UINT], ctypes.c_int),
                (user32.ReleaseDC, [wintypes.HWND, wintypes.HDC], ctypes.c_int), (gdi32.DeleteDC, [wintypes.HDC], wintypes.BOOL),
                (gdi32.DeleteObject, [wintypes.HANDLE], wintypes.BOOL),
                (user32.SendMessageW, [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM], ctypes.c_ssize_t)):
    f.argtypes, f.restype = a, r

shots: list[tuple[str, int, int, bytes]] = []


def shoot(win, name):
    """The window's own contents, without its frame."""
    win.update()
    hwnd = user32.GetAncestor(win.winfo_id(), 2)
    rc = wintypes.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(rc))
    w, h = rc.right, rc.bottom
    dc = user32.GetDC(hwnd)
    mem = gdi32.CreateCompatibleDC(dc)
    bmp = gdi32.CreateCompatibleBitmap(dc, w, h)
    old = gdi32.SelectObject(mem, bmp)
    ok = user32.PrintWindow(hwnd, mem, 3)  # its contents, as it paints them
    head = struct.pack("<IiiHHIIiiII", 40, w, -h, 1, 32, 0, 0, 0, 0, 0, 0) + b"\0" * 12
    info, buf = ctypes.create_string_buffer(head), ctypes.create_string_buffer(w * h * 4)
    gdi32.SelectObject(mem, old)
    gdi32.GetDIBits(dc, bmp, 0, h, buf, info, 0)
    gdi32.DeleteObject(bmp)
    gdi32.DeleteDC(mem)
    user32.ReleaseDC(hwnd, dc)
    if not ok:
        print(name, "PrintWindow failed")
    shots.append((name, w, h, zlib.compress(buf.raw, 1)))


def develop():
    for name, w, h, packed in shots:
        data = zlib.decompress(packed)
        rows = bytearray()
        for y in range(h):
            row = data[y * w * 4:(y + 1) * w * 4]
            line = bytearray(w * 3)
            line[0::3], line[1::3], line[2::3] = row[2::4], row[1::4], row[0::4]
            rows += b"\0" + line

        def chunk(t, d):
            return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)

        (OUT / f"{name}.png").write_bytes(
            b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(bytes(rows), 3)) + chunk(b"IEND", b""))
    print(len(shots), "shots", f"{shots[-1][1]}x{shots[-1][2]}" if shots else "")


# nothing shows, and nothing takes the focus
real_deiconify = tk.Wm.deiconify
real_geometry = tk.Wm.wm_geometry


def ghost(self):
    self.wm_attributes("-alpha", 0.0)
    self.update_idletasks()
    hwnd = user32.GetAncestor(self.winfo_id(), 2)
    user32.SetWindowLongW(hwnd, -20, user32.GetWindowLongW(hwnd, -20) | 0x80000 | 0x20 | 0x8000000 | 0x80)


def deiconify(self):
    ghost(self)
    real_deiconify(self)
    ghost(self)


tk.Wm.deiconify = tk.Wm.wm_deiconify = tk.Tk.deiconify = tk.Toplevel.deiconify = deiconify
tk.Misc.focus_force = lambda self: None
tk.Misc.grab_set = lambda self: None
real_attributes = tk.Wm.wm_attributes
tk.Wm.attributes = tk.Wm.wm_attributes = lambda self, *a, **k: \
    None if a[:1] == ("-alpha",) and len(a) > 1 and float(a[1]) > 0 else real_attributes(self, *a, **k)

winapi.enable_dpi_awareness()
root = tk.Tk(className="Downstream")
root.withdraw()
root.tk.call("tk", "scaling", SCALE * 96 / 72)
settings = Settings.load(HOME / "settings.json")
manager = DownloadManager(settings, HOME / "downloads.json")
manager.stop_queue()
GB, MB = 1024 ** 3, 1024 ** 2
now = datetime.datetime.now().replace(hour=14, minute=12, second=0).timestamp()
DownloadTask.is_running = property(lambda t: t.status == Status.DOWNLOADING)
DownloadTask.stopping = property(lambda t: False)
DownloadTask.active_connections = property(lambda t: getattr(t, "_shown", 8) if t.status == Status.DOWNLOADING else 0)
DownloadTask.connection_limit = lambda t: getattr(t, "_shown", 8)
dialogs.AddDialog._probe = lambda d: None  # nothing is asked of any site


def add(name, status, size, part=1.0, speed=0.0, age=3600, segs=8, shown=8):
    t = manager.create_task(f"https://downloads.example.com/files/{name}", filename=name)
    manager.add(t, "queue")
    t._shown = shown
    t.status, t.size, t.downloaded, t.speed = status, size, int(size * part), speed
    t.resumable, t.created, t.active_seconds, t.connections = True, now - age, 95.0, 8
    if status == Status.COMPLETED:
        t.completed_at, t.file_complete = now - age + 120, True
    else:
        spread(t, part, segs)
    return t


def spread(t, part, segs=8):
    step = t.size // segs
    t.segments = []
    paces = [1.06, .9, 1.14, .97, 1.02, .86, 1.1, .95][:segs]
    for i in range(segs):
        a, b = i * step, (t.size - 1 if i == segs - 1 else (i + 1) * step - 1)
        s = Segment(a, b)
        s.pos = min(b + 1, a + int((b + 1 - a) * min(1.0, part * paces[i] if part < .9 else part + (1 - part) * (paces[i] - 1) * 2)))
        s.worker = object() if t.status == Status.DOWNLOADING and s.pos <= b else None
        t.segments.append(s)
    t.downloaded = sum(s.pos - s.start for s in t.segments)


tasks = [
    add("mountain-timelapse.mp4", Status.DOWNLOADING, int(1.1 * GB), .62, 92 * MB, age=12),
    add("linux-desktop-26.04.iso", Status.DOWNLOADING, int(4.1 * GB), .24, 38 * MB, age=40, shown=6),
    add("project-archive-2026.zip", Status.QUEUED, 640 * MB, 0, age=30),
    add("Quarterly report.pdf", Status.PAUSED, 18 * MB, .42, age=3600),
    add("field-recordings.flac", Status.COMPLETED, 312 * MB, age=7200),
    add("setup-tools-x64.exe", Status.COMPLETED, 94 * MB, age=90000),
    add("satellite-imagery.tif", Status.COMPLETED, int(1.2 * GB), age=93000),
]
tasks[4].checksum_ok = True
tasks[0].active_seconds = 12.3
manager.usage.between = lambda first, last: (int(41.7 * GB), 0)  # (what came in today)


# Pictures of downloads (see pictures.py), painted here: the page's for the video, the files' own for the others.
def mountains(u, v, a):
    sky = ((27, 35, 80), (106, 61, 122), (240, 138, 75))
    k = min(1.0, v / .62)
    r, g, b = (sky[0][i] + (sky[1][i] - sky[0][i]) * min(1, k * 1.6) + (sky[2][i] - sky[1][i]) * max(0, k * 1.6 - .6) / 1.0 for i in range(3))
    d = math.hypot((u - .68) * a, v - .5)
    glow = max(0.0, 1 - d / .34) ** 2
    r, g, b = r + (255 - r) * glow * .55, g + (205 - g) * glow * .5, b + (140 - b) * glow * .35
    if d < .085:
        r, g, b = 255, 222, 160
    for top, colour in ((.50 + .08 * math.sin(u * 7 + 1) + .04 * math.sin(u * 17), (92, 58, 110)),
                        (.63 + .09 * math.sin(u * 5 + 2) + .03 * math.sin(u * 23), (58, 42, 85)),
                        (.80 + .07 * math.sin(u * 4 + .5) + .02 * math.sin(u * 31), (28, 23, 48))):
        if v > top:
            r, g, b = colour
    return r, g, b


def waves(u, v, a):
    r, g, b = 4 + 10 * v, 47 + 40 * (1 - v), 46 + 50 * (1 - v)
    bar = int(u * 46)
    x = bar / 46
    height = .08 + .3 * abs(math.sin(x * 9.1) * math.sin(x * 3.3 + 1)) + .06 * math.sin(x * 41) ** 2
    if (u * 46) % 1 < .62 and abs(v - .5) < height:
        k = 1 - abs(v - .5) / max(height, .01) * .45
        r, g, b = 110 * k + 60, 240 * k, 200 * k + 20
    return r, g, b


def farmland(u, v, a):
    x, y = u * a * 9, v * 9
    cx, cy = int(x + .35 * math.sin(y * .9)), int(y + .3 * math.sin(x * .7))
    h = (cx * 73856093 ^ cy * 19349663) & 0xFFFF
    fields = ((122, 143, 60), (156, 138, 74), (92, 127, 53), (179, 164, 103), (70, 104, 48), (138, 150, 82))
    r, g, b = fields[h % len(fields)]
    stripe = .06 * math.sin((x if h & 1 else y) * 40)
    r, g, b = r * (1 + stripe), g * (1 + stripe), b * (1 + stripe)
    if min((x + .35 * math.sin(y * .9)) % 1, (y + .3 * math.sin(x * .7)) % 1) < .05:
        r, g, b = 196, 184, 150  # (tracks between the fields)
    river = abs(v - (.55 + .18 * math.sin(u * 5.5 + .4) + .05 * math.sin(u * 17)))
    if river < .045:
        r, g, b = 38, 96, 128
    elif river < .06:
        r, g, b = 64, 98, 52
    return r, g, b


def desktop(u, v, a):
    r, g, b = 18 + 30 * u, 24 + 40 * v, 60 + 70 * (1 - v)  # (a desktop's wallpaper, from its page)
    for i, (mid, colour) in enumerate(((.42, (64, 196, 214)), (.55, (88, 120, 236)), (.68, (140, 92, 230)))):
        y = mid + .1 * math.sin(u * (3.2 + i) + i * 1.7) + .03 * math.sin(u * 11 + i)
        d = abs(v - y)
        if d < .09:
            k = (1 - d / .09) ** 1.5 * .85
            r, g, b = r + (colour[0] - r) * k, g + (colour[1] - g) * k, b + (colour[2] - b) * k
    return r, g, b


def page(u, v, a):
    left, right = .2, .8  # (its first page, as a thumbnail shows it: the top of it)
    if not left < u < right:
        return 58, 62, 74
    x = (u - left) / (right - left)
    r = g = b = 248
    if .1 < v < .2 and .08 < x < .7:
        r, g, b = 31, 41, 55
    for line in (.3, .38, .46):
        if line < v < line + .035 and .08 < x < (.92 if line < .46 else .6):
            r, g, b = 170, 176, 186
    for i, tall in enumerate((.18, .3, .24, .38, .44)):
        x0 = .1 + i * .16
        if x0 < x < x0 + .1 and .96 - tall < v < .96:
            r, g, b = (59, 130, 246) if i != 4 else (16, 185, 129)
    return r, g, b


def png(paint, w, h, radius):
    a, rows = w / h, bytearray()
    for y in range(h):
        rows.append(0)
        for x in range(w):
            r, g, b = paint((x + .5) / w, (y + .5) / h, a)
            alpha = 1.0
            if radius:
                cx, cy = min(max(x + .5, radius), w - radius), min(max(y + .5, radius), h - radius)
                alpha = max(0.0, min(1.0, radius - math.hypot(x + .5 - cx, y + .5 - cy) + .5))
            rows += bytes((int(max(0, min(255, r))), int(max(0, min(255, g))), int(max(0, min(255, b))), int(255 * alpha)))

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(bytes(rows), 6)) + chunk(b"IEND", b""))


ART = {"mountain-timelapse.mp4": mountains, "linux-desktop-26.04.iso": desktop, "field-recordings.flac": waves, "satellite-imagery.tif": farmland, "Quarterly report.pdf": page}
painted: dict[tuple, bytes] = {}


def picture(t, w, h, r):
    paint = ART.get(t.filename)
    if paint is None:
        return None
    if (t.id, w, h, r) not in painted:
        painted[t.id, w, h, r] = png(paint, w, h, r)
    return painted[t.id, w, h, r], False


manager.pictures.get = picture
manager.start_queue()
app = main_window.App(root, settings, HOME / "settings.json", manager)
app.read_clipboard = lambda: ""
real_show = widgets.Dialog.show
widgets.Dialog.show = lambda d, focus=None, wait=None: real_show(d, focus, False)


def pump(s):
    end = time.time() + s
    while time.time() < end:
        root.update()
        time.sleep(0.004)


def speed_at(x):
    """The speed x seconds from now, in MB/s: an earlier download, a rest, then these two."""
    if -600 <= x < -97:
        return 58 + 7 * math.sin(x / 4.3) + 3 * math.sin(x / 1.7)
    if x < -74:
        return 0.0
    return min(1.0, (x + 74) / 8) * (128 + 9 * math.sin(x / 3.1) + 4 * math.sin(x / 1.3))


def graph(seconds, now=None):
    """The status bar's last minute, and the page's last minutes (a second each)."""
    app.speed_graph.samples.clear()
    for i in range(60):
        app.speed_graph.samples.append(speed_at(seconds - 59 + i) * MB)
    whole = math.floor(seconds)
    app.speed_history.clear()
    app.speed_history.extend(speed_at(s) * MB for s in range(whole - 599, whole + 1))
    if now is not None:
        app.speed_history[-1] = now
    app.speed_peak = max(app.speed_history)




def in_front():
    """Its title and buttons as they are when it's the window in front (the filmed window never takes the focus)."""
    if app.title_bar is not None:
        user32.SendMessageW(app.title_bar.frame, 0x0086, 1, 0)  # WM_NCACTIVATE


pump(.6)
in_front()
if app.shelf is None:  # (the list shows the first one's details)
    app.tree.selection_set(tasks[0].id)
manager.total_speed = lambda: 130 * MB
graph(0)
app._speed_at = 0
app._show_speed()
app._update_statusbar()
pump(1.5)
app.speed_graph.draw()
tag = f"{look}-{theme_name}"
for scene in scenes:
    if scene == "still":
        app.refresh()
        in_front()
        pump(.8)
        app.speed_graph.draw()
        shoot(root, f"still-{tag}")
    elif scene == "run":  # the first one gets to its end, and the next is looked at
        in_front()
        pump(.4)
        n, fps = 88, 12.5
        t0 = time.time()
        for i in range(n):
            x = i / fps
            a, b, c = tasks[:3]
            if a.status == Status.DOWNLOADING:
                part = .62 + .38 * x / 4.4
                a.speed = (92 + 4 * math.sin(x * 1.7)) * MB
                if part >= 1:
                    a.status, a.completed_at, a.file_complete, a.downloaded = Status.COMPLETED, now, True, a.size
                    for seg in a.segments:
                        seg.pos, seg.worker = seg.end + 1, None
                    app._glow(a, "success")
                    c.status, done_at = Status.DOWNLOADING, x
                else:
                    spread(a, part)
            else:
                c.speed = 84 * MB * min(1, (x - done_at) / .8)
                spread(c, max(0.004, 84 * MB * max(0, x - done_at - .4) / c.size))
            b.speed = (38 + 3 * math.sin(x * 1.3 + 1)) * MB
            spread(b, .24 + 38 * MB * x / b.size)
            manager.total_speed = lambda: sum(t.speed for t in (a, b, c) if t.status == Status.DOWNLOADING)
            graph(x, manager.total_speed())
            app._speed_at = time.monotonic()
            app.speed_graph.draw()
            app.refresh()
            app.update_details()
            app._update_statusbar()
            while time.time() < t0 + (i + .7) / fps:
                root.update()
                time.sleep(.003)
            shoot(root, f"run-{i:03d}")
        print("run took", round(time.time() - t0, 1), "s for", n / fps)
    elif scene == "add":
        address = "https://downloads.example.com/mountain-timelapse.mp4"
        d = dialogs.AddDialog(app, url="")
        pump(.7)
        shoot(d, "add-0")
        d.url_var.set(address)
        d._info("Checking the link…", "muted", "refresh")
        pump(.4)
        shoot(d, "add-1")
        manager.recommended_connections = lambda *a: 8
        d._show_probe("ok", http.ProbeResult(address, 206, int(1.1 * GB), True, "mountain-timelapse.mp4", "video/mp4", "", "", None))
        pump(.5)
        shoot(d, "add-2")
        d.start_button.event_generate("<Enter>")
        pump(.5)
        shoot(d, "add-3")
        d.destroy()
        pump(.3)
    elif scene == "stream":
        d = dialogs.AddDialog(app, url="https://media.example.com/films/big-journey/master.m3u8")
        pump(.4)
        V = hls.Variant
        r = type("R", (), {"filename": "master.m3u8"})()
        shoot(d, "stream-0")
        d._show_probe("stream", (r, streams.Look([V("", 14_000_000, 3840, 2160), V("", 6_200_000, 1920, 1080), V("", 3_100_000, 1280, 720),
                                                   V("", 900_000, 640, 360)], 5412, "big-journey.mp4")))
        pump(.5)
        for i in range(4):
            d.quality_box.current(i)
            pump(.3)
            shoot(d, f"stream-{i + 1}")
        d.destroy()
        pump(.3)
    elif scene == "toast":
        app.toasts.show("Download complete", "mountain-timelapse.mp4", "success", actions=[("Open", lambda: None), ("Show in folder", lambda: None)])
        pump(.8)
        shoot(app.toasts.toasts[-1], "toast")
        app.toasts.close_all()
    elif scene == "privacy":
        app.seen_by_sites = [
            privacy.Sighting("203.0.113.5", "2001:db8:1111:2222:3333:4444:5555:6666", "Dallas, US", "Example Cable, Inc.", at=now - 400),
            privacy.Sighting("198.51.100.20", "", "Amsterdam, NL", "Some VPN Hosting B.V.", way="vpn", at=now)]
        d = dialogs.SettingsDialog(app, "privacy")
        d.hide_var.set(dialogs.HIDE_LABELS["vpn"])
        d.adapter_var.set("My VPN")
        pump(1.0)
        shoot(d, "privacy-0")
        d._reveal()
        pump(.8)
        shoot(d, "privacy-1")
        d.destroy()
        pump(.3)
develop()
print("scale", app.theme.scale)
app.quit()
shutil.rmtree(HOME, ignore_errors=True)
