"""All dialing, native probes, clocks and user state are isolated."""
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import facetime_scheduler as scheduler
import facetime_async_worker as worker

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("queue_api", ROOT/"facetime-mcp-server.py")
api = importlib.util.module_from_spec(spec)
spec.loader.exec_module(api)


class Scheduling(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.root = root
        config = root / "config.json"
        config.write_text(json.dumps({"scheduler": {"busy_policy": "queue",
                          "queue_max_size": 2, "inter_call_delay_seconds": 1}}))
        config.chmod(0o600)
        for p in (patch.dict(os.environ, FACETIME_STATE_DIR=str(root),
                             FACETIME_RECIPIENT="test@example.invalid",
                             FACETIME_CONFIG=str(config)),
                  patch.multiple(api, STATE_DIR=root, ASYNC_DIR=root/"async",
                                 RUNS=root/"requests.json", LOCK=root/"requests.lock"),
                  patch.object(worker, "STATE", root/"async"),
                  patch.object(worker, "CONTROLLER", root/"no-real-controller"),
                  patch.object(api, "CONTROLLER", root/"no-real-controller"),
                  patch.object(api, "ASYNC_WORKER", root/"no-real-worker"),
                  patch.object(scheduler, "probe", return_value=None),
                  patch.object(scheduler, "wake")):
            p.start()
            self.addCleanup(p.stop)
        self.submit = api.facetime_call_start

    def test_cross_client_contention(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            replies = list(pool.map(lambda fn: fn("same", "repeat-001"),
                                    [api.facetime_call, self.submit]*4))
        self.assertEqual([r["position"] for r in replies], [1]*8)
        self.assertEqual(self.submit("changed", "repeat-001")["code"], "REQUEST_ID_CONFLICT")
        self.assertEqual(self.submit("new", "repeat-002")["position"], 2)
        self.assertEqual(self.submit("full", "repeat-003")["code"], "QUEUE_FULL")
        self.assertEqual(self.submit("reject", "repeat-003", busy_policy="reject")["state"], "busy")
        self.assertEqual(self.submit("drop", "repeat-004", busy_policy="drop_if_busy")["state"], "dropped")
        self.assertEqual(api.facetime_call_cancel("repeat-001")["state"], "cancelled")
        self.assertEqual(api.facetime_call_status("repeat-002")["position"], 1)
        self.assertEqual(api.facetime_queue(clear=True)["cancelled"], ["repeat-002"])
        self.assertNotIn("args", worker.load("repeat-001"))

    def test_busy_expiry_and_lost_claim(self):
        self.submit("secret phrase", "waiting-001", ttl_seconds=10)
        with patch.object(worker, "run") as call:
            for reason in ("NATIVE_BUSY", "UNKNOWN", "VISUAL_HELD", "VISUAL_SINGLE"):
                scheduler.probe.return_value = reason
                scheduler.dispatch()
                self.assertEqual(api.facetime_queue()["queued"][0]["reason"], reason)
            call.assert_not_called()
        with patch.object(time, "time", return_value=time.time()+11):
            self.assertEqual(api.facetime_call_wait("waiting-001", 1)["state"], "expired")
        self.assertNotIn("secret phrase", worker.path("waiting-001").read_text())
        scheduler.probe.return_value = None
        self.submit("one", "claim-001")
        self.submit("two", "claim-002")
        with patch.object(worker, "run", side_effect=SystemExit) as call:
            with self.assertRaises(SystemExit):
                scheduler.dispatch()
            scheduler.dispatch()
            self.assertEqual(call.call_count, 1)
            self.assertNotIn("args", worker.load("claim-001"))
            worker.update("claim-001", state="recovery_required", hangup_verified=False)
            scheduler.dispatch()
            self.assertEqual(worker.load("claim-002")["reason"], "RECOVERY_REQUIRED")

    def test_cli_then_sync_dispatch_actual_worker_offline(self):
        # No OS controller or KVM is invoked. A stub executable emits lifecycle markers.
        stub = self.root/"fake-controller"
        stub.write_text("#!/bin/sh\necho \"$*\" >> attempts\n"
                        "echo 'CONNECTED event=1 PLAY_END HANGUP_OK CALL_COMPLETED'\n")
        stub.chmod(0o700)
        with patch.object(sys, "argv", ["controller", "--request-id", "cli-test-001", "first"]):
            self.assertEqual(api.scheduled_cli(), 0)
        self.assertEqual(api.facetime_call("second", "sync-test-002")["position"], 2)
        with patch.object(worker, "CONTROLLER", stub):
            self.assertTrue(scheduler.dispatch())
            self.assertTrue(api.facetime_call_wait("cli-test-001", 1)["hangup_verified"])
            scheduler.dispatch()
            self.assertEqual(worker.load("sync-test-002")["reason"], "INTER_CALL_DELAY")
            time.sleep(1.1)
            scheduler.dispatch()
            self.assertFalse(scheduler.dispatch())
        self.assertTrue(worker.load("sync-test-002")["ok"])
        self.assertEqual([line.split()[-1] for line in
                          (self.root/"attempts").read_text().splitlines()], ["first", "second"])
        for file in worker.STATE.iterdir():
            self.assertEqual(file.stat().st_mode & 0o777, 0o600)
            self.assertNotIn("args", json.loads(file.read_text()))

    def test_sync_reservation_delay_and_recipient_change(self):
        self.submit("one", "scope-001")
        with patch.object(worker, "run") as call:
            api.RUNS.write_text(json.dumps({"sync-001": {"created": time.time(),
                                                         "state": "reserved"}}))
            scheduler.dispatch()
            self.assertEqual(worker.load("scope-001")["reason"], "CONTROLLER_BUSY")
            api.RUNS.write_text(json.dumps({"sync-001": {"completed_at": time.time(),
                                                         "state": "call_terminated"}}))
            scheduler.dispatch()
            self.assertEqual(worker.load("scope-001")["reason"], "INTER_CALL_DELAY")
            with patch.dict(os.environ, FACETIME_RECIPIENT="changed@example.invalid"):
                scheduler.dispatch()
            self.assertEqual(worker.load("scope-001")["state"], "cancelled")
            call.assert_not_called()
