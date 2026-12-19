"""烹饪层（测试版）：F 触发识别，进入烹饪顶层菜单后按固定坐标点击。

规则（经用户确认）：
- 只在普通层由 F 触发识别（建造层 / 旧菜单层不触发）；与对话层同级、互斥。
- 进入特征：简单、烹饪能力（文字）、切换至自由烹饪（文字）、右上 X，四个 NCC 模板
  命中 >= 3 个；F 后等 500ms 截图，两帧确认。（进入时分类一定是简单页，但其它
  分类下前 3 个特征仍命中 3 个，所以简单文字是否变化不影响进入。）
- 进入后分类状态从「简单」开始。按键全部是固定坐标点击：
  * A = 鼠标左键单击（confirm_click）
  * RB + X = 按当前分类顺序点击下一个分类图标（不截图确认）
  * Y = 烹饪能力（整块可点，点文字中心）
  * LT = 左下角图标（只有图标可点，点图标中心）
  * LB + ↑ = 熟练度等级的黑色圆形图标
  * LB + → = 详情按钮（文字 + 箭头居中）
  * → = 数量循环：先截图读黄色气泡里的数字（1~5）；下降阶段到 1 转上升，
    上升阶段以「+ 按钮变灰」判断到最大后转回下降
  * 长按 B = Esc 退出保护：先保持烹饪层映射，0.15s 起每 0.1s 截图反馈是否已回
    普通层；识别到普通层特征（Esc / Q C Enter / 背包）才关闭烹饪层，否则保持
    （子层 Esc 退回烹饪顶层时映射不丢）。普通层长按 B 不受影响。
- 右摇杆仍移动鼠标；层内屏蔽移动、触控板等其它输入。
"""
from __future__ import annotations

import base64
import threading
import time
import zlib

try:
    from PIL import Image, ImageGrab
    AVAILABLE = True
except Exception:  # 精简构建 / 缺 Pillow
    Image = None
    ImageGrab = None
    AVAILABLE = False

from .dialogue_layer import (
    _bag_hud_present,
    _bl_hud_present,
    _box_px,
    _esc_present,
    _ncc,
)
from .sink import foreground_game_client
from . import cooking_templates as T

# ---- 识别特征（参考分辨率 1680x1050）----
FEATURE_NCC_MIN = 0.7
FEATURE_HITS_MIN = 3
# 简单、烹饪能力文字、切换至自由烹饪文字、右上 X
FEATURE_BOXES = {
    "SIMPLE": (136 / 1680, 40 / 1050, 200 / 1680, 70 / 1050),
    "POWER": (1370 / 1680, 24 / 1050, 1474 / 1680, 56 / 1050),
    "FREE": (106 / 1680, 988 / 1050, 256 / 1680, 1024 / 1050),
    "X": (1563 / 1680, 20 / 1050, 1646 / 1680, 84 / 1050),
}
_FEATURES = (
    ("SIMPLE", FEATURE_BOXES["SIMPLE"], T.SIMPLE_SIZE, T.SIMPLE_B64),
    ("POWER", FEATURE_BOXES["POWER"], T.POWER_SIZE, T.POWER_B64),
    ("FREE", FEATURE_BOXES["FREE"], T.FREE_SIZE, T.FREE_B64),
    ("X", FEATURE_BOXES["X"], T.X_SIZE, T.X_B64),
)

# ---- 固定坐标点击目标（参考分辨率 1680x1050）----
CLICK_POWER = (1420 / 1680, 42 / 1050)
CLICK_FREE = (70 / 1680, 1005 / 1050)
CLICK_SKILL = (671 / 1680, 311 / 1050)
CLICK_DETAIL = (740 / 1680, 545 / 1050)
CLICK_MINUS = (988 / 1680, 985 / 1050)
CLICK_PLUS = (1293 / 1680, 984 / 1050)
# 当前分类为第 0/1/2/3 个（简单/招牌/宴客/秘制）时，RB+X 要点的下一个图标。
CATEGORY_TARGETS = (
    (370 / 1680, 71 / 1050),   # 简单 -> 招牌
    (441 / 1680, 68 / 1050),   # 招牌 -> 宴客
    (513 / 1680, 67 / 1050),   # 宴客 -> 秘制
    (105 / 1680, 70 / 1050),   # 秘制 -> 简单
)

