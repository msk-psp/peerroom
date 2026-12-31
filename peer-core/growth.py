"""Follow self-chosen deadlines on the wall clock or in a bounded, isolated rehearsal."""

import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time

if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import growth_summary
import initiative
import project
from bridge import ROOT, Failed, Profiles, clean, encode, engine, error_code, unique
from workday import digest, locked, millis, now, save, secure

BIN = ROOT / "core/peer_growth"
DAY = 86400000
OFFSET = 32400000
DETAIL = """
시각은 input.local_time(한국 시간)이다. 각자 정한 때에 일한다. 배경 역할은 출발점이며 다른 분야를 시도해도 된다.
practice는 네가 직접 선택한 과제에서 썼던 역량과 활동 일수다. 숙련도가 검증됐다는 뜻은 아니다.
experience는 네가 이전에 질문에 답했거나(received=false) 답을 받아 처리한(received=true) 상대와 당시 네 관심사다.
현재 남은 호출 수(remaining)는 동료와 공유한다. 남은 호출이 2회 미만이면 새 질문을 열지 말고
진행 중인 필수 질문에 답하거나 혼자 할 수 있는 부분을 마무리하라.
"""
PERSONAL = """
지금 실제로 새롭게 기여할 수 있는지 스스로 판단하라. 이전 결과의 빈틈을 다른 방법으로 다루거나 관심사를 바꿔도 된다.
혼자 확인할 수 없는 판단이 남았다면 답을 지어내지 말고 필요한 동료의 검토를 구할 수 있다.
다음 확인은 시각과 진행 속도, 새로 할 일이 생길 가능성을 감안하여 정하라. 대화를 위한 대화, 반복적인 점검은 피하라.
추가 필드 세 가지를 쓴다.
skill은 이번에 실제 적용한 방법이나 역량의 짧은 이름(20자 이내, 기존 방식이면 같은 이름 재사용, 쉬면 빈 문자열)이다.
learned_from은 과거 협업이 이번 일의 선택, 접근 방법, 또는 연락 여부에 실제로 영향을 준 경우만
experience의 peer 중 한 명의 이름이다. effect에는 그 경험으로 이번에 달라진 행동 하나를 80자 이내로 적어라.
그런 경험이 없거나 쉬면 두 값 모두 빈 문자열이다. 새로 보낼 메시지나 단순한 친분은 과거 영향의 증거가 아니다.
"""


def prepare(assignment):
    job = assignment["job"]
    context = {k: assignment[k] for k in ("experience", "practice", "remaining")}
    item = {
        **job,
        **context,
        "local_time": project.date_at(assignment["at"]).isoformat(timespec="minutes"),
    }
    summary = dict(
        reason="self" if job["discovery"] else "message",
        notes=len(job["recall"]),
        clock=assignment["at"],
        scheduled=assignment["scheduled"] if job["discovery"] else None,
    )
    action = initiative.DISCOVER + PERSONAL if job["discovery"] else initiative.RESPOND
    return item, initiative.BASE + DETAIL + action, summary


def parse_answer(raw, assignment):
    if not isinstance(raw, str) or len(raw) > 10000:
        raise Failed("invalid_result")
    fence = re.fullmatch(
        r"\s*\x60{3}(?:json)?\s*(\{.*\})\s*\x60{3}\s*", raw, re.I | re.S
    )
    try:
        obj = json.loads(fence[1] if fence else raw, object_pairs_hook=unique)
    except (ValueError, RecursionError):
        raise Failed("invalid_json") from None
    if not isinstance(obj, dict):
        raise Failed("invalid_fields")
    fields = {k: obj.pop(k, "") for k in ("skill", "learned_from", "effect")}
    for v in fields.values():
        if v != "":
            clean(v)
    return dict(**initiative.parse_answer(encode(obj), assignment["job"]), **fields)


