"""对话层（测试版）：感知键盘 F 后 500ms 截图识别，确认进入对话层。

规则（经用户确认）：
- 只在普通层触发（建造层 / 旧菜单层不触发）。
- F 发出后等 500ms 再截图；识别条件 = 无普通层标志 + 白色聊天气泡，连续两帧一致才进入。
- 普通层标志：Esc 键帽（模板匹配）或 左下角 Q C Enter 一排；任一可见即普通层。
- 对话层内：普通层标志出现 → 退出；按 F 后重新截图发现气泡与胶囊都不存在 → 退出。
- 进入时识别并缓存胶囊坐标；↑/↓ 只用缓存坐标移动光标，不截图；对话层内按 F 才刷新。
- 没有胶囊时不移动光标。
- 图片分析全部基于原始分辨率，不缩放；胶囊用固定填充色掩码 + 开运算 + 连通域过滤。
"""
from __future__ import annotations

import base64
import threading
import time
import zlib
from typing import NamedTuple

try:
    from PIL import Image, ImageChops, ImageFilter, ImageGrab
    AVAILABLE = True
except Exception:  # 精简构建 / 缺 Pillow
    Image = None
    ImageChops = None
    ImageGrab = None
    AVAILABLE = False

from .sink import foreground_game_client

# 参考分辨率 1680x1050 下标定，运行时按归一化坐标换算。
BUBBLE_BOX = (0.28, 0.70, 0.72, 0.95)
CAPSULE_BOX = (0.668, 0.20, 1.0, 0.74)

# 普通层固定标志全部用「文字/键帽模板匹配」：
# Esc 键帽、左下 Q C Enter、右上「背包」。模板来自 1680x1050 参考截图。
ESC_NCC_MIN = 0.5
BL_NCC_MIN = 0.65
BAG_NCC_MIN = 0.45
ESC_BOX = (24 / 1680, 4 / 1050, 84 / 1680, 38 / 1050)
BL_BOX = (35 / 1680, 990 / 1050, 240 / 1680, 1030 / 1050)
BAG_BOX = (1562 / 1680, 2 / 1050, 1640 / 1680, 124 / 1050)
_ESC_TEMPLATE_SIZE = (60, 34)
_BL_TEMPLATE_SIZE = (205, 40)
_BAG_TEMPLATE_SIZE = (78, 122)
_ESC_TEMPLATE_B64 = (
    "eNqVlflPG0cUgP+7hZgrB4Q04jIhaTgMtoyBOo7BMbGoSEhStW7jtgltKKH42Jm9D+9iU+xyBIoRQk2llFJgKypVKEhNf+2b8W5E"
    "VBrBZ8mWn+eb9/xmdkbiOYwRm0kmk+lUKp1Kp9kMyyLMCYAoybIoCjyAkWhmdVXkMcYcx2GEEJbIF4QzqVQSvAzAstQlgigrqiKB"
    "LEAGeS6b1WUBNA6XJZgU5oHENuCBiRBMjXlIrKiqLJFsSJozDHBhFo7WipDICxzYxEeIpdCa4QWpBVGWNUURefhRys4ZuipBLh5k"
    "hFkE9QA8jx4M9QDdZeCzp9fj6e7x9FI88JPH6/MG77GQGCYledmyKyQaq1ynoar+kcBRWESaInCZSI3r1AwlSZ8xKRpBy+5dOL3q"
    "qr0DCTFtFqHRdRYapsoi6SqOOdFOn7eP4vW1vEcOcKRauo78DScYzM3bKN3vcZsw2QQIGboi19uxc4Ely0b/kPkvlfa4ao6Ui3Bu"
    "TpebbJXpX7JKdAF4dJP5f7k2SbYtYn/M5wzbrSDugq+F0HrxJLfCdmczNO+L1dXV1nKIoa73HFBVwTD+BJJF9kmIYa5GJ5GMn92/"
    "zpQH1sQTwJdfLeeXVtqOuYtPKYOMl4e/vWstDzEtiVXag6zHdqt9fspirpQ77pZZGWTGX1nqp588znQy4xuWlcdCYbrRcft8lGIx"
    "v33tmLu/vl4qlQqDzNjPVtLf3thR35yyrOf9ze2BMcZ26/48oswvb/114/j/HQ4CoV6mK727M48fB5gu3VoL282y3T8OD18DxvLG"
    "wTuu12lqX0LbtPaVYI9prQTfcWsPbNdc3OoohyqpO0AeY4+n011X23131rKeXOOt375oYZjGkLO+1fuvD0nNWd0sXrL3SyXsq5d5"
    "ylwwmrgzEIjvWlM1id+t0kw8/jzV5mzKo0PqapqebXdit1acPbkenni5ubT0i7X1yNWP92msGLSHuf9+8+YfQFM0bfityznw4ftc"
    "4aeNF1ocFiHw1FjbXDO+/cge5i+W0RRVQ86j39TubqW0uVtdHQPhkVDPeRK/3BeK3PZctkfV+COEkREFjmA1Vn2WZ//6+ATh4UNZ"
    "kiQl7T+D3MUuUObnJYnKsUunNC/cmlFsDHrCirLORVtqr3xwhQDv9efr6lrdbnfDxYarx6hp7p9kJbhadF1V8zPQUmKrqpbPcRlE"
    "LhcWTQ/4PZ69o6OD8DA2VVV3MPHt4UgE2+4E5hBZEhlKKOYEFk4iuJS+6S+7v4ajnAk7wMaQRkdGo9ExTVVVw5zy0TOWw4IkS9kf"
    "ClkENpua9Jfd7fBdznybNWt+Fol892w09sBQFDNyc5DNkBsMbgcRLtt8MS/CZZz++mT382iksLfz/ejHs4ZiGjNeqDCdScPhA7et"
    "KBgLBYPPnOhCnaHh6Z3tV3uJSEyBqBn/F/m8O98="
)
_BL_TEMPLATE_B64 = (
    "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"
)
_BAG_TEMPLATE_B64 = (
    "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"
    "A7wAZI4lvL0kIjk8glVcJPlfvkSvbA=="
)
_TEMPLATE_CACHE = {}

