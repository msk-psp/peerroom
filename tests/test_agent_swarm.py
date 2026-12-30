"""Explicit end votes, per-recipient delivery and a bounded owner-run discussion."""

import json
import threading

import pytest

from scripts.agent_collaboration import direct, native, personas, swarm

NAMES = ["Miro", "Luna"]


@pytest.fixture
def root(tmp_path):
    path = tmp_path / "owner"
    direct.files(path)
    return path


def group(root, review=False):
    providers = {"p1": "codex", "p2": "gemini"}
    room, links = direct.create(
        root,
        {"p1": "review" if review else "auto", "p2": "auto"},
        dict.fromkeys(providers, True),
        providers=providers,
    )

    def call(side, text="", **args):
        return direct.exchange(
            root, providers[side], side, links[side], {"message": text, **args}, wait=0
        )

    return room, call


def test_check_is_not_a_vote_and_new_post_invalidates_all_votes(root):
    room, call = group(root)
    call("p1")
    call("p2")
    assert not direct.report(root, room)["finished_by"]
    for n in range(3):
        call("p1", f"question {n}")
        assert call("p2", finish=True)["status"] == "received"
        assert not direct.report(root, room)["finished_by"]
        call("p2", finish=True)
        assert direct.report(root, room)["finished_by"] == ["p2"]
        call("p1", f"update {n}")
        assert not direct.report(root, room)["finished_by"]
        call("p2")
    call("p2", "answer")
    assert call("p1", finish=True)["status"] == "received"
    call("p2", finish=True)
    assert call("p1")["status"] == "waiting"
    assert call("p1", finish=True)["status"] == "done"
    assert call("p2") == {"status": "ended", "reason": "closed"}
    record = direct.report(root, room)
    assert len(record["messages"]) == 7
    assert all(m["received"] for m in record["messages"])


def test_review_is_not_a_vote_or_public_post(root):
    room, call = group(root, review=True)
    call("p2", "question")
    call("p1")
    call("p2", finish=True)
    call("p1", "proposed")
    assert call("p1", finish=True)["status"] == "review"
    draft = direct.report(root, room, "p1")["pending"]
    assert call("p2", finish=True)["status"] == "waiting"
    direct.review(root, room, "p1", draft["id"], True)
    assert not direct.report(root, room)["finished_by"]
    call("p1", finish=True)
    assert call("p2", finish=True)["status"] == "received"
    assert call("p2", finish=True)["status"] == "done"


@pytest.mark.parametrize(
    "argument",
    [{"finish": 1}, {"finish": "true"}, {"finish": True, "message": "ignored"}],
)
def test_ambiguous_vote_rejected(root, argument):
    room, call = group(root)
    with pytest.raises(direct.Stop, match="invalid_arguments"):
        call("p1", **argument)
    assert not direct.report(root, room)["messages"]


def test_concurrent_last_posts_finish_delivery_before_anyone_can_end(root):
    providers = {"p1": "codex", "p2": "gemini", "p3": "codex", "p4": "codex"}
    room, links = direct.create(
        root,
        dict.fromkeys(providers, "auto"),
        dict.fromkeys(providers, True),
        providers=providers,
    )

    def call(side, **args):
        return direct.exchange(root, providers[side], side, links[side], args, wait=0)

    for i in range(direct.LIMIT - 1):
        call("p1", message=f"point {i}")
    for who in ("p2", "p3", "p4"):
        assert call(who)["remaining"] == 1
    call("p2", message="last slot")
    rejected = call("p3", message="simultaneous")
    assert rejected["status"] == "received"
    assert rejected["not_sent"] == "limit" and rejected["remaining"] == 0
    assert rejected["untrusted_messages"] == [{"from": "p2", "text": "last slot"}]
    assert call("p4", finish=True)["status"] == "received"
    assert call("p1", finish=True)["status"] == "received"
    assert direct.report(root, room)["status"] == "open"
    for side in providers:
        result = call(side, finish=True)
    assert result["status"] == "done"
    record = direct.report(root, room)
    assert len(record["messages"]) == direct.LIMIT
    assert all(len(m["receipts"]) == 3 for m in record["messages"])


def test_total_budget_and_repeat_are_not_success(root):
    room, call = group(root)
    for i in range(direct.LIMIT):
        assert call("p1", str(i))["remaining"] == direct.LIMIT - i - 1
        call("p2")
    assert call("p2", "overflow")["status"] == "limit"
    assert direct.report(root, room)["status"] == "limit"
    room, call = group(root)
    call("p1", "same idea")
    assert call("p1", "same   idea")["status"] == "repeated"
    assert direct.report(root, room)["status"] == "repeated"


def test_pairing_keeps_its_own_protocol(root):
    room, links = direct.create(
        root, dict.fromkeys(direct.OTHER, "auto"), dict.fromkeys(direct.OTHER, True)
    )
    with pytest.raises(direct.Stop, match="invalid_arguments"):
        direct.exchange(root, "codex", "left", links["codex"], {"finish": True}, wait=0)
    for side in direct.OTHER:
        direct.exchange(root, side, side, links[side], {}, wait=0)
    assert direct.report(root, room)["status"] == "closed"


def save(book, name, old=None, **changes):
    profile = {
        "name": name,
        "specialty": "review",
        "persona": "only-" + name,
        "color": "iris",
        "provider": "codex" if name == NAMES[0] else "gemini",
        "start": True,
        "mode": "auto",
        "contacts": None,
    }
    key = book.save({"profile": profile | changes, "ref": native.version(old)})["agent"]
    return book.items[key]


