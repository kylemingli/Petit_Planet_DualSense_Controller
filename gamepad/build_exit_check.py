"""建造层短按 Esc 退出检测：延迟 1.5s 截图，看普通层 HUD 标志是否出现。

短按 Esc（build_cancel）在建造层里只发一次 Esc，游戏可能因此退回普通层，
但程序原先只从长按 B（phone）判断退出，导致 _build_mode 残留、按键不复位。
这里在建造层短按 Esc 后做一次延迟截图：出现普通层标志（Esc / Q C Enter /
背包任一，与对话层同一套模板）即认为已回到普通层。
"""
from __future__ import annotations

import threading
import time

try:
    from PIL import ImageGrab

    AVAILABLE = True
except Exception:  # 精简构建 / 缺 Pillow
    ImageGrab = None
    AVAILABLE = False

from .dialogue_layer import _bag_hud_present, _bl_hud_present, _esc_present
from .sink import foreground_game_client

CHECK_DELAY = 1.5


class BuildExitCheck:
    """一次只允许一个检查在途；检查中再次短按 Esc 直接忽略。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pending_at: float | None = None
        self._result = False

    def request(self, now: float | None = None) -> None:
        if not AVAILABLE:
            return
        with self._lock:
            if self._pending_at is not None:
                return
            self._pending_at = time.monotonic() if now is None else now

    def cancel(self) -> None:
        with self._lock:
            self._pending_at = None
            self._result = False

    def take_result(self) -> bool:
        with self._lock:
            result, self._result = self._result, False
        return result

    def tick(self, now: float) -> None:
        with self._lock:
            pending = self._pending_at
        if pending is None or now - pending < CHECK_DELAY:
            return
        with self._lock:
            self._pending_at = None
        try:
            bounds = foreground_game_client()
            if bounds is None:
                return
            image = ImageGrab.grab(bbox=bounds, all_screens=True).convert("RGB")
            gray = image.convert("L")
            w, h = gray.size
            if _esc_present(gray, w, h) or _bl_hud_present(gray, w, h) or _bag_hud_present(gray, w, h):
                with self._lock:
                    self._result = True
        except Exception:
            pass

    def run(self, stop: threading.Event) -> None:
        while not stop.is_set():
            try:
                self.tick(time.monotonic())
            except Exception:
                pass
            stop.wait(0.05)