# 数量气泡搜索区域（黄色气泡；x 随滑块移动，y 固定）
BUBBLE_BOX = (990 / 1680, 916 / 1050, 1290 / 1680, 960 / 1050)
# 减号旁边「+」按钮区域：亮=可加（未到最大）；灰=已到最大份数。
PLUS_BOX = (1275 / 1680, 965 / 1050, 1315 / 1680, 1005 / 1050)
PLUS_BRIGHT_FRACTION = 0.30
# 数字字形裁剪（相对气泡中心 x，y 为参考分辨率下的固定行）
DIGIT_Y0 = 925
DIGIT_Y1 = 946
DIGIT_IOU_MIN = 0.75

# ---- 时序 ----
ENTRY_DELAY = 0.5
ENTRY_TIMEOUT = 2.5
CONFIRM_FRAMES = 2
QTY_DELAY = 0.15
# 长按 B（Esc）后的退出保护：保持烹饪层，靠截图反馈判断是否已回普通层。
# 0.15s 起每 0.1s 看一次，最长 1s；普通层特征命中 1 次就退出烹饪层。
EXIT_CHECK_DELAY = 0.15
EXIT_CHECK_INTERVAL = 0.1
EXIT_CHECK_TIMEOUT = 1.0

_TEMPLATE_CACHE: dict[str, object] = {}
_DIGIT_CACHE: dict[str, bytes] = {}


def _feature_template(name: str, size: tuple[int, int], b64: str):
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


def _digit_template(digit: str) -> bytes | None:
    if digit in _DIGIT_CACHE:
        return _DIGIT_CACHE[digit]
    b64 = T.DIGIT_TEMPLATES.get(digit)
    if not b64:
        return None
    try:
        raw = zlib.decompress(base64.b64decode(b64))
    except Exception:
        return None
    _DIGIT_CACHE[digit] = raw
    return raw


def _feature_hits(gray, w: int, h: int) -> int:
    hits = 0
    for name, box, size, b64 in _FEATURES:
        if _ncc(gray, _box_px(w, h, box), _feature_template(name, size, b64), FEATURE_NCC_MIN):
            hits += 1
    return hits


def feature_hits(rgb) -> int:
    """对一张截图数烹饪层特征命中数（0~4）。"""
    if rgb is None:
        return 0
    try:
        gray = rgb.convert("L")
        w, h = gray.size
        return _feature_hits(gray, w, h)
    except Exception:
        return 0


def _plus_disabled(rgb, w: int, h: int) -> bool:
    """「+」按钮是否变灰（达到最大份数）。"""
    try:
        x0 = int(round(PLUS_BOX[0] * w))
        y0 = int(round(PLUS_BOX[1] * h))
        x1 = int(round(PLUS_BOX[2] * w))
        y1 = int(round(PLUS_BOX[3] * h))
        px = rgb.load()
        total = bright = 0
        for y in range(max(0, y0), min(h, y1)):
            for x in range(max(0, x0), min(w, x1)):
                r, g, b = px[x, y]
                total += 1
                if (r + g + b) / 3.0 > 180:
                    bright += 1
        return total > 0 and bright / total < PLUS_BRIGHT_FRACTION
    except Exception:
        return False


