"""Private loopback console tests. No credentials or model calls."""

import base64
import contextlib
import http.client
import json
import shutil
import subprocess
import threading
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from scripts.agent_collaboration import browser_auth, connect, direct, gui, install_peer


def form(*, keep=False, review=False):
    return {
        "title": "Owner only <title>",
        "keep": keep,
        "codex": {
            "brief": "calculate the total",
            "facts": "do not share",
            "mode": "review" if review else "auto",
            "start": True,
            "share": True,
            "accept": True,
        },
        "gemini": {
            "brief": "unit size",
            "facts": "3 bytes",
            "mode": "auto",
            "start": False,
            "share": True,
            "accept": False,
        },
    }


def setup(tmp_path, client):
    studio = gui.Studio(tmp_path / "state", client)
    studio.clients = dict.fromkeys(gui.SIDES, True)
    return studio


def until(condition):
    for _ in range(250):
        result = condition()
        if result:
            return result
        time.sleep(0.02)
    pytest.fail("state transition did not occur")


def read(studio):
    return studio.snapshot()["rooms"][0]


def test_inputs_and_permission_projection():
    data = form()
    projected = gui.assignment(data)
    assert projected["jobs"]["codex"] == {"brief": "calculate the total"}
    assert projected["jobs"]["gemini"]["facts"] == "3 bytes"
    assert "do not share" not in json.dumps(projected)
    data["gemini"]["accept"] = True
    data["codex"]["share"] = False
    assert "facts" not in gui.assignment(data)["jobs"]["codex"]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("start", "true"),
        ("mode", "approve"),
        ("brief", "  "),
        ("brief", "a" * 2801),
        ("command", "not allowed"),
        ("facts", []),
        ("share", 1),
        ("accept", None),
    ],
)
def test_reject_ambiguous_assignments(field, value):
    data = form()
    data["codex"][field] = value
    with pytest.raises(direct.Stop):
        gui.assignment(data)


def test_owner_only_review_and_restart(tmp_path):
    sent = threading.Event()
    callers = {}

    def client(side, job, link, *, cancel, reply_only, review, **_):
        callers[side] = (job, reply_only, review)

        def invoke(body=""):
            return direct.exchange(
                studio.root, side, side, link, {"message": body}, wait=3
            )

        if side == "codex":
            assert invoke("size?")["untrusted_messages"] == ["3 bytes"]
            invoke()
            return "22500"
        response = invoke()
        assert response["untrusted_messages"] == ["size?"]
        sent.set()
        invoke("3 bytes")
        invoke()
        return "375"

    studio = setup(tmp_path, client)
    try:
        room = studio.start(form(review=True, keep=True))["room"]
        ticket = until(lambda: read(studio)["pending"].get("codex"))
        assert ticket["text"] == "size?"
        assert not sent.is_set() and read(studio)["messages"] == []
        assert not direct.report(studio.root, room, "gemini")["pending"]
        with pytest.raises(direct.Stop, match="busy"):
            studio.start(form())
        data = {"room": room, "side": "codex", "ticket": ticket["id"]}
        with pytest.raises(direct.Stop, match="stale_review"):
            studio.change("approve", data | {"side": "gemini"})
        studio.change("approve", data)
        with pytest.raises(direct.Stop, match="stale_review"):
            studio.change("approve", data)
        until(lambda: not studio.snapshot()["active"])
        assert sent.is_set()
        assert callers["codex"] == ({"brief": "calculate the total"}, False, True)
        assert callers["gemini"][1:] == (True, False)
        record = read(studio)
        assert record["results"] == {"codex": "22500", "gemini": "375"}
        assert len(record["messages"]) == 2 and all(
            m["received"] for m in record["messages"]
        )
        assert record["status"] == "closed"
        assert "codes" not in record and "connections" not in record
        assert "do not share" not in (studio.root / (room + ".json")).read_text()
        assert read(setup(tmp_path, client)) == record
        with direct.locked(studio.root, room) as state:
            state["until"] = 0
        assert read(studio)["results"] == record["results"]
        with direct.locked(studio.root, room) as state:
            assert not state["codes"]
            state["studio"]["retain_until"] = 0
        studio.sweep()
        assert studio.snapshot()["rooms"] == []
        assert "22500" not in (studio.root / (room + ".json")).read_text()
    finally:
        studio.stop()