BUBBLE_MIN = 0.35
# 胶囊填充色固定（实测 RGB 53,46,42），按颜色容差找；暗场景背景色差更大，不能用亮度。
CAPSULE_FILL = (53, 46, 42)
CAPSULE_FILL_TOLERANCE = 10
CAPSULE_MIN_HEIGHT_PX = 40
CAPSULE_MAX_HEIGHT_PX = 95
CAPSULE_MIN_WIDTH_PX = 100
CAPSULE_TEXT_MIN_PX = 40
CAPSULE_TEXT_DENSITY_MIN = 0.03

ENTRY_DELAY = 0.5
ENTRY_TIMEOUT = 2.5
CONFIRM_FRAMES = 2
# 对话层内只有再次按 F（A 也会发 F）时才刷新截图与胶囊；不再定时采样。
REFRESH_DELAY = 0.5
# 缓存为空时按方向键触发一次胶囊识别：0.15s 后截图，失败后 0.5s 冷却。
PROBE_DELAY = 0.15
PROBE_COOLDOWN = 0.5
JUMP_RADIUS_PX = 120


class Detection(NamedTuple):
    state: str
    hud: bool
    bubble: bool
    capsule_points: list[tuple[int, int]]


def _template(name: str, size: tuple[int, int], b64: str):
    if Image is None:
        return None
    if name in _TEMPLATE_CACHE:
        return _TEMPLATE_CACHE[name]
    try:
        raw = zlib.decompress(base64.b64decode(b64))
        img = Image.frombytes("L", size, raw)
    except Exception:
        img = None
    _TEMPLATE_CACHE[name] = img
    return img


def _ncc(gray, box_px, template, minimum: float) -> bool:
    if template is None:
        return False
    x0, y0, x1, y1 = box_px
    if x1 <= x0 or y1 <= y0:
        return False
    patch = gray.crop((x0, y0, x1, y1)).resize(template.size)
    tpix = list(template.getdata())
    ppix = list(patch.getdata())
    n = len(tpix)
    if not n:
        return False
    tm = sum(tpix) / n
    pm = sum(ppix) / n
    cov = tvar = pvar = 0.0
    for a, b in zip(tpix, ppix):
        da = a - tm
        db = b - pm
        cov += da * db
        tvar += da * da
        pvar += db * db
    if tvar <= 0 or pvar <= 0:
        return False
    return cov / (tvar * pvar) ** 0.5 >= minimum


def _box_px(w: int, h: int, box) -> tuple[int, int, int, int]:
    x0, y0, x1, y1 = box
    return (int(w * x0), int(h * y0), int(w * x1), int(h * y1))


def _esc_present(gray, w: int, h: int) -> bool:
    return _ncc(gray, _box_px(w, h, ESC_BOX),
                _template("esc", _ESC_TEMPLATE_SIZE, _ESC_TEMPLATE_B64), ESC_NCC_MIN)


