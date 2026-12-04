"""Thin wrappers around Windows APIs (all best-effort; every function is a no-op elsewhere)."""

from __future__ import annotations

import base64
import ctypes
import os
import subprocess
import sys
from pathlib import Path

IS_WINDOWS = sys.platform == "win32"

if IS_WINDOWS:
    from ctypes import wintypes


def protect_dll_loading() -> None:
    """Load Windows' own libraries from Windows' folder, before anything asks for them by name alone: otherwise one
    with the same name beside Downstream.exe (in a Downloads folder, say, where a site can put it) would be used."""
    if not IS_WINDOWS:
        return
    kernel32 = ctypes.WinDLL("kernel32")
    try:
        kernel32.SetDefaultDllDirectories(0x800 | 0x400)  # Windows' folder, and ones a program adds (Python's own)
    except (AttributeError, OSError):
        pass
    system = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
    for name in ("version", "uxtheme", "dwmapi", "winmm", "iphlpapi", "winhttp", "powrprof", "shcore", "cryptbase",
                 "bcrypt", "propsys", "profapi", "wtsapi32", "userenv", "dhcpcsvc", "winnsi", "urlmon", "netutils",
                 "srvcli", "wintypes", "textshaping", "cryptsp", "sspicli"):
        kernel32.LoadLibraryExW(ctypes.c_wchar_p(os.path.join(system, name + ".dll")), None, 0x800)


def message_box(text: str, title: str) -> None:
    """Windows' own message box, where there's no window of ours to show it in."""
    if IS_WINDOWS:
        ctypes.windll.user32.MessageBoxW(None, ctypes.c_wchar_p(text), ctypes.c_wchar_p(title), 0x40)


def private_clipboard() -> bool:
    """What's on the clipboard was marked by the program that put it there (a password manager, say) as not for
    others to look at."""
    if not IS_WINDOWS:
        return False
    user32 = ctypes.WinDLL("user32")
    for name in ("ExcludeClipboardContentFromMonitorProcessing", "Clipboard Viewer Ignore"):
        kind = user32.RegisterClipboardFormatW(ctypes.c_wchar_p(name))
        if kind and user32.IsClipboardFormatAvailable(kind):
            return True
    return False


def enable_dpi_awareness() -> None:
    if not IS_WINDOWS:
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # system DPI aware (Tk is not per-monitor aware)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def add_private_font(path: str | Path) -> bool:
    """A font file made usable by this process alone, until it ends (FR_PRIVATE): nothing is installed, and no other
    program sees it."""
    if not IS_WINDOWS:
        return False
    try:
        return ctypes.WinDLL("gdi32").AddFontResourceExW(ctypes.c_wchar_p(str(path)), 0x10, None) > 0
    except (AttributeError, OSError):
        return False


def set_app_user_model_id(app_id: str) -> None:
    """Lets the taskbar show our own icon instead of grouping us under python.exe."""
    if not IS_WINDOWS:
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(ctypes.c_wchar_p(app_id))
    except Exception:
        pass


def enable_dark_menus(dark: bool) -> None:
    """Undocumented uxtheme SetPreferredAppMode (ordinal 135), used by many apps for dark popup menus."""
    if not IS_WINDOWS:
        return
    try:
        uxtheme = ctypes.WinDLL("uxtheme")
        set_mode = uxtheme[135]
        set_mode.argtypes = [ctypes.c_int]
        set_mode(2 if dark else 3)  # 2 = ForceDark, 3 = ForceLight
        flush = uxtheme[136]
        flush()
    except Exception:
        pass


def window_handle(widget) -> int:
    if not IS_WINDOWS:
        return 0
    try:
        return ctypes.windll.user32.GetParent(widget.winfo_id()) or widget.winfo_id()
    except Exception:
        return 0


def set_dark_titlebar(widget, dark: bool) -> None:
    if not IS_WINDOWS:
        return
    try:
        hwnd = window_handle(widget)
        value = ctypes.c_int(1 if dark else 0)
        for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (20 on 20H1+, 19 before)
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(value), ctypes.sizeof(value)) == 0:
                break
        # Nudge Windows into repainting the frame.
        SWP_NOSIZE, SWP_NOMOVE, SWP_NOZORDER, SWP_FRAMECHANGED = 0x1, 0x2, 0x4, 0x20
        ctypes.windll.user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_NOZORDER | SWP_FRAMECHANGED)
    except Exception:
        pass