def seed(folder, profiles):
    with locked(folder):
        data = initiative.load(folder)
        initiative.require_current(data, profiles)
        if not data["index"] or initiative.verify(folder)["status"] != "closed":
            raise Failed("unfinished_source")
        people = data["people"]
        if any(p["next_at"] <= 0 for p in people):
            raise Failed("missing_deadlines")
        # Only receipt metadata for the two endpoints. No older message text,
        # raw model output, third-party conversation or previous prompt.
        records = {
            p["name"]: dict(name=p["name"], practice=[], experience={}) for p in people
        }
        for turn in project.cycles(folder, data):
            interests = {p["name"]: p["interest"] for p in turn["output"]["saved"]}
            for answer in turn["output"]["letters"]:
                parent = answer["reply_to"]
                if (
                    not parent
                    or not answer["read_in"]
                    or turn["output"]["letters"][parent - 1]["answered_by"]
                    != answer["id"]
                ):
                    continue
                for a, b in (("author", "to"), ("to", "author")):
                    who, peer = answer[a], answer[b]
                    records[who]["experience"][peer] = dict(
                        peer=peer,
                        cycle=0,
                        answer=answer["id"],
                        received=(a == "to"),
                        focus=interests[who],
                    )
        for record in records.values():
            record["experience"] = list(record["experience"].values())
        return data, dict(people=people, records=list(records.values()))


def make_folder(profiles, source, *, days=0, calls=0):
    if (
        type(days) is not int
        or type(calls) is not int
        or not 0 <= days <= 3
        or not 0 <= calls <= days * 12
        or (days and not calls)
    ):
        raise Failed("invalid_window")
    prior, journal = seed(initiative.location(source), profiles)
    start = prior["clock"]
    if days:
        start = max(start, min(p["next_at"] for p in journal["people"]))
    journal["calendar"] = dict(
        at=start,
        first_day=(start + OFFSET) // DAY if days else 0,
        days=days,
        budget=calls,
        spent=0,
        today=0,
        cycle=0,
    )
    folder = secure(project.RUNS, True) / dt.datetime.now(project.KST).strftime(
        "growth-%Y%m%d-%H%M%S-%f"
    )
    folder.mkdir(mode=0o700)
    state = dict(
        version=5,
        id=folder.name,
        source=source,
        owner=prior["owner"],
        routes=profiles.info,
        setup=initiative.bind(profiles),
        core=hashlib.sha256(BIN.read_bytes()).hexdigest(),
        seed=digest(journal),
        journal=journal,
        checks=0,
        index=0,
        status="new",
        active=None,
    )
    save(folder / "growth.json", encode(state))
    return folder


def location(run_id):
    if not re.fullmatch(r"growth-\d{8}-\d{6}-\d{6}", run_id):
        raise Failed("invalid_id")
    return secure(secure(project.RUNS, True) / run_id, True)


def load(folder):
    state = project.read(folder / "growth.json")
    if (
        state["version"] != 5
        or state["id"] != folder.name
        or state["core"] != hashlib.sha256(BIN.read_bytes()).hexdigest()
    ):
        raise Failed("different_run_or_binary")
    return state


def trial_budget(state, *, start=False):
    # A real-day owner grant is consumed before calling a provider. Changing
    # the rehearsal clock, the source copy or the process cannot replenish it.
    with locked(project.RUNS):
        path = project.RUNS / ".growth-grant.json"
        today = project.date_at(millis()).date().isoformat()
        old = project.read(path) if path.exists() else None
        calendar = state["journal"]["calendar"]
        scope = dict(
            day=today,
            id=state["id"],
            owner=state["owner"],
            seed=state["seed"],
            limit=calendar["budget"],
            days=calendar["days"],
        )
        if start:
            if (
                (old and old["scope"]["day"] >= today)
                or state["index"]
                or not 1 <= scope["limit"] <= 36
            ):
                raise Failed("grant_unavailable")
            save(path, encode(dict(scope=scope, used=0)))
            return
        if not old or old["scope"] != scope or type(old["used"]) is not int:
            raise Failed("wrong_grant")
        reserved = calendar["spent"] + sum(
            x["kind"] == "start" for x in (state["active"] or {}).get("trace", [])
        )
        if old["used"] != reserved or not 0 <= old["used"] < scope["limit"]:
            raise Failed("grant_exhausted")
        old["used"] += 1
        save(path, encode(old))


