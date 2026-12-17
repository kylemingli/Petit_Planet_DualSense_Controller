"""对话层（测试版）：感知键盘 F 后 500ms 截图识别，确认进入对话层。

规则（经用户确认）：
- 只在普通层触发（建造层 / 旧菜单层不触发）。
- F 发出后等 500ms 再截图；识别条件 = 无 Esc + 白色聊天气泡，连续两帧一致才进入。
- 对话层内：Esc 可见 → 退出；气泡与胶囊都连续两帧不存在 → 退出。
- 胶囊坐标只用于 ↑/↓ 跳光标；没有胶囊时不移动光标。
- 图片分析全部基于原始分辨率，不缩放；胶囊判定用「暗 + 低饱和 + 有白字」,
  因为纯灰阶会把同样暗的棕色木墙并进胶囊。
"""
from __future__ import annotations

import threading
import time
from typing import NamedTuple

try:
    from PIL import Image, ImageChops, ImageGrab
    AVAILABLE = True
except Exception:  # 精简构建 / 缺 Pillow
    Image = None
    ImageChops = None
    ImageGrab = None
    AVAILABLE = False

from .sink import foreground_game_client

# 参考分辨率 1680x1050 下标定，运行时按归一化坐标换算。
ESC_BOX = (24 / 1680, 4 / 1050, 82 / 1680, 38 / 1050)
BUBBLE_BOX = (0.28, 0.70, 0.72, 0.95)
CAPSULE_BOX = (0.668, 0.374, 1.0, 0.74)

ESC_DARK_MIN = 0.15
ESC_WHITE_MIN = 0.08
BUBBLE_MIN = 0.35
TRANSITION_DARK_MIN = 0.20
CAPSULE_LUMA = 75
CAPSULE_SAT = 30
CAPSULE_MIN_HEIGHT_PX = 40
CAPSULE_MAX_HEIGHT_PX = 95
CAPSULE_MIN_WIDTH_PX = 100
CAPSULE_TEXT_MIN_PX = 40
CAPSULE_TEXT_DENSITY_MIN = 0.03

ENTRY_DELAY = 0.5
ENTRY_TIMEOUT = 2.5
CONFIRM_FRAMES = 2
ACTIVE_SAMPLE_INTERVAL = 0.30
EXIT_MISS_FRAMES = 2
JUMP_RADIUS_PX = 120


class Detection(NamedTuple):
    state: str
    esc: bool
    bubble: bool
    capsule_points: list[tuple[int, int]]


def _frame_dark_ratio(gray, w: int, h: int) -> float:
    total = dark = 0
    step = 8
    for y in range(0, h, step):
        for x in range(0, w, step):
            total += 1
            if gray.getpixel((x, y)) < 40:
                dark += 1
    return dark / total if total else 0.0


def _esc_present(gray, w: int, h: int) -> bool:
    x0, y0, x1, y1 = ESC_BOX
    bx0, bx1 = int(w * x0), int(w * x1)
    by0, by1 = int(h * y0), int(h * y1)
    if bx1 <= bx0 or by1 <= by0:
        return False
    dark = white = total = 0
    for y in range(by0, by1):
        for x in range(bx0, bx1):
            v = gray.getpixel((x, y))
            total += 1
            if v < 100:
                dark += 1
            elif v > 170:
                white += 1
    if not total:
        return False
    return dark / total >= ESC_DARK_MIN and white / total >= ESC_WHITE_MIN


def _bubble_present(rgb, w: int, h: int) -> bool:
    x0, y0, x1, y1 = BUBBLE_BOX
    bx0, bx1 = int(w * x0), int(w * x1)
    by0, by1 = int(h * y0), int(h * y1)
    total = cream = 0
    for y in range(by0, by1, 4):
        for x in range(bx0, bx1, 4):
            r, g, b = rgb.getpixel((x, y))
            total += 1
            if r >= 225 and g >= 218 and 170 <= b <= 225 and 8 <= r - b <= 45:
                cream += 1
    return total > 0 and cream / total >= BUBBLE_MIN