def _dwm_set(hwnd: int, attribute: int, value: int) -> bool:
    v = ctypes.c_uint(value)
    return ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(v), ctypes.sizeof(v)) == 0


def _colorref(color: str | None) -> int:
    if not color:
        return 0xFFFFFFFF  # DWMWA_COLOR_DEFAULT
    r, g, b = int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)
    return r | (g << 8) | (b << 16)


def set_window_colors(widget, caption: str | None = None, text: str | None = None,
                      border: str | None = None) -> None:
    """Windows 11: the title bar, its text and the window border in these colours (None: Windows' own)."""
    if not IS_WINDOWS:
        return
    try:
        hwnd = window_handle(widget)
        for attribute, color in ((34, border), (35, caption), (36, text)):  # DWMWA_BORDER/CAPTION/TEXT_COLOR
            _dwm_set(hwnd, attribute, _colorref(color))
    except Exception:
        pass


# --------------------------------------------------------------------------- the system clock

if IS_WINDOWS:
    class _SYSTEMTIME(ctypes.Structure):
        _fields_ = [(name, wintypes.WORD) for name in ("wYear", "wMonth", "wDayOfWeek", "wDay", "wHour", "wMinute",
                                                        "wSecond", "wMilliseconds")]

    class _DYNAMIC_TIME_ZONE_INFORMATION(ctypes.Structure):
        _fields_ = [("Bias", wintypes.LONG), ("StandardName", wintypes.WCHAR * 32),
                    ("StandardDate", _SYSTEMTIME), ("StandardBias", wintypes.LONG),
                    ("DaylightName", wintypes.WCHAR * 32), ("DaylightDate", _SYSTEMTIME),
                    ("DaylightBias", wintypes.LONG), ("TimeZoneKeyName", wintypes.WCHAR * 128),
                    ("DynamicDaylightTimeDisabled", wintypes.BOOLEAN)]


def local_now():
    """The time on the computer's clock, in its time zone as set right now.

    Python reads the time zone once, when it starts; Windows' own clock follows a change of time zone (by
    hand, or automatically on a laptop that travels) at once, and summer time too.
    """
    import datetime

    if IS_WINDOWS:
        try:
            st = _SYSTEMTIME()
            ctypes.windll.kernel32.GetLocalTime(ctypes.byref(st))
            return datetime.datetime(st.wYear, st.wMonth, st.wDay, st.wHour, st.wMinute, st.wSecond,
                                     st.wMilliseconds * 1000)
        except Exception:
            pass
    return datetime.datetime.now()


def time_zone() -> tuple[str, int]:
    """The computer's time zone as set right now: its name (in Windows' words, summer time or not) and how
    far ahead of UTC it is, in minutes."""
    if IS_WINDOWS:
        try:
            tz = _DYNAMIC_TIME_ZONE_INFORMATION()
            which = ctypes.windll.kernel32.GetDynamicTimeZoneInformation(ctypes.byref(tz))
            if which != 0xFFFFFFFF:
                daylight = which == 2  # TIME_ZONE_ID_DAYLIGHT
                bias = tz.Bias + (tz.DaylightBias if daylight else tz.StandardBias if which == 1 else 0)
                name = (tz.DaylightName if daylight else tz.StandardName) or tz.TimeZoneKeyName
                return name, -bias
        except Exception:
            pass
    import time as _time

    local = _time.localtime()
    return _time.tzname[local.tm_isdst > 0], (local.tm_gmtoff or 0) // 60


def clock_is_12_hour() -> bool:
    """Whether Windows shows times on a 12-hour clock (3:30 PM) rather than a 24-hour one (15:30), going by
    the user's region settings."""
    if IS_WINDOWS:
        try:
            buf = ctypes.create_unicode_buffer(80)
            # LOCALE_NAME_USER_DEFAULT (None), LOCALE_STIMEFORMAT: e.g. "h:mm:ss tt" or "HH:mm:ss"
            if ctypes.windll.kernel32.GetLocaleInfoEx(None, 0x1003, buf, len(buf)):
                pattern, quoted = "", False
                for ch in buf.value:  # ignore literal text in quotes
                    if ch == "'":
                        quoted = not quoted
                    elif not quoted:
                        pattern += ch
                return "h" in pattern and "H" not in pattern
        except Exception:
            pass
    return False


