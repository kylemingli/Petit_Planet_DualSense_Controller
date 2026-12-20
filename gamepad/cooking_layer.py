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
- 食材面板子状态（顶层 RB+↓ 点击右侧下一个食材槽打开；面板不会自动关闭）：
  * 右侧食材槽检测亮色圆环（2 个/3 个布局都支持），按 y 从上到下循环点击
  * 十字键：在当前可见 4 列网格内移动一格，只把光标移到格子中心（不点击）；
    点击由 A（鼠标左键）手动完成；到边界光标保持当前格
  * 左键拖动一屏（LB+↑/↓，停 0.5s 再松开），不同时点击；滚动后重新识别格子，
    画面变化则光标放第一完整格，没变（已到底）则保持
  * RB+↓：切下一个食材槽（面板随之换成对应分类）；长按 B = Esc 关面板回顶层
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

# ---- 食材面板（烹饪顶层按 RB+↓ 点击右侧食材槽后左侧出现）----
# 右侧食材槽：亮色圆环（2 个或 3 个槽，y 位置随数量不同，需检测）
SLOT_REGION = (1490 / 1680, 330 / 1050, 1680 / 1680, 760 / 1050)
# 左侧食材面板的奶油色底：多个固定采样点都应是面板底色（普通层/菜品菜单不满足）
PANEL_CREAM_POINTS = (
    (300 / 1680, 150 / 1050),
    (300 / 1680, 170 / 1050),
    (500 / 1680, 500 / 1050),
    (300 / 1680, 990 / 1050),
)
PANEL_CREAM = (236, 234, 212)
PANEL_CREAM_TOL = 22
# 面板物品格子（4 列圆形图标）识别区域
CELL_REGION = (125 / 1680, 180 / 1050, 490 / 1680, 1010 / 1050)
# 格子底色识别：与面板奶油底色 (236,234,212) 的差 > 30 且亮度 > 70。
# 不能用饱和度（灰色/不可用格子饱和度低，会漏检 → 行列缺格 → 跳格）。
PANEL_BG = (236, 234, 212)
PANEL_BG_DIST_MIN = 30
PANEL_MIN_LUM = 70
CELL_MIN_PX = 70
CELL_MAX_PX = 92
PANEL_OPEN_DELAY = 0.35
PANEL_RETRY_INTERVAL = 0.15
PANEL_OPEN_TIMEOUT = 1.2
# 一屏滚动的拖动起止 y（参考 1680x1050；都在物品区可视范围内）
PANEL_SCROLL_TOP = 219 / 1050
PANEL_SCROLL_BOTTOM = 950 / 1050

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


def _components(on: bytearray, W: int, H: int):
    """四连通域：返回 [(minx, miny, maxx, maxy, area), ...]。"""
    seen = bytearray(W * H)
    comps = []
    for start in range(W * H):
        if not on[start] or seen[start]:
            continue
        stack = [start]
        seen[start] = 1
        minx = maxx = start % W
        miny = maxy = start // W
        area = 0
        while stack:
            idx = stack.pop()
            area += 1
            x = idx % W
            y = idx // W
            if x < minx:
                minx = x
            if x > maxx:
                maxx = x
            if y < miny:
                miny = y
            if y > maxy:
                maxy = y
            if x + 1 < W and on[idx + 1] and not seen[idx + 1]:
                seen[idx + 1] = 1
                stack.append(idx + 1)
            if x > 0 and on[idx - 1] and not seen[idx - 1]:
                seen[idx - 1] = 1
                stack.append(idx - 1)
            if y + 1 < H and on[idx + W] and not seen[idx + W]:
                seen[idx + W] = 1
                stack.append(idx + W)
            if y > 0 and on[idx - W] and not seen[idx - W]:
                seen[idx - W] = 1
                stack.append(idx - W)
        comps.append((minx, miny, maxx, maxy, area))
    return comps