def _bl_hud_present(gray, w: int, h: int) -> bool:
    """左下角 Q C Enter 键帽文字模板匹配（普通层固定标志，对话层隐藏）。"""
    return _ncc(gray, _box_px(w, h, BL_BOX),
                _template("bl", _BL_TEMPLATE_SIZE, _BL_TEMPLATE_B64), BL_NCC_MIN)


def _bag_hud_present(gray, w: int, h: int) -> bool:
    """右上角「背包」文字模板匹配（普通层固定标志）。"""
    return _ncc(gray, _box_px(w, h, BAG_BOX),
                _template("bag", _BAG_TEMPLATE_SIZE, _BAG_TEMPLATE_B64), BAG_NCC_MIN)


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
    return _capsule_scan(rgb, gray, w, h)[0]


def _text_anchor_centers(rgb, gray, w: int, h: int, boxes) -> list[tuple[int, int]]:
    """白字锚点（兜底）：只在白气泡存在、主算法 0 胶囊且出现粘连超限块时调用。

    找「暗底上的白字行」：白像素上下 3~10px 内有胶囊填充色，按行聚成文字行，
    取文字行的中心。背景色接近胶囊导致主算法粘连时，这一路不再依赖整体连通域。
    """
    if not boxes:
        return []
    sx = w / 1680.0
    sy = h / 1050.0
    fr, fg, fb = CAPSULE_FILL
    tol = CAPSULE_FILL_TOLERANCE
    px = rgb.load()
    gpx = gray.load()

    def fill(x: int, y: int) -> bool:
        r, g, b = px[x, y]
        return abs(r - fr) <= tol and abs(g - fg) <= tol and abs(b - fb) <= tol

    lines: list[list] = []
    for bx0, by0, bx1, by1 in boxes:
        cur = None
        for y in range(max(3, by0), min(h - 3, by1)):
            xs = []
            for x in range(max(0, bx0), min(w, bx1)):
                if gpx[x, y] < 180:
                    continue
                if not any(fill(x, y - d) for d in range(3, 11)):
                    continue
                if not any(fill(x, y + d) for d in range(3, 11)):
                    continue
                xs.append(x)
            if len(xs) >= 4:
                if cur is None:
                    cur = [y, y, xs[:]]
                else:
                    cur[1] = y
                    cur[2].extend(xs)
            elif cur is not None:
                lines.append(cur)
                cur = None
        if cur is not None:
            lines.append(cur)
    centers: list[tuple[int, int]] = []
    for top, bottom, xs in lines:
        hh = bottom - top + 1
        if not (10 * sy <= hh <= 40 * sy):
            continue
        left, right = min(xs), max(xs)
        if right - left < 20 * sx:
            continue
        centers.append(((left + right) // 2, (top + bottom) // 2))
    centers.sort(key=lambda p: p[1])
    return centers


def _capsule_scan(rgb, gray, w: int, h: int):
    """返回 (胶囊中心列表, 超限暗色块列表)。

    填充色掩码 → 形态学开运算（断开胶囊之间的暗影细连接）→ 连通域 →
    高度/宽度/白字密度过滤。超限块（高度 > 上限）说明发生了粘连，供白字锚点兜底。
    """
    rx0, ry0, rx1, ry1 = CAPSULE_BOX
    x0, x1 = int(w * rx0), int(w * rx1)
    y0, y1 = int(h * ry0), int(h * ry1)
    rw, rh = x1 - x0, y1 - y0
    if rw < 20 or rh < 20:
        return [], []
    sx = w / 1680.0
    sy = h / 1050.0
    fr, fg, fb = CAPSULE_FILL
    tol = CAPSULE_FILL_TOLERANCE

    def near(ch, target):
        return ch.point(lambda v: 255 if abs(v - target) <= tol else 0)

    r, g, b = rgb.split()
    mask = ImageChops.multiply(
        ImageChops.multiply(near(r, fr), near(g, fg)), near(b, fb),
    )
    roi = mask.crop((x0, y0, x1, y1))
    ds = 2
    sw, sh = max(1, rw // ds), max(1, rh // ds)
    # 先缩到半分辨率再做开运算：全尺寸 MinFilter/MaxFilter(9) 实测约 90ms，
    # 半分辨率 5x5 约 10ms，结果基本一致。
    small0 = roi.resize((sw, sh), Image.BOX)
    binary = small0.point(lambda v: 255 if v >= 128 else 0)
    k = max(3, int(round(5 * sx)) | 1)
    small = binary.filter(ImageFilter.MinFilter(k)).filter(ImageFilter.MaxFilter(k))
    on = [v >= 128 for v in small.getdata()]
    seen = [False] * (sw * sh)
    min_h = CAPSULE_MIN_HEIGHT_PX * sy
    max_h = CAPSULE_MAX_HEIGHT_PX * sy
    min_w = CAPSULE_MIN_WIDTH_PX * sx
    min_white = CAPSULE_TEXT_MIN_PX * sx * sy
    white = gray.point(lambda v: 255 if v >= 180 else 0)
    centers: list[tuple[int, int]] = []
    oversized: list[tuple[int, int, int, int]] = []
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
            if cx + 1 < sw and on[idx + 1] and not seen[idx + 1]:
                seen[idx + 1] = True
                stack.append(idx + 1)
            if cx > 0 and on[idx - 1] and not seen[idx - 1]:
                seen[idx - 1] = True
                stack.append(idx - 1)
            if cy + 1 < sh and on[idx + sw] and not seen[idx + sw]:
                seen[idx + sw] = True
                stack.append(idx + sw)
            if cy > 0 and on[idx - sw] and not seen[idx - sw]:
                seen[idx - sw] = True
                stack.append(idx - sw)
        if count < 100:
            continue
        left, right = min_x * ds, max_x * ds
        top, bottom = min_y * ds, max_y * ds
        bw, bh = right - left + 1, bottom - top + 1
        if bh > max_h:
            # 粘连的超限块：记录给白字锚点兜底。
            oversized.append((x0 + left, y0 + top, x0 + right, y0 + bottom))
            continue
        if bh < min_h or bw < min_w:
            continue
        white_count = white.crop(
            (x0 + left, y0 + top, x0 + right + 1, y0 + bottom + 1)
        ).histogram()[255]
        if white_count < min_white:
            continue
        if white_count / (bw * bh) < CAPSULE_TEXT_DENSITY_MIN:
            continue
        centers.append((x0 + (left + right) // 2, y0 + (top + bottom) // 2))
    centers.sort(key=lambda p: p[1])
    return centers, oversized


def _detect_capsules(rgb, gray, w: int, h: int, bubble: bool | None = None) -> list[tuple[int, int]]:
    """胶囊识别：主算法 + 白字锚点兜底（有粘连超限块时合并去重）。

    bubble 为 None 时只在需要兜底时才检查白气泡（方向键触发的胶囊识别走这条）。
    """
    capsules, oversized = _capsule_scan(rgb, gray, w, h)
    if oversized:
        if bubble is None:
            bubble = _bubble_present(rgb, w, h)
        if bubble:
            for point in _text_anchor_centers(rgb, gray, w, h, oversized):
                if all(abs(point[0] - q[0]) > 20 or abs(point[1] - q[1]) > 20 for q in capsules):
                    capsules.append(point)
            capsules.sort(key=lambda p: p[1])
    return capsules


def analyze(rgb, include_capsules: bool = True) -> Detection:
    w, h = rgb.size
    gray = rgb.convert("L")
    hud = _esc_present(gray, w, h) or _bl_hud_present(gray, w, h) or _bag_hud_present(gray, w, h)
    bubble = _bubble_present(rgb, w, h)
    if hud:
        return Detection("normal", True, bubble, [])
    if include_capsules:
        # 没有气泡也可能存在胶囊（用户确认），退出判定需要胶囊信息。
        capsules = _detect_capsules(rgb, gray, w, h, bubble)
    else:
        capsules = []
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
        self._refresh_at: float | None = None
        self._refresh_capsules = False
        self._refresh_from_f = False
        # 由 daemon 注入：F 键当前是否仍按着（长按 F 跳过截图识别）。
        self.f_held = None
        # 缓存为空时，方向键触发的胶囊识别（一次性、带冷却）。
        self._probe_at: float | None = None
        self._probe_dir = 0
        self._probe_retry_at = 0.0
        self._jump = 0
        self._capsules: list[tuple[int, int]] = []
        self._target: tuple[int, int] | None = None
        self._reset_cursor = False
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
        now = time.monotonic()
        with self._lock:
            if not self.active:
                return
            if self._capsules:
                self._jump = 1 if direction >= 0 else -1
                return
            # 缓存为空：方向键说明玩家已经看到选项，触发一次胶囊识别。
            # 识别在途/刷新在途/冷却中都忽略，避免连续截图。
            if self._probe_at is not None or self._refresh_at is not None:
                return
            if now < self._probe_retry_at:
                return
            self._probe_at = now + PROBE_DELAY
            self._probe_dir = 1 if direction >= 0 else -1

    def request_refresh(self, now: float | None = None, *, capsules: bool = False,
                        from_f: bool = False) -> None:
        """对话层内按 F（含 A 的交互 F）时：稍后重新截图，刷新胶囊/判断退出。

        capsules=True 才做胶囊识别（按 F 时选项可能变化）；推左摇杆等只判断退出，
        跳过胶囊识别可省掉大部分计算。from_f=True 表示由 F 触发：到点时若 F 仍
        按着（长按），跳过这次截图，因为进入对话是点击 F。
        """
        with self._lock:
            if not self.active:
                return
            self._refresh_at = (time.monotonic() if now is None else now) + REFRESH_DELAY
            self._refresh_capsules = capsules
            self._refresh_from_f = from_f

    def deactivate(self, reset_cursor: bool = True) -> None:
        with self._lock:
            was_active = self.active
            self.active = False
            self._pending_at = None
            self._confirm = 0
            self._refresh_at = None
            self._refresh_capsules = False
            self._refresh_from_f = False
            self._probe_at = None
            self._probe_dir = 0
            self._probe_retry_at = 0.0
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
            refresh_at = self._refresh_at
            refresh_capsules = self._refresh_capsules
            probe_at = self._probe_at
            capsules = list(self._capsules)
        if pending is not None:
            if now - pending < ENTRY_DELAY:
                return
            if self.f_held is not None and self.f_held():
                # F 仍按着 = 长按：跳过本次截图识别（进入对话是点击 F）。
                with self._lock:
                    self._pending_at = None
                    self._confirm = 0
                return
            # 进入确认只需要 HUD + 气泡，不做胶囊识别。
            result = self._capture(include_capsules=False)
            if result is not None and result.state == "dialog":
                self._confirm += 1
                if self._confirm >= CONFIRM_FRAMES:
                    with self._lock:
                        self.active = True
                        self._pending_at = None
                        self._confirm = 0
                        self._refresh_at = None
                        self._refresh_capsules = False
                        self._capsules = []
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
            # ↑/↓ 直接用已缓存的胶囊坐标，不截图。
            with self._lock:
                self._jump = 0
            if active and capsules:
                target = self._pick_target(capsules, jump)
                if target is not None:
                    with self._lock:
                        self._target = target
            return
        if active and probe_at is not None and now >= probe_at:
            # 缓存为空时方向键触发的胶囊识别（只算胶囊），识别到这次按键立即跳。
            with self._lock:
                self._probe_at = None
                direction = self._probe_dir
                self._probe_dir = 0
            points = self._capture_capsules()
            if points:
                target = self._pick_target(points, direction)
                with self._lock:
                    self._capsules = points
                    if target is not None:
                        self._target = target
            else:
                with self._lock:
                    self._probe_retry_at = now + PROBE_COOLDOWN
            return
        if not active or refresh_at is None or now < refresh_at:
            return
        with self._lock:
            self._refresh_at = None
            self._refresh_capsules = False
            refresh_from_f = self._refresh_from_f
            self._refresh_from_f = False
        if refresh_from_f and self.f_held is not None and self.f_held():
            return
        result = self._capture(include_capsules=refresh_capsules)
        if result is None:
            return
        if result.hud:
            self._exit("dialog_exit_hud")
            return
        if result.bubble or result.capsule_points:
            if refresh_capsules and result.state == "dialog":
                with self._lock:
                    self._capsules = result.capsule_points
            return
        self._exit("dialog_exit_gone")

    def _exit(self, reason: str) -> None:
        with self._lock:
            self.active = False
            self._pending_at = None
            self._confirm = 0
            self._refresh_at = None
            self._refresh_capsules = False
            self._refresh_from_f = False
            self._probe_at = None
            self._probe_dir = 0
            self._probe_retry_at = 0.0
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

    def _capture_capsules(self) -> list[tuple[int, int]]:
        """只做胶囊识别（方向键触发用），返回屏幕坐标。"""
        try:
            bounds = foreground_game_client()
            if bounds is None:
                return []
            image = ImageGrab.grab(bbox=bounds, all_screens=True).convert("RGB")
            gray = image.convert("L")
            w, h = gray.size
            got = _detect_capsules(image, gray, w, h)
            left, top, _right, _bottom = bounds
            return [(left + x, top + y) for x, y in got]
        except Exception:
            return []

    def _capture(self, include_capsules: bool = True) -> Detection | None:
        try:
            bounds = foreground_game_client()
            if bounds is None:
                return None
            image = ImageGrab.grab(bbox=bounds, all_screens=True).convert("RGB")
            got = analyze(image, include_capsules=include_capsules)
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