def ui_language() -> str:
    """The language Windows shows its own menus in, as a code such as "de-DE" ("" if it can't be told)."""
    if IS_WINDOWS:
        try:
            buf = ctypes.create_unicode_buffer(85)  # (LOCALE_NAME_MAX_LENGTH)
            lang = ctypes.windll.kernel32.GetUserDefaultUILanguage()
            if ctypes.windll.kernel32.LCIDToLocaleName(lang, buf, len(buf), 0):
                return buf.value
        except Exception:
            pass
        return ""
    import locale

    return (locale.getlocale()[0] or "").replace("_", "-")


def stay_quick() -> None:
    """Ask Windows 11 not to slow this program down while its window isn't the one in use: it would go to the slow
    cores, and its fine timer ticks (see fine_timer) would be ignored."""
    if not IS_WINDOWS:
        return

    class State(ctypes.Structure):
        _fields_ = [("Version", wintypes.ULONG), ("ControlMask", wintypes.ULONG), ("StateMask", wintypes.ULONG)]

    try:
        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        kernel32.SetProcessInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        # ProcessPowerThrottling 4: EXECUTION_SPEED 1 and IGNORE_TIMER_RESOLUTION 4, both off
        state = State(1, 1 | 4, 0)
        if not kernel32.SetProcessInformation(kernel32.GetCurrentProcess(), 4, ctypes.byref(state), ctypes.sizeof(state)):
            state = State(1, 1, 0)  # (Windows 10 knows only the first)
            kernel32.SetProcessInformation(kernel32.GetCurrentProcess(), 4, ctypes.byref(state), ctypes.sizeof(state))
    except (OSError, AttributeError):
        pass


def refresh_rate() -> int:
    """How many times a second the main screen is drawn (60 if Windows doesn't say)."""
    if not IS_WINDOWS:
        return 60
    try:
        user32, gdi32 = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
        user32.GetDC.restype = ctypes.c_void_p
        dc = user32.GetDC(None)
        try:
            rate = gdi32.GetDeviceCaps(ctypes.c_void_p(dc), 116)  # VREFRESH
        finally:
            user32.ReleaseDC(None, ctypes.c_void_p(dc))
        return rate if rate > 1 else 60
    except Exception:
        return 60


def fine_timer(on: bool) -> None:
    """Ask Windows for 1 ms timer ticks (on) or give the request back (off); calls must pair up.

    With the default ticks (about 16 ms) Tk's timers fire every other tick, so animations run at about
    30 frames a second; with 1 ms ticks they get their 60. Only asked for while something moves.
    """
    if not IS_WINDOWS:
        return
    try:
        if on:
            ctypes.windll.winmm.timeBeginPeriod(1)
        else:
            ctypes.windll.winmm.timeEndPeriod(1)
    except Exception:
        pass


def rounds_windows() -> bool:
    """Whether Windows rounds a frameless window's corners and colours its edge when asked (Windows 11)."""
    return IS_WINDOWS and sys.getwindowsversion().build >= 22000


def set_round_corners(widget, small: bool = False) -> None:
    """Windows 11: round the corners of a window that has no frame (popups, the startup animation)."""
    if not IS_WINDOWS:
        return
    try:
        widget.update_idletasks()
        _dwm_set(window_handle(widget), 33, 3 if small else 2)  # DWMWA_WINDOW_CORNER_PREFERENCE: ROUND(SMALL)
    except Exception:
        pass


def set_click_through(widget) -> None:
    """Clicks pass through the window to whatever is under it (for a menu that is fading away)."""
    if not IS_WINDOWS:
        return
    try:
        user32 = ctypes.windll.user32
        user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
        hwnd = window_handle(widget)
        GWL_EXSTYLE, WS_EX_TRANSPARENT, WS_EX_LAYERED = -20, 0x20, 0x80000
        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style | WS_EX_TRANSPARENT | WS_EX_LAYERED)
    except Exception:
        pass


def set_no_activate(widget) -> None:
    """Clicking a window with WS_EX_NOACTIVATE leaves the active window active (as with Windows menus)."""
    if not IS_WINDOWS:
        return
    try:
        user32 = ctypes.windll.user32
        user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
        hwnd = window_handle(widget)
        GWL_EXSTYLE, WS_EX_NOACTIVATE = -20, 0x08000000
        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style | WS_EX_NOACTIVATE)
    except Exception:
        pass


