"""对话层（测试版）：感知键盘 F 后 500ms 截图识别，确认进入对话层。

规则（经用户确认）：
- 只在普通层触发（建造层 / 旧菜单层不触发）。
- F 发出后等 500ms 再截图；识别条件 = 无普通层标志 + 白色聊天气泡，连续两帧一致才进入。
- 普通层标志：Esc 键帽（模板匹配）或 左下角 Q C Enter 一排；任一可见即普通层。
- 对话层内：普通层标志出现 → 退出；气泡与胶囊都连续两帧不存在 → 退出。
- 胶囊坐标只用于 ↑/↓ 跳光标；没有胶囊时不移动光标。
- 图片分析全部基于原始分辨率，不缩放；胶囊按固定填充色分行，避免暗场景粘连。
"""
from __future__ import annotations

import base64
import threading
import time
import zlib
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
ESC_BOX = (24 / 1680, 4 / 1050, 84 / 1680, 38 / 1050)
BUBBLE_BOX = (0.28, 0.70, 0.72, 0.95)
CAPSULE_BOX = (0.668, 0.374, 1.0, 0.74)
# 普通层固定标志：左下角 Q C Enter 一排（对话层会隐藏）。
BOTTOM_LEFT_BOX = (0.0, 0.90, 0.16, 1.0)
BOTTOM_LEFT_WHITE_MIN = 0.05

# Esc 键帽模板（60x34 灰阶，来自 1680x1050 参考截图），模板匹配才不会被
# 「暗背景+亮窗」这类画面骗过（纯亮度阈值在暗场景会误判有 Esc）。
ESC_NCC_MIN = 0.5
_ESC_TEMPLATE_B64 = (
    "eNqVlflPG0cUgP+7hZgrB4Q04jIhaTgMtoyBOo7BMbGoSEhStW7jtgltKKH42Jm9D+9iU+xyBIoRQk2llFJgKypVKEhNf+"
    "2b8W5EVBrBZ8mWn+eb9/xmdkbiOYwRm0kmk+lUKp1Kp9kMyyLMCYAoybIoCjyAkWhmdVXkMcYcx2GEEJbIF4QzqVQSvAzAstQlgigr"
    "qiKBLEAGeS6b1WUBNA6XJZgU5oHENuCBiRBMjXlIrKiqLJFsSJozDHBhFo7WipDICxzYxEeIpdCa4QWpBVGWNUURefhRys4"
    "ZuipBLh5khFkE9QA8jx4M9QDdZeCzp9fj6e7x9FI88JPH6/MG77GQGCYledmyKyQaq1ynoar+kcBRWESaInCZSI3r1AwlSZ8"
    "xKRpBy+5dOL3qqr0DCTFtFqHRdRYapsoi6SqOOdFOn7eP4vW1vEcOcKRauo78DScYzM3bKN3vcZsw2QQIGboi19uxc4Ely0b/k"
    "Pkvlfa4ao6Ui3BuTpebbJXpX7JKdAF4dJP5f7k2SbYtYn/M5wzbrSDugq+F0HrxJLfCdmczNO+L1dXV1nKIoa73HFBVwTD+BJ"
    "JF9kmIYa5GJ5GMn92/zpQH1sQTwJdfLeeXVtqOuYtPKYOMl4e/vWstDzEtiVXag6zHdqt9fspirpQ77pZZGWTGX1nqp588znQy4"
    "xuWlcdCYbrRcft8lGIxv33tmLu/vl4qlQqDzNjPVtLf3thR35yyrOf9ze2BMcZ26/48oswvb/114/j/HQ4CoV6mK727M48fB5gu"
    "3VoL282y3T8OD18DxvLGwTuu12lqX0LbtPaVYI9prQTfcWsPbNdc3OoohyqpO0AeY4+n011X23131rKeXOOt375oYZjGkLO+1f"
    "uvD0nNWd0sXrL3SyXsq5d5ylwwmrgzEIjvWlM1id+t0kw8/jzV5mzKo0PqapqebXdit1acPbkenni5ubT0i7X1yNWP92msGLSH"
    "uf9+8+YfQFM0bfityznw4ftc4aeNF1ocFiHw1FjbXDO+/cge5i+W0RRVQ86j39TubqW0uVtdHQPhkVDPeRK/3BeK3PZctkfV+C"
    "OEkREFjmA1Vn2WZ//6+ATh4UNZkiQl7T+D3MUuUObnJYnKsUunNC/cmlFsDHrCirLORVtqr3xwhQDv9efr6lrdbnfDxYarx6hp"
    "7p9kJbhadF1V8zPQUmKrqpbPcRlELhcWTQ/4PZ69o6OD8DA2VVV3MPHt4UgE2+4E5hBZEhlKKOYEFk4iuJS+6S+7v4ajnAk7wM"
    "aQRkdGo9ExTVVVw5zy0TOWw4IkS9kfClkENpua9Jfd7fBdznybNWt+Fol892w09sBQFDNyc5DNkBsMbgcRLtt8MS/CZZz++mT38"
    "2iksLfz/ejHs4ZiGjNeqDCdScPhA7etKBgLBYPPnOhCnaHh6Z3tV3uJSEyBqBn/F/m8O98="
)
_ESC_TEMPLATE = None
_ESC_TEMPLATE_FAILED = False

BUBBLE_MIN = 0.35
# 胶囊填充色固定（实测 RGB 53,46,42），按颜色容差找；暗场景背景色差更大，不能用亮度。
CAPSULE_FILL = (53, 46, 42)
CAPSULE_FILL_TOLERANCE = 10
CAPSULE_MIN_RUN = 30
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
    hud: bool
    bubble: bool
    capsule_points: list[tuple[int, int]]


