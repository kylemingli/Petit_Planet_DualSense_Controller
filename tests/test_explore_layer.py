"""探索菜肴层：入口特征、状态切换与内部映射回归。"""
from __future__ import annotations

import base64
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image, ImageDraw

import gamepad.cooking_layer as cooking_layer
from gamepad.bindings import BindingStore
from gamepad.cooking_layer import CookingLayer
from gamepad.daemon import Daemon, Hub
from gamepad.engine import Command, ConfigStore
from gamepad.model import Button


class ExploreFeatureTests(unittest.TestCase):
    def test_both_explore_features_required(self):
        image = Image.new("RGB", (1680, 1050), (0, 0, 0))
        for _name, box, size, b64 in cooking_layer._EXPLORE_FEATURES:
            raw = zlib.decompress(base64.b64decode(b64))
            template = Image.frombytes("L", size, raw).convert("RGB")
            x0 = int(1680 * box[0])
            y0 = int(1050 * box[1])
            image.paste(template, (x0, y0))
        self.assertTrue(cooking_layer.explore_layer_present(image))
        self.assertFalse(
            cooking_layer.explore_layer_present(Image.new("RGB", (1680, 1050), (0, 0, 0)))
        )


class SlotDetectionTests(unittest.TestCase):
    def test_empty_slots_two_to_four(self):
        for ys in ([475, 597], [418, 540, 662], [342, 464, 586, 707]):
            image = Image.new("RGB", (1680, 1050), (0, 0, 0))
            draw = ImageDraw.Draw(image)
            for y in ys:
                draw.ellipse((1581 - 42, y - 42, 1581 + 42, y + 42), fill=(56, 99, 90))
            centers = cooking_layer._slot_centers(image, 1680, 1050)
            self.assertEqual([y for _x, y in centers], ys)
            self.assertTrue(all(x == 1581 for x, _y in centers))

    def test_free_flame_empty_slots_detected(self):
        image = Image.new("RGB", (1680, 1050), (0, 0, 0))
        draw = ImageDraw.Draw(image)
        ys = [342, 464, 586, 707]
        for y in ys:
            draw.ellipse((1581 - 42, y - 42, 1581 + 42, y + 42), fill=(59, 53, 50))
        centers = cooking_layer._slot_centers(image, 1680, 1050)
        self.assertEqual([y for _x, y in centers], ys)

    def test_bright_ring_slots_detected(self):
        image = Image.new("RGB", (1680, 1050), (0, 0, 0))
        draw = ImageDraw.Draw(image)
        for y in (475, 597):
            draw.ellipse(
                (1581 - 46, y - 46, 1581 + 46, y + 46),
                outline=(246, 241, 210),
                width=4,
            )
        centers = cooking_layer._slot_centers(image, 1680, 1050)
        self.assertEqual([y for _x, y in centers], [475, 597])