def work_area() -> tuple[int, int, int, int] | None:
    """Screen area not covered by the taskbar: (left, top, right, bottom)."""
    if not IS_WINDOWS:
        return None
    try:
        rect = wintypes.RECT()
        if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):  # SPI_GETWORKAREA
            return rect.left, rect.top, rect.right, rect.bottom
    except Exception:
        pass
    return None


def high_contrast() -> bool:
    """Whether one of Windows' contrast themes is on."""
    if not IS_WINDOWS:
        return False
    try:
        class HIGHCONTRAST(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("dwFlags", wintypes.DWORD), ("scheme", ctypes.c_void_p)]

        info = HIGHCONTRAST(cbSize=ctypes.sizeof(HIGHCONTRAST))
        if ctypes.windll.user32.SystemParametersInfoW(0x0042, info.cbSize, ctypes.byref(info), 0):  # SPI_GETHIGHCONTRAST
            return bool(info.dwFlags & 1)  # HCF_HIGHCONTRASTON
    except Exception:
        pass
    return False


def animations_on() -> bool:
    """Whether Windows' "Animation effects" are on (Settings > Accessibility > Visual effects)."""
    if not IS_WINDOWS:
        return True
    try:
        on = wintypes.BOOL(True)
        if ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(on), 0):  # SPI_GETCLIENTAREAANIMATION
            return bool(on.value)
    except Exception:
        pass
    return True


def shown_theme(name: str) -> str:
    """"dark" or "light", for Settings.theme: "system" is what Windows' own apps are in."""
    if name != "system":
        return name
    if not IS_WINDOWS:
        return "dark"
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
            return "light" if winreg.QueryValueEx(key, "AppsUseLightTheme")[0] else "dark"
    except OSError:
        return "light"  # (Windows before that setting)


def monitor_work_area(x: int, y: int) -> tuple[int, int, int, int] | None:
    """Work area (left, top, right, bottom) of the monitor showing screen point (x, y), or the nearest one."""
    if not IS_WINDOWS:
        return None
    try:
        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                        ("dwFlags", wintypes.DWORD)]

        user32 = ctypes.windll.user32
        user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
        user32.MonitorFromPoint.restype = wintypes.HMONITOR
        user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)]
        monitor = user32.MonitorFromPoint(wintypes.POINT(int(x), int(y)), 2)  # MONITOR_DEFAULTTONEAREST
        info = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
        if monitor and user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            r = info.rcWork
            return r.left, r.top, r.right, r.bottom
    except Exception:
        pass
    return None


_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 0x00000001


def keep_system_awake(enable: bool) -> None:
    """Must always be called from the same (UI) thread."""
    if not IS_WINDOWS:
        return
    try:
        flags = _ES_CONTINUOUS | (_ES_SYSTEM_REQUIRED if enable else 0)
        ctypes.windll.kernel32.SetThreadExecutionState(ctypes.c_uint(flags))
    except Exception:
        pass


def shutdown_computer(delay_seconds: int = 15) -> None:
    # 'shutdown /a' cancels within the delay.
    subprocess.Popen(["shutdown", "/s", "/t", str(int(delay_seconds)), "/c", "Downstream: all downloads finished."])


def sleep_computer() -> None:
    if IS_WINDOWS:
        ctypes.windll.powrprof.SetSuspendState(0, 0, 0)


def open_path(path: str) -> None:
    if IS_WINDOWS:
        os.startfile(path)  # noqa: S606 - opening the user's own downloaded file is the point
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


def hide_file(path: str) -> None:
    """Give a file the Hidden attribute (Explorer leaves it out unless hidden files are shown)."""
    if IS_WINDOWS:
        attrs = ctypes.windll.kernel32.GetFileAttributesW(str(path))
        if attrs != 0xFFFFFFFF:
            ctypes.windll.kernel32.SetFileAttributesW(str(path), attrs | 0x2)  # FILE_ATTRIBUTE_HIDDEN


def reveal_in_folder(path: str) -> None:
    if IS_WINDOWS:
        if os.path.exists(path):
            subprocess.Popen(f'explorer /select,"{os.path.normpath(path)}"')
        else:
            folder = os.path.dirname(path)
            if os.path.isdir(folder):
                os.startfile(folder)
    else:
        open_path(os.path.dirname(path))