@pytest.mark.parametrize("action", ["decline", "remove", "stop"])
def test_cancellation_cannot_publish_late_results(tmp_path, action):
    def client(side, job, link, *, cancel, **_):
        if side == "codex":
            direct.exchange(
                studio.root, side, "single", link, {"message": "private draft"}, wait=0
            )
        cancel.wait(4)
        return "late reply"

    studio = setup(tmp_path, client)
    try:
        room = studio.start(form(review=True))["room"]
        ticket = until(lambda: read(studio)["pending"].get("codex"))
        data = {"room": room, "side": "codex", "ticket": ticket["id"]}
        if action == "stop":
            studio.stop()
        else:
            studio.change(action, data)
        until(lambda: not studio.snapshot()["active"])
        with pytest.raises(direct.Stop):
            studio.change("approve", data)
        raw = (studio.root / (room + ".json")).read_text()
        assert "late reply" not in raw and "private draft" not in raw
        assert not json.loads(raw)["codes"]
        if action == "decline":
            assert read(studio)["status"] == "declined"
        else:
            assert not studio.snapshot()["rooms"]
            assert "calculate the total" not in raw
    finally:
        studio.stop()


def test_non_gui_rooms_not_listed_or_mutable(tmp_path):
    studio = setup(tmp_path, None)
    room, _ = direct.create(
        studio.root, dict.fromkeys(gui.SIDES, "review"), dict.fromkeys(gui.SIDES, True)
    )
    assert not studio.snapshot()["rooms"]
    with pytest.raises(direct.Stop, match="not_found"):
        studio.change("remove", {"room": room})
    assert direct.report(studio.root, room)["status"] == "open"


def test_client_failure_and_short_retention(tmp_path):
    def client(*a, **kw):
        raise OSError("private error payload")

    studio = setup(tmp_path, client)
    room = studio.start(form())["room"]
    until(lambda: not studio.snapshot()["active"])
    assert read(studio)["status"] == "interrupted" and read(studio)["errors"]
    assert "private error" not in json.dumps(studio.snapshot())
    with direct.locked(studio.root, room) as state:
        state["until"] = 0
    assert not studio.snapshot()["rooms"]


def test_orphaned_jobs_are_interrupted_without_relaunch(tmp_path):
    studio = setup(tmp_path, None)
    room, _ = direct.create(
        studio.root, dict.fromkeys(gui.SIDES, "auto"), dict.fromkeys(gui.SIDES, True)
    )
    with direct.locked(studio.root, room) as state:
        state["studio"] = gui.assignment(form()) | {"retain_until": state["until"]}
    (studio.index / room).touch()
    revived = setup(tmp_path, None)
    assert not revived.active and read(revived)["status"] == "interrupted"
    assert read(revived)["finished"]


@contextlib.contextmanager
def running_console(studio, port=0):
    with gui.OwnerServer(studio, port) as server:
        thread = threading.Thread(
            target=server.serve_forever, args=(0.02,), daemon=True
        )
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join(2)


def post(server, path, data=None, key=None, **headers):
    fields = {"Origin": "http://" + server.address, "Content-Type": "application/json"}
    if key:
        fields["Authorization"] = "Bearer " + key
    with contextlib.closing(
        http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=4)
    ) as conn:
        conn.request("POST", path, json.dumps(data or {}), fields | headers)
        response = conn.getresponse()
        assert response.headers["Cache-Control"] == "no-store"
        return response.status, json.loads(response.read())


def browser_request(private):
    public = private.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    return {"public": base64.b64encode(public).decode()}