class ExploreStateTests(unittest.TestCase):
    def test_request_explore_check_sets_state_after_two_frames(self):
        layer = CookingLayer()
        layer.enabled = True
        layer.active = True
        layer._grab = lambda: Image.new("RGB", (1680, 1050), (0, 0, 0))
        with mock.patch.object(cooking_layer, "explore_layer_present", return_value=True):
            layer.request_explore_check(0.0)
            layer.tick(0.4)
            self.assertFalse(layer.explore)
            layer.tick(0.5)
        self.assertTrue(layer.explore)
        self.assertFalse(layer.free)
        self.assertTrue(layer.panel)
        self.assertEqual(len(layer._panel_rows), len(cooking_layer.EXPLORE_GRID_ROWS))
        self.assertEqual(layer._panel_rows[0][0], cooking_layer.EXPLORE_DEFAULT_CURSOR)

    def test_request_explore_check_keeps_top_without_features(self):
        layer = CookingLayer()
        layer.enabled = True
        layer.active = True
        layer._grab = lambda: Image.new("RGB", (1680, 1050), (0, 0, 0))
        with mock.patch.object(cooking_layer, "explore_layer_present", return_value=False):
            layer.request_explore_check(0.0)
            layer.tick(0.4)
            layer.tick(0.5)
        self.assertFalse(layer.explore)
        self.assertFalse(layer.panel)

    def test_explore_slot_switch_keeps_explore_grid(self):
        layer = CookingLayer()
        layer.enabled = True
        layer.active = True
        layer._explore = True
        layer._panel = True
        layer._panel_rows = [list(row) for row in cooking_layer.EXPLORE_GRID_ROWS]
        layer._slot_at = 0.0
        layer._slot_dir = 1
        layer._grab = lambda: Image.new("RGB", (1680, 1050), (0, 0, 0))
        with mock.patch.object(
            cooking_layer, "_slot_centers", return_value=[(100, 200), (300, 400)]
        ):
            layer.tick(1.0)
        self.assertTrue(layer.panel)
        self.assertEqual(layer._panel_rows, [list(row) for row in cooking_layer.EXPLORE_GRID_ROWS])
        self.assertIsNone(layer._panel_cells_at)
        target, wheel = layer.panel_nav(0, 1)
        self.assertIsNotNone(target)
        self.assertEqual(wheel, 0)

    def test_explore_slot_move_only_sets_cursor_without_click(self):
        layer = CookingLayer()
        layer.enabled = True
        layer.active = True
        layer._explore = True
        layer._panel = True
        rows = [list(row) for row in cooking_layer.EXPLORE_GRID_ROWS]
        layer._panel_rows = rows
        layer._grab = lambda: Image.new("RGB", (1680, 1050), (0, 0, 0))
        layer.request_next_slot(0.0, click=False)
        with mock.patch.object(
            cooking_layer, "_slot_centers", return_value=[(100, 200), (300, 400)]
        ):
            layer.tick(1.0)
        self.assertIsNone(layer.take_click())
        self.assertEqual(layer.take_slot_move(), (100 / 1680, 200 / 1050))
        self.assertEqual(layer._panel_rows, rows)
        self.assertEqual(layer._slot_index, 1)
        self.assertIsNone(layer._panel_cells_at)

    def test_explore_category_uses_explore_targets(self):
        layer = CookingLayer()
        layer.active = True
        layer._explore = True
        self.assertEqual(
            layer.free_category_step(1),
            cooking_layer.EXPLORE_CATEGORY_TARGETS[1],
        )
        free = CookingLayer()
        free.active = True
        free._free = True
        self.assertEqual(
            free.free_category_step(1),
            cooking_layer.FREE_CATEGORY_TARGETS[1],
        )

    def test_subpage_clear_removes_explore(self):
        layer = CookingLayer()
        layer.active = True
        layer._explore = True
        layer._panel = True
        layer._clear_subpage_locked()
        self.assertFalse(layer.explore)
        self.assertFalse(layer.panel)


