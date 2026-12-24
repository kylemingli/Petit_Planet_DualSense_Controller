"""手柄守护进程：热插拔识别多协议手柄、组合键解析、DualSense 触控板双模式与游戏输入送达。"""
from __future__ import annotations

import contextlib
import ctypes
import sys
from dataclasses import replace
import threading
import time

from .bindings import ACTION_CATALOG, BindingStore, ChordResolver
from .layer_exit_check import LayerExitCheck
from .devices import GamepadManager, list_hid_pads
from .dialogue_layer import AVAILABLE as DIALOGUE_AVAILABLE, DialogueLayer
from .cooking_layer import (
    AVAILABLE as COOKING_AVAILABLE,
    CLICK_DETAIL,
    CLICK_FREE,
    CLICK_POWER,
    CLICK_SKILL,
    CLICK_PIN,
    CLICK_START,
    EXPLORE_DETAIL,
    FREE_APPLIANCE_TOGGLE,
    COOK_RECIPE_CURSOR,
    EXPLORE_DEFAULT_CURSOR,
    PANEL_DEFAULT_CURSOR,
    PANEL_DETAIL,
    CookingLayer,
)
from .engine import Command, ConfigStore, Engine, EngineConfig
from .frame_input import (
    CLICK_SUPPRESS_WINDOW as CLICK_SUPPRESS_WINDOW,
    ClickSuppressor,
    filter_taps_while_tool_held as filter_taps_while_tool_held,
    plan_frame_input,
)
from .haptic_config import HapticStore
from .haptic_runtime import HapticRuntime
from .hid_native import DUALSENSE_PIDS, SONY_VID
from .model import Button, Kind, Reading
from .menu_navigation import (
    AVAILABLE as MENU_NAV_AVAILABLE,
    CAPTURE_INTERVAL,
    MAX_FRAME_AGE,
    MENU_EXIT_GRACE,
    MenuCapture,
    MenuSelection,
)
from .profiles import profile_for
from .sink import USER32, InputSink, cursor_pos, foreground_game_client, game_status, is_admin
from .touchpad import TouchpadProcessor
from .ui import build_fingerprint

TOGGLE_HOTKEY = 0x77  # F8
# 每 0.65s 全量枚举 HID 会让蓝牙手柄句柄抖动、偶发「断连」。放宽到 1.2s，
# 热插拔仍由界面「重新扫描」按钮即时触发。
RESCAN_INTERVAL = 1.2
STATUS_INTERVAL = 0.35  # 前台窗口 / 权限诊断刷新间隔（P1-2 后由后台线程负责）
CAPTURE_TIMEOUT = 30.0
DISCONNECT_GRACE_FRAMES = 3  # 连续 3 帧读不到才松手，容忍蓝牙/USB 瞬时丢帧

# P1-1：单帧位移最多补 2 帧的时间。旧逻辑把 dt 裁到 50ms（约 6 帧），
# 一次长卡顿后满摇杆会一次性灌入 1500*0.05=75px，视角猛跳一下；
# 2 帧上限（默认约 16.7ms）既保留低帧率下的速度补偿，又把长卡顿的
# 单帧位移砍到约 25px。用 interval 的倍数而非绝对值，--fps 变化时仍成立。
MAX_DT_FRAMES = 2.0
BAG_DIRECTION_MAX_WAIT = 0.55
BAG_DIRECTIONS = frozenset({Button.DPAD_UP, Button.DPAD_DOWN, Button.DPAD_LEFT, Button.DPAD_RIGHT})
# 对话层放行的动作：A 的三路输出（F / 左键 / Space）、RT 的鼠标左键按住、
# 长按 B 的 Esc、滚轮透传。
DIALOGUE_ALLOWED_ACTIONS = frozenset({
    "interact", "confirm_click", "vault", "use_tool", "phone", "wheel_up", "wheel_down",
})
# 烹饪层固定坐标点击：光标移到目标后等一帧再点，给游戏 UI 悬停注册时间。
COOK_CLICK_DELAY = 0.05
# 食材面板点完“减号/详情”这类偏移目标后，把光标放回图标中心前等一会。
COOK_RESTORE_DELAY = 0.12
# 自由烹饪 8x4 边缘滚轮长按连发：按住 0.4s 后每 0.12s 发一格。
FREE_HOLD_DELAY = 0.4
FREE_HOLD_INTERVAL = 0.12


def _log_runtime_error(text: str) -> None:
    """把运行时异常落盘：windowed 模式没有控制台，用户只能靠日志反馈问题。

    与 __main__ 的 _log_startup_note 写入同一路径（LOCALAPPDATA/PetitPad/error.log），
    异常本身绝不外抛，避免「写日志失败」变成第二次崩溃。
    """
    try:
        import os
        import tempfile
        import traceback
        from pathlib import Path

        base = Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()) / "PetitPad"
        base.mkdir(parents=True, exist_ok=True)
        with (base / "error.log").open("a", encoding="utf-8") as fh:
            fh.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {text}\n")
            fh.write(traceback.format_exc())
    except Exception:
        pass


# winmm: timeBeginPeriod / timeEndPeriod 成功时返回 TIMERR_NOERROR(0)。
TIMERR_NOERROR = 0
HIGH_RES_TIMER_PERIOD_MS = 1


@contextlib.contextmanager
def _high_res_timer():
    """在 Windows 上把系统时钟分辨率临时提升到 1ms（P0-1 帧节拍修复）。

    Windows 默认计时器粒度约 15.6ms：主循环 1/120≈8.33ms 的 sleep 会被量化，
    实际退化成约 64Hz 且帧间隔忽长忽短。右摇杆是唯一的每帧连续量输入，
    帧间隔抖动会直接表现为「转动视角忽快忽慢 / 卡顿」。提升粒度后 sleep 能
    真正接近 8.33ms，帧间隔变稳定。

    只影响本进程的计时器粒度，不发送键鼠输入、不触碰实体设备、不产生震动；
    timeBeginPeriod / timeEndPeriod 严格成对调用，异常或失败时静默降级。
    与 P0-2 的绝对截止节拍叠加：粒度负责「睡得准」，截止节拍负责「不漂移」。
    """
    winmm = None
    enabled = False
    if sys.platform == "win32":
        try:
            winmm = ctypes.WinDLL("winmm")
            winmm.timeBeginPeriod.argtypes = [ctypes.c_uint]
            winmm.timeBeginPeriod.restype = ctypes.c_uint
            winmm.timeEndPeriod.argtypes = [ctypes.c_uint]
            winmm.timeEndPeriod.restype = ctypes.c_uint
            if winmm.timeBeginPeriod(HIGH_RES_TIMER_PERIOD_MS) == TIMERR_NOERROR:
                enabled = True
        except (OSError, AttributeError):
            winmm = None
    try:
        yield enabled
    finally:
        if enabled and winmm is not None:
            try:
                winmm.timeEndPeriod(HIGH_RES_TIMER_PERIOD_MS)
            except (OSError, AttributeError):
                pass