def _read_quantity(rgb, w: int, h: int) -> tuple[int, bool] | None:
    """找黄色气泡并识别其中的数字 1~5。

    返回 (数字, 是否已达最大份数)；找不到 / 读不出返回 None。
    最大份数由「+」按钮是否变灰判断（多张截图验证：最大时 + 是灰色）。
    """
    if Image is None or rgb is None:
        return None
    try:
        sx = w / 1680.0
        sy = h / 1050.0
        bx0 = int(round(BUBBLE_BOX[0] * w))
        by0 = int(round(BUBBLE_BOX[1] * h))
        bx1 = int(round(BUBBLE_BOX[2] * w))
        by1 = int(round(BUBBLE_BOX[3] * h))
        px = rgb.load()
        xs: list[int] = []
        ys: list[int] = []
        for y in range(max(0, by0), min(h, by1)):
            for x in range(max(0, bx0), min(w, bx1)):
                r, g, b = px[x, y]
                if r > 200 and g > 150 and b < 140:
                    xs.append(x)
                    ys.append(y)
        if not xs:
            return None
        x0, x1 = min(xs), max(xs)
        y0, y1 = min(ys), max(ys)
        bw, bh = x1 - x0 + 1, y1 - y0 + 1
        if not (40 * sx <= bw <= 80 * sx and 28 * sy <= bh <= 46 * sy):
            return None
        cx = (x0 + x1) // 2
        left = int(round(cx - 16 * sx))
        top = int(round(DIGIT_Y0 * sy))
        right = int(round(cx + 17 * sx))
        bottom = int(round(DIGIT_Y1 * sy))
        rw, rh = right - left, bottom - top
        if rw <= 0 or rh <= 0:
            return None
        bits = bytearray()
        for y in range(top, bottom):
            for x in range(left, right):
                r, g, b = px[x, y]
                bits.append(1 if (r < 170 and g < 150 and b < 120) else 0)
        if (rw, rh) == T.DIGIT_SIZE:
            mask = list(bits)
        else:
            img = Image.frombytes("L", (rw, rh), bytes(255 if v else 0 for v in bits))
            img = img.resize(T.DIGIT_SIZE, Image.NEAREST)
            mask = [1 if v >= 128 else 0 for v in img.getdata()]
        best_digit = None
        best_score = 0.0
        for digit in ("1", "2", "3", "4", "5"):
            tpl = _digit_template(digit)
            if tpl is None or len(tpl) != len(mask):
                continue
            inter = union = 0
            for a, b in zip(tpl, mask):
                if a or b:
                    union += 1
                    if a and b:
                        inter += 1
            score = inter / union if union else 0.0
            if score > best_score:
                best_score = score
                best_digit = digit
        if best_digit is None or best_score < DIGIT_IOU_MIN:
            return None
        return int(best_digit), _plus_disabled(rgb, w, h)
    except Exception:
        return None


