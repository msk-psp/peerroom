"""Offline integration tests using the real Blood core, without credentials."""

import io
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import bridge


def say(to, text, reply_to=0, needs_reply=False):
    return dict(to=to, text=text, reply_to=reply_to, needs_reply=needs_reply)


def output(*mail):
    return bridge.encode(dict(work="가상 결과", done=True, mail=mail))


class LocalClients:
    info = {}
    setup = bridge.setup(dict.fromkeys(bridge.TASKS, True))
    allowed = True

    def __init__(self):
        self.barrier = threading.Barrier(3, timeout=3)
        self.seen = []

    def verify(self):
        if not self.allowed:
            raise bridge.Failed("revoked")

    def run(self, job, cancel):
        self.seen.append(job)
        if not job["work"]:
            self.barrier.wait()
            if job["name"] == "미로":
                return output(say("루나", "가상 질문", needs_reply=True))
        elif job["name"] == "루나":
            return output(say("미로", "가상 답", 1))
        return output()


class BridgeTests(unittest.TestCase):
    def test_concurrent_start_direct_routing_and_replay(self):
        clients = LocalClients()
        with (
            tempfile.TemporaryDirectory() as base,
            patch.object(bridge, "ROOT", Path(base)),
            redirect_stdout(io.StringIO()),
        ):
            report = bridge.live(clients)
            self.assertEqual(report["status"], "closed")
            self.assertEqual(report["calls"], 5)
            self.assertEqual(report["letters"][0]["answered_by"], 2)
            self.assertTrue(all(x["read_in"] for x in report["letters"]))
            self.assertEqual({j["name"] for j in clients.seen[:3]}, set(bridge.TASKS))
            self.assertEqual([j["name"] for j in clients.seen[3:]], ["루나", "미로"])
            self.assertFalse(
                any(j["history"] for j in clients.seen if j["name"] == "테오")
            )
            folder = next((Path(base) / "runs").iterdir())
            with patch.object(bridge, "Profiles", side_effect=AssertionError):
                self.assertEqual(bridge.replay(folder), report)
                text = (folder / "transcript.md").read_text()
                self.assertEqual(text, bridge.markdown(folder, report))
                self.assertIn("1번에 답글", text)
                self.assertIn("미답변 0건", text)
                self.assertIn("    가상 답", text)
            file = folder / "report.json"
            file.write_text(file.read_text().replace("가상 답", "변경"))
            with self.assertRaisesRegex(bridge.Failed, "replay_mismatch"):
                bridge.replay(folder)

    def test_revoke_before_delivery(self):
        clients = LocalClients()
        sent = []

        def revoke(job, cancel):
            clients.barrier.wait()
            clients.allowed = False
            return output(say("루나", "전달되면 안 됨"))

        clients.run = revoke
        with self.assertRaisesRegex(bridge.Failed, "revoked"):
            bridge.execute(clients, lambda kind, **fields: sent.append(kind))
        self.assertEqual(sent, ["start"] * 3)

    def test_no_retry_or_delivery_after_client_failure(self):
        clients = LocalClients()

        def fail(job, cancel):
            clients.barrier.wait()
            if job["name"] == "루나":
                raise bridge.Failed("test_failure")
            self.assertTrue(cancel.wait(3))
            return output()

        clients.run = fail
        events = []
        with self.assertRaisesRegex(bridge.Failed, "test_failure"):
            bridge.execute(clients, lambda kind, **fields: events.append(kind))
        self.assertEqual(events, ["start"] * 3 + ["failed"])

    def test_bad_outputs_are_never_applied(self):
        good = output(say("루나", "안녕"))
        self.assertEqual(bridge.decision(good, 4)["ticket"], 4)
        for bad in [
            good.replace('"work":', '"work":"1","work":'),
            good.replace('"done":true', '"done":1'),
            good.replace('"reply_to":0', '"reply_to":true'),
            good.replace('"mail":', '"ticket":1,"mail":'),
            output(say("루나", "가" * 401)),
            output(say("루나", "보이지 않는 문자\u200b")),
            output(say("다른 사람", "안녕")),
            "not JSON",
        ]:
            with self.subTest(bad=bad[:35]), self.assertRaises(bridge.Failed):
                bridge.decision(bad, 1)

    def test_only_selected_context_reaches_each_provider(self):
        from types import SimpleNamespace
        from unittest.mock import Mock

        profiles = object.__new__(bridge.Profiles)
        profiles.actors = {"미로": {"id": "local-id", "persona": "only mine"}}
        profiles.routes = {"local-id": ("codex", "chosen-model")}
        profiles.personas = SimpleNamespace(
            identity=lambda a: {"persona": a["persona"]},
            model_option=lambda m: {"model": m},
        )
        profiles.connect = SimpleNamespace(run_client=Mock(return_value=output()))
        with bridge.engine() as send:
            job = send(LocalClients.setup)["jobs"][0]
        cancel = threading.Event()
        profiles.run(job, cancel)
        args, kwargs = profiles.connect.run_client.call_args
        self.assertEqual(
            (args[0], args[2], kwargs),
            ("codex", None, dict(model="chosen-model", cancel=cancel)),
        )
        payload = args[1]
        self.assertEqual(payload["agent"], {"persona": "only mine"})
        self.assertEqual(payload["history"], [])
        self.assertEqual(payload["input"]["task"], bridge.TASKS["미로"])
        self.assertNotIn("ticket", payload["input"])
        for private in ("local-id", bridge.TASKS["루나"], bridge.TASKS["테오"]):
            self.assertNotIn(private, bridge.encode(payload))

    def test_no_message_and_budget_are_distinct(self):
        for done, status, calls in [(True, "closed", 3), (False, "limit", 12)]:
            clients = LocalClients()
            clients.run = lambda job, cancel: bridge.encode(
                dict(work="work", done=done, mail=[])
            )
            frame = bridge.execute(clients, lambda *a, **kw: None)
            self.assertEqual(
                (frame["status"], frame["calls"], frame["letters"]), (status, calls, [])
            )