def browser_proof(server, profile, private):
    status, data = post(server, "/browser/challenge", profile)
    assert status == 200
    challenge = data["challenge"]
    message = f"Peer browser v1\nhttp://{server.address}\n{profile['id']}\n{challenge}"
    signature = private.sign(
        message.encode(),
        padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=32),
        hashes.SHA256(),
    )
    return {"challenge": challenge, "signature": base64.b64encode(signature).decode()}


def test_remembered_browser_restart_and_revoke(tmp_path):
    studio = setup(tmp_path, None)
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    request = browser_request(private)
    with running_console(studio) as first:
        port = first.server_port
        original = first.secret
        assert post(first, "/api/state")[0] == 403
        assert (
            post(first, "/browser/request", request, Origin="https://example.invalid")[
                0
            ]
            == 403
        )
        assert (
            post(first, "/browser/request", request, Host="example.invalid")[0] == 403
        )
        assert post(first, "/browser/request", {"public": "bogus"})[0] == 403
        status, profile = post(first, "/browser/request", request)
        assert status == 200 and set(profile) == {"id"}
        assert post(first, "/browser/challenge", profile)[0] == 403
        for key in (None, original):
            assert post(first, "/browser/remember", profile, key)[0] == 403
        assert (
            post(first, "/browser/remember", profile, first.browser.control)[0] == 200
        )
        assert (
            post(first, "/browser/remember", profile, first.browser.control)[0] != 200
        )
        assert post(first, "/browser/request", browser_request(other))[0] != 200
        record = studio.root / "console.browser"
        assert record.stat().st_mode & 0o777 == 0o600
        assert json.loads(record.read_text()) == dict(
            profile, **request, origin="http://" + first.address
        )
        wrong = browser_proof(first, profile, other)
        assert post(first, "/browser/verify", wrong)[0] == 403
        signed = browser_proof(first, profile, private)
        status, data = post(first, "/browser/verify", signed)
        assert status == 200 and set(data) == {"session"}
        previous = data["session"]
        assert previous != original
        assert post(first, "/browser/verify", signed)[0] == 403
        assert post(first, "/api/state", key=previous)[0] == 200
        stale = browser_proof(first, profile, private)
    with running_console(studio, port) as second:
        assert post(second, "/browser/verify", stale)[0] == 403
        for key in (None, original, previous):
            assert post(second, "/api/state", key=key)[0] == 403
        signed = browser_proof(second, profile, private)
        status, data = post(second, "/browser/verify", signed)
        session = data["session"]
        assert status == 200 and session != previous
        assert post(second, "/api/state", key=session)[0] == 200
        assert post(second, "/api/state", key=session, Origin="null")[0] == 403
        stale = browser_proof(second, profile, private)
        assert post(second, "/browser/forget", key=session)[0] == 403
        assert post(second, "/browser/forget", key=second.browser.control)[0] == 200
        assert not record.exists()
        assert post(second, "/browser/verify", stale)[0] == 403
        assert post(second, "/browser/challenge", profile)[0] == 403
        assert post(second, "/api/state", key=session)[0] == 403
        assert post(second, "/api/state", key=second.secret)[0] == 200


def test_browser_cli_approval_expiry_and_offline_forget(tmp_path, monkeypatch, capsys):
    studio = setup(tmp_path, None)
    monkeypatch.setattr(direct, "ROOT", studio.root)
    clock = 0
    monkeypatch.setattr(browser_auth, "time", SimpleNamespace(monotonic=lambda: clock))
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    request = browser_request(private)
    with running_console(studio) as server:
        path = studio.root / "console.session"
        path.write_text(
            json.dumps(
                {
                    "port": server.server_port,
                    "key": server.secret,
                    "control": server.browser.control,
                }
            )
        )
        status, profile = post(server, "/browser/request", request)
        assert status == 200
        args = SimpleNamespace(
            remember_browser=profile["id"], forget_browser=False, stop=False
        )
        clock += 120
        with pytest.raises(direct.Stop, match="browser_request_failed"):
            gui.existing(path, args)
        assert not (studio.root / "console.browser").exists()
        _, profile = post(server, "/browser/request", request)
        args.remember_browser = profile["id"]
        gui.existing(path, args)
        assert capsys.readouterr().out.strip() == "Browser registered"
        signed = browser_proof(server, profile, private)
        clock += 30
        assert post(server, "/browser/verify", signed)[0] == 403
        fresh = browser_proof(server, profile, private)
        # A failed attempt also consumes its nonce.
        assert post(server, "/browser/verify", {**fresh, "signature": ""})[0] == 403
        assert post(server, "/browser/verify", fresh)[0] == 403
        with running_console(studio) as different_port:
            assert post(different_port, "/browser/challenge", profile)[0] == 403
        assert post(server, "/api/state", key=server.browser.control)[0] == 403
        assert post(server, "/browser/challenge", profile, Origin="null")[0] == 403
        status, _ = post(
            server, "/browser/challenge", profile, **{"Content-Type": "text/plain"}
        )
        assert status == 403
    record = studio.root / "console.browser"
    assert record.exists()
    args.forget_browser, args.remember_browser = True, None
    gui.launch(args)
    assert not record.exists()
    assert capsys.readouterr().out.strip() == "Browser forgotten"