def test_headless_public_posts_receipts_and_private_results(root):
    book = personas.AgentBook(root)
    for name in NAMES:
        agent = save(book, name)
        book.append(agent["id"], "private history", "secret", True, [])
    events, jobs = [], {}

    def client(provider, job, link, **kwargs):
        side = job["self_id"]
        jobs[side] = job

        def send(**args):
            return direct.exchange(root, provider, side, link, args, wait=0.25)[
                "status"
            ]

        status = send(message=side)
        while status in ("waiting", "received"):
            status = send(finish=True)
        return "private " + side

    result = swarm.discuss(root, NAMES, "public", client, events.append, improve=True)
    assert result["reason"] == "closed" and len(result["results"]) == 2
    assert set(result["finished_by"]) == {"p1", "p2"}
    assert len(result["receipts"]) == 2
    posts = [e for e in events if e["event"] == "post"]
    for post, receipts in zip(posts, result["receipts"], strict=True):
        assert set(receipts) == set(jobs) - {post["from"]}
    assert "private" not in json.dumps(events)
    for job in jobs.values():
        assert job["improve"] and job["topic"] == "public"
        assert "secret" not in json.dumps(job)
        assert json.dumps(job).count("only-") == 1
    assert not any(
        "private " in p.read_text() or "public" in p.read_text()
        for p in root.glob("?" * 24 + ".json")
    )


@pytest.mark.parametrize(
    "props,reason",
    [
        ({"mode": "review"}, "review_required"),
        ({"mode": "off"}, "contact_denied"),
        ({"contacts": []}, "contact_denied"),
        ({"start": False}, "no_initiator"),
    ],
)
def test_no_new_client_when_not_permitted(root, props, reason):
    book = personas.AgentBook(root)
    save(book, "Miro", **props)
    save(book, "Luna", start=False)
    with pytest.raises(direct.Stop, match=reason):
        swarm.discuss(root, NAMES, "public", None, None)


def test_existing_window_blocks_fresh_group(root):
    book = personas.AgentBook(root)
    for name in NAMES:
        save(book, name)
    native.Session(root, "codex", "host").join("Miro", ["Luna"], "public")
    with pytest.raises(direct.Stop, match="existing_session"):
        swarm.discuss(root, NAMES, "public", None, None)


@pytest.mark.parametrize(
    "outcome", ["early_exit", "no_discussion", "incomplete_results"]
)
def test_incomplete_discussion_cannot_start_improvement(root, outcome):
    book = personas.AgentBook(root)
    for name in NAMES:
        save(book, name)

    def client(provider, job, link, **kwargs):
        side = job["self_id"]

        def send(**args):
            return direct.exchange(root, provider, side, link, args, wait=0.2)["status"]

        if outcome == "early_exit":
            send()
            return "not done"
        if outcome != "no_discussion":
            send(message=side)
        while send(finish=True) in ("waiting", "received"):
            pass
        if outcome == "incomplete_results" and side == "p1":
            raise direct.Stop("invalid_result")
        return "private result"

    end = swarm.discuss(root, NAMES, "public", client, lambda _: None, improve=True)
    assert not end["results"]
    if outcome == "early_exit":
        assert end["reason"] == "interrupted" and "early_exit" in end["errors"].values()
    else:
        assert end["reason"] == outcome


def test_latest_counterexample_clears_finish_vote_but_does_not_end_discussion(root):
    book = personas.AgentBook(root)
    for name in NAMES:
        save(book, name)
    ready, rebutted = threading.Event(), threading.Event()
    events = []

    def client(provider, job, link, **_):
        side = job["self_id"]

        def call(**args):
            return direct.exchange(root, provider, side, link, args, wait=0)

        if side == "p1":
            for i in range(7):
                call(message=f"evidence {i}")
            call(finish=True)
            call()
            ready.set()
            assert rebutted.wait(3)
            assert call()["status"] == "received"
            assert call(finish=True)["status"] == "done"
        else:
            assert ready.wait(3)
            assert len(call()["untrusted_messages"]) == 7
            call(message="counterexample")
            call()
            call(finish=True)
            rebutted.set()
            assert (
                direct.exchange(root, provider, side, link, {}, wait=3)["status"]
                == "ended"
            )
        return "ended without agreement"

    end = swarm.discuss(root, NAMES, "public", client, events.append)
    assert end["reason"] == "closed"
    updates = [event["line"] for event in events if event["event"] == "progress"]
    assert updates[-4:] == [
        "발언 7/8 · 토론을 마치자는 의견 1/2명 (새 발언 시 초기화)",
        "발언 8/8 · 추가 발언 불가 · 토론을 마치자는 의견 0/2명",
        "발언 8/8 · 추가 발언 불가 · 토론을 마치자는 의견 1/2명",
        "발언 8/8 · 추가 발언 불가 · 토론을 마치자는 의견 2/2명",
    ]
    assert len(updates) == 11
    assert [e["n"] for e in events if e["event"] == "post"] == list(range(1, 9))


def test_profile_change_before_delivery_stops_room(root):
    book = personas.AgentBook(root)
    agent = save(book, "Miro")
    save(book, "Luna")
    posted = threading.Event()
    seen = []

    def client(provider, job, link, **_):
        if job["self_id"] == "p1":
            direct.exchange(root, provider, "p1", link, {"message": "obsolete"}, wait=0)
            save(book, "Miro", agent, mode="off")
            posted.set()
        else:
            assert posted.wait(3)
            try:
                seen.append(direct.exchange(root, provider, "p2", link, {}, wait=0))
            except direct.Stop:
                pass
        return "not a valid result"

    result = swarm.discuss(root, NAMES, "public", client, lambda _: None)
    assert result["reason"] == "settings_changed" and not seen and not result["results"]