def _capsule_centers(rgb, gray, w: int, h: int) -> list[tuple[int, int]]:
    """返回图像坐标系下按 y 排序的胶囊中心；半分辨率做连通域，约几十毫秒。"""
    rx0, ry0, rx1, ry1 = CAPSULE_BOX
    x0, x1 = int(w * rx0), int(w * rx1)
    y0, y1 = int(h * ry0), int(h * ry1)
    rw, rh = x1 - x0, y1 - y0
    if rw < 20 or rh < 20:
        return []
    roi = rgb.crop((x0, y0, x1, y1))
    luma = roi.convert("L")
    r, g, b = roi.split()
    maxc = ImageChops.lighter(ImageChops.lighter(r, g), b)
    minc = ImageChops.darker(ImageChops.darker(r, g), b)
    sat = ImageChops.subtract(maxc, minc)
    mask = ImageChops.multiply(
        luma.point(lambda v: 255 if v < CAPSULE_LUMA else 0),
        sat.point(lambda v: 255 if v <= CAPSULE_SAT else 0),
    )
    ds = 2
    sw, sh = max(1, rw // ds), max(1, rh // ds)
    small = mask.resize((sw, sh), Image.BOX)
    data = list(small.getdata())
    on = [v >= 128 for v in data]
    seen = [False] * (sw * sh)
    sx = w / 1680.0
    sy = h / 1050.0
    min_h = CAPSULE_MIN_HEIGHT_PX * sy
    max_h = CAPSULE_MAX_HEIGHT_PX * sy
    min_w = CAPSULE_MIN_WIDTH_PX * sx
    white = gray.point(lambda v: 255 if v >= 180 else 0)
    centers: list[tuple[int, int]] = []
    for start in range(sw * sh):
        if not on[start] or seen[start]:
            continue
        stack = [start]
        seen[start] = True
        min_x = max_x = start % sw
        min_y = max_y = start // sw
        count = 0
        while stack:
            idx = stack.pop()
            count += 1
            cx, cy = idx % sw, idx // sw
            if cx < min_x:
                min_x = cx
            if cx > max_x:
                max_x = cx
            if cy < min_y:
                min_y = cy
            if cy > max_y:
                max_y = cy
            if cx + 1 < sw:
                ni = idx + 1
                if on[ni] and not seen[ni]:
                    seen[ni] = True
                    stack.append(ni)
            if cx > 0:
                ni = idx - 1
                if on[ni] and not seen[ni]:
                    seen[ni] = True
                    stack.append(ni)
            if cy + 1 < sh:
                ni = idx + sw
                if on[ni] and not seen[ni]:
                    seen[ni] = True
                    stack.append(ni)
            if cy > 0:
                ni = idx - sw
                if on[ni] and not seen[ni]:
                    seen[ni] = True
                    stack.append(ni)
        if count < 100:
            continue
        left, right = min_x * ds, max_x * ds
        top, bottom = min_y * ds, max_y * ds
        bw, bh = right - left + 1, bottom - top + 1
        if not (min_h <= bh <= max_h) or bw < min_w:
            continue
        white_count = white.crop((x0 + left, y0 + top, x0 + right + 1, y0 + bottom + 1)).histogram()[255]
        if white_count < CAPSULE_TEXT_MIN_PX * sx * sy:
            continue
        if white_count / (bw * bh) < CAPSULE_TEXT_DENSITY_MIN:
            continue
        centers.append((x0 + (left + right) // 2, y0 + (top + bottom) // 2))
    centers.sort(key=lambda p: p[1])
    return centers


def analyze(rgb) -> Detection:
    w, h = rgb.size
    gray = rgb.convert("L")
    esc = _esc_present(gray, w, h)
    bubble = _bubble_present(rgb, w, h)
    transition = _frame_dark_ratio(gray, w, h) >= TRANSITION_DARK_MIN
    if transition:
        return Detection("transition", esc, bubble, [])
    if esc:
        return Detection("normal", esc, bubble, [])
    # 没有气泡也可能存在胶囊（用户确认），退出判定需要胶囊信息。
    capsules = _capsule_centers(rgb, gray, w, h)
    if bubble:
        return Detection("dialog", esc, bubble, capsules)
    return Detection("normal", esc, bubble, capsules)


class DialogueLayer:
    """对话层状态机；worker 线程按需截图，不阻塞 120Hz 主循环。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.enabled = False
        self.active = False
        self._pending_at: float | None = None
        self._confirm = 0
        self._misses = 0
        self._jump = 0
        self._capsules: list[tuple[int, int]] = []
        self._target: tuple[int, int] | None = None
        self._reset_cursor = False
        self._last_sample = 0.0
        self._reported = ""
        self._last_reported_at = 0.0

    @property
    def pending(self) -> bool:
        return self._pending_at is not None

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = bool(enabled)

    def request_enter(self, now: float | None = None) -> None:
        if not self.enabled:
            return
        with self._lock:
            if self.active or self._pending_at is not None:
                return
            self._pending_at = time.monotonic() if now is None else now
            self._confirm = 0

    def request_jump(self, direction: int) -> None:
        with self._lock:
            if self.active:
                self._jump = 1 if direction >= 0 else -1

    def deactivate(self, reset_cursor: bool = True) -> None:
        with self._lock:
            was_active = self.active
            self.active = False
            self._pending_at = None
            self._confirm = 0
            self._misses = 0
            self._jump = 0
            self._capsules = []
            if was_active and reset_cursor:
                self._reset_cursor = True

    def take_cursor_target(self) -> tuple[int, int] | None:
        with self._lock:
            target, self._target = self._target, None
        return target

    def take_reset_cursor(self) -> bool:
        with self._lock:
            reset, self._reset_cursor = self._reset_cursor, False
        return reset

    def take_report(self) -> str:
        """给界面 / 日志展示最近一次状态变化（节流由调用方处理）。"""
        with self._lock:
            text, self._reported = self._reported, ""
        return text

    # ---- worker 线程 ----
    def tick(self, now: float) -> None:
        if not AVAILABLE:
            return
        if not self.enabled:
            self.deactivate(reset_cursor=False)
            return
        with self._lock:
            pending = self._pending_at
            jump = self._jump
            active = self.active
        if pending is not None:
            if now - pending < ENTRY_DELAY:
                return
            result = self._capture()
            if result is not None and result.state == "dialog":
                self._confirm += 1
                if self._confirm >= CONFIRM_FRAMES:
                    with self._lock:
                        self.active = True
                        self._pending_at = None
                        self._confirm = 0
                        self._misses = 0
                        self._capsules = result.capsule_points
                        self._reported = "dialog_enter"
                return
            if result is not None:
                self._confirm = 0
            if now - pending > ENTRY_TIMEOUT:
                with self._lock:
                    self._pending_at = None
                    self._confirm = 0
            return
        if jump:
            with self._lock:
                self._jump = 0
            result = self._capture()
            if result is not None and result.state == "dialog" and result.capsule_points:
                target = self._pick_target(result.capsule_points, jump)
                if target is not None:
                    with self._lock:
                        self._capsules = result.capsule_points
                        self._target = target
            return
        if not active:
            return
        if now - self._last_sample < ACTIVE_SAMPLE_INTERVAL:
            return
        self._last_sample = now
        result = self._capture()
        if result is None:
            return
        if result.esc:
            self._exit("dialog_exit_esc")
            return
        if result.bubble or result.capsule_points:
            self._misses = 0
            if result.state == "dialog" and result.capsule_points:
                self._capsules = result.capsule_points
            return
        self._misses += 1
        if self._misses >= EXIT_MISS_FRAMES:
            self._exit("dialog_exit_gone")

    def _exit(self, reason: str) -> None:
        with self._lock:
            self.active = False
            self._pending_at = None
            self._confirm = 0
            self._misses = 0
            self._jump = 0
            self._capsules = []
            self._target = None
            self._reset_cursor = True
            self._reported = reason

    def _pick_target(self, points: list[tuple[int, int]], direction: int) -> tuple[int, int] | None:
        from .sink import cursor_pos
        cur_x, cur_y = cursor_pos()
        best_idx = -1
        best_d = JUMP_RADIUS_PX * JUMP_RADIUS_PX
        for i, (x, y) in enumerate(points):
            d = (x - cur_x) ** 2 + (y - cur_y) ** 2
            if d <= best_d:
                best_d = d
                best_idx = i
        if best_idx < 0:
            return points[0] if direction > 0 else points[-1]
        idx = (best_idx + (1 if direction > 0 else -1)) % len(points)
        return points[idx]

    def _capture(self) -> Detection | None:
        try:
            bounds = foreground_game_client()
            if bounds is None:
                return None
            image = ImageGrab.grab(bbox=bounds, all_screens=True).convert("RGB")
            got = analyze(image)
            left, top, _right, _bottom = bounds
            return Detection(
                got.state,
                got.esc,
                got.bubble,
                [(left + x, top + y) for x, y in got.capsule_points],
            )
        except Exception:
            return None

    def run(self, stop: threading.Event) -> None:
        while not stop.is_set():
            try:
                self.tick(time.monotonic())
            except Exception:
                pass
            stop.wait(0.05)