def test_browser_trust_fails_closed_for_unsafe_records(tmp_path):
    studio = setup(tmp_path, None)
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    with running_console(studio) as server:
        profile = {"id": "a" * 16}
        record = studio.root / "console.browser"
        record.write_text("not JSON")
        record.chmod(0o600)
        assert post(server, "/browser/challenge", profile)[0] == 403
        record.write_text(
            json.dumps(
                dict(
                    profile,
                    **browser_request(private),
                    origin="http://" + server.address,
                )
            )
        )
        record.chmod(0o644)
        assert post(server, "/browser/challenge", profile)[0] == 403
        record.chmod(0o600)
        target = record.rename(tmp_path / "target")
        record.symlink_to(target)
        assert post(server, "/browser/challenge", profile)[0] == 403
        assert post(server, "/api/state", key=server.secret)[0] == 200


def test_loopback_server_has_no_public_api_or_general_file_routes(tmp_path):
    studio = setup(tmp_path, None)
    with gui.OwnerServer(studio) as server:
        th = threading.Thread(target=server.serve_forever, daemon=True)
        th.start()

        def request(path="/api/state", method="POST", body="{}", **headers):
            auth = {
                "Origin": "http://" + server.address,
                "Content-Type": "application/json",
                "Authorization": "Bearer " + server.secret,
            }
            with contextlib.closing(
                http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)
            ) as conn:
                conn.request(method, path, body, auth | headers)
                res = conn.getresponse()
                return res.status, res.read(), res.headers

        try:
            assert server.server_address[0] == "127.0.0.1"
            for name, (asset, mime) in gui.ASSETS.items():
                code, payload, hdr = request(name, "GET", Authorization="")
                assert code == 200 and server.secret.encode() not in payload
                assert hdr.get_content_type() == mime
                assert (
                    payload == (Path(gui.__file__).parent / "web" / asset).read_bytes()
                )
                assert hdr["Cache-Control"] == "no-store"
                assert "img-src 'none'" in hdr["Content-Security-Policy"]
                assert "frame-ancestors 'none'" in hdr["Content-Security-Policy"]
            assert request("/api/state", "GET")[0] == 404
            assert request("/state.json", "GET")[0] == 404
            for headers in [
                {"Origin": "https://example.invalid"},
                {"Authorization": "Bearer invalid"},
                {"Host": "example.invalid"},
                {"Content-Type": "text/plain"},
            ]:
                assert (
                    request("/api/start", body=json.dumps(form()), **headers)[0] == 403
                )
            assert not studio.ids
            assert request(body="[]")[0] == 400
            assert request(body="X" * 65537)[0] == 400
            assert request("/api/exec")[0] == 404
            assert request("/api/start")[0] == 409
            assert request()[0] == 200
        finally:
            server.shutdown()
            th.join(2)


@pytest.mark.skipif(
    not shutil.which("node"), reason="Markdown renderer requires Node for testing"
)
def test_markdown_renderer():
    suite = Path(__file__).with_name("test_agent_markdown.cjs")
    subprocess.run(["node", "--test", str(suite)], check=True, timeout=30)