class CookingLayer:
    """烹饪层状态机；worker 线程按需截图，不阻塞 120Hz 主循环。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.enabled = False
        self.active = False
        # 由 daemon 注入：F 当前是否仍按着（长按 F 跳过截图识别，同对话层）。
        self.f_held = None
        self._pending_at: float | None = None
        self._confirm = 0
        self._category = 0
        self._qty_at: float | None = None
        # 数量循环方向：down=从最大往 1 降；up=从 1 往最大升。
        self._qty_phase = "down"
        self._click: tuple[float, float] | None = None
        # 长按 B（Esc）后的退出保护：保持烹饪层，定时截图反馈是否回到普通层。
        self._exit_next: float | None = None
        self._exit_until = 0.0
        self._reported = ""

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

    def deactivate(self) -> None:
        with self._lock:
            self.active = False
            self._pending_at = None
            self._confirm = 0
            self._exit_next = None
            self._exit_until = 0.0
            self._category = 0
            self._qty_at = None
            self._qty_phase = "down"
            self._click = None

    def request_exit_check(self, now: float | None = None) -> None:
        """长按 B 发出 Esc 后：先保持烹饪层，定时截图反馈是否已回普通层。

        只有截图明确识别到普通层特征才关闭烹饪层；否则保持（子层 Esc 回烹饪顶层
        时映射不丢）。普通层长按 B 不会走到这里。
        """
        if not self.active:
            return
        now = time.monotonic() if now is None else now
        with self._lock:
            if not self.active:
                return
            self._exit_next = now + EXIT_CHECK_DELAY
            self._exit_until = now + EXIT_CHECK_TIMEOUT
            self._qty_at = None
            self._click = None

    def _check_normal_layer(self) -> bool:
        """截图反馈：当前是否已是普通层（Esc 键帽 / Q C Enter / 背包任一命中）。"""
        image = self._grab()
        if image is None:
            return False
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

    def cycle_category(self) -> tuple[float, float] | None:
        """按固定顺序返回下一次 RB+X 要点击的分类图标坐标，并推进状态。"""
        with self._lock:
            if not self.active:
                return None
            target = CATEGORY_TARGETS[self._category]
            self._category = (self._category + 1) % len(CATEGORY_TARGETS)
            return target

    def request_quantity(self, now: float | None = None) -> None:
        """→ 键触发的数量循环：延迟截图读数字，读到了由 daemon 取走点击目标。"""
        with self._lock:
            if not self.active:
                return
            if self._exit_next is not None:
                return
            if self._qty_at is not None:
                return
            self._qty_at = (time.monotonic() if now is None else now) + QTY_DELAY

    def take_click(self) -> tuple[float, float] | None:
        with self._lock:
            click, self._click = self._click, None
        return click

    def take_report(self) -> str:
        with self._lock:
            text, self._reported = self._reported, ""
        return text

    # ---- worker 线程 ----
    def tick(self, now: float) -> None:
        if not AVAILABLE:
            return
        if not self.enabled:
            self.deactivate()
            return
        with self._lock:
            pending = self._pending_at
            active = self.active
            qty_at = self._qty_at
            exit_next = self._exit_next
            exit_until = self._exit_until
        if pending is not None:
            if now - pending < ENTRY_DELAY:
                return
            if self.f_held is not None and self.f_held():
                with self._lock:
                    self._pending_at = None
                    self._confirm = 0
                return
            hits = self._capture_features()
            if hits is not None and hits >= FEATURE_HITS_MIN:
                self._confirm += 1
                if self._confirm >= CONFIRM_FRAMES:
                    with self._lock:
                        self.active = True
                        self._pending_at = None
                        self._confirm = 0
                        self._category = 0
                        self._qty_at = None
                        self._qty_phase = "down"
                        self._click = None
                        self._exit_next = None
                        self._exit_until = 0.0
                        self._reported = "cook_enter"
                return
            if hits is not None:
                self._confirm = 0
            if now - pending > ENTRY_TIMEOUT:
                with self._lock:
                    self._pending_at = None
                    self._confirm = 0
            return
        if active and exit_next is not None and now >= exit_next:
            # 退出保护：保持烹饪层，等截图反馈确认已回普通层才关闭烹饪层。
            if self._check_normal_layer():
                self.deactivate()
                with self._lock:
                    self._reported = "cook_exit_normal"
                return
            with self._lock:
                if now >= exit_until:
                    self._exit_next = None
                else:
                    self._exit_next = now + EXIT_CHECK_INTERVAL
            return
        if active and qty_at is not None and now >= qty_at:
            with self._lock:
                self._qty_at = None
            result = self._capture_quantity()
            if result is not None:
                number, at_max = result
                with self._lock:
                    if at_max:
                        # 到最大份数：只有数 > 1 才点 −，切回下降。
                        if number > 1:
                            self._click = CLICK_MINUS
                            self._qty_phase = "down"
                    elif self._qty_phase == "up":
                        self._click = CLICK_PLUS
                    elif number > 1:
                        self._click = CLICK_MINUS
                    else:
                        self._click = CLICK_PLUS
                        self._qty_phase = "up"
            return

    def _grab(self):
        try:
            bounds = foreground_game_client()
            if bounds is None:
                return None
            return ImageGrab.grab(bbox=bounds, all_screens=True).convert("RGB")
        except Exception:
            return None

    def _capture_features(self) -> int | None:
        image = self._grab()
        if image is None:
            return None
        try:
            return feature_hits(image)
        except Exception:
            return None

    def _capture_quantity(self) -> tuple[int, bool] | None:
        image = self._grab()
        if image is None:
            return None
        try:
            w, h = image.size
            return _read_quantity(image, w, h)
        except Exception:
            return None

    def run(self, stop: threading.Event) -> None:
        while not stop.is_set():
            try:
                self.tick(time.monotonic())
            except Exception:
                pass
            stop.wait(0.05)