def _esc_template():
    global _ESC_TEMPLATE, _ESC_TEMPLATE_FAILED
    if _ESC_TEMPLATE is None and not _ESC_TEMPLATE_FAILED and Image is not None:
        try:
            raw = zlib.decompress(base64.b64decode(_ESC_TEMPLATE_B64))
            _ESC_TEMPLATE = Image.frombytes("L", (60, 34), raw)
        except Exception:
            _ESC_TEMPLATE_FAILED = True
    return _ESC_TEMPLATE


def _esc_present(gray, w: int, h: int) -> bool:
    template = _esc_template()
    if template is None:
        return False
    x0, y0, x1, y1 = ESC_BOX
    box = (int(w * x0), int(h * y0), int(w * x1), int(h * y1))
    if box[2] <= box[0] or box[3] <= box[1]:
        return False
    patch = gray.crop(box).resize(template.size)
    tpix = list(template.getdata())
    ppix = list(patch.getdata())
    n = len(tpix)
    if not n:
        return False
    tm = sum(tpix) / n
    pm = sum(ppix) / n
    cov = 0.0
    tvar = 0.0
    pvar = 0.0
    for a, b in zip(tpix, ppix):
        da = a - tm
        db = b - pm
        cov += da * db
        tvar += da * da
        pvar += db * db
    if tvar <= 0 or pvar <= 0:
        return False
    return cov / (tvar * pvar) ** 0.5 >= ESC_NCC_MIN


def _bl_hud_present(gray, w: int, h: int) -> bool:
    """左下角 Q C Enter 一排是普通层固定标志；对话层会隐藏。"""
    x0, y0, x1, y1 = BOTTOM_LEFT_BOX
    bx0, bx1 = int(w * x0), int(w * x1)
    by0, by1 = int(h * y0), int(h * y1)
    total = white = 0
    for y in range(by0, by1, 2):
        for x in range(bx0, bx1, 2):
            total += 1
            if gray.getpixel((x, y)) >= 200:
                white += 1
    return total > 0 and white / total >= BOTTOM_LEFT_WHITE_MIN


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
    """返回图像坐标系下按 y 排序的胶囊中心。

    按行找「足够长的胶囊填充色连续段」再分行，不用连通域：
    暗场景里背景和胶囊颜色接近，连通域会粘成一大块；按行最大连续长度就能分开。
    """
    rx0, ry0, rx1, ry1 = CAPSULE_BOX
    x0, x1 = int(w * rx0), int(w * rx1)
    y0, y1 = int(h * ry0), int(h * ry1)
    if x1 - x0 < 20 or y1 - y0 < 20:
        return []
    sx = w / 1680.0
    sy = h / 1050.0
    fr, fg, fb = CAPSULE_FILL
    tol = CAPSULE_FILL_TOLERANCE
    min_run = max(10, int(CAPSULE_MIN_RUN * sx))
    px = rgb.load()
    rows: list[tuple[int, int, int]] = []
    for y in range(y0, y1):
        best = 0
        best_l = best_r = 0
        run = 0
        start = 0
        for x in range(x0, x1):
            r, g, b = px[x, y]
            if abs(r - fr) <= tol and abs(g - fg) <= tol and abs(b - fb) <= tol:
                if run == 0:
                    start = x
                run += 1
                if run > best:
                    best = run
                    best_l = start
                    best_r = x
            else:
                run = 0
        if best >= min_run:
            rows.append((y, best_l, best_r))
    segments: list[list[tuple[int, int, int]]] = []
    for item in rows:
        if segments and item[0] - segments[-1][-1][0] <= 2:
            segments[-1].append(item)
        else:
            segments.append([item])
    min_h = CAPSULE_MIN_HEIGHT_PX * sy
    max_h = CAPSULE_MAX_HEIGHT_PX * sy
    min_w = CAPSULE_MIN_WIDTH_PX * sx
    white = gray.point(lambda v: 255 if v >= 180 else 0)
    centers: list[tuple[int, int]] = []
    for seg in segments:
        top, bottom = seg[0][0], seg[-1][0]
        bh = bottom - top + 1
        if not (min_h <= bh <= max_h):
            continue
        left = min(s[1] for s in seg)
        right = max(s[2] for s in seg)
        bw = right - left + 1
        if bw < min_w:
            continue
        white_count = white.crop((left, top, right + 1, bottom + 1)).histogram()[255]
        if white_count < CAPSULE_TEXT_MIN_PX * sx * sy:
            continue
        if white_count / (bw * bh) < CAPSULE_TEXT_DENSITY_MIN:
            continue
        centers.append(((left + right) // 2, (top + bottom) // 2))
    centers.sort(key=lambda p: p[1])
    return centers


def analyze(rgb) -> Detection:
    w, h = rgb.size
    gray = rgb.convert("L")
    hud = _esc_present(gray, w, h) or _bl_hud_present(gray, w, h)
    bubble = _bubble_present(rgb, w, h)
    if hud:
        return Detection("normal", True, bubble, [])
    # 没有气泡也可能存在胶囊（用户确认），退出判定需要胶囊信息。
    capsules = _capsule_centers(rgb, gray, w, h)
    if bubble:
        return Detection("dialog", False, bubble, capsules)
    return Detection("normal", False, bubble, capsules)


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
        if result.hud:
            self._exit("dialog_exit_hud")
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
                got.hud,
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
