# SPDX-License-Identifier: GPL-3.0-only
"""Global hotkey -> copy hovered item in the game -> read clipboard.

Same approach as Awakened PoE Trade / Exiled Exchange 2: we only send the game's
own copy shortcut (Ctrl+C, or Ctrl+Alt+C for the advanced text with tiers) and
read the Windows clipboard. No memory reading, no packet inspection.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Callable
from typing import Any

_LOG = logging.getLogger(__name__)


def foreground_window_title() -> str:
    if os.name != "nt":
        return ""
    import ctypes

    user32 = ctypes.windll.user32
    hwnd = user32.GetForegroundWindow()
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


class ItemCopier:
    """Listens for the hotkey (and optionally Alt+left click) and calls `on_item(text)`."""

    def __init__(
        self,
        get_settings: Callable[[], Any],
        on_item: Callable[..., None],
        on_error: Callable[[str], None],
        get_positions: Callable[[], dict[str, list[int]]] | None = None,
        on_sweep: Callable[[list[tuple[str, str | None]]], None] | None = None,
    ) -> None:
        self._get_settings = get_settings
        self._on_item = on_item
        self._on_error = on_error
        self._get_positions = get_positions or (lambda: {})
        self._on_sweep = on_sweep
        self._kb_listener: Any = None
        self._mouse_listener: Any = None
        self._busy = threading.Lock()
        self._alt_down = False

    # -- lifecycle --
    def start(self) -> None:
        from pynput import keyboard, mouse

        s = self._get_settings()
        self.stop()
        keys = {s.hotkey: self.trigger}
        sweep_key = getattr(s, "sweep_hotkey", "")
        if sweep_key and sweep_key != s.hotkey and self._on_sweep:
            keys[sweep_key] = lambda: threading.Thread(target=self.sweep, daemon=True).start()
        try:
            self._kb_listener = keyboard.GlobalHotKeys(keys)
            self._kb_listener.start()
        except ValueError as exc:
            self._on_error(f"熱鍵格式錯誤：{', '.join(keys)}（{exc}）")
        self._mouse_mode = getattr(s, "mouse_trigger", "none") or "none"
        if s.alt_click and self._mouse_mode == "none":
            self._mouse_mode = "alt_left"
        if self._mouse_mode != "none":
            self._alt_watch = keyboard.Listener(
                on_press=self._on_press, on_release=self._on_release
            )
            self._alt_watch.start()
            self._mouse_listener = mouse.Listener(on_click=self._on_click)
            self._mouse_listener.start()

    def stop(self) -> None:
        for name in ("_kb_listener", "_mouse_listener", "_alt_watch"):
            lst = getattr(self, name, None)
            if lst is not None:
                lst.stop()
                setattr(self, name, None)

    # -- alt+click --
    def _on_press(self, key: Any) -> None:
        from pynput import keyboard

        if key in (keyboard.Key.alt, keyboard.Key.alt_l, keyboard.Key.alt_r, keyboard.Key.alt_gr):
            self._alt_down = True

    def _on_release(self, key: Any) -> None:
        from pynput import keyboard

        if key in (keyboard.Key.alt, keyboard.Key.alt_l, keyboard.Key.alt_r, keyboard.Key.alt_gr):
            self._alt_down = False

    def _on_click(self, x: int, y: int, button: Any, pressed: bool) -> None:
        from pynput import mouse

        if not pressed:
            return
        mode = getattr(self, "_mouse_mode", "none")
        hit = (
            (mode == "alt_left" and button == mouse.Button.left and self._alt_down)
            or (mode == "x1" and button == getattr(mouse.Button, "x1", None))
            or (mode == "x2" and button == getattr(mouse.Button, "x2", None))
        )
        if hit:
            threading.Thread(target=self.trigger, daemon=True).start()

    # -- copy --
    def trigger(self) -> None:
        if not self._busy.acquire(blocking=False):
            return
        try:
            s = self._get_settings()
            title = foreground_window_title()
            wanted = [t.strip() for t in (s.game_window_title or "").split("|") if t.strip()]
            if os.name == "nt" and wanted and not any(t in title for t in wanted):
                return
            pos = _mouse_pos()
            text = self.copy_item(s)
            if text:
                self._on_item(text, pos)
            else:
                self._on_error("沒有讀到物品（滑鼠要停在物品上；或遊戲沒有回應複製）")
        except Exception as exc:  # noqa: BLE001
            _LOG.exception("copy failed")
            self._on_error(f"讀取物品失敗：{exc}")
        finally:
            self._busy.release()

    def _in_game(self, s: Any) -> bool:
        title = foreground_window_title()
        wanted = [t.strip() for t in (s.game_window_title or "").split("|") if t.strip()]
        return not (os.name == "nt" and wanted and not any(t in title for t in wanted))

    def sweep(self, hover_s: float = 0.12) -> None:
        """Read every equipped item: hover each remembered slot position and copy it.

        Only moves the cursor and sends the game's copy shortcut; no clicks.
        """
        if not self._busy.acquire(blocking=False):
            return
        try:
            import pyperclip
            from pynput.mouse import Controller as Mouse

            s = self._get_settings()
            if not self._in_game(s):
                return
            pos = self._get_positions()
            if not pos:
                self._on_error(
                    "還不知道裝備格的位置：開著裝備欄，用一般熱鍵逐格讀一次，之後就能一鍵讀全身"
                )
                return
            mouse = Mouse()
            start_pos = mouse.position
            before = _safe_paste(pyperclip)
            out: list[tuple[str, str | None]] = []
            try:
                for slot, xy in pos.items():
                    mouse.position = (int(xy[0]), int(xy[1]))
                    time.sleep(hover_s)
                    out.append((slot, self.copy_item(s, restore=False)))
            finally:
                mouse.position = start_pos
                if s.restore_clipboard and before is not None:
                    threading.Timer(0.15, lambda: pyperclip.copy(before)).start()
            if self._on_sweep:
                self._on_sweep(out)
        except Exception as exc:  # noqa: BLE001
            _LOG.exception("sweep failed")
            self._on_error(f"一鍵讀全身失敗：{exc}")
        finally:
            self._busy.release()

    def copy_item(self, s: Any, timeout: float = 0.6, restore: bool = True) -> str | None:
        import pyperclip
        from pynput.keyboard import Controller, Key

        kb = Controller()
        before = _safe_paste(pyperclip)
        marker = f"__POE2BUYER_{time.time_ns()}"
        pyperclip.copy(marker)

        # Release the user's hotkey modifiers first so the game sees a clean chord.
        for k in (Key.shift, Key.ctrl, Key.alt):
            kb.release(k)
        mods = [Key.ctrl] + ([Key.alt] if "alt" in s.copy_keys.lower() else [])
        for k in mods:
            kb.press(k)
        kb.press("c")
        kb.release("c")
        for k in reversed(mods):
            kb.release(k)

        deadline = time.monotonic() + timeout
        text: str | None = None
        while time.monotonic() < deadline:
            time.sleep(0.03)
            cur = _safe_paste(pyperclip)
            if cur and cur != marker:
                text = cur
                break
        if restore and s.restore_clipboard and before is not None:
            # Give the game a moment, then put the user's clipboard back.
            threading.Timer(0.15, lambda: pyperclip.copy(before)).start()
        return text


def _mouse_pos() -> tuple[int, int] | None:
    try:
        from pynput.mouse import Controller

        x, y = Controller().position
        return (int(x), int(y))
    except Exception:  # noqa: BLE001
        return None


def _safe_paste(pyperclip: Any) -> str | None:
    try:
        return pyperclip.paste()
    except Exception:  # noqa: BLE001
        return None