def message_beep() -> None:
    if IS_WINDOWS:
        try:
            import winsound

            winsound.MessageBeep(winsound.MB_ICONASTERISK)
        except Exception:
            pass


def play_sound(choice: str) -> None:
    """"" for Windows' own sound, "none" for none, or a .wav file (Windows' own if that isn't there any more)."""
    if choice == "none":
        return
    if IS_WINDOWS and choice and os.path.isfile(choice):
        try:
            import winsound

            winsound.PlaySound(choice, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
            return
        except Exception:
            pass
    message_beep()


def busy_screen() -> bool:
    """A full-screen program, a game or a presentation is in front."""
    if not IS_WINDOWS:
        return False
    state = ctypes.c_int()
    try:
        ok = ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state)) == 0
    except (AttributeError, OSError):
        return False
    return ok and state.value in (2, 3, 4)  # QUNS_BUSY, QUNS_RUNNING_D3D_FULL_SCREEN, QUNS_PRESENTATION_MODE


def icons_changed() -> None:
    """Explorer looks at icons again."""
    if IS_WINDOWS:
        ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)  # SHCNE_ASSOCCHANGED


def top_window(hwnd: int) -> int:
    """The window (with its frame) a widget's is in."""
    user = ctypes.windll.user32
    user.GetAncestor.argtypes, user.GetAncestor.restype = [wintypes.HWND, wintypes.UINT], wintypes.HWND
    return user.GetAncestor(hwnd, 2) or hwnd


def accent_colour() -> str:
    """Windows' accent colour, as #rrggbb ("" if it can't be told)."""
    if not IS_WINDOWS:
        return ""
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\DWM") as key:
            value = int(winreg.QueryValueEx(key, "AccentColor")[0])
    except (OSError, ValueError, TypeError):
        return ""
    return f"#{value & 255:02x}{value >> 8 & 255:02x}{value >> 16 & 255:02x}"  # (it's kept as 0xAABBGGRR)


def delete_file(path: str, to_bin: bool = True) -> bool:
    """Delete a file: to the Recycle Bin, where its drive has one."""
    if not os.path.isfile(path):
        return False
    if IS_WINDOWS and to_bin:
        class FileOp(ctypes.Structure):
            _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", ctypes.c_void_p), ("pTo", ctypes.c_void_p),
                        ("fFlags", ctypes.c_ushort), ("aborted", wintypes.BOOL), ("mappings", ctypes.c_void_p),
                        ("title", wintypes.LPCWSTR)]

        names = ctypes.create_unicode_buffer(os.path.abspath(path) + "\0")  # (a list: ended by two zeros)
        # FO_DELETE; FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI
        op = FileOp(None, 3, ctypes.cast(names, ctypes.c_void_p), None, 0x40 | 0x10 | 0x4 | 0x400, False, None, None)
        if ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op)) == 0 and not op.aborted and not os.path.exists(path):
            return True
    try:
        os.remove(path)
        return True
    except OSError:
        return False


def downloads_folder() -> Path:
    if IS_WINDOWS:
        try:
            import winreg

            key = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
                value, _ = winreg.QueryValueEx(k, "{374DE290-123F-4565-9164-39C4925E467B}")
                path = Path(os.path.expandvars(value))
                if path.is_dir():
                    return path
        except OSError:
            pass
    return Path.home() / "Downloads"


# --------------------------------------------------------------------------- startup registration

_RUN_KEY = r"Microsoft\Windows\CurrentVersion\Run"
_APPROVED_KEY = r"Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"  # (Task Manager's Startup apps switch)
_RUN_VALUE = "Downstream"


def _user_key(path: str) -> str:
    """Under HKEY_CURRENT_USER\\Software, or the tests' own key (as install.py's)."""
    return (os.environ.get("DOWNSTREAM_TEST_REGISTRY") or "Software") + "\\" + path


def launch_target() -> tuple[str, list[str]]:
    """The program and arguments that start this copy of Downstream (the .exe, or Python and the script)."""
    if getattr(sys, "frozen", False):
        return sys.executable, []
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    if pythonw.exists():
        exe = pythonw  # no console window
    return str(exe), [str(Path(__file__).resolve().parent.parent / "Downstream.pyw")]


