"""Offline cross-day and permission tests against the compiled Blood binaries."""

from contextlib import redirect_stdout
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import bridge
import growth as g
import growth_summary
import initiative
import project
from test_initiative import Worker, choice, mail, output


class Active(Worker):
    minutes = 1440

    def run(self, job, cancel, *, instructions):
        self.jobs.append(job)
        name = job["name"]
        if job["discovery"]:
            assert not job["history"]
            result = choice(
                skill="design", interest="chosen " + name, minutes=self.minutes
            )
            if name == "미로":
                result.update(
                    learned_from="루나",
                    effect="ask for counterexample",
                    mail=[
                        mail("루나", "rule?", request=True),
                        mail("테오", "implementation?", request=True),
                    ],
                )
        elif name == "미로":
            assert len(job["history"]) == 4
            result = output(work="revised again")
        else:
            m = job["history"][0]
            assert len(job["history"]) == 1 and m["to"] == name
            result = output(mail=[mail("미로", "answer from " + name, m["id"])])
        return bridge.encode(result)


class Growth(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(patch.object(project, "RUNS", Path(tmp) / "runs"))
        self.enterContext(
            patch.object(project, "git", side_effect=AssertionError("no git"))
        )
        self.ts = 21000 * g.DAY
        self.enterContext(patch.object(initiative, "millis", return_value=self.ts))
        self.clock = self.enterContext(patch.object(g, "millis", return_value=self.ts))
        seed = Worker()
        self.source = initiative.make_folder(seed)
        initiative.tick(self.source, seed)
        self.frozen = (self.source / "initiative.json").read_bytes()
        self.main = (project.RUNS / ".project-usage.json").read_bytes()
        self.client = Active()

    def trial(self, calls=36):
        return g.make_folder(self.client, self.source.name, days=3, calls=calls)

    def test_linked_rehearsal_three_korean_dates_and_coalescing(self):
        folder = self.trial()
        result = g.rehearse(folder, self.client)
        self.assertEqual(result["status"], "closed")
        stats = g.verify(folder)
        self.assertEqual(
            (stats["calls"], stats["self_checks"], stats["messages"]), (18, 9, 12)
        )
        self.assertEqual(
            (stats["answered"], stats["read"], stats["delayed"]), (6, 12, 0)
        )
        self.assertEqual((stats["cited_experience"], stats["recontacted"]), (3, 3))
        self.assertEqual(list(stats["by_day"].values()), [6, 6, 6])
        self.assertEqual(self.client.jobs[0]["experience"][0]["peer"], "루나")
        self.assertNotIn("objection", bridge.encode(self.client.jobs))
        self.assertFalse(
            any("ask for counterexample" in bridge.encode(j) for j in self.client.jobs)
        )
        self.assertEqual((self.source / "initiative.json").read_bytes(), self.frozen)
        self.assertEqual((project.RUNS / ".project-usage.json").read_bytes(), self.main)
        self.assertEqual(project.read(project.RUNS / ".growth-grant.json")["used"], 18)
        self.assertEqual(len(self.client.jobs), 18)
        self.assertEqual(
            [r["practice"][0]["days"] for r in result["saved"]["records"]], [3, 3, 3]
        )
        self.assertIn("answer from 루나", (folder / "transcript.md").read_text())
        self.assertEqual((folder / "transcript.md").stat().st_mode & 0o777, 0o600)
        self.assertEqual(g.location(folder.name), folder)
        with self.assertRaisesRegex(g.Failed, "grant_unavailable"):
            g.rehearse(self.trial(), self.client)

    def test_real_and_simulated_clocks_are_separate(self):
        real = g.make_folder(self.client, self.source.name)
        demo = self.trial()
        with self.assertRaisesRegex(g.Failed, "clock_mode_mismatch"):
            g.step(demo, self.client)
        with self.assertRaisesRegex(g.Failed, "clock_mode_mismatch"):
            g.rehearse(real, self.client)
        self.assertEqual(g.step(real, self.client)["calls"], 0)
        self.clock.return_value += 30 * 60000
        self.assertEqual(g.step(real, self.client)["calls"], 4)
        self.assertEqual(g.step(real, Active())["calls"], 0)
        self.assertEqual(g.verify(real)["self_checks"], 1)
        self.assertEqual(project.read(project.RUNS / ".project-usage.json")["used"], 9)

    def test_daily_exhaustion_and_no_reuse_of_a_grant(self):
        self.client.minutes = 15
        folder = self.trial()
        frame = g.rehearse(folder, self.client)
        stats = g.verify(folder)
        self.assertLessEqual(stats["calls"], 36)
        self.assertEqual(list(stats["by_day"].values()), [12, 12, 12])
        self.assertGreater(stats["delayed"], 0)
        self.assertEqual(len(self.client.jobs), 36)
        self.assertEqual(frame["saved"]["calendar"]["spent"], 36)
        self.assertIn(
            "## 늦게 시작한 개인 활동", (folder / "transcript.md").read_text()
        )
        with self.assertRaises(g.Failed):
            g.rehearse(folder, self.client)

    def test_overview_counts_personal_work_and_received_answers_separately(self):
        folder = self.trial()
        g.rehearse(folder, self.client)
        rows = growth_summary.overview(project.cycles(folder, g.load(folder)))
        self.assertIn("\n".join(rows), (folder / "transcript.md").read_text())
        self.assertIn("| 미로 | design | 3 | 3 | 1, 4, 7 |", rows)
        self.assertEqual(sum("루나 · 이전 기록" in line for line in rows), 1)
        self.assertEqual(sum("ask for counterexample" in line for line in rows), 3)
        self.assertEqual(sum("루나 1회, 테오 1회" in line for line in rows), 3)
        unsafe = growth_summary.cell("![image](location)\n| <img>")
        for token in ("![", "|", "\n", "<"):
            self.assertNotIn(token, unsafe)

    def test_cap_in_mid_conversation_never_invents_a_reply(self):
        folder = self.trial(2)
        frame = g.rehearse(folder, self.client)
        self.assertEqual((frame["status"], frame["calls"]), ("limit", 2))
        stats = g.verify(folder)
        self.assertEqual((stats["questions"], stats["answered"]), (2, 1))
        with self.assertRaisesRegex(g.Failed, "no_automatic_retry"):
            g.step(folder, self.client, trial=True)

    def test_cannot_move_model_route_or_use_an_interrupted_run(self):
        folder = self.trial()
        old = self.client.routes
        self.client.routes = {"offline": "revoked"}
        with self.assertRaisesRegex(g.Failed, "profile_changed"):
            self.trial()
        with self.assertRaisesRegex(g.Failed, "profile_changed"):
            g.rehearse(folder, self.client)
        self.client.routes = old
        self.client.run = lambda *_a, **_kw: "broken"
        with self.assertRaisesRegex(g.Failed, "invalid_json"):
            g.rehearse(folder, self.client)
        self.assertEqual(project.read(project.RUNS / ".growth-grant.json")["used"], 1)
        with self.assertRaisesRegex(g.Failed, "interrupted"):
            g.step(folder, Active(), trial=True)

    def test_replay_detects_overstated_experience_or_invented_deadline(self):
        folder = self.trial(4)
        g.rehearse(folder, self.client)
        path = folder / "cycle-000001.json"
        turn = project.read(path)
        turn["trace"][0]["scheduled"] += 1
        g.save(path, g.encode(turn))
        with self.assertRaisesRegex(g.Failed, "context_mismatch"):
            g.verify(folder)
        turn["trace"][0]["scheduled"] -= 1
        turn["output"]["influences"][0]["contacted"] = False
        g.save(path, g.encode(turn))
        with self.assertRaisesRegex(g.Failed, "snapshot_mismatch"):
            g.verify(folder)
