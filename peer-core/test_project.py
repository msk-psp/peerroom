"""Local-only integration between the project journal, Git adapter and Blood."""

from contextlib import redirect_stdout
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import bridge
import project as p


class Fake:
    group = ["fake identity"]
    routes = {"fake": "offline"}
    info = {name: dict(provider="offline") for name in p.ROLES}
    setup = bridge.setup(dict.fromkeys(p.ROLES, True))

    def __init__(self):
        self.jobs = []

    def verify(self):
        pass

    def run(self, job, cancel, *, instructions):
        self.jobs.append(job)
        name = job["name"]
        result = dict(work="work " + name, memory="note " + name, mail=[])
        if "goal" in job["reasons"]:
            result.update(
                goal="goal " + name,
                measure="measure " + name,
                watch=["interface" if name == "루나" else "tests"],
                next_step="next " + name,
            )
            if name == "루나":
                result["mail"] = [
                    dict(to="미로", text="request", reply_to=0, needs_reply=True)
                ]
        elif job["reasons"] == ["question"]:
            result["mail"] = [
                dict(to="루나", text="response", reply_to=1, needs_reply=False)
            ]
        else:
            result["next_step"] = ""
        return bridge.encode(result)


class Project(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(patch.object(p, "RUNS", Path(tmp) / "runs"))
        self.a = "a" * 40
        self.b = "b" * 40
        self.c = "c" * 40
        self.head = self.enterContext(
            patch.object(p, "ref", return_value=("fixture", self.b))
        )
        self.diff = self.enterContext(
            patch.object(
                p,
                "commits_since",
                side_effect=lambda x, y: (
                    [] if x == y else [dict(commit=y, areas=["interface"])]
                ),
            )
        )
        self.clients = Fake()
        self.folder = p.make_folder(self.clients, self.a, demo=True)

    def test_two_days_and_overlapping_causes(self):
        first = p.tick(self.folder, self.clients)
        self.assertEqual((first["calls"], first["status"]), (4, "closed"))
        self.assertEqual(len(first["saved"]["inbox"]), 1)
        self.assertEqual(len(self.clients.jobs), 4)
        for _ in range(3):
            self.assertEqual(p.tick(self.folder, self.clients)["jobs"], [])
        self.assertEqual(len(self.clients.jobs), 4)
        self.head.return_value = ("fixture", self.c)
        fresh = Fake()
        second = p.tick(self.folder, fresh, tomorrow=True)
        self.assertEqual((second["calls"], second["status"]), (3, "closed"))
        self.assertEqual(first["saved"]["day"] + 1, second["saved"]["day"])
        for job in fresh.jobs:
            n = job["name"]
            self.assertEqual(job["goal"], "goal " + n)
            self.assertEqual(job["next_step"], "next " + n)
            self.assertEqual(job["notes"], ["note " + n])
            self.assertNotIn(self.c, bridge.encode(job))
            if n == "루나":
                self.assertEqual(job["reasons"], ["commit", "morning"])
                self.assertEqual(job["history"][0]["text"], "response")
            else:
                self.assertEqual(job["history"], [])
                self.assertEqual(job["reasons"], ["morning"])
        self.assertEqual(p.verify(self.folder)["calls"], 7)
        sample = p.compare_first(self.folder)
        self.assertEqual(sample["shared_messages"], 2)
        self.assertEqual((sample["prior_dispatches"], sample["actual_calls"]), (5, 4))
        self.assertEqual(sample["models_invoked_by_comparison"], 0)
        transcript = (self.folder / "transcript.md").read_text()
        self.assertIn("1번에 답글 · 2차 업무에서 처리", transcript)
        self.assertEqual(transcript.count("    response\n"), 1)
        self.assertEqual(p.load(self.folder)["empty"], 3)
        self.assertEqual(p.read(p.RUNS / ".project-usage.json")["used"], 7)
        with self.assertRaisesRegex(p.Failed, "demo_only_once"):
            p.tick(self.folder, fresh, tomorrow=True)
        self.assertEqual(len(fresh.jobs), 3)

    def test_only_matching_worker_runs_without_morning(self):
        p.tick(self.folder, self.clients)
        self.head.return_value = ("fixture", self.c)
        fresh = Fake()
        p.tick(self.folder, fresh)
        self.assertEqual([j["name"] for j in fresh.jobs], ["루나"])
        self.assertEqual(p.verify(self.folder)["calls"], 5)

    def test_owner_scope_and_git_pin_rechecked(self):
        fresh = Fake()
        fresh.routes = {"fake": "changed"}
        with self.assertRaisesRegex(p.Failed, "profile_changed"):
            p.tick(self.folder, fresh)
        self.head.return_value = ("other", self.c)
        with self.assertRaisesRegex(p.Failed, "wrong_branch"):
            p.tick(self.folder, self.clients)
        self.assertFalse(self.clients.jobs)
        self.assertFalse(fresh.jobs)

    def test_incomplete_dispatch_cannot_repeat(self):
        self.clients.run = lambda *args, **kwargs: "bad"
        with self.assertRaises(ValueError):
            p.tick(self.folder, self.clients)
        replacement = Fake()
        with self.assertRaisesRegex(p.Failed, "interrupted"):
            p.tick(self.folder, replacement)
        self.assertFalse(replacement.jobs)

    def test_simulated_rollover_cannot_reset_real_usage(self):
        for _ in range(12):
            p.reserve()
        with self.assertRaisesRegex(p.Failed, "daily_limit"):
            p.reserve()
        self.assertEqual(p.read(p.RUNS / ".project-usage.json")["used"], 12)

    def test_demo_only_and_read_only(self):
        real = p.make_folder(self.clients)
        with self.assertRaisesRegex(p.Failed, "demo_only_once"):
            p.tick(real, self.clients, tomorrow=True)
        self.assertEqual(p.verify(real)["calls"], 0)
        self.assertFalse(self.clients.jobs)

    def test_replay_detects_mutation(self):
        p.tick(self.folder, self.clients)
        path = self.folder / "cycle-000001.json"
        cycle = p.read(path)
        cycle["output"]["saved"]["people"][0]["goal"] = "wrong"
        p.save(path, p.encode(cycle))
        with self.assertRaisesRegex(p.Failed, "snapshot_mismatch"):
            p.verify(self.folder)

    def test_category_and_head_are_bound_to_evidence(self):
        p.tick(self.folder, self.clients)
        path = self.folder / "cycle-000001.json"
        cycle = p.read(path)
        cycle["events"][0]["areas"] = ["guide"]
        p.save(path, p.encode(cycle))
        with self.assertRaisesRegex(p.Failed, "event_mismatch"):
            p.verify(self.folder)


class GitInput(unittest.TestCase):
    def test_paths_never_become_model_text(self):
        a, b = "0" * 40, "2" * 40
        raw = b"peer-core/core/evil\\nname.blood\0peer-core/test_new.py\0peer-core/runs/private.json\0data/key.pem\0"
        with patch.object(p, "git", side_effect=[b.encode(), a.encode(), raw]) as git:
            self.assertEqual(
                p.commits_since(a, b), [dict(commit=b, areas=["core", "tests"])]
            )
            self.assertNotIn("show", str(git.call_args_list))
        with patch.object(p, "git", return_value=b""):
            with self.assertRaisesRegex(p.Failed, "diverged"):
                p.commits_since(a, b)
        self.assertEqual(p.commits_since(b, b), [])
        with self.assertRaises(p.Failed):
            p.oid("--help")
