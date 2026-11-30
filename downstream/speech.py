"""Reading notifications aloud, with the voice Windows has (its speech API, SAPI)."""

from __future__ import annotations

import ctypes
import logging
import queue
import re
import threading

from .winapi import IS_WINDOWS

log = logging.getLogger(__name__)

_CLSID_SPVOICE = "{96749377-3391-11D2-9EE3-00C04F797396}"
_IID_ISPVOICE = "{6C44DF74-72B9-4992-A1EC-EF996E0422D4}"
# ISpVoice's methods, by their place in its vtable.
_SPEAK, _SET_VOLUME, _WAIT = 20, 30, 32
_ASYNC, _PURGE, _NOT_XML = 1, 2, 16
LONGEST = 400  # characters of a notification that are read


def spoken(title: str, message: str) -> str:
    """What to say for a notification: a sentence each, without the marks that only mean something on screen."""
    parts = [re.sub(r"[\s·›…“”]+", " ", part).strip(" .") for part in (title, *message.split("\n"))]
    return ". ".join(p for p in parts if p)[:LONGEST]


class Speaker:
    """Says things one after another on a thread of its own, which starts with the first of them."""

    def __init__(self, volume: int = 100):
        self.volume = volume
        self.error = ""
        self._queue: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def say(self, text: str) -> None:
        if not text or not IS_WINDOWS:
            return
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, daemon=True, name="ds-speech")
                self._thread.start()
        while self._queue.qsize() > 3:  # it's behind: what's new matters more
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break
        self._queue.put(text)

    def stop(self) -> None:
        """Say no more (what's being said is cut short)."""
        with self._lock:
            thread, self._thread = self._thread, None
        if thread is not None:
            self._queue.put(None)

    def _run(self) -> None:
        from .com import Apartment, create_instance

        mine = threading.current_thread()
        with Apartment():
            try:
                voice = create_instance(_CLSID_SPVOICE, _IID_ISPVOICE)
            except OSError as e:
                self.error = str(e)
                log.warning("No voice to read notifications with: %s", e)
                return
            with voice:
                def speak(text: str, flags: int) -> None:
                    voice.call(_SPEAK, (ctypes.c_wchar_p, ctypes.c_ulong, ctypes.c_void_p), text, flags, None)

                try:
                    voice.call(_SET_VOLUME, (ctypes.c_ushort,), max(0, min(100, self.volume)))
                    while (text := self._queue.get()) is not None and self._thread is mine:
                        speak(text, _ASYNC | _NOT_XML)
                        # (S_FALSE while it's still talking; HRESULT as a plain number, as that isn't an error)
                        while self._thread is mine and voice.call(_WAIT, (ctypes.c_ulong,), 200,
                                                                  restype=ctypes.c_long) == 1:
                            pass
                    speak("", _ASYNC | _PURGE | _NOT_XML)
                except OSError as e:  # no sound device, or no voice installed
                    self.error = str(e)
                    log.warning("Couldn't read a notification aloud: %s", e)
