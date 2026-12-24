"""烹饪层（测试版）：F 触发识别，进入烹饪顶层菜单后按固定坐标点击。

规则（经用户确认）：
- 只在普通层由 F 触发识别（建造层 / 旧菜单层不触发）；与对话层同级、互斥。
- 进入特征：简单、烹饪能力（文字）、切换至自由烹饪（文字）、右上 X，四个 NCC 模板
  命中 >= 3 个；F 后等 500ms 截图，两帧确认。（进入时分类一定是简单页，但其它
  分类下前 3 个特征仍命中 3 个，所以简单文字是否变化不影响进入。）
- 进入后分类状态从「简单」开始。按键全部是固定坐标点击：
  * A = 鼠标左键单击（confirm_click）
  * RB + X = 按当前分类顺序点击下一个分类图标（不截图确认）
  * RB + A = 点击“开始烹饪”（1500,981）
  * Y = 烹饪能力（整块可点，点文字中心）
  * LT = 左下角图标（只有图标可点，点图标中心）
  * LB + ↑ = “置顶”灰色图钉（菜谱详情卡左上，625,170）
  * LB + ← = 熟练度等级（671,311）
  * LB + → = 详情按钮（740,545）
  * RB + ↑/↓ = 海鲜选择槽 上一个/下一个（到首尾停，不循环）
  * RB + ←/→ = 菜品数量 减少/增加 1 份（到 1/5 停，不循环；先截图读气泡数字）
  * 默认 ↑/↓ = 菜谱栏滚轮：先把光标放到菜谱栏中心 (290,550)，再发一格滚轮；
    菜谱不建固定网格，滚完用右摇杆移光标、A 点菜谱
  * B 固定（不参与改键）：短按 = Esc 子层回退，由公共 LayerExitCheck 延迟截图
    确认主界面（Esc / Q C Enter / 背包，连续两帧）后复位烹饪层；同时由本层
    检查是否回到普通烹饪顶层（与进入时同一组特征，连续两帧），命中则清掉
    食材面板/自由烹饪子状态并保留烹饪层映射，两种检查都没命中就保持现状；
    长按 = Esc 并无条件强制复位到普通层。旧的“长按 B 退出保护”已取消。
- 食材面板子状态（顶层 RB+↓ 点击右侧下一个食材槽打开；RB+A 开始烹饪或 B 按统一规则离开）：
  * 右侧食材槽检测亮色圆环（2 个/3 个布局都支持），按 y 从上到下；RB+↓ 下一个、
    RB+↑ 上一个，到首尾停
  * 背景参照固定：白框外沿、列表可视区、4 列 x、8 个完整行 y；有效交点 =
    8 行 x 4 列 = 32 个，底部半行不纳入。面板出现只用固定背景锚点确认；
    鼠标目标来自固定交点网格，不再逐格识别（不会因某格识别失败整格跳过）
  * 十字键：在 32 个固定交点内移动，只把光标移到交点（不点击）；点击由 A
    手动完成；打到第 8 行再按 ↓（或第 1 行再按 ↑）时，光标停在边缘不动，
    同时发一格鼠标滚轮（下/上）让列表翻一行；左右到边界停
  * 面板打开/切槽后默认光标在首行首格 (178,224)
  * A：在图标中心左键点击（选中/增加食材）
  * RB+A：点击右下角“开始烹饪”固定按钮 (1500,981)；点完退出面板回烹饪
    顶层，光标回点击前位置（避免下一次 A 再点到“开始烹饪”）
  * RB+X：当前格子食材减 1——worker 定位徽章上的橙色减号后点击
  * LB+→：点击详情卡上的“详情 ▸”固定按钮 (714,470)；点完删除/详情后
    光标回当前图标中心
  * RB+↓/↑：切下一个/上一个食材槽（面板随之换成对应分类，光标回第一交点；
    到首尾停）；B 短按 = Esc + 统一检查，长按 = 强制复位
- 自由烹饪子页（LT 切；普通烹饪键位完全不变）：
  * 子页特征：左侧分类栏；LT 进入后 worker 用面板锚点确认并置 _free
  * 左侧 8x4 同普通食材面板：十字键 + 边缘滚轮；长按仅自由烹饪的边缘滚轮
    连发（0.4s 首延、0.12s 重复）
  * A = 当前槽 +1；RB+X = 当前槽 −1（点橙色减号）；LB+→ = 详情；
    RB+A = 开始烹饪；RT = 按住鼠标左键（整个烹饪层）
  * LB+↑/↓ = 左分类栏 上/下（选中自动单击；到首尾停；切换后网格光标回第一格）
  * RB+↑/↓ = 食材槽 上/下（3 槽；到首尾停）
  * RB+← = 3 个厨具循环（煮锅/砂锅→烤箱→榨汁机）；RB+→ = 独立开/关
    厨具弹窗（点底部呼出/当前）；不检测黄勾/弹窗；LB+← 空
- 探索菜肴子层（独立于自由烹饪）：
  * 入口：烹饪顶层 RB+A 点击后，同时识别顶部“探索菜肴”标题和右下“食材不足”
    按钮（连续两帧）才进入；进入后复用自由烹饪的网格/分类/槽/厨具/详情/
    A 加/RB+X 减/RB+A 开始/RT；LT 不参与切换；短按 B 回烹饪顶层（清 _explore），
    长按 B 强制复位到普通层
  * 自由烹饪没有菜品数量；LT = 退出自由烹饪
- 右摇杆仍移动鼠标；层内屏蔽移动、触控板等其它输入；RT 按住左键整个烹饪层有效。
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
    _box_px,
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

# 探索菜肴层进入特征：顶部“探索菜肴”标题 + 右下“食材不足”按钮，两个都命中才算进入。
EXPLORE_FEATURE_BOXES = {
    "EXPLORE_TITLE": (176 / 1680, 24 / 1050, 266 / 1680, 50 / 1050),
    "EXPLORE_LACK": (1458 / 1680, 952 / 1050, 1580 / 1680, 998 / 1050),
}
_EXPLORE_FEATURES = (
    ("EXPLORE_TITLE", EXPLORE_FEATURE_BOXES["EXPLORE_TITLE"], T.EXPLORE_TITLE_SIZE, T.EXPLORE_TITLE_B64),
    ("EXPLORE_LACK", EXPLORE_FEATURE_BOXES["EXPLORE_LACK"], T.EXPLORE_LACK_SIZE, T.EXPLORE_LACK_B64),
)

# ---- 固定坐标点击目标（参考分辨率 1680x1050）----
CLICK_POWER = (1420 / 1680, 42 / 1050)
CLICK_FREE = (70 / 1680, 1005 / 1050)
CLICK_SKILL = (671 / 1680, 311 / 1050)
CLICK_DETAIL = (740 / 1680, 545 / 1050)
CLICK_MINUS = (988 / 1680, 985 / 1050)
CLICK_PLUS = (1293 / 1680, 984 / 1050)
# 菜谱详情卡左上角的“置顶”灰色图钉按钮（LB+↑）。
CLICK_PIN = (625 / 1680, 170 / 1050)
# 菜谱栏（左侧 3 列卡片）中心：↑/↓ 滚轮前先把光标放这里，滚轮才作用在菜谱栏。
COOK_RECIPE_CURSOR = (290 / 1680, 550 / 1050)
# “开始烹饪”按钮（右下角黄色按钮，固定位置；顶层和食材面板都有）。
CLICK_START = (1500 / 1680, 981 / 1050)
# 当前分类为第 0/1/2/3 个（简单/招牌/宴客/秘制）时，RB+X 要点的下一个图标。
CATEGORY_TARGETS = (
    (370 / 1680, 71 / 1050),   # 简单 -> 招牌
    (441 / 1680, 68 / 1050),   # 招牌 -> 宴客
    (513 / 1680, 67 / 1050),   # 宴客 -> 秘制
    (105 / 1680, 70 / 1050),   # 秘制 -> 简单
)
# 自由烹饪左分类栏 8 个分类图标（从上到下；LB+↑/↓ 自动单击）。
FREE_CATEGORY_TARGETS = tuple(
    (83 / 1680, y / 1050) for y in (236, 320, 407, 491, 575, 658, 751, 832)
)
# 探索菜肴层左分类栏整体比自由烹饪低一行（实测中心；LB+↑/↓ 自动单击）。
EXPLORE_CATEGORY_TARGETS = tuple(
    (83 / 1680, y / 1050) for y in (330, 414, 501, 585, 671, 762, 846, 928)
)
# 自由烹饪厨具：RB+← 只在 3 个厨具图标循环；RB+→ 独立点底部呼出/当前开/关。
FREE_APPLIANCE_TARGETS = (
    (1007 / 1680, 828 / 1050),   # 煮锅/砂锅
    (1123 / 1680, 828 / 1050),   # 烤箱
    (1240 / 1680, 828 / 1050),   # 榨汁机
)
FREE_APPLIANCE_TOGGLE = (1083 / 1680, 957 / 1050)  # 底部呼出/当前（开/关弹窗）
# 按 LT 切自由烹饪后，等界面出现再确认左侧分类栏/面板。
FREE_OPEN_DELAY = 0.35
FREE_OPEN_TIMEOUT = 1.2
# B 短按回退后，确认已回到普通烹饪顶层的特征检查（与进入时同一组特征）。
TOP_CHECK_DELAY = 0.3
TOP_CHECK_INTERVAL = 0.1
TOP_CHECK_CONFIRM = 2
TOP_CHECK_TIMEOUT = 1.0
# RB+A 点击后判断是否进入探索菜肴层：等界面切换，连续两帧两个特征都命中。
EXPLORE_CHECK_DELAY = 0.4
EXPLORE_CHECK_INTERVAL = 0.1
EXPLORE_CHECK_CONFIRM = 2
EXPLORE_CHECK_TIMEOUT = 1.5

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

# ---- 食材面板（烹饪顶层按 RB+↓ 点击右侧食材槽后左侧出现）----
# 右侧食材槽：2~4 个槽，数量和 y 位置随菜谱不同；空槽为暗绿圆心 + 灰环，
# 有内容槽为亮色圆环。4 槽时最上面的槽顶约 300，区域上移到 250。
SLOT_REGION = (1490 / 1680, 250 / 1050, 1680 / 1680, 760 / 1050)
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
# ---- 背景参照 / 固定网格（1680x1050 参考像素，随窗口缩放）----
# 白框外沿、列表可视区、4 列 x、8 个完整行 y、格高、行距；都不随滚动变化。
PANEL_FRAME = (46 / 1680, 111 / 1050, 532 / 1680, 1028 / 1050)
PANEL_VIEW = (141 / 1680, 170 / 1050, 486 / 1680, 965 / 1050)
PANEL_COLS_FIXED = (178 / 1680, 267 / 1680, 357 / 1680, 446 / 1680)
PANEL_ROWS_FIXED = (
    224 / 1050, 316 / 1050, 407 / 1050, 498 / 1050,
    590 / 1050, 681 / 1050, 772 / 1050, 864 / 1050,
)
# 32 个有效交点（8 行 x 4 列）；底部半行不纳入。
PANEL_GRID_ROWS = tuple(
    tuple((cx, cy) for cx in PANEL_COLS_FIXED) for cy in PANEL_ROWS_FIXED
)
# 面板出现判定：标题区/左侧固定边内的奶油底色（滚动条、滚动内容碰不到）。
PANEL_PRESENT_POINTS = (
    (300 / 1680, 130 / 1050),
    (400 / 1680, 130 / 1050),
    (300 / 1680, 150 / 1050),
    (400 / 1680, 150 / 1050),
    (52 / 1680, 300 / 1050),
    (52 / 1680, 600 / 1050),
    (52 / 1680, 900 / 1050),
)
PANEL_PRESENT_TOL = 8
# 面板默认光标：首行首格 (178,224)。
PANEL_DEFAULT_CURSOR = PANEL_GRID_ROWS[0][0]
# 探索层材料列表顶行从旧网格第 2 行开始（旧第 1 行在探索层是标题/空槽位置），
# 只对探索层生效；其余行保持原行距，不新增底部行（底部可滚动到）。
EXPLORE_GRID_ROWS = PANEL_GRID_ROWS[1:]
EXPLORE_DEFAULT_CURSOR = EXPLORE_GRID_ROWS[0][0]
# 食材面板详情卡“详情 ▸”按钮的固定中心（LB+→）。
PANEL_DETAIL = (714 / 1680, 470 / 1050)
# 探索菜肴层的详情卡更高，“详情 ▸”比自由烹饪低约 53px；只在探索层使用。
EXPLORE_DETAIL = (714 / 1680, 523 / 1050)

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


def explore_layer_present(rgb) -> bool:
    """探索菜肴层：顶部“探索菜肴”标题和右下“食材不足”按钮都命中。"""
    if rgb is None:
        return False
    try:
        gray = rgb.convert("L")
        w, h = gray.size
        for name, box, size, b64 in _EXPLORE_FEATURES:
            if not _ncc(
                gray,
                _box_px(w, h, box),
                _feature_template(name, size, b64),
                FEATURE_NCC_MIN,
            ):
                return False
        return True
    except Exception:
        return False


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
    """检测右侧食材槽圆心（2~4 个），按 y 从上到下排序。

    有内容的槽用亮色圆环；探索层空槽内部是暗绿圆形；自由烹饪层空槽内部是
    暗灰火焰圆形。三种特征都收集后再合并去重。不判断高亮/当前槽。
    """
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
        green = bytearray(W * H)
        gray = bytearray(W * H)
        px = rgb.load()
        for yy in range(H):
            row = yy * W
            for xx in range(W):
                r, g, b = px[x0 + xx, y0 + yy]
                if r > 225 and g > 220 and b > 205:
                    on[row + xx] = 1
                if abs(r - 56) <= 25 and abs(g - 99) <= 25 and abs(b - 90) <= 25:
                    green[row + xx] = 1
                if abs(r - 59) <= 20 and abs(g - 53) <= 20 and abs(b - 50) <= 20:
                    gray[row + xx] = 1
        out = []
        for minx, miny, maxx, maxy, _area in _components(on, W, H):
            bw, bh = maxx - minx + 1, maxy - miny + 1
            if 76 * sx <= bw <= 120 * sx and 76 * sy <= bh <= 120 * sy:
                out.append((x0 + (minx + maxx) // 2, y0 + (miny + maxy) // 2))
        min_area = 1500 * sx * sy
        for mask in (green, gray):
            for minx, miny, maxx, maxy, area in _components(mask, W, H):
                bw, bh = maxx - minx + 1, maxy - miny + 1
                if 55 * sx <= bw <= 110 * sx and 55 * sy <= bh <= 110 * sy and area >= min_area:
                    out.append((x0 + (minx + maxx) // 2, y0 + (miny + maxy) // 2))
        out.sort(key=lambda p: p[1])
        dedup = []
        for x, y in out:
            if any(abs(x - ox) <= 20 and abs(y - oy) <= 20 for ox, oy in dedup):
                continue
            dedup.append((x, y))
        return dedup
    except Exception:
        return []


def _panel_present(rgb, w: int, h: int) -> bool:
    """固定背景锚点是否全是面板奶油底色（确认食材面板已出现）。"""
    try:
        px = rgb.load()
        for nx, ny in PANEL_PRESENT_POINTS:
            x = min(w - 1, max(0, int(round(nx * w))))
            y = min(h - 1, max(0, int(round(ny * h))))
            r, g, b = px[x, y]
            if (abs(r - 236) > PANEL_PRESENT_TOL
                    or abs(g - 234) > PANEL_PRESENT_TOL
                    or abs(b - 212) > PANEL_PRESENT_TOL):
                return False
        return True
    except Exception:
        return False


def _panel_minus_center(rgb, cell, w: int, h: int):
    """在格子顶部找已选徽章的橙色减号药丸，返回其中心（归一化）；没找到 None。

    cell 是该格子的固定交点（归一化）。减号药丸随数量位数会左右变，所以不写死
    偏移，直接按橙色连通域找（药丸约 28x25；橙色鱼在下面，不进入顶部区域）。
    """
    try:
        cx = cell[0] * w
        cy = cell[1] * h
        sx, sy = w / 1680.0, h / 1050.0
        x0 = max(0, int(round(cx - 70 * sx)))
        x1 = min(w, int(round(cx + 80 * sx)))
        y0 = max(0, int(round(cy - 60 * sy)))
        y1 = min(h, int(round(cy - 5 * sy)))
        W, H = x1 - x0, y1 - y0
        if W <= 0 or H <= 0:
            return None
        on = bytearray(W * H)
        px = rgb.load()
        for yy in range(H):
            row = yy * W
            for xx in range(W):
                r, g, b = px[x0 + xx, y0 + yy]
                if r > 195 and 70 < g < 185 and b < 130:
                    on[row + xx] = 1
        best = None
        for minx, miny, maxx, maxy, area in _components(on, W, H):
            bw, bh = maxx - minx + 1, maxy - miny + 1
            if not (18 * sx <= bw <= 45 * sx and 15 * sy <= bh <= 40 * sy):
                continue
            if area < 150 * sx * sy:
                continue
            ox = x0 + (minx + maxx) // 2
            oy = y0 + (miny + maxy) // 2
            # 减号在格子中心上方；取最靠上的那个（徽章在图标上面）。
            if oy >= cy - 10 * sy:
                continue
            if best is None or oy < best[0]:
                best = (oy, ox)
        if best is None:
            return None
        return (best[1] / w, best[0] / h)
    except Exception:
        return None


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
        # 菜品数量方向：+1 增加 / -1 减少（到 1 或 5 停，不循环）。
        self._qty_dir = 1
        self._click: tuple[float, float] | None = None
        # 长按 B（Esc）后的退出保护：保持烹饪层，定时截图反馈是否回到普通层。
        # 食材面板子状态（RB+↓ 打开）：格子缓存为归一化坐标的二维表
        self._panel = False
        self._panel_rows: list[list[tuple[float, float]]] = []
        self._panel_cursor = (0, 0)
        # 面板打开/切槽完成后，让 daemon 把系统光标放到首行首格一次。
        self._panel_cursor_reset = False
        # RB+Y 删除食材：worker 定位当前格子徽章的橙色减号，返回其点击坐标。
        self._panel_minus_at: float | None = None
        self._panel_minus_click: tuple[float, float] | None = None
        self._panel_sig = b""
        self._panel_force_reset = True
        self._panel_cells_at: float | None = None
        self._panel_cells_until = 0.0
        # 稳定性校验用：上一次识别到的格子布局（连续两次一致才接受缓存）
        self._panel_cand = None
        self._slot_at: float | None = None
        # 已选槽位（下一个要点的下标 = _slot_index；当前下标 = _slot_index-1）。
        # _slot_dir: +1 下一个 / -1 上一个；到首尾停，不循环。
        self._slot_index = 0
        self._slot_dir = 1
        # True=detect+tap slot immediately（普通面板/顶层）；False=only move cursor
        # to the slot（free/explore），由 A 单击当前光标位置触发。
        self._slot_click = True
        self._slot_move: tuple[float, float] | None = None
        self._page_rows = 0
        # 自由烹饪子页（LT 切换）：左侧分类栏/食材面板 + 3 槽 + 厨具。
        self._free = False
        self._free_category = 0
        self._free_appliance = 0
        self._free_check_at: float | None = None
        self._free_check_enter = True
        self._free_check_until = 0.0
        # B 短按发 Esc 后，确认是否回到“烹饪顶层”（普通烹饪菜单）：
        # 用进入时的特征延迟截图，连续两帧命中才清掉面板/自由烹饪子状态。
        self._top_check_at: float | None = None
        self._top_check_until = 0.0
        self._top_check_confirm = 0
        # 探索菜肴子层（RB+A 点击后识别）：独立子层，内部映射复用自由烹饪，
        # LT 不参与切换，短按 B 回烹饪顶层，长按 B 强制复位。
        self._explore = False
        self._explore_check_at: float | None = None
        self._explore_check_until = 0.0
        self._explore_check_confirm = 0
        self._reported = ""

    @property
    def pending(self) -> bool:
        return self._pending_at is not None

    @property
    def panel(self) -> bool:
        return self._panel

    @property
    def free(self) -> bool:
        return self._free

    @property
    def explore(self) -> bool:
        return self._explore

    def request_free(self, now: float | None = None) -> None:
        """LT：切进/切出自由烹饪；等左侧分类栏出现/消失后再确认。"""
        with self._lock:
            if not self.active:
                return
            now2 = time.monotonic() if now is None else now
            if self._free_check_at is not None:
                return
            self._free_check_enter = not self._free
            self._free_check_at = now2 + FREE_OPEN_DELAY
            self._free_check_until = now2 + FREE_OPEN_TIMEOUT

    def request_top_check(self, now: float | None = None) -> None:
        """B 短按发 Esc 后：确认是否回到普通烹饪顶层。

        回到顶层只清掉食材面板/自由烹饪子状态并保留烹饪层映射；没回到顶层
        （还在面板里）则什么都不改。普通层退出仍由 daemon 的 LayerExitCheck 判断。
        """
        with self._lock:
            if not self.active:
                return
            now2 = time.monotonic() if now is None else now
            self._top_check_at = now2 + TOP_CHECK_DELAY
            self._top_check_until = now2 + TOP_CHECK_TIMEOUT
            self._top_check_confirm = 0

    def request_explore_check(self, now: float | None = None) -> None:
        """烹饪顶层 RB+A 点击后：判断是否进入探索菜肴层。

        只有同时命中“探索菜肴”标题和“食材不足”按钮才置 _explore，并复用
        自由烹饪的网格/分类/槽/厨具映射；否则保持顶层（开始烹饪/食材不足）。
        """
        with self._lock:
            if not self.active:
                return
            now2 = time.monotonic() if now is None else now
            self._explore_check_at = now2 + EXPLORE_CHECK_DELAY
            self._explore_check_until = now2 + EXPLORE_CHECK_TIMEOUT
            self._explore_check_confirm = 0

    def _clear_subpage_locked(self) -> None:
        """清掉食材面板/自由烹饪/探索菜肴子状态，回到烹饪顶层映射（调用方持锁）。"""
        self._qty_at = None
        self._click = None
        self._panel = False
        self._panel_rows = []
        self._panel_cursor = (0, 0)
        self._panel_cursor_reset = False
        self._panel_minus_at = None
        self._panel_minus_click = None
        self._panel_sig = b""
        self._panel_cells_at = None
        self._panel_cand = None
        self._panel_force_reset = True
        self._slot_at = None
        self._slot_move = None
        self._slot_click = True
        self._free = False
        self._free_check_at = None
        self._free_check_until = 0.0
        self._top_check_at = None
        self._top_check_confirm = 0
        self._explore = False
        self._explore_check_at = None
        self._explore_check_confirm = 0

    def free_category_step(self, delta: int) -> tuple[float, float] | None:
        """LB+↑/↓：自由烹饪左分类栏上/下一个；到首尾停；切换后网格光标回第一格。"""
        with self._lock:
            if not self.active or not (self._free or self._explore):
                return None
            targets = EXPLORE_CATEGORY_TARGETS if self._explore else FREE_CATEGORY_TARGETS
            idx = self._free_category + (1 if delta > 0 else -1)
            if idx < 0 or idx >= len(targets):
                return None
            self._free_category = idx
            if self._panel_rows:
                self._panel_cursor = (0, 0)
            return targets[idx]

    def free_appliance_step(self) -> tuple[float, float] | None:
        """RB+←：自由烹饪 3 个厨具图标循环（不检测黄勾/弹窗）。"""
        with self._lock:
            if not self.active or not (self._free or self._explore):
                return None
            idx = self._free_appliance % len(FREE_APPLIANCE_TARGETS)
            self._free_appliance = (idx + 1) % len(FREE_APPLIANCE_TARGETS)
            return FREE_APPLIANCE_TARGETS[idx]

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
            self._category = 0
            self._qty_at = None
            self._qty_dir = 1
            self._click = None
            self._panel = False
            self._panel_rows = []
            self._panel_cursor = (0, 0)
            self._panel_cursor_reset = False
            self._panel_minus_at = None
            self._panel_minus_click = None
            self._panel_sig = b""
            self._panel_force_reset = True
            self._panel_cells_at = None
            self._panel_cells_until = 0.0
            self._panel_cand = None
            self._slot_at = None
            self._slot_index = 0
            self._slot_move = None
            self._slot_click = True
            self._page_rows = 0
            self._free = False
            self._free_category = 0
            self._free_appliance = 0
            self._free_check_at = None
            self._free_check_enter = True
            self._free_check_until = 0.0
            self._top_check_at = None
            self._top_check_until = 0.0
            self._top_check_confirm = 0
            self._explore = False
            self._explore_check_at = None
            self._explore_check_until = 0.0
            self._explore_check_confirm = 0

    def leave_panel(self) -> None:
        """RB+A 点“开始烹饪”后：立刻退出食材面板/自由烹饪，回烹饪顶层。

        游戏的烹饪过程结束、再回烹饪主界面是游戏设定；程序这边从点击开始就
        回到顶层映射，期间继续屏蔽 F 的层检测。
        """
        with self._lock:
            if not self._panel and not self._free and not self._explore:
                return
            self._free = False
            self._explore = False
            self._explore_check_at = None
            self._explore_check_confirm = 0
            self._free_check_at = None
            self._panel = False
            self._panel_rows = []
            self._panel_cursor = (0, 0)
            self._panel_cursor_reset = False
            self._panel_minus_at = None
            self._panel_minus_click = None
            self._panel_sig = b""
            self._panel_force_reset = True
            self._panel_cells_at = None
            self._panel_cells_until = 0.0
            self._panel_cand = None
            self._slot_at = None
            self._slot_move = None
            self._slot_click = True
            self._top_check_at = None
            self._top_check_confirm = 0

    def request_next_slot(self, now: float | None = None, click: bool = True) -> None:
        """RB+↓：检测右侧食材槽并切到下一个（到最后一个停，不循环）。

        click=True 时把光标移到槽位并立即点击；click=False 时只移动光标（悬停高亮），
        由后续 A 单击当前光标位置触发。
        """
        with self._lock:
            if not self.active or self._slot_at is not None or self._panel_cells_at is not None:
                return
            self._slot_dir = 1
            self._slot_click = click
            self._slot_at = time.monotonic() if now is None else now

    def request_prev_slot(self, now: float | None = None, click: bool = True) -> None:
        """RB+↑：检测右侧食材槽并切到上一个（到第一个停，不循环）。"""
        with self._lock:
            if not self.active or self._slot_at is not None or self._panel_cells_at is not None:
                return
            self._slot_dir = -1
            self._slot_click = click
            self._slot_at = time.monotonic() if now is None else now

    def request_panel_minus(self, now: float | None = None) -> None:
        """RB+Y：定位当前格子徽章上的橙色减号并点击（删除该食材）。"""
        with self._lock:
            if not self.active or not self._panel or not self._panel_rows:
                return
            if self._panel_minus_at is not None or self._panel_minus_click is not None:
                return
            self._panel_minus_at = time.monotonic() if now is None else now

    def take_panel_minus_click(self) -> tuple[float, float] | None:
        with self._lock:
            click, self._panel_minus_click = self._panel_minus_click, None
        return click

    def panel_cursor_point(self) -> tuple[float, float] | None:
        """当前光标所在的固定交点（归一化）；面板未就绪返回 None。"""
        with self._lock:
            if not self._active_panel_locked():
                return None
            r, c = self._panel_cursor
            rows = self._panel_rows
            if r >= len(rows) or not rows[r]:
                return None
            c = min(c, len(rows[r]) - 1)
            return rows[r][c]

    def _active_panel_locked(self) -> bool:
        return bool(self.active and self._panel and self._panel_rows)

    def panel_nav(self, dx: int, dy: int):
        """十字键导航：返回 (目标交点或 None, 滚轮方向)。

        滚轮方向：0=只移动光标；+1=第 1 行再按 ↑（滚轮向上）；-1=第 8 行再按 ↓
        （滚轮向下）。触发滚轮时 _panel_cursor 停在边缘不动。
        """
        with self._lock:
            if not self.active or not self._panel or not self._panel_rows:
                return None, 0
            rows = self._panel_rows
            r, c = self._panel_cursor
            if r >= len(rows):
                r, c = 0, 0
            if not rows[r]:
                return None, 0
            c = min(c, len(rows[r]) - 1)
            if dy < 0 and r == 0:
                return None, 1
            if dy > 0 and r == len(rows) - 1:
                return None, -1
            nr, nc = r, c
            if dy:
                nr = max(0, min(len(rows) - 1, r + dy))
                nc = min(c, max(0, len(rows[nr]) - 1)) if rows[nr] else 0
            elif dx:
                nc = max(0, min(len(rows[r]) - 1, c + dx))
            self._panel_cursor = (nr, nc)
            return rows[nr][nc], 0

    def take_panel_cursor_reset(self) -> bool:
        """面板打开/切槽完成后取走一次“把系统光标放首行首格”的信号。"""
        with self._lock:
            reset, self._panel_cursor_reset = self._panel_cursor_reset, False
        return reset

    def cycle_category(self) -> tuple[float, float] | None:
        """按固定顺序返回下一次 RB+X 要点击的分类图标坐标，并推进状态。"""
        with self._lock:
            if not self.active:
                return None
            target = CATEGORY_TARGETS[self._category]
            self._category = (self._category + 1) % len(CATEGORY_TARGETS)
            return target

    def request_quantity(self, direction: int = 1, now: float | None = None) -> None:
        """RB+←/→ 菜品数量：延迟截图读数字，减少/增加 1 份（到 1/5 停，不循环）。"""
        with self._lock:
            if not self.active:
                return
            if self._qty_at is not None:
                return
            self._qty_dir = 1 if direction >= 0 else -1
            self._qty_at = (time.monotonic() if now is None else now) + QTY_DELAY

    def take_click(self) -> tuple[float, float] | None:
        with self._lock:
            click, self._click = self._click, None
        return click

    def take_slot_move(self) -> tuple[float, float] | None:
        """取走待执行的槽位“仅移动光标”目标（不产生点击）。"""
        with self._lock:
            target, self._slot_move = self._slot_move, None
        return target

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
            slot_at = self._slot_at
            cells_at = self._panel_cells_at
            panel = self._panel
            minus_at = self._panel_minus_at
            free_check_at = self._free_check_at
            free_check_enter = self._free_check_enter
            free_check_until = self._free_check_until
            top_check_at = self._top_check_at
            top_check_until = self._top_check_until
            explore_check_at = self._explore_check_at
            explore_check_until = self._explore_check_until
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
                        self._qty_dir = 1
                        self._click = None
                        self._panel = False
                        self._panel_rows = []
                        self._panel_cursor = (0, 0)
                        self._panel_cursor_reset = False
                        self._panel_minus_at = None
                        self._panel_minus_click = None
                        self._panel_sig = b""
                        self._panel_force_reset = True
                        self._panel_cand = None
                        self._panel_cells_at = None
                        self._panel_cells_until = 0.0
                        self._slot_at = None
                        self._slot_index = 0
                        self._page_rows = 0
                        self._free = False
                        self._free_category = 0
                        self._free_appliance = 0
                        self._free_check_at = None
                        self._free_check_enter = True
                        self._free_check_until = 0.0
                        self._top_check_at = None
                        self._top_check_until = 0.0
                        self._top_check_confirm = 0
                        self._explore = False
                        self._explore_check_at = None
                        self._explore_check_until = 0.0
                        self._explore_check_confirm = 0
                        self._reported = "cook_enter"
                return
            if hits is not None:
                self._confirm = 0
            if now - pending > ENTRY_TIMEOUT:
                with self._lock:
                    self._pending_at = None
                    self._confirm = 0
            return
        if active and explore_check_at is not None and now >= explore_check_at:
            with self._lock:
                self._explore_check_at = None
            image = self._grab()
            present = explore_layer_present(image) if image is not None else False
            with self._lock:
                if present:
                    self._explore_check_confirm += 1
                    if self._explore_check_confirm >= EXPLORE_CHECK_CONFIRM:
                        self._explore = True
                        self._free = False
                        self._panel = True
                        self._panel_rows = [list(row) for row in EXPLORE_GRID_ROWS]
                        self._panel_cursor = (0, 0)
                        self._panel_cursor_reset = True
                        self._panel_force_reset = False
                        self._panel_cand = None
                        self._page_rows = len(EXPLORE_GRID_ROWS)
                        self._free_category = 0
                        self._free_appliance = 0
                        self._slot_at = None
                        self._slot_index = 0
                        self._slot_dir = 1
                        self._explore_check_at = None
                        self._explore_check_confirm = 0
                        self._free_check_at = None
                        self._top_check_at = None
                        return
                else:
                    self._explore_check_confirm = 0
                if now < explore_check_until:
                    self._explore_check_at = now + EXPLORE_CHECK_INTERVAL
                else:
                    self._explore_check_confirm = 0
            return
        if active and top_check_at is not None and now >= top_check_at:
            with self._lock:
                self._top_check_at = None
            top_state = self._capture_top_state()
            with self._lock:
                if (
                    top_state is not None
                    and top_state[0] >= FEATURE_HITS_MIN
                    and not top_state[1]
                ):
                    self._top_check_confirm += 1
                    if self._top_check_confirm >= TOP_CHECK_CONFIRM:
                        self._top_check_confirm = 0
                        self._clear_subpage_locked()
                        return
                else:
                    self._top_check_confirm = 0
                if now < top_check_until:
                    self._top_check_at = now + TOP_CHECK_INTERVAL
                else:
                    self._top_check_confirm = 0
            return
        if active and free_check_at is not None and now >= free_check_at:
            with self._lock:
                self._free_check_at = None
            image = self._grab()
            present = False
            if image is not None:
                w, h = image.size
                present = _panel_present(image, w, h)
            if free_check_enter:
                if present:
                    with self._lock:
                        self._free = True
                        self._explore = False
                        self._panel = True
                        self._panel_rows = [list(row) for row in PANEL_GRID_ROWS]
                        self._panel_cursor = (0, 0)
                        self._panel_cursor_reset = True
                        self._panel_force_reset = False
                        self._panel_cand = None
                        self._page_rows = 8
                        self._free_category = 0
                        self._free_appliance = 0
                        self._free_check_at = None
                elif now < free_check_until:
                    with self._lock:
                        self._free_check_at = now + 0.1
            elif not present:
                with self._lock:
                    self._free = False
                    self._panel = False
                    self._panel_rows = []
                    self._panel_cursor = (0, 0)
                    self._panel_cursor_reset = False
                    self._panel_sig = b""
                    self._panel_cand = None
                    self._free_check_at = None
            elif now < free_check_until:
                with self._lock:
                    self._free_check_at = now + 0.1
            return
        if active and slot_at is not None and now >= slot_at:
            with self._lock:
                self._slot_at = None
                direction = self._slot_dir
                click = self._slot_click
            image = self._grab()
            if image is not None:
                w, h = image.size
                slots = _slot_centers(image, w, h)
                if slots:
                    with self._lock:
                        if direction > 0:
                            idx = self._slot_index
                            if idx >= len(slots):
                                idx = -1
                            else:
                                self._slot_index = idx + 1
                        else:
                            current = self._slot_index - 1
                            if current > 0:
                                idx = current - 1
                                self._slot_index = current
                            else:
                                idx = -1
                        if idx >= 0:
                            target = (slots[idx][0] / w, slots[idx][1] / h)
                            if click:
                                self._click = target
                                self._panel = True
                                if self._explore:
                                    # 探索层切槽：左侧面板一直在，不走 _panel_present 确认；
                                    # 否则锚点不匹配会把 _panel/_panel_rows 清掉，导致上下/滚轮失效。
                                    self._panel_rows = [list(row) for row in EXPLORE_GRID_ROWS]
                                    self._panel_cursor = (0, 0)
                                    self._panel_cursor_reset = True
                                    self._panel_force_reset = False
                                    self._panel_cells_at = None
                                    self._panel_cells_until = 0.0
                                    self._page_rows = len(EXPLORE_GRID_ROWS)
                                else:
                                    self._panel_rows = []
                                    self._panel_cursor = (0, 0)
                                    self._panel_cursor_reset = False
                                    self._panel_force_reset = True
                                    self._panel_cells_at = now + PANEL_OPEN_DELAY
                                    self._panel_cells_until = now + PANEL_OPEN_DELAY + PANEL_OPEN_TIMEOUT
                                self._panel_minus_at = None
                                self._panel_minus_click = None
                                self._panel_sig = b""
                                self._panel_cand = None
                            else:
                                # 自由/探索层：只移动光标到槽位（悬停高亮），不点击；
                                # 由 A 单击当前光标位置触发重选/删除。
                                self._slot_move = target
                        self._slot_dir = 1
            return
        if active and panel and cells_at is not None and now >= cells_at:
            with self._lock:
                self._panel_cells_at = None
            image = self._grab()
            ok = False
            if image is not None:
                w, h = image.size
                # 只用固定背景锚点确认面板出现；不再逐格识别，鼠标目标来自固定的
                # 8x4 交点网格（半行不纳入）。
                ok = _panel_present(image, w, h)
            if ok:
                with self._lock:
                    rows = EXPLORE_GRID_ROWS if self._explore else PANEL_GRID_ROWS
                    self._panel_rows = [list(row) for row in rows]
                    self._panel_cursor = (0, 0)
                    self._panel_cursor_reset = True
                    self._panel_force_reset = False
                    self._panel_cand = None
                    self._page_rows = len(rows)
            elif now >= self._panel_cells_until:
                with self._lock:
                    self._panel = False
                    self._free = False
                    self._panel_rows = []
                    self._panel_cursor = (0, 0)
                    self._panel_cursor_reset = False
                    self._panel_minus_at = None
                    self._panel_minus_click = None
                    self._panel_sig = b""
                    self._panel_cand = None
            else:
                with self._lock:
                    self._panel_cells_at = now + PANEL_RETRY_INTERVAL
            return
        if active and minus_at is not None and now >= minus_at:
            with self._lock:
                self._panel_minus_at = None
                rows = self._panel_rows
                r, c = self._panel_cursor
            image = self._grab()
            if image is not None and rows and r < len(rows) and rows[r]:
                w, h = image.size
                c = min(c, len(rows[r]) - 1)
                target = _panel_minus_center(image, rows[r][c], w, h)
                if target is not None:
                    with self._lock:
                        self._panel_minus_click = target
            return
        if active and qty_at is not None and now >= qty_at:
            with self._lock:
                self._qty_at = None
            result = self._capture_quantity()
            if result is not None:
                number, at_max = result
                with self._lock:
                    if self._qty_dir > 0:
                        if not at_max:
                            self._click = CLICK_PLUS
                    elif number > 1:
                        self._click = CLICK_MINUS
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

    def _capture_top_state(self) -> tuple[int, bool] | None:
        """烹饪顶层判定用：特征命中数 + 左侧面板是否仍在。"""
        image = self._grab()
        if image is None:
            return None
        try:
            w, h = image.size
            return feature_hits(image), _panel_present(image, w, h)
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