def check_carry(folder, state):
    if state["active"] is not None:
        raise Failed("interrupted_no_automatic_retry")
    if state["status"] not in ("new", "closed"):
        raise Failed("stopped_no_automatic_retry")
    if state["index"]:
        previous = project.read(folder / f"cycle-{state['index']:06d}.json")["output"]
        if previous["status"] != "closed" or previous["saved"] != state["journal"]:
            raise Failed("carry_mismatch")
    elif digest(state["journal"]) != state["seed"]:
        raise Failed("seed_mismatch")


def step(folder, profiles, *, trial=False, seconds=420):
    with locked(folder):
        data = load(folder)
        check_carry(folder, data)
        initiative.require_current(data, profiles)
        if bool(data["journal"]["calendar"]["days"]) != trial:
            raise Failed("clock_mode_mismatch")
        if trial:
            clock, remaining = 0, 0

            def charge():
                trial_budget(data)
        else:
            remaining, day = project.allowance(None, 0)
            clock = millis()

            def charge():
                project.reserve(day=day)

        packet = dict(
            setup=data["setup"],
            previous=data["journal"],
            now=clock,
            allowance=remaining,
        )
        cycle = dict(input=packet, trace=[], at=now(), pid=os.getpid())

        def persist():
            data["active"] = cycle
            save(folder / "growth.json", encode(data))

        with engine(BIN) as send:
            cycle["blood"] = send.pid
            try:
                frame = project.drive_models(
                    cycle,
                    profiles,
                    send,
                    persist,
                    seconds,
                    current=lambda: initiative.require_current(data, profiles),
                    prepare=prepare,
                    parse=parse_answer,
                    charge=charge,
                )
            except BaseException as exc:
                if cycle["trace"]:
                    cycle["error"] = error_code(exc)
                    persist()
                raise
        data["checks"] += 1
        if frame["calls"]:
            data["index"] += 1
            cycle.update(ended=now(), output=frame, calls=frame["calls"])
            save(folder / f"cycle-{data['index']:06d}.json", encode(cycle))
            data.update(journal=frame["saved"], active=None, status=frame["status"])
        save(folder / "growth.json", encode(data))
        if frame["calls"]:
            save(folder / "transcript.md", report(folder, data))
        c = frame["saved"]["calendar"]
        print(
            encode(
                dict(
                    id=folder.name,
                    cycle=data["index"],
                    time=project.date_at(c["at"]).isoformat(),
                    status=frame["status"],
                    calls=frame["calls"],
                    total=c["spent"],
                    next_at=project.date_at(frame["next_at"]).isoformat(),
                )
            ),
            flush=True,
        )
        return frame


def rehearse(folder, profiles):
    data = load(folder)
    check_carry(folder, data)
    initiative.require_current(data, profiles)
    if not data["journal"]["calendar"]["days"]:
        raise Failed("clock_mode_mismatch")
    trial_budget(data, start=True)
    while True:
        frame = step(folder, profiles, trial=True)
        c = frame["saved"]["calendar"]
        if (
            frame["status"] != "closed"
            or not frame["calls"]
            or c["spent"] >= c["budget"]
            or (frame["next_at"] + OFFSET) // DAY >= c["first_day"] + c["days"]
        ):
            return frame


def day_key(at):
    return project.date_at(at).date().isoformat()


