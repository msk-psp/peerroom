"""Test the real Blood executable with only temporary files and offline doubles."""

from contextlib import redirect_stdout
import io
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import bridge
import initiative as ai
import project
from test_project import Fake


def output(**updates):
    obj = dict(work="independent result", memory="one lesson", weight=4, mail=[])
    obj.update(updates)
    return obj


def choice(**updates):
    obj = output(
        task="new task", reason="self-selected", interest="free topic", minutes=30
    )
    obj.update(updates)
    return obj


def mail(to, text, parent=0, request=False):
    return dict(to=to, text=text, reply_to=parent, needs_reply=request)


class Worker(Fake):
    def run(self, job, cancel, *, instructions):
        self.jobs.append(job)
        name = job["name"]
        if job["discovery"]:
            assert job["history"] == []
            if name == "미로":
                result = choice(mail=[mail("루나", "question", request=True)])
            elif name == "루나":
                result = choice(minutes=45)
            else:
                result = choice(task="", minutes=15, work="nothing new", memory="")
        elif name == "루나":
            result = output(mail=[mail("미로", "objection", 1, False)])
        else:
            assert name == "미로" and job["history"][-1]["text"] == "objection"
            result = output(work="revised", memory="improved lesson")
        return bridge.encode(result)


class Initiative(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(patch.object(project, "RUNS", Path(tmp) / "runs"))
        self.client = Worker()
        self.clock = self.enterContext(
            patch.object(ai, "millis", return_value=1800000000000)
        )
        self.git = self.enterContext(
            patch.object(
                project, "git", side_effect=AssertionError("unexpected git access")
            )
        )
        self.folder = ai.make_folder(self.client)

    def test_no_user_task_or_git_reaction_updates_work_and_closes(self):
        result = ai.tick(self.folder, self.client)
        self.assertEqual((result["status"], result["calls"]), ("closed", 5))
        self.assertEqual(len(self.client.jobs), 5)
        for job in self.client.jobs:
            self.assertFalse(
                {"topic", "task", "next_step", "changes", "events", "goal"} & job.keys()
            )
            if job["discovery"]:
                self.assertEqual(job["history"], [])
                self.assertEqual(job["last_task"], "")
                self.assertEqual(job["recall"], [])
        self.assertEqual(
            {j["name"] for j in self.client.jobs if j["discovery"]},
            set(self.client.info),
        )
        self.assertEqual(
            [j["name"] for j in self.client.jobs if not j["discovery"]],
            ["루나", "미로"],
        )
        self.assertEqual(result["saved"][0]["work"], "revised")
        self.assertEqual(
            result["saved"][0]["links"],
            [dict(name="루나", focus="free topic", answers=1)],
        )
        self.assertEqual(result["saved"][1]["links"], [])
        self.assertEqual(
            result["saved"][2]["next_at"], self.clock.return_value + 180 * 60000
        )
        report = (self.folder / "transcript.md").read_text()
        self.assertIn("    objection\n", report)
        self.assertIn("    revised\n", report)
        self.assertNotIn("improved lesson", report)
        self.assertEqual(
            ai.verify(self.folder),
            dict(
                status="closed",
                checks=1,
                cycles=1,
                calls=5,
                self_checks=3,
                rests=1,
                initiators={"미로": 1},
                messages=2,
                read=2,
                questions=1,
                answered=1,
                replay="matched",
            ),
        )
        self.assertEqual(
            (self.folder / "initiative.json").stat().st_mode & 0o777, 0o600
        )
        self.git.assert_not_called()

    def test_watch_sleeps_until_next_choice_and_only_wakes_due_people(self):
        waits = []

        def advance(seconds):
            waits.append(seconds)
            if len(waits) == 2:
                raise KeyboardInterrupt()
            self.clock.return_value += int(1000 * seconds)

        with (
            patch.object(ai.sys, "argv", ["initiative.py", "watch", self.folder.name]),
            patch.object(ai, "Profiles", return_value=self.client),
            patch.object(ai.os, "umask"),
            patch.object(ai, "time", SimpleNamespace(sleep=advance)),
            self.assertRaises(KeyboardInterrupt),
        ):
            ai.main()
        self.assertEqual(waits, [1800, 900])
        report = ai.verify(self.folder)
        self.assertEqual(
            (report["cycles"], report["self_checks"], report["rests"]), (2, 4, 1)
        )
        self.assertEqual(
            [j["name"] for j in self.client.jobs[5:] if j["discovery"]], ["미로"]
        )
        self.git.assert_not_called()

    def test_two_independent_contacts_never_see_each_others_question(self):
        def converse(job, cancel, *, instructions):
            name = job["name"]
            if job["discovery"]:
                requests = (
                    []
                    if name != "루나"
                    else [
                        mail(other, "for " + other, request=True)
                        for other in ("미로", "테오")
                    ]
                )
                return bridge.encode(choice(mail=requests))
            if name == "루나":
                return bridge.encode(output(work="combined"))
            self.assertEqual([m["text"] for m in job["history"]], ["for " + name])
            return bridge.encode(
                output(mail=[mail("루나", "from " + name, job["history"][0]["id"])])
            )

        self.client.run = converse
        frame = ai.tick(self.folder, self.client)
        self.assertEqual(frame["status"], "closed")
        report = ai.verify(self.folder)
        self.assertEqual(report["initiators"], {"루나": 2})
        self.assertEqual((report["answered"], report["read"]), (2, 4))
        self.assertEqual(
            {p["name"] for p in frame["saved"][1]["links"]}, {"미로", "테오"}
        )
        self.assertEqual(frame["saved"][1]["work"], "combined")

    def test_due_restart_uses_only_owned_memory_and_silences_empty_ticks(self):
        first = ai.tick(self.folder, self.client)
        new = Worker()
        for _ in range(3):
            self.assertEqual(ai.tick(self.folder, new)["calls"], 0)
        self.assertFalse(new.jobs)
        self.clock.return_value = first["next_at"]
        self.assertEqual(ai.tick(self.folder, new)["calls"], 3)
        owned = new.jobs[0]
        self.assertEqual(
            (owned["name"], owned["last_task"], owned["work"]),
            ("미로", "new task", "revised"),
        )
        self.assertEqual(owned["recall"][0]["text"], "improved lesson")
        self.assertEqual(owned["cooperation"][0]["name"], "루나")
        self.assertNotIn("improved lesson", bridge.encode(new.jobs[1]))
        self.assertNotIn("테오", [j["name"] for j in new.jobs])
        self.assertEqual(ai.verify(self.folder)["calls"], 8)
        self.assertEqual(project.read(project.RUNS / ".project-usage.json")["used"], 8)

    def test_import_only_personal_notes_and_interests_without_pending_mail(self):
        with patch.object(project, "ref", return_value=("old", "a" * 40)):
            with patch.object(project, "commits_since", return_value=[]):
                source = project.make_folder(Fake())
                old = project.tick(source, Fake())
        self.assertTrue(old["saved"]["inbox"])
        state = project.load(source)
        folder = ai.make_folder(self.client, source.name)
        self.assertEqual(state, project.load(source))
        ai.tick(folder, self.client)
        for job in self.client.jobs:
            if job["discovery"]:
                self.assertEqual(len(job["recall"]), 1)
                self.assertEqual(job["recall"][0]["text"], "note " + job["name"])
                self.assertEqual(job["history"], [])
                self.assertNotIn("response", bridge.encode(job))
                self.assertNotIn("goal ", bridge.encode(job))
                self.assertEqual(job["last_task"], "")
                self.assertEqual(job["work"], "")
        self.git.assert_not_called()
        self.client.routes = {"offline": "changed"}
        with self.assertRaisesRegex(ai.Failed, "profile_changed"):
            ai.make_folder(self.client, source.name)

    def test_extension_is_bounded_to_one_cycle_and_real_day(self):
        for _ in range(10):
            project.reserve()
        result = ai.tick(self.folder, self.client, extra=10)
        self.assertEqual(result["calls"], 5)
        with self.assertRaisesRegex(ai.Failed, "daily_limit"):
            project.reserve()
        with self.assertRaisesRegex(ai.Failed, "extension_denied"):
            ai.tick(self.folder, self.client, extra=10)
        other = ai.make_folder(self.client)
        with self.assertRaisesRegex(ai.Failed, "extension_denied"):
            ai.tick(other, self.client, extra=10)
        self.assertEqual(ai.tick(other, self.client)["status"], "limit")
        self.assertEqual(len(self.client.jobs), 5)
        self.assertEqual(project.read(project.RUNS / ".project-usage.json")["used"], 15)
        self.clock.return_value = result["next_at"]
        self.assertEqual(ai.tick(self.folder, self.client)["status"], "limit")
        self.assertEqual(len(self.client.jobs), 5)
        self.assertEqual(ai.verify(self.folder)["status"], "closed")

    def test_grant_cannot_cross_midnight_or_exceed_the_approved_total(self):
        ts = 1800000000000
        with patch.object(project, "millis", return_value=ts) as real:
            for _ in range(10):
                project.reserve()
            count, day = project.allowance("one", 10)
            self.assertEqual(count, 12)
            for _ in range(count):
                project.reserve("one", day)
            for scope in ("one", "two", None):
                with self.assertRaisesRegex(ai.Failed, "daily_limit"):
                    project.reserve(scope, day)
            real.return_value += 86400000
            with self.assertRaisesRegex(ai.Failed, "daily_limit"):
                project.reserve("one", day)
            for _ in range(12):
                project.reserve()
            with self.assertRaisesRegex(ai.Failed, "daily_limit"):
                project.reserve()

    def test_failed_or_revoked_run_never_restarts_or_delivers(self):
        self.client.run = lambda *_args, **_kwargs: "invalid"
        with self.assertRaisesRegex(ai.Failed, "invalid_json"):
            ai.tick(self.folder, self.client)
        with self.assertRaisesRegex(ai.Failed, "interrupted"):
            ai.tick(self.folder, Worker())
        fresh = ai.make_folder(self.client)
        self.client.routes = {"other": "changed"}
        with self.assertRaisesRegex(ai.Failed, "profile_changed"):
            ai.tick(fresh, self.client)
        self.assertFalse(self.client.jobs)

    def test_scope_change_during_model_call(self):
        def revoke(*args, **kwargs):
            self.client.routes = {"changed": "elsewhere"}
            return bridge.encode(choice(mail=[mail("루나", "must not be sent")]))

        self.client.run = revoke
        with self.assertRaisesRegex(ai.Failed, "profile_changed"):
            ai.tick(self.folder, self.client)
        active = ai.load(self.folder)["active"]
        self.assertFalse(any(e["kind"] == "finish" for e in active["trace"]))

    def test_read_only_verify_detects_tampering(self):
        ai.tick(self.folder, self.client)
        path = self.folder / "cycle-000001.json"
        data = project.read(path)
        data["input"]["previous"][0]["interest"] = "rewrite history"
        ai.save(path, ai.encode(data))
        with self.assertRaisesRegex(ai.Failed, "carry_mismatch"):
            ai.verify(self.folder)
        self.assertEqual(len(self.client.jobs), 5)

    def test_fields_and_invitation_are_not_model_controlled(self):
        item = {"discovery": True, "ticket": 1}
        for obj in (
            choice(interest=[]),
            choice(minutes=True),
            choice(weight=20),
            choice(ticket=8),
            choice(contacts=["other"]),
            choice(mail=[mail("other", "no")]),
            choice(mail=[mail("루나", str(n)) for n in range(4)]),
        ):
            with self.subTest(obj=obj), self.assertRaises(ai.Failed):
                ai.parse_answer(bridge.encode(obj), item)
        with self.assertRaisesRegex(ai.Failed, "invalid_fields"):
            ai.parse_answer(bridge.encode(choice()), dict(item, discovery=False))
        with self.assertRaisesRegex(ai.Failed, "duplicate_key"):
            ai.parse_answer('{"weight":1,"weight":2}', item)