class ExploreRouteTests(unittest.TestCase):
    def _daemon(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return Daemon(
            hub=Hub(),
            fps=60,
            store=BindingStore(path=Path(tmp.name) / "bindings.json"),
            config_store=ConfigStore(path=Path(tmp.name) / "config.json"),
        )

    def _explore_daemon(self):
        daemon = self._daemon()
        cooking = daemon.cooking
        cooking.set_enabled(True)
        cooking.active = True
        cooking._explore = True
        cooking._panel = True
        cooking._panel_rows = [list(row) for row in cooking_layer.EXPLORE_GRID_ROWS]
        return daemon

    def test_top_rb_a_schedules_explore_check(self):
        daemon = self._daemon()
        daemon.cooking.set_enabled(True)
        daemon.cooking.active = True
        daemon._route_cooking_input(
            Command(
                pressed=frozenset({Button.R1, Button.SOUTH}),
                just_pressed=frozenset({Button.SOUTH}),
            ),
            set(),
            set(),
            1.0,
        )
        self.assertIsNotNone(daemon.cooking._explore_check_at)

    def test_explore_slot_keys_are_move_only(self):
        daemon = self._explore_daemon()
        with mock.patch.object(daemon.cooking, "request_next_slot") as nxt, \
                mock.patch.object(daemon.cooking, "request_prev_slot") as prev:
            daemon._route_cooking_input(
                Command(
                    pressed=frozenset({Button.R1, Button.DPAD_DOWN}),
                    just_pressed=frozenset({Button.DPAD_DOWN}),
                ),
                set(),
                set(),
                1.0,
            )
            daemon._route_cooking_input(
                Command(
                    pressed=frozenset({Button.R1, Button.DPAD_UP}),
                    just_pressed=frozenset({Button.DPAD_UP}),
                ),
                set(),
                set(),
                2.0,
            )
        nxt.assert_called_once_with(1.0, click=False)
        prev.assert_called_once_with(2.0, click=False)

    def test_free_slot_keys_are_move_only(self):
        daemon = self._explore_daemon()
        daemon.cooking._explore = False
        daemon.cooking._free = True
        with mock.patch.object(daemon.cooking, "request_next_slot") as nxt:
            daemon._route_cooking_input(
                Command(
                    pressed=frozenset({Button.R1, Button.DPAD_DOWN}),
                    just_pressed=frozenset({Button.DPAD_DOWN}),
                ),
                set(),
                set(),
                1.0,
            )
        nxt.assert_called_once_with(1.0, click=False)

    def test_explore_reuses_free_panel_mapping(self):
        daemon = self._explore_daemon()
        daemon._route_cooking_input(
            Command(
                pressed=frozenset({Button.R1, Button.WEST}),
                just_pressed=frozenset({Button.WEST}),
            ),
            set(),
            set(),
            1.0,
        )
        self.assertIsNotNone(daemon.cooking._panel_minus_at)

    def test_explore_ignores_lt_and_keeps_state(self):
        daemon = self._explore_daemon()
        daemon.cooking._free_check_at = None
        daemon._route_cooking_input(
            Command(
                pressed=frozenset({Button.L2}),
                just_pressed=frozenset({Button.L2}),
            ),
            set(),
            set(),
            1.0,
        )
        self.assertTrue(daemon.cooking.explore)
        self.assertIsNone(daemon.cooking._free_check_at)
        self.assertEqual(daemon._cook_click_queue, [])

    def test_explore_rb_a_start_leaves_explore(self):
        daemon = self._explore_daemon()
        daemon._route_cooking_input(
            Command(
                pressed=frozenset({Button.R1, Button.SOUTH}),
                just_pressed=frozenset({Button.SOUTH}),
            ),
            set(),
            set(),
            1.0,
        )
        self.assertFalse(daemon.cooking.explore)
        self.assertFalse(daemon.cooking.panel)

    def test_explore_lb_right_uses_explore_detail(self):
        daemon = self._explore_daemon()
        daemon._cook_click_queue.clear()
        with mock.patch(
            "gamepad.daemon.foreground_game_client", return_value=(0, 0, 1680, 1050)
        ), mock.patch("gamepad.daemon.USER32", new=mock.Mock()), mock.patch.object(
            daemon, "_schedule_cook_restore"
        ):
            daemon._route_cooking_input(
                Command(
                    pressed=frozenset({Button.L1, Button.DPAD_RIGHT}),
                    just_pressed=frozenset({Button.DPAD_RIGHT}),
                ),
                set(),
                set(),
                1.0,
            )
        self.assertTrue(daemon._cook_click_queue)
        _due, x, y = daemon._cook_click_queue[-1]
        self.assertAlmostEqual(x, cooking_layer.EXPLORE_DETAIL[0])
        self.assertAlmostEqual(y, cooking_layer.EXPLORE_DETAIL[1])

    def test_explore_top_edge_up_and_bottom_edge_down_send_wheel(self):
        daemon = self._explore_daemon()
        daemon.cooking._panel_cursor = (0, 0)
        out = set()
        daemon._free_dpad_step(
            Command(
                pressed=frozenset({Button.DPAD_UP}),
                just_pressed=frozenset({Button.DPAD_UP}),
            ),
            out,
            1.0,
        )
        self.assertIn("wheel_up", out)
        daemon.cooking._panel_cursor = (len(cooking_layer.EXPLORE_GRID_ROWS) - 1, 0)
        out = set()
        daemon._free_dpad_step(
            Command(
                pressed=frozenset({Button.DPAD_DOWN}),
                just_pressed=frozenset({Button.DPAD_DOWN}),
            ),
            out,
            2.0,
        )
        self.assertIn("wheel_down", out)

    def test_free_lb_right_keeps_panel_detail(self):
        daemon = self._explore_daemon()
        daemon.cooking._explore = False
        daemon.cooking._free = True
        daemon._cook_click_queue.clear()
        with mock.patch(
            "gamepad.daemon.foreground_game_client", return_value=(0, 0, 1680, 1050)
        ), mock.patch("gamepad.daemon.USER32", new=mock.Mock()), mock.patch.object(
            daemon, "_schedule_cook_restore"
        ):
            daemon._route_cooking_input(
                Command(
                    pressed=frozenset({Button.L1, Button.DPAD_RIGHT}),
                    just_pressed=frozenset({Button.DPAD_RIGHT}),
                ),
                set(),
                set(),
                1.0,
            )
        self.assertTrue(daemon._cook_click_queue)
        _due, x, y = daemon._cook_click_queue[-1]
        self.assertAlmostEqual(x, cooking_layer.PANEL_DETAIL[0])
        self.assertAlmostEqual(y, cooking_layer.PANEL_DETAIL[1])


if __name__ == "__main__":
    unittest.main()