def test_zipapp_contains_web_assets_and_preserves_cli(tmp_path):
    dest = tmp_path / "agent-peer"
    install_peer.install(dest)
    with zipfile.ZipFile(dest) as z:
        for filename, _ in gui.ASSETS.values():
            assert z.read("peer/web/" + filename)
    for cmd in ("gui", "run", "pair", "serve"):
        proc = subprocess.run(
            [str(dest), cmd, "--help"], capture_output=True, check=True, text=True
        )
        assert "usage:" in proc.stdout


def test_cancelled_call_does_not_launch(monkeypatch):
    cancel = threading.Event()
    cancel.set()
    monkeypatch.setattr(connect, "command", lambda s, p: (["not-an-executable"], ""))
    with pytest.raises(direct.Stop, match="cancelled"):
        connect.run_client("codex", {"brief": "hello"}, "link", cancel=cancel)


def test_review_and_reply_instructions_do_not_include_link(monkeypatch):
    def capture(side, prompt):
        assert "A human reviews" in prompt
        assert "Do not initiate" in prompt
        assert "owner-secret" not in prompt
        raise direct.Stop("captured")

    monkeypatch.setattr(connect, "command", capture)
    with pytest.raises(direct.Stop, match="captured"):
        connect.run_client(
            "gemini", {"brief": "hello"}, "owner-secret", reply_only=True, review=True
        )


def topic(n=3):
    return {
        "kind": "swarm",
        "topic": "How should we coordinate?",
        "keep": False,
        "members": [
            {
                "provider": ("codex", "gemini")[i % 2],
                "role": f"role {i + 1}",
                "start": True,
                "mode": "auto",
            }
            for i in range(n)
        ],
    }


@pytest.mark.parametrize("count", [0, 1, 5])
def test_swarm_size_limit(count):
    with pytest.raises(direct.Stop, match="invalid_members"):
        gui.assignment(topic(count))


def test_swarm_rejects_extra_data_or_inactive_roster():
    data = topic()
    data["members"][1]["role"] = "role 1"
    with pytest.raises(direct.Stop, match="invalid_roles"):
        gui.assignment(data)
    data = topic()
    data["members"][2]["facts"] = "not shared"
    with pytest.raises(direct.Stop, match="invalid_members"):
        gui.assignment(data)
    data = topic()
    for m in data["members"]:
        m["start"] = False
    with pytest.raises(direct.Stop, match="no_initiator"):
        gui.assignment(data)


def swarm_setup(root, *, review=False):
    providers = {"p1": "codex", "p2": "gemini", "p3": "codex"}
    modes = dict.fromkeys(providers, "auto")
    if review:
        modes["p1"] = "review"
    room, links = direct.create(
        root, modes, {"p1": True, "p2": True, "p3": False}, providers=providers
    )

    def ask(side, text="", *, finish=False):
        return direct.exchange(
            root,
            providers[side],
            side,
            links[side],
            {"message": text, "finish": finish},
            wait=0,
        )

    return room, links, ask


def test_markdown_stays_literal_through_projection_review_and_delivery(tmp_path):
    text = "## 검토\n\n- **문서** [보기](https://example.org)\n\n```js\n1 < 2\n```"
    pair = form()
    pair["codex"].update(brief=text, facts="**excluded**")
    assert gui.assignment(pair)["jobs"]["codex"] == {"brief": text}
    group = gui.assignment({**topic(), "topic": text})
    assert all(job["topic"] == text for job in group["jobs"].values())

    root = tmp_path / "state"
    room, _, ask = swarm_setup(root, review=True)
    assert ask("p1", text)["status"] == "review"
    draft = direct.report(root, room, "p1")["pending"]
    assert draft["text"] == text
    assert not direct.report(root, room)["messages"]
    direct.review(root, room, "p1", draft["id"], True)
    for role in ("p2", "p3"):
        assert ask(role)["untrusted_messages"] == [{"from": "p1", "text": text}]


