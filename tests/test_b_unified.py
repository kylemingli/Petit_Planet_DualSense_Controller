"""B 键固定、统一退出检查、建造/烹饪 B 路由回归。"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gamepad.bindings import BindingStore
from gamepad.daemon import Daemon, Hub
from gamepad.engine import ConfigStore
from gamepad.layer_exit_check import LayerExitCheck


class FixedBBindingTests(unittest.TestCase):
    def test_b_actions_are_locked_to_east(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bindings.json"
            store = BindingStore(path=path)
            store.update(
                bindings_patch={"phone": "start", "context_exit": "south"},
                build_overrides_patch={"build_cancel": "north"},
                persist=False,
            )
            self.assertEqual(store.bindings["phone"], "east")
            self.assertEqual(store.bindings["context_exit"], "east")
            self.assertEqual(store.build_overrides["build_cancel"], "east")
            store.save()
            reloaded = BindingStore(path=path)
            self.assertEqual(reloaded.bindings["phone"], "east")
            self.assertEqual(reloaded.bindings["context_exit"], "east")
            self.assertEqual(reloaded.build_overrides["build_cancel"], "east")

    def test_old_custom_b_is_forced_back_on_load(self):
        import json

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bindings.json"
            path.write_text(
                json.dumps(
                    {
                        "schema": 2,
                        "bindings": {"phone": "start", "context_exit": "north"},
                        "build_overrides": {"build_cancel": "west"},
                    }
                ),
                encoding="utf-8",
            )
            store = BindingStore(path=path)
            self.assertEqual(store.bindings["phone"], "east")
            self.assertEqual(store.bindings["context_exit"], "east")
            self.assertEqual(store.build_overrides["build_cancel"], "east")


class LayerExitCheckTests(unittest.TestCase):
    def test_requires_delay_and_two_consecutive_frames(self):
        ok = [True]
        check = LayerExitCheck(probe=lambda: ok[0])
        check.request(0.0)
        check.tick(0.1)
        self.assertFalse(check.take_result())
        check.tick(0.3)
        self.assertFalse(check.take_result())
        check.tick(0.4)
        self.assertTrue(check.take_result())

    def test_timeout_keeps_mapping(self):
        check = LayerExitCheck(probe=lambda: False)
        check.request(0.0)
        check.tick(0.3)
        check.tick(1.6)
        self.assertFalse(check.take_result())


class BRouteTests(unittest.TestCase):
    def _daemon(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return Daemon(
            hub=Hub(),
            fps=60,
            store=BindingStore(path=Path(tmp.name) / "bindings.json"),
            config_store=ConfigStore(path=Path(tmp.name) / "config.json"),
        )

    def test_cooking_short_b_sends_esc_and_checks(self):
        daemon = self._daemon()
        daemon.cooking.set_enabled(True)
        daemon.cooking.active = True
        tapped, held = daemon._route_cooking_input(
            self._cmd(), {"context_exit"}, set(), 5.0
        )
        self.assertEqual(tapped, {"close_ui"})
        self.assertEqual(held, set())
        self.assertTrue(daemon.cooking.active)
        self.assertIsNotNone(daemon.exit_check._pending_at)
        self.assertIsNotNone(daemon.cooking._top_check_at)

    def test_cooking_top_check_clears_panel_after_short_b(self):
        daemon = self._daemon()
        layer = daemon.cooking
        layer.set_enabled(True)
        layer.active = True
        layer._panel = True
        layer._panel_rows = [[(0.1, 0.2)]]
        layer._capture_top_state = lambda: (3, False)
        layer.request_top_check(0.0)
        layer.tick(0.3)
        self.assertTrue(layer.panel)
        layer.tick(0.4)
        self.assertFalse(layer.panel)
        self.assertFalse(layer.free)
        self.assertTrue(layer.active)

    def test_cooking_top_check_keeps_panel_without_top_features(self):
        daemon = self._daemon()
        layer = daemon.cooking
        layer.set_enabled(True)
        layer.active = True
        layer._panel = True
        layer._capture_top_state = lambda: (1, True)
        layer.request_top_check(0.0)
        layer.tick(0.3)
        layer.tick(0.4)
        self.assertTrue(layer.panel)

    def test_cooking_long_b_unconditional_reset(self):
        daemon = self._daemon()
        daemon.cooking.set_enabled(True)
        daemon.cooking.active = True
        tapped, held = daemon._route_cooking_input(
            self._cmd(), set(), {"phone"}, 5.0
        )
        self.assertIn("phone", held)
        self.assertFalse(daemon.cooking.active)

    def test_build_short_b_checks_and_long_b_resets(self):
        daemon = self._daemon()
        daemon._build_mode = True
        daemon._apply_build_toggle(set(), {"build_cancel"}, 10.0)
        self.assertTrue(daemon._build_mode)
        self.assertIsNotNone(daemon.exit_check._pending_at)
        daemon._apply_build_toggle({"phone"}, set(), 11.0)
        self.assertFalse(daemon._build_mode)
        self.assertIsNone(daemon.exit_check._pending_at)

    @staticmethod
    def _cmd():
        from gamepad.engine import Command

        return Command(pressed=frozenset(), just_pressed=frozenset())


if __name__ == "__main__":
    unittest.main()
