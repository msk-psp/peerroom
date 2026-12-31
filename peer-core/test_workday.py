"""Offline recovery tests. Only the local Blood executable receives input."""

from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

import bridge
import workday as w


class Demo:
    setup = bridge.setup(dict.fromkeys(bridge.TASKS, True))
    info = {n: {"provider": "offline"} for n in bridge.TASKS}
    group = ["test"]
    routes = {"test": "offline"}

    def __init__(self):
        self.jobs = []
        self.barrier = threading.Barrier(3, timeout=5)

    def verify(self):
        pass

    def run(self, job, stop, *, instructions):
        self.jobs.append(job)
        if not job["memory"]:
            self.barrier.wait()
        mail = []
        if job["reason"] == "failure":
            mail = [
                dict(to="미로", text="검증 관련 질문", needs_reply=True, reply_to=0)
            ]
        if job["reason"] == "mail" and job["name"] == "미로":
            mail = [dict(to="테오", text="정책 답변", needs_reply=False, reply_to=1)]
        return w.encode(
            dict(
                work=job["name"] + " private work",
                done=True,
                memory=job["name"] + " private note",
                after_s=0,
                mail=mail,
            )
        )


class Recovery(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.enterContext(patch.object(w, "RUNS", Path(root.name) / "runs"))
        self.enterContext(redirect_stdout(io.StringIO()))
        self.clock = self.enterContext(patch.object(w, "millis", return_value=10000))
        self.clients = Demo()
        self.first = [[0, n, "task", "work for " + n] for n in bridge.TASKS]
        self.plan = self.first + [[10, "테오", "failure", "late callback"]]
        self.folder = w.create(self.clients, self.plan)

    def pause(self):
        first = w.run(self.folder, self.clients, checkpoint=True)
        self.assertEqual(
            (first["status"], first["calls"], first["next_at"]), ("waiting", 3, 20000)
        )

    def test_fresh_process_rehydrates_all_pending_work_and_private_memory(self):
        self.pause()
        self.clock.return_value = 25000
        fresh = Demo()
        final = w.run(self.folder, fresh)
        self.assertEqual(final["status"], "closed")
        self.assertEqual([x["name"] for x in fresh.jobs], ["테오", "미로", "테오"])
        self.assertEqual(fresh.jobs[0]["reason"], "failure")
        for j in fresh.jobs:
            self.assertEqual(j["memory"], [j["name"] + " private note"])
            self.assertEqual(j["work"], j["name"] + " private work")
            for name in bridge.TASKS:
                if name != j["name"]:
                    self.assertNotIn(name + " private", w.encode(j))
        self.assertEqual([m["read_in"] for m in final["letters"]], [5, 6])
        self.assertEqual(final["letters"][0]["answered_by"], 2)
        self.assertEqual(w.inspect_day(self.folder), final)
        self.assertEqual(w.load(self.folder)["processes"][1]["restored_calls"], 3)
        with self.assertRaisesRegex(w.Failed, "session_ended"):
            w.run(self.folder, fresh)
        self.assertEqual(len(fresh.jobs), 3)
        for f in self.folder.iterdir():
            self.assertEqual(f.stat().st_mode & 0o777, 0o600)

    def test_next_shift_reuses_only_own_notes(self):
        self.pause()
        self.clock.return_value = 20000
        w.run(self.folder, self.clients)
        fresh = Demo()
        other = w.create(
            fresh, [[0, "루나", "task", "a different job"]], self.folder.name
        )
        result = w.run(other, fresh)
        self.assertEqual(result["status"], "closed")
        self.assertEqual(len(fresh.jobs), 1)
        self.assertEqual(fresh.jobs[0]["memory"], ["루나 private note"])
        self.assertEqual(fresh.jobs[0]["work"], "")
        self.assertEqual(fresh.jobs[0]["history"], [])
        fresh.routes = {"test": "other"}
        with self.assertRaisesRegex(w.Failed, "profile_changed"):
            w.create(fresh, self.first, self.folder.name)

    def test_duplicate_resume_changed_profile_and_tamper_are_blocked(self):
        self.pause()
        with w.locked(self.folder), self.assertRaisesRegex(w.Failed, "already_running"):
            w.run(self.folder, self.clients)
        fresh = Demo()
        fresh.group = ["different enrollment"]
        with self.assertRaisesRegex(w.Failed, "profile_changed"):
            w.run(self.folder, fresh)
        data = w.load(self.folder)
        data["frame"]["desks"][0]["work"] = "edited"
        w.save(self.folder / "journal.json", w.encode(data))
        with self.assertRaisesRegex(w.Failed, "checkpoint_mismatch"):
            w.run(self.folder, self.clients)
        self.assertFalse(fresh.jobs)

    def test_interrupt_never_duplicates_a_paid_call(self):
        broken = Demo()
        broken.run = lambda *a, **kw: "invalid"
        with self.assertRaises(ValueError):
            w.run(self.folder, broken)
        self.assertEqual(w.inspect_day(self.folder)["status"], "interrupted")
        with self.assertRaisesRegex(w.Failed, "interrupted_call"):
            w.run(self.folder, self.clients)
        self.assertFalse(self.clients.jobs)

    def test_abrupt_exit_after_durable_wait_does_not_rebill(self):
        # Simulate abrupt loss of a separate host while the only remaining
        # assignment is not yet due. Use local clients with no model bindings.
        script = """
import os, sys
from pathlib import Path
sys.path.insert(0,str(Path.cwd()))
import workday as w
from test_workday import Demo
folder=Path(sys.argv[1])
w.RUNS=folder.parent
w.millis=lambda:10000
save=w.save
def crash_after_commit(path, content):
    save(path,content)
    if w.load(folder)['frame']['status']=='waiting':
        os._exit(77)
w.save=crash_after_commit
w.run(folder,Demo())
"""
        child = subprocess.run(
            [sys.executable, "-IB", "-c", script, str(self.folder)],
            cwd=w.ROOT,
            stdout=subprocess.DEVNULL,
            timeout=12,
            env={"LANG": "en_US.UTF-8"},
        )
        self.assertEqual(child.returncode, 77)
        self.assertEqual(w.inspect_day(self.folder)["status"], "waiting")
        self.clock.return_value = 21000
        fresh = Demo()
        final = w.run(self.folder, fresh)
        self.assertEqual(final["status"], "closed")
        self.assertEqual([j["ticket"] for j in fresh.jobs], [4, 5, 6])
        self.assertEqual(fresh.jobs[0]["memory"], ["테오 private note"])

    def test_appended_change_wakes_just_one_agent(self):
        self.pause()
        snapshot = w.run(
            self.folder,
            self.clients,
            extra=[[0, "루나", "update", "new constraint"]],
            checkpoint=True,
        )
        self.assertEqual(snapshot["calls"], 4)
        self.assertEqual(self.clients.jobs[-1]["reason"], "update")
        self.assertEqual(self.clients.jobs[-1]["name"], "루나")
        self.assertEqual(snapshot["pending"][0]["id"], 4)

    def test_untrusted_state_and_invalid_event(self):
        for row in [
            [0, "unknown", "task", "msg"],
            [0, "미로", "bad", "msg"],
            [-1, "미로", "task", "msg"],
        ]:
            with self.assertRaises(w.Failed):
                w.events([row], 1000)
        with self.assertRaises(w.Failed):
            w.folder_for("../local")
        file = self.folder / "journal.json"
        os.chmod(file, 0o640)
        with self.assertRaises(w.Failed):
            w.load(self.folder)
        with self.assertRaises(w.Failed):
            w.submission(
                json.dumps(
                    dict(work="ok", memory="note", done=False, mail=[], after_s=0)
                ),
                3,
            )

    def test_only_one_explicit_mail_allowance_and_no_new_work(self):
        def ping(job, stop, *, instructions):
            target = "루나" if job["name"] == "미로" else "미로"
            m = dict(
                to=target, text=f"update {job['ticket']}", reply_to=0, needs_reply=False
            )
            return w.encode(
                dict(done=True, after_s=0, mail=[m], work="result", memory="")
            )

        self.clients.run = ping
        folder = w.create(self.clients, self.first[:1])
        first = w.run(folder, self.clients)
        self.assertEqual((first["calls"], first["status"]), (12, "limit"))
        with self.assertRaisesRegex(w.Failed, "session_ended"):
            w.run(folder, self.clients)
        with self.assertRaisesRegex(w.Failed, "no_new_work"):
            w.run(folder, self.clients, extend=True, extra=self.first)
        final = w.run(folder, self.clients, extend=True)
        self.assertEqual((final["calls"], final["status"]), (18, "limit"))
        self.assertEqual([m["id"] for m in final["letters"]], list(range(1, 19)))
        with self.assertRaisesRegex(w.Failed, "extension_denied"):
            w.run(folder, self.clients, extend=True)