def launch_command() -> str:
    exe, args = launch_target()
    return " ".join(f'"{part}"' for part in (exe, *args)) + " --minimized"


def launches_at_startup() -> bool:
    """Whether Windows starts this copy when you sign in: its entry is there, for this program, and isn't turned off in
    Task Manager (which marks it off beside the entry, rather than taking it away)."""
    if not IS_WINDOWS:
        return False
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _user_key(_RUN_KEY)) as k:
            command = str(winreg.QueryValueEx(k, _RUN_VALUE)[0])
    except OSError:
        return False
    if not command.lower().startswith(f'"{launch_target()[0]}"'.lower()):
        return False  # (another copy's)
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _user_key(_APPROVED_KEY)) as k:
            mark = winreg.QueryValueEx(k, _RUN_VALUE)[0]
    except OSError:
        return True
    return not (isinstance(mark, bytes) and mark[:1] and mark[0] & 1)  # (an odd first byte: turned off)


def set_launch_at_startup(enable: bool) -> None:
    if not IS_WINDOWS:
        return
    import winreg

    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, _user_key(_RUN_KEY), 0, winreg.KEY_SET_VALUE) as k:
        if enable:
            winreg.SetValueEx(k, _RUN_VALUE, 0, winreg.REG_SZ, launch_command())
        else:
            try:
                winreg.DeleteValue(k, _RUN_VALUE)
            except FileNotFoundError:
                pass
    try:  # Task Manager's mark goes too: turned on here, it's on there as well
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _user_key(_APPROVED_KEY), 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, _RUN_VALUE)
    except OSError:
        pass


# --------------------------------------------------------------------------- who is connecting

def process_path(pid: int) -> str | None:
    """Full path of a running program, or None if it can't be read."""
    if not IS_WINDOWS or pid <= 0:
        return None
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                   ctypes.POINTER(wintypes.DWORD)]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return None
        try:
            buf = ctypes.create_unicode_buffer(32768)
            size = wintypes.DWORD(len(buf))
            if k32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                return buf.value
        finally:
            k32.CloseHandle(handle)
    except Exception:
        pass
    return None


def wait_for_process(pid: int, timeout: float) -> bool:
    """Wait for a program to end. True once it has (or if it isn't running), False if it's still there."""
    if not IS_WINDOWS or pid <= 0:
        return True
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        k32.WaitForSingleObject.restype = wintypes.DWORD
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = k32.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
        if not handle:
            return True  # gone already
        try:
            return k32.WaitForSingleObject(handle, int(timeout * 1000)) == 0  # WAIT_OBJECT_0
        finally:
            k32.CloseHandle(handle)
    except Exception:
        return True


def end_process(pid: int) -> bool:
    """End a program at once (one that has been asked to quit, and hasn't)."""
    if not IS_WINDOWS or pid <= 0:
        return False
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = k32.OpenProcess(0x0001, False, pid)  # PROCESS_TERMINATE
        if not handle:
            return False
        try:
            return bool(k32.TerminateProcess(handle, 0))
        finally:
            k32.CloseHandle(handle)
    except Exception:
        return False


def file_version(path: str) -> tuple[int, int, int, int] | None:
    """The version in a program file's Properties (its version resource), or None if it has none."""
    if not IS_WINDOWS:
        return None
    try:
        ver = ctypes.WinDLL("version")
        ver.GetFileVersionInfoSizeW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
        ver.GetFileVersionInfoW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
        ver.VerQueryValueW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p),
                                       ctypes.POINTER(wintypes.UINT)]
        size = ver.GetFileVersionInfoSizeW(path, None)
        if not size:
            return None
        data = ctypes.create_string_buffer(size)
        if not ver.GetFileVersionInfoW(path, 0, size, data):
            return None
        info, length = ctypes.c_void_p(), wintypes.UINT()
        if not ver.VerQueryValueW(data, "\\", ctypes.byref(info), ctypes.byref(length)) or length.value < 52:
            return None
        fixed = (wintypes.DWORD * 13).from_address(info.value)  # VS_FIXEDFILEINFO
        if fixed[0] != 0xFEEF04BD:
            return None
        ms, ls = fixed[2], fixed[3]  # dwFileVersionMS, dwFileVersionLS
        return ms >> 16, ms & 0xFFFF, ls >> 16, ls & 0xFFFF
    except Exception:
        return None