def test_swarm_no_partial_receipt_mistaken_for_done_or_authority(tmp_path):
    root = tmp_path / "state"
    room, links, ask = swarm_setup(root)
    ask("p1", "one")
    with pytest.raises(direct.Stop, match="not_paired"):
        direct.exchange(root, "gemini", "other", links["p1"], {}, wait=0)
    with pytest.raises(direct.Stop, match="not_paired"):
        direct.exchange(root, "codex", "other", "", {"link": links["p1"]}, wait=0)
    with pytest.raises(direct.Stop, match="another_session"):
        direct.exchange(root, "codex", "other", links["p1"], {}, wait=0)
    assert ask("p2")["untrusted_messages"] == [{"from": "p1", "text": "one"}]
    with pytest.raises(direct.Stop, match="initiation_disabled"):
        ask("p3", "not yet")
    assert not direct.report(root, room)["messages"][0]["received"]
    assert ask("p1")["status"] == "waiting"
    assert ask("p3")["untrusted_messages"] == [{"from": "p1", "text": "one"}]
    assert direct.report(root, room)["messages"][0]["received"]
    ask("p3", "reply")
    assert ask("p2")["untrusted_messages"] == [{"from": "p3", "text": "reply"}]
    assert ask("p1")["untrusted_messages"] == [{"from": "p3", "text": "reply"}]
    assert ask("p2")["status"] == "waiting"
    ask("p3", finish=True)
    assert ask("p1", finish=True)["status"] == "waiting"
    assert ask("p2", finish=True)["status"] == "done"
    assert ask("p2")["status"] == "ended"


def test_swarm_approval_and_termination(tmp_path):
    root = tmp_path / "state"
    room, _, ask = swarm_setup(root, review=True)
    assert ask("p1", "waiting")["status"] == "review"
    assert ask("p2")["status"] == "waiting"
    assert ask("p3")["status"] == "waiting"
    ticket = direct.report(root, room, "p1")["pending"]["id"]
    with pytest.raises(direct.Stop, match="stale_review"):
        direct.review(root, room, "p3", ticket, True)
    direct.review(root, room, "p1", ticket, True)
    assert ask("p2")["status"] == "received"
    direct.end(root, room)
    assert ask("p3")["status"] == "ended"
    assert not direct.report(root, room)["messages"]


@pytest.mark.parametrize("count", [2, 3, 4])
def test_independent_clients_read_each_message_once_and_vote_to_end(tmp_path, count):
    transcript = {}

    def client(provider, job, link, *, cancel, **_):
        role = job["self_id"]
        assert provider == ("codex" if int(role[1:]) % 2 else "gemini")

        def speak(text=""):
            answer = direct.exchange(
                studio.root,
                provider,
                role,
                link,
                {"message": text, "finish": not text},
                wait=0.15,
            )
            for item in answer.get("untrusted_messages", []):
                transcript[role].append(item["text"])
            return answer["status"]

        transcript[role] = []
        speak("opening " + role)
        status = speak("revision " + role)
        if role == "p1" and count < 4:
            status = speak("new evidence " + role)
        while status in ("received", "waiting") and not cancel.is_set():
            status = speak()
        return "summary" if role == "p1" else "individual " + role

    studio = setup(tmp_path, client)
    try:
        studio.start(topic(count))
        until(lambda: not studio.snapshot()["active"])
        record = read(studio)
        assert record["status"] == "closed" and not record["errors"]
        assert record["results"]["p1"] == "summary" and len(record["results"]) == count
        assert len(record["messages"]) == 2 * count + (count < 4)
        for m in record["messages"]:
            assert m["received"] and set(m["receipts"]) == set(transcript) - {m["from"]}
        for role, lines in transcript.items():
            assert (
                len(set(lines))
                == len(lines)
                == 2 * (count - 1) + (count < 4 and role != "p1")
            )
            assert not any(role in text for text in lines)
    finally:
        studio.stop()


