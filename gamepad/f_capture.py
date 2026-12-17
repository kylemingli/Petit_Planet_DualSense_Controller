"""测试用：实际发出键盘 F 时，静默截取整屏 PNG（原始分辨率，最多 100 张）。"""
from __future__ import annotations

import threading
import time
from pathlib import Path

CAPTURE_DELAY_SECONDS = 0.25
MAX_SHOTS = 100


def default_directory() -> Path:
    return Path.home() / "Pictures" / "PetitPad截图" / "f按键(A)"


class FKeyCapture:
    """F 键按下瞬间触发一次延迟截图；同一时刻只允许一张在途。"""

    def __init__(self, directory: Path | None = None) -> None:
        self._directory = directory
        self._lock = threading.Lock()
        self._pending = False
        self.enabled = False

    def directory(self) -> Path:
        return self._directory or default_directory()

    def request(self) -> None:
        if not self.enabled:
            return
        with self._lock:
            if self._pending:
                return
            self._pending = True
        threading.Thread(target=self._capture, daemon=True).start()

    def _capture(self) -> None:
        try:
            time.sleep(CAPTURE_DELAY_SECONDS)
            from PIL import ImageGrab

            folder = self.directory()
            folder.mkdir(parents=True, exist_ok=True)
            if len(list(folder.glob("*.png"))) >= MAX_SHOTS:
                return
            image = ImageGrab.grab(all_screens=True)
            number = self._next_number(folder)
            image.save(folder / f"{number:04d}.png", format="PNG")
        except Exception:
            pass
        finally:
            with self._lock:
                self._pending = False

    @staticmethod
    def _next_number(folder: Path) -> int:
        highest = 0
        for path in folder.glob("*.png"):
            try:
                highest = max(highest, int(path.stem))
            except ValueError:
                continue
        return highest + 1
