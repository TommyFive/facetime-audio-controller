"""Offline regression tests for GUI transitions; no calls or UI actions."""
import importlib.util
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
spec=importlib.util.spec_from_file_location("gui_routing_fast",ROOT/"facetime-call-fast.py")
mod=importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
class RoutingTests(unittest.TestCase):
    def test_lock_during_playback(self):
        with patch.object(mod,"call_state",return_value="GUI_LOCKED"), patch.object(mod,"guarded") as ax, patch.object(mod,"kvm") as kvm, patch.object(mod,"native_idle"):
            mod.verified_hangup("test",24,"GUI_UNLOCKED")
            ax.assert_not_called()
            kvm.assert_called_once()
    def test_unlock_during_playback(self):
        with patch.object(mod,"call_state",return_value="GUI_UNLOCKED"), patch.object(mod,"guarded") as ax, patch.object(mod,"kvm") as kvm, patch.object(mod,"native_idle"):
            mod.verified_hangup("test",24,"GUI_LOCKED")
            ax.assert_called_once()
            kvm.assert_not_called()
    def test_lock_between_probe_and_ax(self):
        with patch.object(mod,"call_state",side_effect=["GUI_UNLOCKED","GUI_LOCKED"]), patch.object(mod,"guarded",side_effect=RuntimeError("AX locked")), patch.object(mod.txn,"check"), patch.object(mod,"kvm") as kvm:
            mod.verified_hangup("test",24,"GUI_UNLOCKED")
            kvm.assert_called_once()
    def test_ax_failure_while_unlocked_fails_closed(self):
        with patch.object(mod,"call_state",return_value="GUI_UNLOCKED"), patch.object(mod,"guarded",side_effect=RuntimeError("AX failed")), patch.object(mod.txn,"check"), patch.object(mod,"kvm") as kvm:
            with self.assertRaisesRegex(RuntimeError,"AX failed"):
                mod.verified_hangup("test",24,"GUI_UNLOCKED")
            kvm.assert_not_called()
    def test_priority_interrupt_never_falls_back(self):
        with patch.object(mod,"call_state",return_value="GUI_UNLOCKED"), patch.object(mod,"guarded",side_effect=mod.txn.Interrupted("priority")), patch.object(mod,"kvm") as kvm:
            with self.assertRaises(mod.txn.Interrupted):
                mod.verified_hangup("test",24,"GUI_UNLOCKED")
            kvm.assert_not_called()

    def test_no_click_fallback_reuses_request_without_url(self):
        with patch.object(mod,"guarded",side_effect=RuntimeError("no uniquely matching FaceTime prompt detected after 12 checks")) as ax,patch.object(mod.txn,"check"),patch.object(mod.txn,"update"),patch.object(mod,"kvm") as kvm:
            self.assertTrue(mod.ax_dial_with_fallback("test",20,True))
            ax.assert_called_once()
            self.assertEqual(kvm.call_args.args[0][0],"confirm")
            self.assertIn("--no-cancel-on-timeout",kvm.call_args.args[0])

    def test_unknown_ax_failure_never_retries(self):
        with patch.object(mod,"guarded",side_effect=RuntimeError("unknown")),patch.object(mod,"kvm") as kvm:
            with self.assertRaises(RuntimeError):mod.ax_dial_with_fallback("test",20,True)
            kvm.assert_not_called()

    def test_unlocked_hangup_falls_back_when_configured(self):
        with patch.object(mod,"call_state",return_value="GUI_UNLOCKED"),patch.object(mod,"guarded",side_effect=RuntimeError("no AX card")),patch.object(mod.txn,"check"),patch.object(mod,"kvm") as kvm:
            mod.verified_hangup("test",24,"GUI_UNLOCKED",False,True)
            self.assertEqual(kvm.call_args.args[0][0],"hangup")

    def test_ax_timeout_is_not_proof_no_click(self):
        import subprocess
        with patch.object(mod,"guarded",side_effect=subprocess.TimeoutExpired("ax",28)),patch.object(mod,"kvm") as kvm:
            with self.assertRaises(subprocess.TimeoutExpired):mod.ax_dial_with_fallback("test",20,True)
            kvm.assert_not_called()

    def test_ax_hangup_success_requires_native_verification(self):
        with patch.object(mod,"call_state",return_value="GUI_UNLOCKED"),patch.object(mod,"guarded"),patch.object(mod,"native_idle",side_effect=RuntimeError("busy")):
            with self.assertRaisesRegex(RuntimeError,"busy"):mod.verified_hangup("test",24,"GUI_UNLOCKED")