def _slot_centers(rgb, w: int, h: int) -> list[tuple[int, int]]:
    """检测右侧食材槽圆心（2 个或 3 个），按 y 从上到下排序。"""
    try:
        sx, sy = w / 1680.0, h / 1050.0
        x0 = int(round(SLOT_REGION[0] * w))
        y0 = int(round(SLOT_REGION[1] * h))
        x1 = int(round(SLOT_REGION[2] * w))
        y1 = int(round(SLOT_REGION[3] * h))
        W, H = x1 - x0, y1 - y0
        if W <= 0 or H <= 0:
            return []
        on = bytearray(W * H)
        px = rgb.load()
        for yy in range(H):
            row = yy * W
            for xx in range(W):
                r, g, b = px[x0 + xx, y0 + yy]
                if r > 225 and g > 220 and b > 205:
                    on[row + xx] = 1
        out = []
        for minx, miny, maxx, maxy, _area in _components(on, W, H):
            bw, bh = maxx - minx + 1, maxy - miny + 1
            if 76 * sx <= bw <= 120 * sx and 76 * sy <= bh <= 120 * sy:
                out.append((x0 + (minx + maxx) // 2, y0 + (miny + maxy) // 2))
        out.sort(key=lambda p: p[1])
        return out
    except Exception:
        return []


def _panel_present(rgb, w: int, h: int) -> bool:
    """左侧食材面板是否出现：若干固定采样点都是奶油色面板底色。"""
    try:
        px = rgb.load()
        for nx, ny in PANEL_CREAM_POINTS:
            x = min(w - 1, max(0, int(nx * w)))
            y = min(h - 1, max(0, int(ny * h)))
            r, g, b = px[x, y]
            if (abs(r - PANEL_CREAM[0]) > PANEL_CREAM_TOL
                    or abs(g - PANEL_CREAM[1]) > PANEL_CREAM_TOL
                    or abs(b - PANEL_CREAM[2]) > PANEL_CREAM_TOL):
                return False
        return True
    except Exception:
        return False


def _panel_cells(rgb, w: int, h: int):
    """识别面板里完整的食材格子，返回 [[(x, y), ...], ...]（按行、列排序）。"""
    try:
        sx, sy = w / 1680.0, h / 1050.0
        x0 = int(round(CELL_REGION[0] * w))
        y0 = int(round(CELL_REGION[1] * h))
        x1 = int(round(CELL_REGION[2] * w))
        y1 = int(round(CELL_REGION[3] * h))
        W, H = x1 - x0, y1 - y0
        if W <= 0 or H <= 0:
            return []
        on = bytearray(W * H)
        px = rgb.load()
        br, bg, bb = PANEL_BG
        for yy in range(H):
            row = yy * W
            for xx in range(W):
                r, g, b = px[x0 + xx, y0 + yy]
                lum = (r + g + b) / 3.0
                dist = max(abs(r - br), abs(g - bg), abs(b - bb))
                if lum > PANEL_MIN_LUM and dist > PANEL_BG_DIST_MIN:
                    on[row + xx] = 1
        cells = []
        for minx, miny, maxx, maxy, _area in _components(on, W, H):
            bw, bh = maxx - minx + 1, maxy - miny + 1
            if not (CELL_MIN_PX * sx <= bw <= CELL_MAX_PX * sx
                    and CELL_MIN_PX * sy <= bh <= CELL_MAX_PX * sy):
                continue
            if abs(bw - bh) > 0.25 * max(bw, bh):
                continue
            cells.append((x0 + (minx + maxx) // 2, y0 + (miny + maxy) // 2))
        cells.sort(key=lambda p: (p[1], p[0]))
        rows: list[list[tuple[int, int]]] = []
        for cell in cells:
            if rows and cell[1] - rows[-1][0][1] <= 40 * sy:
                rows[-1].append(cell)
            else:
                rows.append([cell])
        for r in rows:
            r.sort(key=lambda p: p[0])
        return rows
    except Exception:
        return []


def _same_layout(a, b) -> bool:
    """两次识别到的格子布局是否一致（行数、列数、各中心位置都在容差内）。"""
    if not a or not b or len(a) != len(b):
        return False
    for ra, rb in zip(a, b):
        if len(ra) != len(rb):
            return False
        for (xa, ya), (xb, yb) in zip(ra, rb):
            if abs(xa - xb) > 0.004 or abs(ya - yb) > 0.004:
                return False
    return True


def _panel_signature(rgb, w: int, h: int) -> bytes:
    """物品区缩小后的画面签名，用于判断滚动后画面是否变化（不认物品图像）。"""
    if Image is None:
        return b""
    try:
        x0 = int(round(CELL_REGION[0] * w))
        y0 = int(round(CELL_REGION[1] * h))
        x1 = int(round(CELL_REGION[2] * w))
        y1 = int(round(CELL_REGION[3] * h))
        img = rgb.crop((x0, y0, x1, y1)).resize((32, 32), Image.BILINEAR)
        return img.tobytes()
    except Exception:
        return b""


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
        # 食材面板子状态（RB+↓ 打开）：格子缓存为归一化坐标的二维表
        self._panel = False
        self._panel_rows: list[list[tuple[float, float]]] = []
        self._panel_cursor = (0, 0)
        self._panel_sig = b""
        self._panel_force_reset = True
        self._panel_cells_at: float | None = None
        self._panel_cells_until = 0.0
        # 稳定性校验用：上一次识别到的格子布局（连续两次一致才接受缓存）
        self._panel_cand = None
        self._slot_at: float | None = None
        self._slot_index = 0
        self._page_rows = 0
        self._reported = ""

    @property
    def pending(self) -> bool:
        return self._pending_at is not None

    @property
    def panel(self) -> bool:
        return self._panel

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
            self._panel = False
            self._panel_rows = []
            self._panel_cursor = (0, 0)
            self._panel_sig = b""
            self._panel_force_reset = True
            self._panel_cells_at = None
            self._panel_cells_until = 0.0
            self._panel_cand = None
            self._slot_at = None
            self._slot_index = 0
            self._page_rows = 0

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
            # Esc 会关闭食材面板（回到烹饪顶层）；普通层特征由退出保护再判断。
            self._panel = False
            self._panel_rows = []
            self._panel_cursor = (0, 0)
            self._panel_sig = b""
            self._panel_cells_at = None
            self._panel_cand = None
            self._slot_at = None

    def request_next_slot(self, now: float | None = None) -> None:
        """RB+↓：检测右侧食材槽并点击下一个（从简单入口一直循环）。"""
        with self._lock:
            if not self.active or self._slot_at is not None or self._panel_cells_at is not None:
                return
            self._slot_at = time.monotonic() if now is None else now

    def panel_move(self, dx: int, dy: int) -> tuple[float, float] | None:
        """十字键：在当前可见网格内移动一格并返回要点击的格子中心（归一化）。"""
        with self._lock:
            if not self.active or not self._panel or not self._panel_rows:
                return None
            rows = self._panel_rows
            r, c = self._panel_cursor
            if r >= len(rows):
                r, c = 0, 0
            if not rows[r]:
                return None
            c = min(c, len(rows[r]) - 1)
            nr, nc = r, c
            if dy:
                nr = max(0, min(len(rows) - 1, r + dy))
                nc = min(c, max(0, len(rows[nr]) - 1)) if rows[nr] else 0
            elif dx:
                nc = max(0, min(len(rows[r]) - 1, c + dx))
            self._panel_cursor = (nr, nc)
            return rows[nr][nc]

    def panel_scroll_spec(self, direction: int):
        """一屏滚动的拖动参数 (x, y0, y1)（归一化）；direction>0 向下滚。"""
        with self._lock:
            if not self.active or not self._panel or not self._panel_rows:
                return None
            rows = self._panel_rows
            ys = [row[0][1] for row in rows if row]
            if len(ys) < 2:
                return None
            diffs = sorted(b - a for a, b in zip(ys, ys[1:]) if b > a)
            if not diffs:
                return None
            spacing = diffs[len(diffs) // 2]
            page_rows = max(self._page_rows, len(rows), 1)
            page = page_rows * spacing
            if direction > 0:
                y0, y1 = PANEL_SCROLL_BOTTOM, PANEL_SCROLL_BOTTOM - page
            else:
                y0, y1 = PANEL_SCROLL_TOP, PANEL_SCROLL_TOP + page
            y0 = max(0.05, min(0.95, y0))
            y1 = max(0.05, min(0.95, y1))
            xs = sorted(c[0] for c in rows[0])
            x = ((xs[0] + xs[1]) / 2) if len(xs) >= 2 else xs[0]
            return (x, y0, y1)

    def scroll_finished(self, now: float | None = None) -> None:
        """一屏拖动结束后：重新识别格子；画面变化则光标回第一格，没变则保持。"""
        with self._lock:
            if not self.active or not self._panel:
                return
            self._panel_rows = []
            self._panel_force_reset = False
            self._panel_cand = None
            self._panel_cells_at = (time.monotonic() if now is None else now) + 0.15
            self._panel_cells_until = self._panel_cells_at + 1.5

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
            slot_at = self._slot_at
            cells_at = self._panel_cells_at
            panel = self._panel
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
                        self._panel = False
                        self._panel_rows = []
                        self._panel_cursor = (0, 0)
                        self._panel_sig = b""
                        self._panel_force_reset = True
                        self._panel_cand = None
                        self._panel_cells_at = None
                        self._panel_cells_until = 0.0
                        self._slot_at = None
                        self._slot_index = 0
                        self._page_rows = 0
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
        if active and slot_at is not None and now >= slot_at:
            with self._lock:
                self._slot_at = None
            image = self._grab()
            if image is not None:
                w, h = image.size
                slots = _slot_centers(image, w, h)
                if slots:
                    with self._lock:
                        idx = self._slot_index % len(slots)
                        self._slot_index += 1
                        self._click = (slots[idx][0] / w, slots[idx][1] / h)
                        self._panel = True
                        self._panel_rows = []
                        self._panel_cursor = (0, 0)
                        self._panel_sig = b""
                        self._panel_force_reset = True
                        self._panel_cand = None
                        self._panel_cells_at = now + PANEL_OPEN_DELAY
                        self._panel_cells_until = now + PANEL_OPEN_DELAY + PANEL_OPEN_TIMEOUT
            return
        if active and panel and cells_at is not None and now >= cells_at:
            with self._lock:
                self._panel_cells_at = None
            image = self._grab()
            detected = None
            if image is not None:
                w, h = image.size
                if _panel_present(image, w, h):
                    rows_px = _panel_cells(image, w, h)
                    if rows_px:
                        rows = [[(x / w, y / h) for (x, y) in row] for row in rows_px]
                        detected = (rows, _panel_signature(image, w, h))
            if detected is None:
                with self._lock:
                    if now < self._panel_cells_until:
                        self._panel_cells_at = now + PANEL_RETRY_INTERVAL
                    else:
                        self._panel = False
                        self._panel_rows = []
                        self._panel_cursor = (0, 0)
                        self._panel_sig = b""
                        self._panel_cand = None
                return
            rows, sig = detected
            with self._lock:
                # 稳定性校验：连续两次识别到的格子布局一致才接受缓存，过滤面板
                # 打开/滚动动画中的半截画面；超时则接受当前这次（至少可用）。
                if _same_layout(self._panel_cand, rows):
                    accept = True
                elif now >= self._panel_cells_until:
                    accept = True
                else:
                    self._panel_cand = rows
                    self._panel_cells_at = now + PANEL_RETRY_INTERVAL
                    accept = False
                if accept:
                    force = self._panel_force_reset
                    same = (not force) and bool(self._panel_sig) and sig == self._panel_sig
                    self._panel_rows = rows
                    self._page_rows = max(self._page_rows, len(rows))
                    self._panel_sig = sig
                    self._panel_cand = None
                    if force or not same:
                        self._panel_cursor = (0, 0)
                    else:
                        r, c = self._panel_cursor
                        r = max(0, min(r, len(rows) - 1))
                        c = max(0, min(c, max(0, len(rows[r]) - 1)))
                        self._panel_cursor = (r, c)
                    self._panel_force_reset = False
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