def connection_owner(local_port: int, remote_port: int) -> str | None:
    """The program that owns the loopback TCP connection local_port -> remote_port on this PC.

    The integration server uses this to tell which browser an extension request came from: the
    browser's own connection to us shows up in the system's TCP table with its process ID.
    """
    if not IS_WINDOWS:
        return None
    try:
        import struct

        iphlpapi = ctypes.WinDLL("iphlpapi")
        fn = iphlpapi.GetExtendedTcpTable
        fn.restype = wintypes.DWORD
        fn.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD), wintypes.BOOL, wintypes.ULONG,
                       ctypes.c_int, wintypes.ULONG]
        size = wintypes.DWORD(0)
        for _ in range(5):  # the table can grow between the size query and the read
            buf = ctypes.create_string_buffer(max(size.value, 4))
            # AF_INET = 2, TCP_TABLE_OWNER_PID_CONNECTIONS = 4
            result = fn(buf, ctypes.byref(size), False, 2, 4, 0)
            if result == 0:
                break
            if result != 122:  # ERROR_INSUFFICIENT_BUFFER
                return None
        else:
            return None
        (count,) = struct.unpack_from("<I", buf, 0)
        for i in range(count):
            # MIB_TCPROW_OWNER_PID: state, local addr, local port, remote addr, remote port, pid.
            # Ports sit in the low 16 bits in network byte order.
            _, _, lport, _, rport, pid = struct.unpack_from("<6I", buf, 4 + 24 * i)
            if _net_port(lport) == local_port and _net_port(rport) == remote_port:
                return process_path(pid)
    except Exception:
        pass
    return None


def _net_port(value: int) -> int:
    return ((value & 0xFF) << 8) | ((value >> 8) & 0xFF)


# --------------------------------------------------------------------------- sparse files

def make_sparse(fileobj) -> bool:
    """Mark a file sparse so writes far into it don't force NTFS to zero-fill the gap first."""
    if not IS_WINDOWS:
        return True
    try:
        import msvcrt

        handle = msvcrt.get_osfhandle(fileobj.fileno())
        returned = wintypes.DWORD(0)
        FSCTL_SET_SPARSE = 0x000900C4
        ok = ctypes.windll.kernel32.DeviceIoControl(
            wintypes.HANDLE(handle), FSCTL_SET_SPARSE, None, 0, None, 0, ctypes.byref(returned), None
        )
        return bool(ok)
    except Exception:
        return False


def set_file_size(fileobj, size: int) -> None:
    """Make a new file that long at once, with nothing written. (On Windows, truncate() writes zeros all the
    way instead: half a minute for 30 GB, with the server's connection waiting meanwhile.) OSError if it can't."""
    if not IS_WINDOWS:
        fileobj.truncate(size)
        return
    import msvcrt

    end = ctypes.c_longlong(size)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    FILE_END_OF_FILE_INFO = 6
    if not kernel32.SetFileInformationByHandle(
            wintypes.HANDLE(msvcrt.get_osfhandle(fileobj.fileno())), FILE_END_OF_FILE_INFO, ctypes.byref(end),
            ctypes.sizeof(end)):
        raise ctypes.WinError(ctypes.get_last_error())


# --------------------------------------------------------------------------- secret storage (DPAPI)

if IS_WINDOWS:

    class _Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi(data: bytes, protect: bool) -> bytes:
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    buf = ctypes.create_string_buffer(data, len(data))
    blob_in = _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    blob_out = _Blob()
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    ok = fn(ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out))
    if not ok:
        raise OSError("DPAPI call failed")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def protect_secret(text: str) -> str:
    """Encrypt for the current Windows user. Elsewhere this is only obfuscation."""
    if not text:
        return ""
    raw = text.encode("utf-8")
    if IS_WINDOWS:
        try:
            return "dpapi:" + base64.b64encode(_dpapi(raw, True)).decode("ascii")
        except OSError:
            pass
    return "b64:" + base64.b64encode(raw).decode("ascii")


def unprotect_secret(value: str) -> str:
    if not value:
        return ""
    try:
        kind, _, payload = value.partition(":")
        data = base64.b64decode(payload)
        if kind == "dpapi" and IS_WINDOWS:
            return _dpapi(data, False).decode("utf-8")
        if kind == "b64":
            return data.decode("utf-8")
    except Exception:
        pass
    return ""
