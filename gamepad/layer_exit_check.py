"""统一的层退出检查：B 短按发出 Esc 后，确认是否已回到普通层（主界面）。

建造层与烹饪层共用这一套：按普通层 HUD 特征（Esc / Q C Enter / 背包）判断，
延迟后连续两帧命中才确认，超时未命中则保持当前层的按键映射。
长按 B 是无条件复位，不走这里。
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

# 与 F 识别类似：延迟后截图，连续两帧确认主界面。
CHECK_DELAY = 0.3
CHECK_INTERVAL = 0.1
CHECK_CONFIRM = 2
CHECK_TIMEOUT = 1.5


def normal_layer_present(image) -> bool:
    """截图里是否出现普通层 HUD 特征（Esc / Q C Enter / 背包任一）。"""
    try:
        gray = image.convert("L")
        w, h = gray.size
        return bool(
            _esc_present(gray, w, h)
            or _bl_hud_present(gray, w, h)
            or _bag_hud_present(gray, w, h)
        )
    except Exception:
        return False


class LayerExitCheck:
    """一次只跑一个退出检查；重复请求会从最新一次短按重新计时。"""

    def __init__(self, probe=None) -> None:
        # probe 仅供测试注入；生产环境用前台游戏窗口截图。
        self._probe = probe
        self._lock = threading.Lock()
        self._pending_at: float | None = None
        self._start_at = 0.0
        self._next_at = 0.0
        self._until = 0.0
        self._positive = 0
        self._result = False

    def _available(self) -> bool:
        return self._probe is not None or AVAILABLE

    def request(self, now: float | None = None) -> None:
        if not self._available():
            return
        now = time.monotonic() if now is None else now
        with self._lock:
            start = now + CHECK_DELAY
            self._pending_at = start
            self._start_at = start
            self._next_at = start
            self._until = now + CHECK_TIMEOUT
            self._positive = 0
            self._result = False

    def cancel(self) -> None:
        with self._lock:
            self._pending_at = None
            self._positive = 0
            self._result = False

    def take_result(self) -> bool:
        with self._lock:
            result, self._result = self._result, False
        return result

    def _sample(self) -> bool:
        if self._probe is not None:
            try:
                return bool(self._probe())
            except Exception:
                return False
        if ImageGrab is None:
            return False
        try:
            bounds = foreground_game_client()
            if bounds is None:
                return False
            image = ImageGrab.grab(bbox=bounds, all_screens=True).convert("RGB")
            return normal_layer_present(image)
        except Exception:
            return False

    def tick(self, now: float) -> None:
        with self._lock:
            if self._pending_at is None:
                return
            if now < self._start_at or now < self._next_at:
                return
            if now >= self._until:
                self._pending_at = None
                self._positive = 0
                return
            self._next_at = now + CHECK_INTERVAL
        ok = self._sample()
        with self._lock:
            if self._pending_at is None:
                return
            if ok:
                self._positive += 1
                if self._positive >= CHECK_CONFIRM:
                    self._result = True
                    self._pending_at = None
            else:
                self._positive = 0

    def run(self, stop: threading.Event) -> None:
        while not stop.wait(0.05):
            try:
                self.tick(time.monotonic())
            except Exception:
                pass