def verify(folder):
    data = load(folder)
    if data["active"] is not None:
        raise Failed("interrupted_no_automatic_retry")
    prior = data["seed"]
    total = messages = read = questions = answered = choices = rests = late = (
        citations
    ) = repeat = 0
    by_day = {}
    status = "new"
    for i, turn in enumerate(project.cycles(folder, data), 1):
        packet = turn["input"]
        if (
            set(packet) != {"previous", "now", "allowance", "setup"}
            or digest(packet["previous"]) != prior
            or packet["setup"] != data["setup"]
            or status not in ("new", "closed")
        ):
            raise Failed("carry_mismatch")
        saved, count = project.replay_cycle(
            turn, BIN, describe=lambda assignment: prepare(assignment)[2]
        )
        frame = turn["output"]
        c = saved["calendar"]
        total += count
        if (
            c["cycle"] != i
            or count != turn["calls"]
            or frame["calls"] != count
            or c["spent"] != total
        ):
            raise Failed("calendar_mismatch")
        for event in turn["trace"]:
            if event["kind"] == "start":
                key = day_key(event["clock"])
                by_day[key] = by_day.get(key, 0) + 1
                if by_day[key] > 12:
                    raise Failed("daily_limit")
                if event["reason"] == "self":
                    choices += 1
                    if event["seen"] or event["clock"] < event["scheduled"]:
                        raise Failed("invalid_self_wake")
                    late += int(event["clock"] > event["scheduled"])
            else:
                for idea in event["value"]["ideas"]:
                    rests += int(not idea["task"])
        for m in frame["letters"]:
            messages += 1
            read += int(m["read_in"] > 0)
            questions += int(m["needs_reply"])
            answered += int(m["answered_by"] > 0)
        for influence in frame["influences"]:
            citations += 1
            repeat += int(influence["contacted"])
        prior = digest(saved)
        status = frame["status"]
    if (
        prior != digest(data["journal"])
        or status != data["status"]
        or data["checks"] < data["index"]
    ):
        raise Failed("snapshot_mismatch")
    return dict(
        status=status,
        cycles=data["index"],
        calls=total,
        by_day=by_day,
        self_checks=choices,
        rests=rests,
        delayed=late,
        messages=messages,
        read=read,
        questions=questions,
        answered=answered,
        cited_experience=citations,
        recontacted=repeat,
        replay="matched",
    )


def when(at):
    return project.date_at(at).strftime("%Y-%m-%d %H:%M:%S")