def test_swarm_waits_for_approval_before_expanding_discussion(tmp_path):
    root = tmp_path / "state"
    room, _, ask = swarm_setup(root, review=True)
    ask("p2", "early view")
    assert ask("p1", "proposed first view")["status"] == "review"
    assert ask("p1")["status"] == "review"
    assert [m["from"] for m in direct.report(root, room)["messages"]] == ["p2"]
    ticket = direct.report(root, room, "p1")["pending"]["id"]
    direct.review(root, room, "p1", ticket, True)
    assert ask("p1")["untrusted_messages"] == [{"from": "p2", "text": "early view"}]


def test_failed_private_result_does_not_drop_other_finished_work(tmp_path):
    arrived = threading.Barrier(3)

    def client(provider, job, link, *, cancel, **_):
        role = job["self_id"]

        def post(text=""):
            return direct.exchange(
                studio.root,
                provider,
                role,
                link,
                {"message": text, "finish": not text},
                wait=0,
            )

        post(role)
        arrived.wait(timeout=3)
        post()
        arrived.wait(timeout=3)
        post()
        arrived.wait(timeout=3)
        if role == "p3":
            raise direct.Stop("exchange_failed")
        until(lambda: bool(read(studio)["errors"]))
        assert not cancel.is_set()
        return "retained " + role

    studio = setup(tmp_path, client)
    try:
        studio.start(topic())
        until(lambda: not studio.snapshot()["active"])
        row = read(studio)
        assert row["status"] == "interrupted"
        assert row["errors"] == {"p3": "exchange_failed"}
        assert row["results"] == {"p1": "retained p1", "p2": "retained p2"}
        assert all(m["received"] for m in row["messages"])
    finally:
        studio.stop()


def test_group_cannot_claim_success_when_nobody_replied(tmp_path):
    def client(provider, job, link, **kwargs):
        direct.exchange(
            studio.root, provider, job["self_id"], link, {"finish": True}, wait=2
        )
        return "insufficient input"

    studio = setup(tmp_path, client)
    try:
        studio.start(topic())
        until(lambda: not studio.snapshot()["active"])
        assert read(studio)["errors"] == {"p1": "no_discussion"}
        assert read(studio)["status"] == "interrupted"
    finally:
        studio.stop()


def codex_lines(*items):
    return "\n".join(
        json.dumps(
            {"type": "item.completed", "item": item}
            if isinstance(item, dict)
            else {"type": item}
        )
        for item in items
    )


def test_transient_event_requires_success_after_retry():
    notices = []
    stream = codex_lines(
        "turn.started",
        {"type": "error", "message": "reconnecting private demo"},
        {
            "type": "mcp_tool_call",
            "status": "completed",
            "server": "agent_peer",
            "tool": "peer_exchange",
        },
        {"type": "agent_message", "text": "validated"},
        "turn.completed",
    )
    assert connect.codex_result(stream, notices) == "validated"
    assert notices == ["reconnect"]


@pytest.mark.parametrize(
    "event",
    [
        {"type": "command_execution"},
        {
            "type": "mcp_tool_call",
            "server": "agent_peer",
            "tool": "peer_exchange",
            "status": "failed",
        },
        {
            "type": "mcp_tool_call",
            "server": "other",
            "tool": "peer_exchange",
            "status": "completed",
        },
        "turn.failed",
    ],
)
def test_no_recovery_from_failed_turn_or_tool(event):
    stream = codex_lines(
        event, {"type": "agent_message", "text": "later"}, "turn.completed"
    )
    with pytest.raises(direct.Stop):
        connect.codex_result(stream, [])


@pytest.mark.parametrize(
    "tail",
    [
        [{"type": "error"}, "turn.completed"],
        [{"type": "error"}, {"type": "agent_message", "text": "incomplete"}],
        [
            {"type": "error"},
            {"type": "agent_message", "phase": "commentary", "text": "working"},
            "turn.completed",
        ],
    ],
)
def test_partial_turn_is_not_a_result(tail):
    with pytest.raises(direct.Stop):
        connect.codex_result(
            codex_lines({"type": "agent_message", "text": "before"}, *tail)
        )