class Hub:
    """线程安全的最新状态，供界面轮询与控制。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.stop_event = threading.Event()
        self._state: dict = {
            "enabled": True,
            "device": None,
            "devices": [],
            "profile": None,
            "reading": Reading().as_dict(),
            "config": EngineConfig().as_dict(),
            "actions": [a.as_dict() for a in ACTION_CATALOG],
            "bindings": {},
            "build_overrides": {},
            "build_mode": False,
            "build_tool_group": 0,
            "touchpad_swipes": {},
            "touchpad": {"mode": "gesture", "last_event": "", "last_event_at": 0.0},
            "active_actions": [],
            "active_modifiers": [],
            "capture_active": False,
            "fps": 120,
            # 空壳打包（scripts/build_clean.ps1 顶替 menu_navigation）时该标志为
            # False，界面据此把「对话和背包导航」开关置灰并说明原因，避免用户
            # 勾了一个没有任何效果的开关。
            "menu_nav_available": MENU_NAV_AVAILABLE,
            "game_running": False,
            "foreground": False,
            "game_title": "",
            "is_admin": is_admin(),
            "game_elevated": False,
            "uipi_blocked": False,
            "send_ok": True,
            "updated": 0.0,
            # 设备数据帧诊断：connected 与「真的读到输入」是两回事。
            "data_ok": True,
            "frames": 0,
            "last_report_id": "",
            "activity": 0,
            "report_mode": "",
            "build_id": build_fingerprint(),
            "notice": "",
            "notice_at": 0.0,
            # 前台窗口识别诊断，便于定位「游戏没被认出来」。
            "fg_exe": "",
            "fg_title": "",
            "fg_class": "",
            "fg_matched": False,
        }
        self.owner = None

    def publish(self, **changes) -> None:
        with self._lock:
            self._state.update(changes)
            self._state["updated"] = time.time()

    def snapshot(self) -> dict:
        with self._lock:
            snap = dict(self._state)
        # 滚轮发送统计直接从 InputSink 读取，界面可区分「组合键没触发」和「游戏没响应」。
        owner = self.owner
        sink = getattr(owner, "sink", None) if owner is not None else None
        if sink is not None:
            try:
                snap.update(sink.wheel_stats())
            except Exception:  # 状态读取异常不能让 /api/state 变成零字节空响应
                snap.update({"wheel_up_sent": 0, "wheel_down_sent": 0, "last_wheel_at": 0.0})
        return snap

    def set_enabled(self, enabled: bool) -> bool:
        owner = self.owner
        if owner is not None:
            owner.set_enabled(enabled)
        return bool(enabled)

    def update_config(self, patch: dict) -> dict:
        owner = self.owner
        if owner is not None:
            return owner.update_config(patch)
        with self._lock:
            cfg = EngineConfig()
            cfg.update(self._state.get("config") or {})
            updated = cfg.update(patch)
            self._state["config"] = updated
            return updated

    def update_bindings(
        self,
        bindings_patch: dict | None = None,
        touchpad_swipes_patch: dict | None = None,
        build_overrides_patch: dict | None = None,
    ) -> dict:
        owner = self.owner
        if owner is not None:
            return owner.update_bindings(bindings_patch, touchpad_swipes_patch, build_overrides_patch)
        return {}

    def reset_bindings(self) -> dict:
        owner = self.owner
        if owner is not None:
            return owner.reset_bindings()
        return {}

    def set_touchpad_mode(self, mode: str) -> str:
        owner = self.owner
        if owner is not None:
            return owner.set_touchpad_mode(mode)
        return mode

    def set_capture(self, active: bool) -> bool:
        owner = self.owner
        if owner is not None:
            return owner.set_capture(active)
        return False

    def select_device(self, device_id: str) -> bool:
        owner = self.owner
        if owner is not None:
            return owner.select_device(device_id)
        return False

    def rescan(self) -> list[dict]:
        owner = self.owner
        if owner is not None:
            return owner.force_rescan()
        return []

    def rumble(self, strength: float = 0.45, duration: float = 0.22) -> bool:
        owner = self.owner
        if owner is not None:
            return owner.rumble(strength, duration)
        return False

    def haptics(self) -> dict:
        owner = self.owner
        return owner.haptic_store.as_dict() if owner is not None else {}

    def set_haptics(self, patch: dict) -> dict:
        owner = self.owner
        return owner.haptic_store.update(patch) if owner is not None else {}

    def reset_haptics(self) -> dict:
        owner = self.owner
        return owner.haptic_store.reset() if owner is not None else {}

    def test_haptics(self) -> bool:
        owner = self.owner
        return owner.test_haptics() if owner is not None else False

    def set_haptic_game_events(self, events: dict) -> dict:
        """由游戏状态检测器注入：tool/fish_signal/nibble/hooked/line_tension。"""
        owner = self.owner
        return owner.set_haptic_game_events(events) if owner is not None else {}

    def test_wheel(self, direction: int = 1, count: int = 3) -> bool:
        owner = self.owner
        return owner.test_wheel(direction, count) if owner is not None else False

    def request_shutdown(self) -> None:
        self.stop_event.set()


class Daemon:
    def __init__(
        self,
        hub: Hub | None = None,
        fps: int = 120,
        index: int = 0,
        store: BindingStore | None = None,
        haptic_store: HapticStore | None = None,
        config_store: ConfigStore | None = None,
    ) -> None:
        self.hub = hub or Hub()
        self.hub.owner = self
        self.manager = GamepadManager()
        self.backend = self.manager.xinput
        self.config_store = config_store or ConfigStore()
        self.engine = Engine(self.config_store.load(EngineConfig()))
        self.store = store or BindingStore()
        self.haptic_store = haptic_store or HapticStore()
        self.haptic_runtime = HapticRuntime()
        # 真实游戏事件注入点；没有检测器时保持为空，触觉层绝不凭 A 键猜钓鱼事件。
        self.haptic_game_events: dict = {}
        self.resolver = ChordResolver()
        self.click_suppressor = ClickSuppressor()
        self.menu_capture = MenuCapture()
        self.menu_selection = MenuSelection()
        # 对话层（测试）：F 触发识别；只在普通层生效，与建造层/旧菜单层互斥。
        self.dialogue = DialogueLayer()
        self._dialogue_b_latched = False
        # 烹饪层（测试）：与对话层同级，F 触发识别；固定坐标点击 + 数量循环。
        self.cooking = CookingLayer()
        self._cook_b_latched = False
        self._cook_click_queue: list[tuple[float, float, float]] = []
        # 食材面板点击减号/详情后：把系统光标放回原图标中心（归一化坐标）。
        self._cook_restore_pos: tuple[float, float] | None = None
        self._cook_restore_at: float | None = None
        # 自由烹饪边缘滚轮长按连发状态（0=无；+1 上边缘 / -1 下边缘）。
        self._free_edge_dir = 0
        self._free_edge_at = 0.0
        self._free_edge_next = 0.0
        # 建造层短按 Esc 是否已退回普通层：延迟 1.5s 截图检查普通层 HUD 标志。
        self.exit_check = LayerExitCheck()
        # 对话层内推左摇杆：静止→推动 的边沿触发一次识别（冷却 1s），用于发现
        # 剧情自己结束的对话并退回普通层，避免层残留让 F 无法正常交互。
        self._dialogue_stick_moving = False
        self._dialogue_move_refresh_at = 0.0
        self._menu_consuming = False
        self._menu_armed = False
        self._bag_direction: tuple[float, frozenset[Button]] | None = None
        self._last_menu_at = 0.0
        # 建造层：状态只由游戏编辑器驱动（Y→K 进、长按 B→Esc 出），没有手动开关。
        self._build_mode = False
        # 建造工具组：点按 RB 在 道路/印花 → 河流 → 山体 间循环。
        self._build_tool_group = 0
        self._tool_cycle_latched = False
        self.touchpad = TouchpadProcessor()
        self.sink = InputSink()
        self.sink.on_f_press = self._on_f_emitted
        self.dialogue.f_held = lambda: self.sink.key_held("F")
        self.cooking.f_held = lambda: self.sink.key_held("F")
        self.devices = []
        self.index = index
        self._selected_device_id = ""
        self._op_lock = threading.RLock()
        self.fps = max(30, fps)
        self.enabled = True
        self.interval = 1.0 / self.fps
        self._rescan_at = 0.0
        self._disconnect_frames = 0
        self._status_at = 0.0
        self._capture_until = 0.0
        self._was_capturing = False
        # 物理按住但已被作废的键：HID 超时 / 断连 / 录键结束后，必须等真正
        # 松开再按一次才允许重新触发，避免旧按住状态在恢复时被当成新按下。
        self._last_pressed: frozenset[Button] = frozenset()
        self._stale_pressed: set[Button] = set()
        self._menu_b_exit_latched = False
        self._last_toggle = 0.0
        self._auto_switch_at = 0.0
        # 逐帧异常隔离：单帧异常不再杀死整个主循环（否则表现为「用几分钟突然
        # 不能操控，只能重启」）。连续异常时松手防卡键、节流写日志、超过阈值
        # 尝试重置读取管线，给偶发 ctypes/HID 错误自愈机会。
        self._frame_error_streak = 0
        self._frame_error_logged = 0
        self._profile_cache: dict = {}
        self._cached_game_status: dict = game_status()
        # P1-2：后台低频监控线程是否接管了慢速枚举 / 窗口状态刷新。
        self._bg_monitor_active = False
        self.hub.publish(
            config=self.engine.config.as_dict(),
            actions=[a.as_dict() for a in ACTION_CATALOG],
            bindings=self.store.bindings,
            build_overrides=self.store.build_overrides,
            build_mode=self._build_mode,
            build_tool_group=self._build_tool_group,
            touchpad_swipes=self.store.touchpad_swipes,
            touchpad=self.touchpad.status_dict(),
            fps=self.fps,
            **self._cached_game_status,
        )

    def _reset_pipeline_locked(self) -> None:
        """重置输入管线状态（不含松键与清反馈），供断连 / 暂停 / 自愈复用。

        必须与 _clear_input_state_locked 保持一致的字段集合：漏掉菜单状态会让
        上一会话的 _menu_consuming 残留，菜单结束后继续吞掉移动 / 视角输入。
        """
        self.engine.reset()
        self.resolver.reset()
        self.click_suppressor.reset()
        self.touchpad.reset()
        self.menu_selection.reset()
        self._menu_consuming = False
        self._menu_armed = False
        self._bag_direction = None
        self._last_menu_at = 0.0
        self._cook_click_queue.clear()
        self._cook_b_latched = False
        self._cook_restore_pos = None
        self._cook_restore_at = None
        self._free_edge_dir = 0
        self._free_edge_at = 0.0
        self._free_edge_next = 0.0

    def _clear_input_state_locked(self) -> None:
        """在锁内统一释放输出并重置引擎、组合键和触控板状态。"""
        self.sink.release_all()
        self._reset_pipeline_locked()
        self.haptic_runtime.reset()
        self.manager.clear_feedback(self._device())

    def _invalidate_held_keys_locked(self) -> None:
        """作废旧按住序列：释放输出并记住当前物理按键，等松开后才重新触发。"""
        if self._last_pressed:
            self._stale_pressed.update(self._last_pressed)
        self._clear_input_state_locked()

    def _release_outputs_locked(self) -> None:
        """失焦 / 暂停 / 断连路径：有未确认松键就继续尝试，不受 active 标志限制。"""
        if self.sink.has_pending_release():
            self.sink.release_all()

    def _filtered_reading(self, reading: Reading) -> Reading:
        """过滤仍在物理按住但已被作废的键，直到它们真正松开。"""
        if not self._stale_pressed:
            return reading
        physical = frozenset(reading.pressed)
        self._stale_pressed.intersection_update(physical)
        if not self._stale_pressed:
            return reading
        return replace(
            reading,
            pressed=frozenset(p for p in physical if p not in self._stale_pressed),
        )

    def set_enabled(self, enabled: bool) -> None:
        with self._op_lock:
            self.enabled = bool(enabled)
            if not self.enabled:
                self._clear_input_state_locked()
            self.hub.publish(
                enabled=self.enabled,
                active_actions=[] if not self.enabled else self.hub.snapshot().get("active_actions", []),
                active_modifiers=[] if not self.enabled else self.hub.snapshot().get("active_modifiers", []),
            )

    @staticmethod
    def _is_dualsense(device) -> bool:
        """只对原生 HID 直连的 DualSense 成立。

        XInput 虚拟设备、DS4、Switch Pro、国产手柄一律排除，避免自动显现
        鼠标光标的特殊优化外溢到其它手柄的键位与组合键上。
        """
        if device is None:
            return False
        return (
            bool(getattr(device, "native_hid", False))
            and device.kind == Kind.PLAYSTATION
            and int(getattr(device, "vid", 0) or 0) == SONY_VID
            and int(getattr(device, "pid", 0) or 0) in DUALSENSE_PIDS
        )

    def _auto_show_mouse_hold(self, device, mode: str) -> bool:
        """DualSense 专用：切到触控板鼠标模式时自动按住 Alt 显现游戏内光标。

        全局开关 auto_alt_mouse_mode 默认开启且仍可手动关闭；RS/R3 的
        show_mouse(Alt) 手动显现键位保持不变。其它手柄一律不自动发送 Alt。
        """
        return bool(
            mode == "mouse"
            and self.engine.config.auto_alt_mouse_mode
            and self._is_dualsense(device)
        )

    def update_config(self, patch: dict) -> dict:
        with self._op_lock:
            updated = self.engine.config.update(patch)
            self.config_store.save(self.engine.config)
            self.hub.publish(config=updated)
            return updated

    def update_bindings(
        self,
        bindings_patch: dict | None = None,
        touchpad_swipes_patch: dict | None = None,
        build_overrides_patch: dict | None = None,
    ) -> dict:
        with self._op_lock:
            data = self.store.update(bindings_patch, touchpad_swipes_patch, build_overrides_patch)
            self.resolver.reset()
            self.hub.publish(
                bindings=data["bindings"],
                build_overrides=data["build_overrides"],
                touchpad_swipes=data["touchpad_swipes"],
            )
            return data

    def reset_bindings(self) -> dict:
        with self._op_lock:
            data = self.store.reset()
            self.resolver.reset()
            self._build_mode = False
            self._build_tool_group = 0
            self._tool_cycle_latched = False
            self.hub.publish(
                bindings=data["bindings"],
                build_overrides=data["build_overrides"],
                touchpad_swipes=data["touchpad_swipes"],
                build_mode=False,
                build_tool_group=0,
            )
            return data

    def set_touchpad_mode(self, mode: str) -> str:
        with self._op_lock:
            m = self.touchpad.set_mode(mode)
            self.hub.publish(touchpad=self.touchpad.status_dict())
            return m

    def set_capture(self, active: bool) -> bool:
        with self._op_lock:
            target = bool(active)
            if target:
                self._capture_until = time.monotonic() + CAPTURE_TIMEOUT
                self._invalidate_held_keys_locked()
            else:
                self._capture_until = 0.0
                # 保存 / 取消录键时按住的键不能立刻打进游戏；松开并再次按下才生效。
                self._invalidate_held_keys_locked()
            self.hub.publish(
                capture_active=target,
                active_actions=[] if target else self.hub.snapshot().get("active_actions", []),
                active_modifiers=[] if target else self.hub.snapshot().get("active_modifiers", []),
            )
            return target

    def select_device(self, device_id: str) -> bool:
        with self._op_lock:
            for i, dev in enumerate(self.devices):
                if dev.device_id == device_id:
                    changed = (self._selected_device_id != dev.device_id) or (self.index != i)
                    self.index = i
                    self._selected_device_id = dev.device_id
                    self._invalidate_held_keys_locked()
                    self.hub.publish(
                        device=dev.as_dict(),
                        devices=[d.as_dict() for d in self.devices],
                        profile=self._profile(dev.kind).as_dict(),
                        reading=Reading().as_dict() if changed else self.hub.snapshot().get("reading", Reading().as_dict()),
                        active_actions=[],
                        active_modifiers=[],
                    )
                    return True
            return False

    def force_rescan(self) -> list[dict]:
        with self._op_lock:
            self._rescan_at = 0.0
            self._rescan(time.monotonic())
            device = self._device()
            payload = [d.as_dict() for d in self.devices]
            self.hub.publish(
                device=device.as_dict() if device is not None else None,
                devices=payload,
                profile=self._profile(device.kind).as_dict() if device is not None else None,
            )
            return payload

    def rumble(self, strength: float = 0.45, duration: float = 0.22) -> bool:
        with self._op_lock:
            return self.manager.rumble(self._device(), strength=strength, duration=duration)

    def set_haptic_game_events(self, events: dict) -> dict:
        with self._op_lock:
            self.haptic_game_events = dict(events) if isinstance(events, dict) else {}
            return dict(self.haptic_game_events)

    def test_haptics(self) -> bool:
        # 震动功能已按用户要求整体停用：测试按钮也不再向设备发送任何反馈。
        return False

    def test_wheel(self, direction: int = 1, count: int = 3) -> bool:
        """界面诊断用：直接向系统发滚轮事件，不要求游戏前台。"""
        return self.sink.wheel_test(direction, count)

    def _fire_haptics(
        self,
        frame,
        tapped: set[str],
        move_x: float,
        move_y: float,
        now: float,
        rt: float = 0.0,
        *,
        allow: bool,
    ) -> None:
        """把这一帧翻译成情境触觉事件并下发；关闭命令不受前台限制。"""
        # 即使输入没送达游戏也要推进运行时状态，否则松开 RT 后张力不会衰减、震动会残留。
        commands = self.haptic_runtime.frame(
            held=frame.held_actions,
            tapped=frozenset(tapped),
            move_x=move_x,
            move_y=move_y,
            now=now,
            config=self.haptic_store,
            rt=rt,
            game_events=self.haptic_game_events,
        )
        if not commands:
            return
        with self._op_lock:
            device = self._device()
            for fb in commands:
                if fb.clear:
                    # 清理命令必须始终执行，否则切到后台时持续扳机震动会残留。
                    self.manager.clear_feedback(device)
                    continue
                if not allow:
                    continue
                self.manager.feedback(
                    device,
                    fb.rumble,
                    trigger_strength=fb.trigger_strength,
                    trigger_frequency=fb.trigger_frequency,
                    trigger=fb.trigger,
                    trigger_ramp=fb.trigger_ramp,
                    high=fb.high,
                    low=fb.low,
                    duration=fb.duration,
                    auto_off=not fb.sustained,
                )

    def _hotkey(self) -> None:
        if USER32 is None:
            return
        pressed = bool(USER32.GetAsyncKeyState(TOGGLE_HOTKEY) & 0x0001)
        if pressed and time.monotonic() - self._last_toggle > 0.4:
            self._last_toggle = time.monotonic()
            self.set_enabled(not self.enabled)

    def _rescan(self, now: float, pads: list[dict] | None = None) -> bool:
        """同步重扫：界面「重新扫描」与后台线程缺席时的兜底。

        pads 由后台监控线程在锁外预枚举后传入，此时 scan() 跳过 SetupAPI
        全量枚举，锁内只做 discover、reader 管理与 WinMM 独立探测。
        """
        with self._op_lock:
            if now < self._rescan_at:
                return False
            self._rescan_at = now + RESCAN_INTERVAL
            devices = self.manager.scan(pads=pads) if pads is not None else self.manager.scan()
            return self._apply_scanned_devices_locked(devices)

    def _apply_scanned_devices_locked(self, devices: list) -> bool:
        """在 _op_lock 内应用一次扫描结果；不触碰 SetupAPI 枚举。"""
        prev_device = self._device()
        prev_id = prev_device.device_id if prev_device is not None else ""
        changed = [(d.device_id, d.kind) for d in devices] != [(d.device_id, d.kind) for d in self.devices]
        self.devices = devices

        if not self.devices:
            self.index = 0
            new_id = ""
        else:
            target_id = self._selected_device_id or prev_id
            matched_idx = None
            if target_id:
                for idx, dev in enumerate(self.devices):
                    if dev.device_id == target_id:
                        matched_idx = idx
                        break
            if matched_idx is not None:
                self.index = matched_idx
            elif self.index >= len(self.devices):
                self.index = 0
            active = self.devices[self.index]
            self._selected_device_id = active.device_id
            new_id = active.device_id

        if prev_id != new_id:
            self._clear_input_state_locked()
        return changed

    def _refresh_game_status(self, now: float) -> dict:
        """前台状态只由后台低频线程刷新；主循环直接读缓存，绝不在这里调 game_status()。"""
        if self._bg_monitor_active:
            return self._cached_game_status
        if now >= self._status_at:
            self._status_at = now + STATUS_INTERVAL
            self._cached_game_status = game_status()
        return self._cached_game_status

    def _background_monitor(self, stop: threading.Event) -> None:
        """P1-2 后台低频线程：锁外做耗时的 HID 枚举与游戏窗口检查。

        - list_hid_pads() 是模块级纯枚举，不持有 _op_lock / manager._lock，
          不触碰 reader 生命周期；即使被慢速 SetupAPI 卡住，主循环仍按 120Hz 推进；
        - scan(pads=...) 仍保留 WinMM 独立发现链，绝不退回「设备列表为空才探测」；
        - game_status() 同样在锁外计算，只把结果在锁内写入 _cached_game_status。
        """
        next_rescan = 0.0
        next_status = 0.0
        try:
            while not stop.is_set():
                now = time.monotonic()
                if now >= next_rescan:
                    next_rescan = now + RESCAN_INTERVAL
                    try:
                        pads = list_hid_pads()  # 锁外：慢速 SetupAPI 枚举
                    except Exception:
                        pads = None  # 枚举失败时跳过本次，保持上次设备列表
                    if stop.is_set():
                        break
                    if pads is not None:
                        with self._op_lock:
                            self._rescan_at = time.monotonic() + RESCAN_INTERVAL
                            self._apply_scanned_devices_locked(self.manager.scan(pads=pads))
                if now >= next_status:
                    next_status = now + STATUS_INTERVAL
                    try:
                        gstat = game_status()
                    except Exception:
                        # 中性降级：窗口枚举失败不推断为驱动 / 权限问题，沿用上次结果。
                        gstat = None
                    if gstat is not None and not stop.is_set():
                        with self._op_lock:
                            self._cached_game_status = gstat
                stop.wait(timeout=0.10)
        finally:
            # 线程异常退出时让主循环恢复同步兜底，避免设备永远不再重扫。
            self._bg_monitor_active = False

    def _menu_monitor(self, stop: threading.Event) -> None:
        # 与 _background_monitor 同样兜底：sample() 只认 ImportError/OSError/
        # ValueError，Pillow 与 ctypes 偶发的 RuntimeError / IndexError /
        # MemoryError 会直接杀死 petitpad-menu 线程，表现为菜单导航悄悄失效。
        # 这里隔离单轮异常、节流写日志并继续循环，绝不静默退出。
        logged = 0
        while not stop.is_set():
            now = time.monotonic()
            try:
                self.menu_capture.sample(
                    MENU_NAV_AVAILABLE
                    and self.engine.config.menu_navigation and self.enabled and now >= self._capture_until,
                    self.menu_selection.scroll_reference,
                )
            except Exception:
                logged += 1
                if logged in (1, 30) or logged % 300 == 0:
                    _log_runtime_error(
                        f"菜单导航采样连续异常 {logged} 次，已跳过本轮并保持线程运行"
                    )
                # 只解除菜单消费态：菜单识别不上了就立刻把输入还给玩家。
                # 不做整管线 reset，避免误松玩家正按着的移动键。
                with self._op_lock:
                    self.menu_selection.reset()
                    self._menu_armed = False
                    self._menu_consuming = False
            stop.wait(max(0, CAPTURE_INTERVAL - (time.monotonic()-now)))

    def _device(self):
        if not self.devices:
            return None
        if self._selected_device_id:
            for dev in self.devices:
                if dev.device_id == self._selected_device_id:
                    return dev
        return self.devices[min(self.index, len(self.devices) - 1)]

    def _maybe_switch_xinput_slot(self, now: float, current, reading) -> bool:
        """当前 XInput 槽位从未有过状态变化、而另一个槽位在动时自动切过去。

        Steam Input / reWASD / DS4Windows 会创建虚拟 XInput 设备并占住 slot 0，
        真实手柄被挤到后面的槽位；此时界面照样显示「已连接」，但读数永远全零。
        """
        if current is None or current.native_hid or current.transport != "xinput":
            return False
        if int(getattr(reading, "activity", 0) or 0) > 0:
            return False
        if now - self._auto_switch_at < 1.5:
            return False
        backend = getattr(self.manager, "xinput", None)
        activity = getattr(backend, "activity", None)
        if not callable(activity):
            return False
        best_id, best_score = "", 0
        for dev in self.devices:
            if dev.native_hid or dev.transport != "xinput" or dev.device_id == current.device_id:
                continue
            score = int(activity(dev.index))
            if score > best_score:
                best_id, best_score = dev.device_id, score
        if not best_id or best_score <= 0:
            return False
        self._auto_switch_at = now
        if self.select_device(best_id):
            self.hub.publish(
                notice="当前手柄槽位一直没有输入，已自动切换到有数据的槽位。",
                notice_at=time.time(),
            )
            return True
        return False

    def _profile(self, kind: Kind):
        profile = self._profile_cache.get(kind)
        if profile is None:
            profile = profile_for(kind)
            self._profile_cache[kind] = profile
        return profile

    def _apply_build_toggle(self, held: set[str], tapped: set[str], now: float) -> None:
        """让建造层跟随游戏编辑器，并处理点按 RB 循环工具组这两个内部动作。

        output 为空串本就不发键；这里显式移除循环动作，避免出现在 active_actions
        里误导。RB 的组合键（撤销/重做、滚轮）成立时 r1 进入 _modifier_used，
        点按不会误触发工具组切换。

        建造层的进出没有手动开关，只认游戏侧信号：Y 发出的 K 是「进星球建设」，
        长按 B 发出的 Esc 是「退出编辑器」。这两个键都由本程序自己发出，所以能
        直接拿来同步，用户不必再记一个额外的切换键。

        B 固定：短按发 Esc 后走统一的主界面检查（没检测到就保持建造层映射），
        长按（phone）无条件立刻复位到普通层映射。
        """
        cycling = "build_tool_cycle" in held or "build_tool_cycle" in tapped
        held.discard("build_tool_cycle")
        tapped.discard("build_tool_cycle")

        if "planet_build" in tapped:
            if not self._build_mode:
                self._build_mode = True
                self.exit_check.cancel()
                self.hub.publish(build_mode=True)
        elif (tapped | held) & {"phone", "close_ui"}:
            if self._build_mode:
                self._build_mode = False
                self.exit_check.cancel()
                self.hub.publish(build_mode=False)

        # B 短按（build_cancel）发过 Esc：统一延迟截图检查主界面；确认才退出。
        if self._build_mode and "build_cancel" in tapped:
            self.exit_check.request(now)

        if cycling and not self._tool_cycle_latched:
            self._tool_cycle_latched = True
            self._build_tool_group = (self._build_tool_group + 1) % 3
            self.hub.publish(build_tool_group=self._build_tool_group)
        elif not cycling:
            self._tool_cycle_latched = False

    def _on_f_emitted(self) -> None:
        """键盘 F 真正发出时：只有普通层才让对话层 / 烹饪层开始 500ms 后识别。

        建造层（Y→F 找角度）和旧菜单层都不触发，保证「菜单判断只在普通层生效」。
        对话层与烹饪层同级、互斥：各自由自己的特征识别命中后才会真正进入。
        """
        dialogue_on = DIALOGUE_AVAILABLE and self.engine.config.dialogue_layer
        cooking_on = COOKING_AVAILABLE and self.engine.config.cooking_layer
        if not (dialogue_on or cooking_on):
            return
        if self._build_mode or self._menu_consuming:
            return
        if self.dialogue.active:
            # 对话层内再按 F（A 也会发 F）：刷新胶囊/判断是否已退出，不做定时采样。
            # F 若长按（到点时仍按着）则跳过截图。
            if dialogue_on:
                self.dialogue.request_refresh(capsules=True, from_f=True)
            return
        if self.cooking.active:
            # 烹饪层内 A 只发左键、不再发 F（F 是普通层的层检测触发键）；这里只做保护。
            return
        if dialogue_on:
            self.dialogue.request_enter()
        if cooking_on:
            self.cooking.request_enter()

    def _route_dialogue_input(
        self, cmd: Command, tapped: set[str], held: set[str], now: float,
    ) -> tuple[set[str], set[str]]:
        """对话层：只放行 A（F/左键/Space）、滚轮透传与长按 B 的 Esc；↑/↓ 跳胶囊。"""
        moving = abs(cmd.move_x) > 0.05 or abs(cmd.move_y) > 0.05
        if moving and not self._dialogue_stick_moving and now - self._dialogue_move_refresh_at >= 1.0:
            self._dialogue_move_refresh_at = now
            self.dialogue.request_refresh()
        self._dialogue_stick_moving = moving
        # RB+↑/↓ 是滚轮透传，不能同时当成跳胶囊。
        if Button.R1 not in cmd.pressed:
            if Button.DPAD_UP in cmd.just_pressed:
                self.dialogue.request_jump(-1)
            if Button.DPAD_DOWN in cmd.just_pressed:
                self.dialogue.request_jump(1)
        if Button.EAST not in cmd.pressed:
            self._dialogue_b_latched = False
        if "phone" in held and not self._dialogue_b_latched:
            # 长按 B 发 Esc 并立刻退出对话层，不等下一帧识别。
            self._dialogue_b_latched = True
            self.dialogue.deactivate()
        held = {a for a in held if a in DIALOGUE_ALLOWED_ACTIONS}
        tapped = {a for a in tapped if a in DIALOGUE_ALLOWED_ACTIONS}
        return tapped, held

    def _queue_cook_click(self, norm: tuple[float, float], now: float) -> None:
        """烹饪层固定坐标点击：先把光标移过去，到点后再真正点击（给游戏一帧悬停）。"""
        if USER32 is None:
            return
        bounds = foreground_game_client()
        if bounds is None:
            return
        left, top, right, bottom = bounds
        x = left + int(round(norm[0] * (right - left)))
        y = top + int(round(norm[1] * (bottom - top)))
        USER32.SetCursorPos(x, y)
        self._cook_click_queue.append((now + COOK_CLICK_DELAY, norm[0], norm[1]))

    def _set_cursor_norm(self, nx: float, ny: float) -> None:
        if USER32 is None:
            return
        bounds = foreground_game_client()
        if bounds is None:
            return
        left, top, right, bottom = bounds
        USER32.SetCursorPos(
            left + int(round(nx * (right - left))),
            top + int(round(ny * (bottom - top))),
        )

    def _cancel_cook_restore(self) -> None:
        self._cook_restore_pos = None
        self._cook_restore_at = None

    def _schedule_cook_restore(
        self, now: float, point: tuple[float, float] | None = None,
    ) -> None:
        """点击后，等点击生效再把光标放回图标中心 / 点击前的位置。"""
        if point is None:
            point = self.cooking.panel_cursor_point()
        if point is None:
            return
        self._cook_restore_pos = point
        self._cook_restore_at = now + COOK_CLICK_DELAY + COOK_RESTORE_DELAY

    def _cursor_norm(self) -> tuple[float, float] | None:
        """当前鼠标在游戏窗口内的归一化坐标（用于点开始烹饪后回位）。"""
        bounds = foreground_game_client()
        if bounds is None:
            return None
        try:
            x, y = cursor_pos()
        except Exception:
            return None
        left, top, right, bottom = bounds
        if not (left <= x < right and top <= y < bottom):
            return None
        return ((x - left) / (right - left), (y - top) / (bottom - top))

    def _free_dpad_step(self, cmd: Command, out_tapped: set[str], now: float) -> None:
        """自由烹饪 8x4：十字键移动；上/下边缘滚轮；按住边缘滚轮长按连发。"""
        for btn, dx, dy in (
            (Button.DPAD_UP, 0, -1), (Button.DPAD_DOWN, 0, 1),
            (Button.DPAD_LEFT, -1, 0), (Button.DPAD_RIGHT, 1, 0),
        ):
            if btn in cmd.just_pressed:
                self._cancel_cook_restore()
                target, wheel = self.cooking.panel_nav(dx, dy)
                if target is not None:
                    self._set_cursor_norm(target[0], target[1])
                    self._free_edge_dir = 0
                elif wheel:
                    out_tapped.add("wheel_up" if wheel > 0 else "wheel_down")
                    self._free_edge_dir = 1 if wheel > 0 else -1
                    self._free_edge_at = now
                    self._free_edge_next = now + FREE_HOLD_DELAY
                break
        if self._free_edge_dir:
            btn = Button.DPAD_UP if self._free_edge_dir > 0 else Button.DPAD_DOWN
            if btn in cmd.pressed and now >= self._free_edge_next:
                _target, wheel = self.cooking.panel_nav(0, -1 if self._free_edge_dir > 0 else 1)
                if wheel:
                    out_tapped.add("wheel_up" if wheel > 0 else "wheel_down")
                    self._free_edge_next = now + FREE_HOLD_INTERVAL
                else:
                    self._free_edge_dir = 0

    def _route_cooking_input(
        self, cmd: Command, tapped: set[str], held: set[str], now: float,
    ) -> tuple[set[str], set[str]]:
        """烹饪顶层与食材面板：按键固定坐标点击；十字键到边缘发滚轮；B 短按=Esc+统一检查，长按=强制复位。"""
        out_tapped: set[str] = set()
        out_held: set[str] = set()
        if Button.R2 in cmd.pressed:
            # RT：整个烹饪层和普通层一致，按住鼠标左键。
            out_held.add("use_tool")
        if Button.EAST not in cmd.pressed:
            self._cook_b_latched = False
        if "phone" in held:
            # 长按 B：无条件立刻复位到普通层映射（不检查、不等确认）。
            if not self._cook_b_latched:
                self._cook_b_latched = True
                self._cook_click_queue.clear()
                self._cancel_cook_restore()
                self.exit_check.cancel()
                self.cooking.deactivate()
            out_held.add("phone")
            return out_tapped, out_held
        if "context_exit" in tapped:
            # B 短按 = Esc 子层回退；发 Esc 后用统一主界面检查确认，未确认就保持
            # 烹饪层映射；同时让烹饪层用同一组顶层特征校对子页，避免面板已回
            # 顶层但程序还停在面板映射。
            self._cancel_cook_restore()
            self._cook_click_queue.clear()
            self.exit_check.request(now)
            self.cooking.request_top_check(now)
            out_tapped.add("close_ui")
            return out_tapped, out_held
        if Button.SOUTH in cmd.just_pressed and Button.R1 not in cmd.pressed:
            # A = 鼠标左键单击：confirm_click 在 sink 里输出 mouse_left tap。
            out_tapped.add("confirm_click")
        if self.cooking.free or self.cooking.explore:
            # ---- 自由烹饪 / 探索菜肴子页（探索层复用同一套内部映射）----
            if Button.L2 in cmd.just_pressed and self.cooking.free:
                # LT：仅自由烹饪层退出，回烹饪顶层；探索层 LT 不处理。
                self._cancel_cook_restore()
                self._free_edge_dir = 0
                self._queue_cook_click(CLICK_FREE, now)
                self.cooking.request_free(now)
                return out_tapped, out_held
            if Button.R1 in cmd.pressed and Button.SOUTH in cmd.just_pressed:
                # RB+A：开始烹饪；退出自由烹饪/面板回顶层，光标回点击前位置。
                point = self._cursor_norm()
                if point is None:
                    point = self.cooking.panel_cursor_point()
                self._cancel_cook_restore()
                self._queue_cook_click(CLICK_START, now)
                self._schedule_cook_restore(now, point)
                self.cooking.leave_panel()
                self.exit_check.cancel()
                self._free_edge_dir = 0
                return out_tapped, out_held
            if Button.R1 in cmd.pressed and Button.WEST in cmd.just_pressed:
                # RB+X：当前槽减数量（点徽章橙色减号）。
                self._cancel_cook_restore()
                self.cooking.request_panel_minus(now)
                return out_tapped, out_held
            if Button.R1 in cmd.pressed and Button.DPAD_LEFT in cmd.just_pressed:
                # RB+←：3 个厨具图标循环。
                target = self.cooking.free_appliance_step()
                if target is not None:
                    self._cancel_cook_restore()
                    self._queue_cook_click(target, now)
                return out_tapped, out_held
            if Button.R1 in cmd.pressed and Button.DPAD_RIGHT in cmd.just_pressed:
                # RB+→：独立开/关厨具弹窗（点底部呼出/当前）。
                self._cancel_cook_restore()
                self._queue_cook_click(FREE_APPLIANCE_TOGGLE, now)
                return out_tapped, out_held
            if Button.R1 in cmd.pressed and Button.DPAD_DOWN in cmd.just_pressed:
                self._cancel_cook_restore()
                # 自由/探索层：只移动光标到槽位，不点击；由 A 单击当前光标触发。
                self.cooking.request_next_slot(now, click=False)
                return out_tapped, out_held
            if Button.R1 in cmd.pressed and Button.DPAD_UP in cmd.just_pressed:
                self._cancel_cook_restore()
                self.cooking.request_prev_slot(now, click=False)
                return out_tapped, out_held
            if Button.L1 in cmd.pressed:
                if Button.DPAD_UP in cmd.just_pressed:
                    target = self.cooking.free_category_step(-1)
                elif Button.DPAD_DOWN in cmd.just_pressed:
                    target = self.cooking.free_category_step(1)
                else:
                    target = None
                if target is not None:
                    self._cancel_cook_restore()
                    self._queue_cook_click(target, now)
                if Button.DPAD_RIGHT in cmd.just_pressed:
                    # LB+→：详情；探索菜肴层的详情卡更低，使用探索层坐标。
                    self._cancel_cook_restore()
                    detail = EXPLORE_DETAIL if self.cooking.explore else PANEL_DETAIL
                    self._queue_cook_click(detail, now)
                    self._schedule_cook_restore(now)
                return out_tapped, out_held
            if Button.R1 not in cmd.pressed and Button.L1 not in cmd.pressed:
                self._free_dpad_step(cmd, out_tapped, now)
            return out_tapped, out_held
        if self.cooking.panel:
            # ---- 食材面板子状态 ----
            if Button.L2 in cmd.just_pressed:
                # LT：从普通食材面板切到自由烹饪。
                self._cancel_cook_restore()
                self._free_edge_dir = 0
                self._queue_cook_click(CLICK_FREE, now)
                self.cooking.request_free(now)
                return out_tapped, out_held
            if Button.R1 in cmd.pressed and Button.SOUTH in cmd.just_pressed:
                # RB+A：点击“开始烹饪”；立刻退出面板回顶层，光标回点击前的位置，
                # 并取消可能还在跑的长按 B 退出保护（烹饪动画期间不能误退层）。
                point = self._cursor_norm()
                if point is None:
                    point = self.cooking.panel_cursor_point()
                self._cancel_cook_restore()
                self._queue_cook_click(CLICK_START, now)
                self._schedule_cook_restore(now, point)
                self.cooking.leave_panel()
                self.exit_check.cancel()
                return out_tapped, out_held
            if Button.R1 in cmd.pressed and Button.WEST in cmd.just_pressed:
                # RB+X：删除当前格子的食材（worker 定位徽章上的橙色减号后点击）。
                self._cancel_cook_restore()
                self.cooking.request_panel_minus(now)
                return out_tapped, out_held
            if Button.R1 in cmd.pressed and Button.DPAD_DOWN in cmd.just_pressed:
                self._cancel_cook_restore()
                self.cooking.request_next_slot(now)
                return out_tapped, out_held
            if Button.R1 in cmd.pressed and Button.DPAD_UP in cmd.just_pressed:
                self._cancel_cook_restore()
                self.cooking.request_prev_slot(now)
                return out_tapped, out_held
            if Button.L1 in cmd.pressed:
                if Button.DPAD_RIGHT in cmd.just_pressed:
                    # LB+→：点击详情卡上的“详情 ▸”固定按钮。
                    self._cancel_cook_restore()
                    self._queue_cook_click(PANEL_DETAIL, now)
                    self._schedule_cook_restore(now)
                return out_tapped, out_held
            if Button.R1 not in cmd.pressed and Button.L1 not in cmd.pressed:
                # 一次只处理一个方向：十字键斜向抖动时不会一帧移动两格。
                # 在 32 个固定交点内移动光标（不点击）；第 8 行再按 ↓ / 第 1 行
                # 再按 ↑ 时，光标停在边缘不动，发一格鼠标滚轮翻一行。
                for btn, dx, dy in (
                    (Button.DPAD_UP, 0, -1), (Button.DPAD_DOWN, 0, 1),
                    (Button.DPAD_LEFT, -1, 0), (Button.DPAD_RIGHT, 1, 0),
                ):
                    if btn in cmd.just_pressed:
                        self._cancel_cook_restore()
                        target, wheel = self.cooking.panel_nav(dx, dy)
                        if target is not None:
                            self._set_cursor_norm(target[0], target[1])
                        elif wheel:
                            out_tapped.add("wheel_up" if wheel > 0 else "wheel_down")
                        break
            return out_tapped, out_held
        # ---- 烹饪顶层（菜品菜单）----
        if Button.R1 in cmd.pressed and Button.SOUTH in cmd.just_pressed:
            # RB+A：点击“开始烹饪”；光标回点击前的位置，取消旧的退出保护。
            point = self._cursor_norm()
            self._cancel_cook_restore()
            self._queue_cook_click(CLICK_START, now)
            self._schedule_cook_restore(now, point)
            self.exit_check.cancel()
            # 点击后判断：若进入探索菜肴层，再切到探索层映射（复用自由烹饪内部映射）。
            self.cooking.request_explore_check(now)
        if Button.R1 in cmd.pressed and Button.WEST in cmd.just_pressed:
            target = self.cooking.cycle_category()
            if target is not None:
                self._queue_cook_click(target, now)
        if Button.NORTH in cmd.just_pressed:
            self._queue_cook_click(CLICK_POWER, now)
        if Button.R1 in cmd.pressed:
            if Button.DPAD_UP in cmd.just_pressed:
                # RB+↑：上一个海鲜槽（到第一个停）。
                self.cooking.request_prev_slot(now)
            if Button.DPAD_DOWN in cmd.just_pressed:
                # RB+↓：下一个海鲜槽（到最后一个停）。
                self.cooking.request_next_slot(now)
            if Button.DPAD_LEFT in cmd.just_pressed:
                self.cooking.request_quantity(-1, now)
            if Button.DPAD_RIGHT in cmd.just_pressed:
                self.cooking.request_quantity(1, now)
        if Button.L1 in cmd.pressed:
            if Button.DPAD_UP in cmd.just_pressed:
                # LB+↑：菜谱详情卡上的“置顶”图钉。
                self._queue_cook_click(CLICK_PIN, now)
            if Button.DPAD_LEFT in cmd.just_pressed:
                # LB+←：熟练度等级。
                self._queue_cook_click(CLICK_SKILL, now)
            if Button.DPAD_RIGHT in cmd.just_pressed:
                # LB+→：详情。
                self._queue_cook_click(CLICK_DETAIL, now)
        if Button.L2 in cmd.just_pressed:
            # LT：切到自由烹饪；等左侧分类栏出现再确认。
            self._free_edge_dir = 0
            self._queue_cook_click(CLICK_FREE, now)
            self.cooking.request_free(now)
        if (Button.R1 not in cmd.pressed and Button.L1 not in cmd.pressed
                and (Button.DPAD_UP in cmd.just_pressed or Button.DPAD_DOWN in cmd.just_pressed)):
            # 默认 ↑/↓：把光标放到菜谱栏中心再发一格滚轮；右摇杆仍可移动鼠标。
            self._set_cursor_norm(COOK_RECIPE_CURSOR[0], COOK_RECIPE_CURSOR[1])
            out_tapped.add("wheel_up" if Button.DPAD_UP in cmd.just_pressed else "wheel_down")
        return out_tapped, out_held

    def _route_menu_input(
        self, cmd: Command, tapped: set[str], held: set[str], now: float,
    ) -> tuple[set[str], bool]:
        """Route menus and apply cursor moves only while the captured window is foreground."""
        menu_frame = self.menu_capture.latest
        menu_active = bool(
            self.engine.config.menu_navigation and menu_frame
            and (menu_frame.layout.rows or menu_frame.layout.kind in ("dialog", "bag_item"))
            and now-menu_frame.captured_at <= MAX_FRAME_AGE
        )
        bag_seen = self.menu_capture.bag_seen
        bag_visible = self.engine.config.menu_navigation and bag_seen is not None
        menu_click = False
        if Button.EAST not in cmd.pressed:
            self._menu_b_exit_latched = False
        if menu_active or bag_visible:
            if not self._menu_consuming:
                self.sink.release_all()
                self.click_suppressor.reset()
            if not cmd.pressed:
                self._menu_armed = True
            self._menu_consuming = True
            self._last_menu_at = now if menu_active else max(self._last_menu_at, bag_seen.captured_at)
            # 默认长按 B 在菜单里退出：phone(long=east) 达到长按阈值后只发一次
            # Esc 并结束菜单接管；菜单内短按 B 的场景点击已被下面的 tapped 清空。
            long_b_exit = (
                self._menu_armed
                and not self._menu_b_exit_latched
                and Button.EAST in cmd.pressed
                and "phone" in held
            )
            close_menu = self._menu_armed and ("close_ui" in tapped or long_b_exit)
            if long_b_exit:
                self._menu_b_exit_latched = True
            if close_menu:
                # 玩家主动关闭界面：当帧立即退出消费态。等宽限期会让移动、
                # 视角和按键在菜单关掉后继续被吞掉，表现为「退出后卡一下」。
                self.menu_selection.reset()
                self._menu_armed = False
                self._menu_consuming = False
                self._bag_direction = None
                return {"close_ui"}, False

            confirm = self._menu_armed and "confirm_click" in tapped
            edges = cmd.just_pressed if self._menu_armed else frozenset()
            tapped = set()
            fast_scroll = self.menu_capture.scroll_preview
            if not confirm and fast_scroll is not None and now - fast_scroll.captured_at <= MAX_FRAME_AGE:
                preview = self.menu_selection.preview_scroll_position(fast_scroll, now, fast=True)
                if (preview is not None and USER32 is not None
                        and foreground_game_client() == fast_scroll.bounds):
                    USER32.SetCursorPos(*preview)
            if menu_active:
                digits = frozenset()
                if (menu_frame.layout.kind == "bag_item" and USER32 is not None
                        and foreground_game_client() == menu_frame.bounds):
                    digits = frozenset(
                        number for number in range(1, 10)
                        if (USER32.GetAsyncKeyState(0x30+number) | USER32.GetAsyncKeyState(0x60+number)) & 0x8000
                    )
                queued = self._bag_direction
                self._bag_direction = None
                if (queued and bag_visible and menu_frame.layout.kind in ("bag", "bag_item")
                        and not (edges or confirm or digits) and now - queued[0] <= BAG_DIRECTION_MAX_WAIT):
                    edges = queued[1]
                sync_cursor = menu_frame.layout.kind in ("bag", "bag_item") and (bool(edges) or confirm or bool(digits))
                needs_cursor = sync_cursor or self.menu_selection.kind != menu_frame.layout.kind
                point, click, scroll = self.menu_selection.step(
                    menu_frame, edges, confirm, now, cursor_pos() if needs_cursor else (0, 0),
                    digits=digits, sync_cursor=sync_cursor,
                )
                if (point is not None and USER32 is not None and foreground_game_client() == menu_frame.bounds
                        and USER32.SetCursorPos(*point)):
                    menu_click = click
                    if scroll:
                        tapped.add("wheel_up" if scroll > 0 else "wheel_down")
            else:
                # Keep gameplay mappings suppressed while scrolling invalidates
                # the target coordinates. A pending click cannot cross this gap.
                self.menu_selection.cancel_confirm()
                if bag_seen is not None and now - bag_seen.captured_at <= MAX_FRAME_AGE:
                    preview = self.menu_selection.preview_scroll_position(bag_seen, now)
                    if (preview is not None and USER32 is not None
                            and foreground_game_client() == bag_seen.bounds):
                        USER32.SetCursorPos(*preview)
                if confirm:
                    self._bag_direction = None
                elif edges & BAG_DIRECTIONS:
                    self._bag_direction = (now, edges & BAG_DIRECTIONS)
        elif (not self.engine.config.menu_navigation
                or now-self._last_menu_at >= MENU_EXIT_GRACE):
            # 菜单帧消失：只保留极短的防闪烁宽限，宽限过后无条件恢复输入。
            # 原实现按 CONFIRM_TIMEOUT（0.65s）判定，且仍要求「没有按键按住」
            # 才解除，玩家推着摇杆关掉背包时会长时间无法移动。
            self.menu_selection.reset()
            self._menu_armed = False
            self._menu_consuming = False
            self._bag_direction = None
        if self._menu_consuming:
            held.clear()
            if not menu_active:
                tapped.clear()
        return tapped, menu_click

    def step(self, dt: float) -> None:
        with self._op_lock:
            now = time.monotonic()
            gstat = self._refresh_game_status(now)
            diag = {
                "data_ok": False,
                "frames": 0,
                "last_report_id": "",
                "activity": 0,
                "report_mode": "",
            }
            capturing = now < self._capture_until
            if self._was_capturing and not capturing:
                # 录键超时自然结束：当前按住的键同样是"录制期间的旧键"。
                self._invalidate_held_keys_locked()
            self._was_capturing = capturing
            device = self._device()
            if device is None or not self.enabled:
                self._invalidate_held_keys_locked()
                self._release_outputs_locked()
                self.hub.publish(
                    enabled=self.enabled,
                    device=device.as_dict() if device is not None else None,
                    devices=[d.as_dict() for d in self.devices],
                    profile=self._profile(device.kind).as_dict() if device is not None else None,
                    reading=Reading().as_dict(),
                    config=self.engine.config.as_dict(),
                    bindings=self.store.bindings,
                    touchpad_swipes=self.store.touchpad_swipes,
                    touchpad=self.touchpad.status_dict(),
                    active_actions=[],
                    active_modifiers=[],
                    capture_active=capturing,
                    send_ok=self.sink.last_send_ok,
                    **gstat,
                    **diag,
                )
                return

            reading = self.manager.read(device)
            if not reading.connected:
                # 蓝牙/USB 偶尔只丢一帧，立刻松手会让玩家感觉「断连」和按键卡住。
                self._disconnect_frames += 1
                if self._disconnect_frames >= DISCONNECT_GRACE_FRAMES:
                    self._invalidate_held_keys_locked()
                else:
                    self._release_outputs_locked()
                self._reset_pipeline_locked()
                self.hub.publish(
                    enabled=self.enabled,
                    device=device.as_dict(),
                    devices=[d.as_dict() for d in self.devices],
                    profile=self._profile(device.kind).as_dict(),
                    reading=reading.as_dict(),
                    config=self.engine.config.as_dict(),
                    bindings=self.store.bindings,
                    touchpad_swipes=self.store.touchpad_swipes,
                    touchpad=self.touchpad.status_dict(),
                    active_actions=[],
                    active_modifiers=[],
                    capture_active=capturing,
                    send_ok=self.sink.last_send_ok,
                    **gstat,
                    **diag,
                )
                return

            self._disconnect_frames = 0
            diag.update(
                data_ok=bool(getattr(reading, "data_ok", True)),
                frames=int(getattr(reading, "frames", 0) or 0),
                last_report_id=str(getattr(reading, "last_report_id", "") or ""),
                activity=int(getattr(reading, "activity", 0) or 0),
                report_mode=str(getattr(reading, "report_mode", "") or "")
                or str(getattr(device, "report_mode", "") or ""),
            )
            if not diag["data_ok"]:
                # HID 数据过期不是"没有任何键按下"：取消本次序列、释放已输出的
                # 键鼠、清待发点击与组合键状态；旧按住键记录为 stale，恢复后
                # 必须先松开再按下才重新触发。
                self._invalidate_held_keys_locked()
                self.hub.publish(
                    enabled=self.enabled,
                    device=device.as_dict(),
                    devices=[d.as_dict() for d in self.devices],
                    profile=self._profile(device.kind).as_dict(),
                    reading=reading.as_dict(),
                    config=self.engine.config.as_dict(),
                    bindings=self.store.bindings,
                    touchpad_swipes=self.store.touchpad_swipes,
                    touchpad=self.touchpad.status_dict(),
                    active_actions=[],
                    active_modifiers=[],
                    capture_active=capturing,
                    send_ok=self.sink.last_send_ok,
                    **gstat,
                    **diag,
                )
                return
            # Steam Input 等虚拟设备占住 slot 0 时，自动切到真正在动的槽位。
            if self._maybe_switch_xinput_slot(now, device, reading):
                return
            self._last_pressed = frozenset(reading.pressed)
            reading = self._filtered_reading(reading)
            cmd = self.engine.step(reading, dt)

            # 录制按键模式下只向界面回传实时按键，不向游戏发送控制事件
            if capturing:
                if self.sink.active:
                    self.sink.release_all()
                self.hub.publish(
                    enabled=self.enabled,
                    device=device.as_dict(),
                    devices=[d.as_dict() for d in self.devices],
                    profile=self._profile(device.kind).as_dict(),
                    reading=reading.as_dict(),
                    config=self.engine.config.as_dict(),
                    bindings=self.store.bindings,
                    build_overrides=self.store.build_overrides,
                    build_mode=self._build_mode,
                    build_tool_group=self._build_tool_group,
                    touchpad_swipes=self.store.touchpad_swipes,
                    touchpad=self.touchpad.status_dict(),
                    active_actions=[],
                    active_modifiers=[],
                    capture_active=True,
                    send_ok=self.sink.last_send_ok,
                    **gstat,
                    **diag,
                )
                return

            tp_event = self.touchpad.step(
                reading,
                sensitivity=self.engine.config.touchpad_sensitivity,
                now=now,
            )
            # 建造模式用「普通绑定 + 建造覆盖层」；长按←切换时先按当前模式解析，
            # 翻转后下一帧即套用新键位（8ms 延迟不可感知，且避免同帧二次 step 破坏
            # ChordResolver 的按键计时状态）。
            act_frame = self.resolver.step(
                cmd.pressed,
                self.store.effective_bindings(self._build_mode, self._build_tool_group),
                now=now,
            )

            tapped = set(act_frame.tapped_actions)
            held = set(act_frame.held_actions)
            # 对话层 / 烹饪层激活时不处理建造层开关：RB+Y(planet_build) 是原始组合动作，
            # 若先走 _apply_build_toggle 会直接进建造层（哪怕层路由随后会过滤掉它）。
            if not (self.dialogue.active or self.cooking.active):
                self._apply_build_toggle(held, tapped, now)
            if self.exit_check.take_result():
                # B 短按发 Esc 后，统一检查确认已回主界面：只复位当前特殊层的映射。
                self.exit_check.cancel()
                if self._build_mode:
                    self._build_mode = False
                    self.hub.publish(build_mode=False)
                if self.cooking.active:
                    self.cooking.deactivate()
            dialogue_on = DIALOGUE_AVAILABLE and self.engine.config.dialogue_layer
            cooking_on = COOKING_AVAILABLE and self.engine.config.cooking_layer
            self.dialogue.set_enabled(dialogue_on)
            self.cooking.set_enabled(cooking_on)
            if not dialogue_on or self._build_mode:
                self.dialogue.deactivate()
            if not cooking_on or self._build_mode:
                self.cooking.deactivate()
            if self.dialogue.active and self.cooking.active:
                self.cooking.deactivate()
            if self.dialogue.active:
                # 对话层：只放行 A / 滚轮 / 长按 B，↑/↓ 用于跳胶囊；旧菜单层不参与。
                tapped, held = self._route_dialogue_input(cmd, tapped, held, now)
                self._cook_click_queue.clear()
                menu_click = False
            elif self.cooking.active:
                # 烹饪层：全部自定义（固定坐标点击），长按 B = Esc 退出。
                self._dialogue_stick_moving = False
                if self.cooking.take_panel_cursor_reset():
                    # 面板打开/切槽完成后，系统光标放到首行首格；探索层首行是旧网格第 2 行。
                    cursor = EXPLORE_DEFAULT_CURSOR if self.cooking.explore else PANEL_DEFAULT_CURSOR
                    self._set_cursor_norm(cursor[0], cursor[1])
                tapped, held = self._route_cooking_input(cmd, tapped, held, now)
                menu_click = False
            else:
                self._dialogue_stick_moving = False
                tapped, menu_click = self._route_menu_input(cmd, tapped, held, now)
            dialogue_active = self.dialogue.active
            cooking_active = self.cooking.active
            if cooking_active:
                # 数量数字识别完成后，worker 交来 −/+ 目标；排进点击队列。
                slot_move = self.cooking.take_slot_move()
                if slot_move is not None:
                    self._set_cursor_norm(slot_move[0], slot_move[1])
                click = self.cooking.take_click()
                if click is not None:
                    self._queue_cook_click(click, now)
                minus = self.cooking.take_panel_minus_click()
                if minus is not None:
                    self._queue_cook_click(minus, now)
                    self._schedule_cook_restore(now)
                # 到点的固定坐标点击：重新落一次光标再注入确认点击。每帧只发一次，
                # 避免多个点击挤在同一帧时被合并成一个（看起来像跳格）。
                if self._cook_click_queue and self._cook_click_queue[0][0] <= now:
                    _due, nx, ny = self._cook_click_queue.pop(0)
                    bounds = foreground_game_client()
                    if USER32 is not None and bounds is not None:
                        left, top, right, bottom = bounds
                        USER32.SetCursorPos(
                            left + int(round(nx * (right - left))),
                            top + int(round(ny * (bottom - top))),
                        )
                    tapped.add("confirm_click")
                # 点完减号/详情后，把系统光标放回图标中心。
                if (self._cook_restore_pos is not None and self._cook_restore_at is not None
                        and not self._cook_click_queue and now >= self._cook_restore_at):
                    self._set_cursor_norm(self._cook_restore_pos[0], self._cook_restore_pos[1])
                    self._cancel_cook_restore()
            else:
                self._cook_click_queue.clear()
                self._cancel_cook_restore()
            # 抑制 A 键附带的「确认点击」鼠标左键：游戏里左键=使用工具，
            # 拿着工具按 A 想跳跃/翻越，或在堆肥桶前按 A 配肥/收获肥料时，
            # 这个多余点击会被判成使用工具，把 F 交互挤掉。工具使用本身走
            # RT(use_tool)，不受影响；F 交互(interact)生效时同样清掉该点击。
            # P2-2：用带短延迟的抑制器覆盖「先按 A、后按 RT」——点击推迟 60ms，
            # 窗口内 RT 进入 held 就追溯性取消。截屏菜单导航激活时 bypass，不改其时序。
            tapped = self.click_suppressor.submit(
                tapped, held, self.engine.config.suppress_click_while_tool, now,
                bypass=self._menu_consuming or dialogue_active or cooking_active,
            )
            # 仅 DualSense 特殊优化：切到触控板鼠标模式时自动按住 Alt 显现游戏光标。
            menu = self._menu_consuming
            frame_input = plan_frame_input(
                cmd, tp_event, held, tapped, self.store.touchpad_swipes,
                menu_consuming=menu,
                menu_click=menu_click,
                hold_alt=not menu and self._auto_show_mouse_hold(device, tp_event.mode),
                allow_any_window=self.engine.config.target_any_window,
                dialogue_layer=dialogue_active,
                cooking_layer=cooking_active,
            )
            target = self.dialogue.take_cursor_target()
            if target is not None and USER32 is not None:
                USER32.SetCursorPos(int(target[0]), int(target[1]))
            if self.dialogue.take_reset_cursor() and USER32 is not None:
                USER32.SetCursorPos(USER32.GetSystemMetrics(0) // 2, USER32.GetSystemMetrics(1) // 2)
            self.sink.f_capture.enabled = self.engine.config.f_test_capture
            sent = self.sink.apply_actions(**frame_input, dt=dt, now=now)

            # 触觉反馈已整体停用：主循环不再调用 _fire_haptics，运行时不会产生任何
            # 手柄震动或扳机效果。底层模块保留，便于以后按需恢复。
            # self._fire_haptics(
            #     act_frame, frame_input["tapped_actions"], cmd.move_x, cmd.move_y, now,
            #     rt=reading.right_trigger,
            #     allow=sent and not capturing,
            # )

            active_actions = sorted(held | frame_input["tapped_actions"])
            if menu_click and sent and self.sink.last_send_ok:
                active_actions.append("confirm_click")
            uipi = bool(gstat.get("uipi_blocked") or (not self.sink.last_send_ok and self.sink.last_error == 5))
            self.hub.publish(
                enabled=self.enabled,
                device=device.as_dict(),
                devices=[d.as_dict() for d in self.devices],
                profile=self._profile(device.kind).as_dict(),
                reading=reading.as_dict(),
                config=self.engine.config.as_dict(),
                bindings=self.store.bindings,
                build_overrides=self.store.build_overrides,
                build_mode=self._build_mode,
                build_tool_group=self._build_tool_group,
                touchpad_swipes=self.store.touchpad_swipes,
                touchpad=self.touchpad.status_dict(),
                active_actions=active_actions,
                active_modifiers=sorted(m.value for m in act_frame.active_modifiers),
                capture_active=False,
                send_ok=self.sink.last_send_ok,
                **{**gstat, "uipi_blocked": uipi},
                **diag,
            )

    def run(self, stop: threading.Event | None = None) -> None:
        """120Hz 主循环：只做热键、读手柄、算动作、发输入，不做慢速枚举。

        P0-1：timeBeginPeriod(1) 高精度计时器，消除 15.6ms 粒度量化；
        P0-2：绝对截止时间节拍，补偿每帧处理耗时，避免逐帧漂移；
        P1-1：单帧 dt 上限收紧到 2 帧，长卡顿后不再一次灌入 50ms 位移；
        P1-2：SetupAPI HID 枚举与 game_status() 全部移到 _background_monitor。
        """
        stop = stop or self.hub.stop_event
        bg_stop = threading.Event()
        bg_thread: threading.Thread | None = None
        menu_thread: threading.Thread | None = None
        if not stop.is_set():
            self._bg_monitor_active = True
            bg_thread = threading.Thread(
                target=self._background_monitor,
                args=(bg_stop,),
                name="petitpad-monitor",
                daemon=True,
            )
            bg_thread.start()
            menu_thread = threading.Thread(
                target=self._menu_monitor, args=(bg_stop,), name="petitpad-menu", daemon=True,
            )
            menu_thread.start()
            dialogue_thread = threading.Thread(
                target=self.dialogue.run, args=(bg_stop,), name="petitpad-dialogue", daemon=True,
            )
            dialogue_thread.start()
            cooking_thread = threading.Thread(
                target=self.cooking.run, args=(bg_stop,), name="petitpad-cooking", daemon=True,
            )
            cooking_thread.start()
            exit_check_thread = threading.Thread(
                target=self.exit_check.run, args=(bg_stop,), name="petitpad-exitcheck", daemon=True,
            )
            exit_check_thread.start()

        with _high_res_timer():
            next_tick = time.monotonic()
            last = next_tick
            try:
                while not stop.is_set():
                    now = time.monotonic()
                    # P1-1：正常帧保留真实间隔（低帧率下速度仍正确），但长卡顿
                    # 最多只补 2 帧，超出部分丢弃；max(0.0) 防时钟回拨产生负 dt。
                    dt = min(self.interval * MAX_DT_FRAMES, max(0.0, now - last))
                    last = now
                    try:
                        self._hotkey()
                        # 后台线程缺席（异常退出 / 单测）时才在主循环兜底重扫。
                        if not self._bg_monitor_active:
                            self._rescan(now)
                        self.step(dt)
                        # 一帧成功即清零连续错误计数。
                        self._frame_error_streak = 0
                    except Exception:
                        # 单帧异常绝不能终止主循环——这是「跑几分钟后手柄失灵、
                        # 只能重启」的高发根因。松手避免卡键，连续异常达到阈值
                        # 时重置读取/解析状态并落盘日志（节流，避免刷屏）。
                        self._frame_error_streak += 1
                        try:
                            with self._op_lock:
                                self.sink.release_all()
                        except Exception:
                            pass
                        if self._frame_error_streak in (1, 30, 300) or (
                            self._frame_error_streak % 3000 == 0
                        ):
                            self._frame_error_logged += 1
                            _log_runtime_error(
                                f"主循环第 {self._frame_error_streak} 帧连续异常 "
                                f"(累计记录 {self._frame_error_logged} 次)，已隔离并松手"
                            )
                        if self._frame_error_streak >= 600:
                            # 连续约 5s 都失败：尝试让读取/解析状态机回到干净态，
                            # 配合后台重扫争取自愈；计数保留以便下次阈值仍能触发。
                            # 走统一重置，与断连分支保持同一份字段集合（含
                            # click_suppressor 与菜单状态，否则卡住的点击与菜单
                            # 消费态会跟着残留）。
                            try:
                                with self._op_lock:
                                    self._reset_pipeline_locked()
                            except Exception:
                                pass

                    # P0-2：按绝对截止时间补眠，处理耗时不再叠加到帧周期上。
                    next_tick += self.interval
                    sleep_for = next_tick - time.monotonic()
                    if sleep_for > 0.0015:
                        time.sleep(sleep_for - 0.0005)
                    after = time.monotonic()
                    # 落后超过两帧时重置截止时间，避免一次长卡顿后疯狂追帧。
                    if after - next_tick > self.interval * 2.0:
                        next_tick = after
            finally:
                bg_stop.set()
                self._bg_monitor_active = False
                if bg_thread is not None and bg_thread.is_alive():
                    bg_thread.join(timeout=1.5)
                if menu_thread is not None:
                    menu_thread.join(timeout=1.0)
                with self._op_lock:
                    # 退出时对仍待释放的键鼠做有界重试，避免一次 SendInput 失败
                    # 就把按键留在系统按下状态。
                    self.sink.release_all_bounded(3)
                    self._reset_pipeline_locked()
                    self.haptic_runtime.reset()
                    self.manager.clear_feedback(self._device())
                    self.manager.close()
                    self.hub.publish(active_actions=[], active_modifiers=[])