def report(folder, data):
    calendar = data["journal"]["calendar"]
    simulated = bool(calendar["days"])
    turns = list(project.cycles(folder, data))
    rows = [
        "# Peer Core · 관심사와 협업 기록",
        "",
        "한국 시간 기준 시험 시각이다. 모델을 호출한 실제 시각은 각 회차에 따로 적었다."
        if simulated
        else "한국 시간 기준 실제 일정이다.",
        "방법 이름과 과거 경험의 영향은 각자 설명한 내용이다. 반복 횟수는 직접 선택한 과제로만 계산한다.",
        "이전 경험에서 0회는 가져온 기록을, 그 뒤의 번호는 이 실행의 회차를 가리킨다.",
        "",
        f"진행한 회차 {data['index']}개 · 모델 호출 {calendar['spent']}회 · {data['status']}",
        "",
        *growth_summary.overview(turns),
    ]
    for i, turn in enumerate(turns, 1):
        frame = turn["output"]
        starts = {e["ticket"]: e for e in turn["trace"] if e["kind"] == "start"}
        ends = {
            e["value"]["result"]["ticket"]: e
            for e in turn["trace"]
            if e["kind"] == "finish"
        }
        prior = {p["name"]: p for p in turn["input"]["previous"]["people"]}
        rows += [
            f"## {i}회 · {when(starts[1]['clock'])} · {frame['status']}",
            "",
            f"실제 실행 {turn['at']} ~ {turn['ended']} · 모델 {frame['calls']}회",
            "",
        ]
        for ticket, item in starts.items():
            value = ends[ticket]["value"]
            if not value["ideas"]:
                continue
            idea = value["ideas"][0]
            name = item["name"]
            rows += [
                f"### {name} · 희망 {when(item['scheduled'])} · 활동 {when(item['clock'])}",
                "",
                initiative.block(
                    (idea["task"] or "휴식")
                    + " | "
                    + (value["skill"] or "기록한 방법 없음")
                ),
                "",
                initiative.block(prior[name]["interest"] + " → " + idea["interest"]),
                "",
                initiative.block(idea["reason"]),
                "",
                initiative.block(value["result"]["work"]),
                "",
            ]
        for use in frame["influences"]:
            e = use["prior"]
            kind = "받은 답" if e["received"] else "보낸 답"
            actual = (
                "같은 동료에게 새로 연락함"
                if use["contacted"]
                else "해당 동료에게 새 연락 없음"
            )
            rows += [
                f"**{use['name']}의 과거 협업 경험** · {e['cycle']}회 {e['answer']}번 · {e['peer']} · {kind} · {actual}",
                "",
                initiative.block(use["effect"]),
                "",
            ]
        rows += ["### 발언 원문", ""]
        if not frame["letters"]:
            rows += ["연락 없이 마쳤다.", ""]
        for m in frame["letters"]:
            stamp = when(starts[m["sent_in"]]["clock"])
            parent = f"{m['reply_to']}번에 답글" if m["reply_to"] else "먼저 연락"
            read = (
                f"{when(starts[m['read_in']]['clock'])}에 처리"
                if m["read_in"]
                else "미처리"
            )
            rows += [
                f"**{m['id']}. {m['author']} → {m['to']}** · {stamp} · {parent} · {read}",
                "",
                initiative.block(m["text"]),
                "",
            ]
        for p in frame["saved"]["people"]:
            if p["work"] != prior[p["name"]]["work"] and any(
                e["name"] == p["name"] and e["reason"] == "message"
                for e in starts.values()
            ):
                rows += [
                    f"**{p['name']}의 수신 후 결과**",
                    "",
                    initiative.block(p["work"]),
                    "",
                ]
    rows += ["## 마지막 상태", ""]
    for p, r in zip(data["journal"]["people"], data["journal"]["records"], strict=True):
        rows += [
            f"### {p['name']} · 다음 희망 시각 {when(p['next_at'])}",
            "",
            initiative.block(p["interest"]),
            "",
        ]
        for skill in r["practice"]:
            rows += [
                initiative.block(
                    f"{skill['skill']} · {skill['sessions']}회 · {skill['days']}일"
                ),
                "",
            ]
    if data["active"]:
        rows += [
            "진행 중이거나 중단된 호출이 있다. 이 문서는 완료된 회차까지 표시한다.",
            "",
        ]
    return "\n".join(rows)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    live = commands.add_parser(
        "new", help="bind existing interests and deadlines to wall time"
    )
    live.add_argument("--from-self", required=True)
    demo = commands.add_parser(
        "simulate", help="one owner-approved accelerated run using real models"
    )
    demo.add_argument("--from-self", required=True)
    demo.add_argument("--days", type=int, choices=range(1, 4), required=True)
    demo.add_argument("--calls", type=int, required=True)
    for name in ("tick", "watch", "show", "verify"):
        commands.add_parser(name).add_argument("id")
    args = parser.parse_args()
    if args.action == "new":
        print(make_folder(Profiles(), args.from_self))
        return 0
    if args.action == "simulate":
        profiles = Profiles()
        folder = make_folder(profiles, args.from_self, days=args.days, calls=args.calls)
        print(folder, flush=True)
        result = rehearse(folder, profiles)
        print(encode(verify(folder)))
        return int(result["status"] != "closed")
    folder = location(args.id)
    if args.action == "show":
        print(report(folder, load(folder)))
        return 0
    if args.action == "verify":
        print(encode(verify(folder)))
        return 0
    profiles = Profiles()
    while True:
        frame = step(folder, profiles)
        if frame["status"] != "closed":
            return 1
        if args.action != "watch":
            return 0
        time.sleep(max(1, (frame["next_at"] - millis()) / 1000))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (Exception, KeyboardInterrupt) as exc:
        sys.exit("stopped: " + error_code(exc))
