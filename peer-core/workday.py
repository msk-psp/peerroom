"""A private journal and model transport for the Blood workday entry point."""

import argparse
import contextlib
import copy
import datetime as dt
import fcntl
import hashlib
import json
import os
from pathlib import Path
import queue
import re
import stat
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor

if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from bridge import (
    ROOT,
    TASKS,
    Failed,
    Profiles,
    clean,
    decision,
    encode,
    engine,
    error_code,
    now,
    unique,
    INSTRUCTIONS,
)

DAY = ROOT / "core/peer_day"
SETTLE = ROOT / "core/peer_settle"
RUNS = ROOT / "runs"
TOPIC = "가상의 Peer 승인 알림에서 사용자가 ‘10분 뒤 다시 알림’을 선택할 수 있다. 오래된 알림으로 잘못 승인하는 일을 막고 싶다."
ROLES = {
    "미로": "제품의 승인 기준과 사용자가 기대할 동작을 정한다.",
    "루나": "좁은 목록에서 문구 한 줄(12자 이내)과 동작 하나로 상태를 전달한다.",
    "테오": "타이머와 승인 상태가 엇갈릴 때의 구현 방식과 검증 사례를 만든다.",
}
# These are independent inputs, never messages or model completions.
EXAMPLE = [
    [
        0,
        "미로",
        "task",
        "다른 기기에서 이미 승인한 건에 대해 미뤄 둔 알림이 남아 있다. 제품 원칙을 정하고 그 이유를 기억한다.",
    ],
    [
        4,
        "루나",
        "task",
        "알림을 미뤘어도 사용자가 직접 찾아볼 수 있는 승인 대기 목록의 문구와 동작을 고른다. 정한 문구를 기억한다.",
    ],
    [
        9,
        "테오",
        "task",
        "현재 타이머에는 요청 ID만 있다. 같은 알림의 콜백이 두 번 오더라도 한 번만 울릴 수 있게 설계하고 검증 기준을 기억한다.",
    ],
    [
        65,
        "테오",
        "failure",
        "가상 검증 실패. 알림을 미루고 7분 후 같은 요청 ID의 승인 범위가 바뀌자 예전 예약이 새 권한에 대해 울렸다. 기존 설계를 고쳐라. 변경된 요청을 즉시 알릴지 계속 미룰지 제품 정책은 추측하지 않는다.",
    ],
    [
        68,
        "미로",
        "update",
        "신규 조건. 같은 요청 ID의 승인 범위가 변경될 수 있다. 먼저 정한 원칙을 바탕으로 기존 예약을 어떻게 처리하고 사용자가 다시 판단할 시점을 언제로 할지 정한다.",
    ],
    [
        71,
        "루나",
        "update",
        "사용자가 목록을 보는 사이 승인 범위가 변경될 수 있다. 기존 문구와 동작을 재검토한다. 변경을 판별할 방법이나 다시 알려야 할 시점은 임의로 가정하지 않는다.",
    ],
]
PROMPT = (
    INSTRUCTIONS
    + """
이번 호출의 구체적인 일은 input.assignment다. reason이 mail이면 새로 온 메시지를 우선 처리한다.
memory는 이 업무 공간에서 네가 과거에 남긴 개인 기억이다. 앞서 내린 결정을 살펴보고 필요한 부분만 고쳐라.
앞 JSON의 work, done, mail에 memory와 after_s 두 필드를 추가해 총 다섯 필드를 출력한다.
memory는 다음 업무에도 쓸 결정이나 기준 한 줄(한국어 90자 이내, 추가할 내용이 없으면 빈 문자열)이다.
업무 카드, 타인의 메시지, 개인 정보나 추론 과정은 기억에 적지 마라. 기억 문장을 그대로 동료에게 보내지 마라.
after_s는 혼자 할 후속 작업이 있을 때만 다시 볼 초 수(정수 1~86400)다. 이 경우 done=false로 한다.
답변을 기다리거나 본인 일이 끝났으면 done=true, after_s=0이다. 질문이나 새 업무가 오면 자동으로 깨어난다.
기존에 해결된 문제를 다시 묻지 말고 실제 결정에 필요한 경우에만 질문한다. 한도가 있으므로 부수적인 문제는 확장하지 마라.
"""
)


def millis():
    return time.time_ns() // 1_000_000


def digest(data):
    return hashlib.sha256(
        json.dumps(
            data, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
    ).hexdigest()


def identity(profiles):
    # Pin the exact enrollment, grants, revision and provider settings, not just aliases.
    return digest([profiles.group, profiles.routes])


def events(items, start, serial=0):
    if not isinstance(items, list) or not items or len(items) + serial > 12:
        raise Failed("invalid_events")
    out = []
    for index, row in enumerate(items, serial + 1):
        if not isinstance(row, list) or len(row) != 4:
            raise Failed("invalid_event")
        delay, name, kind, text = row
        if (
            type(delay) is not int
            or not 0 <= delay <= 604800
            or name not in tuple(ROLES)
            or kind not in ("task", "failure", "update")
        ):
            raise Failed("invalid_event")
        clean(text)
        out.append(
            dict(id=index, at=start + 1000 * delay, name=name, kind=kind, text=text)
        )
    return out


def new_plan(profiles, items, notebooks=None):
    setup = copy.deepcopy(profiles.setup)
    setup["topic"] = TOPIC
    for member in setup["members"]:
        member["task"] = ROLES[member["name"]]
    at = millis()
    return dict(
        setup=setup,
        now=at,
        events=events(items, at),
        notebooks=notebooks or [dict(name=n, notes=[]) for n in ROLES],
    )


def submission(raw, ticket):
    if not isinstance(raw, str) or len(raw) > 10000:
        raise Failed("invalid_result")
    fenced = re.fullmatch(
        r"\s*\x60{3}(?:json)?\s*(\{.*\})\s*\x60{3}\s*", raw, re.I | re.S
    )
    obj = json.loads(fenced[1] if fenced else raw, object_pairs_hook=unique)
    if not isinstance(obj, dict):
        raise Failed("invalid_result")
    memory = obj.pop("memory", "")
    after = obj.pop("after_s", 0)
    if memory != "":
        clean(memory)
    if type(after) is not int or after < 0 or after > 86400:
        raise Failed("invalid_revisit")
    result = decision(encode(obj), ticket)
    if result["done"] and after or not result["done"] and not after:
        raise Failed("inconsistent_revisit")
    return dict(result=result, memory=memory, after_s=after)


def model_input(assignment):
    return {
        **assignment["job"],
        **{k: assignment[k] for k in ("memory", "reason", "assignment")},
    }


def secure(path, directory=False):
    st = path.lstat()
    check = stat.S_ISDIR if directory else stat.S_ISREG
    if not check(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise Failed("unsafe_local_state")
    return path


def folder_for(run_id):
    if not re.fullmatch(r"day-\d{8}-\d{6}-\d{6}", run_id):
        raise Failed("invalid_run_id")
    return secure(secure(RUNS, True) / run_id, True)


@contextlib.contextmanager
def locked(folder):
    fd = os.open(secure(folder, True), os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Failed("already_running") from None
        yield
    finally:
        os.close(fd)


def save(path, content):
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf8", dir=path.parent, delete=False
        ) as f:
            tmp = Path(f.name)
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        fd = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        if tmp:
            tmp.unlink(missing_ok=True)


def load(folder):
    path = secure(folder / "journal.json")
    if path.stat().st_size > 4_000_000:
        raise Failed("oversized_journal")
    data = json.loads(path.read_text(encoding="utf8"), object_pairs_hook=unique)
    if (
        data["version"] != 2
        or data["id"] != folder.name
        or data["core"] != hashlib.sha256(DAY.read_bytes()).hexdigest()
    ):
        raise Failed("incompatible_journal")
    return data


def create(profiles, items, previous=None):
    profiles.verify()
    notes = None
    if previous:
        past = load(folder_for(previous))
        check_owner(past, profiles)
        with runtime(past) as send:
            frame, _ = restore(past, send)
        if frame["status"] != "closed":
            raise Failed("previous_not_closed")
        notes = [dict(name=a["name"], notes=a["notes"]) for a in frame["agendas"]]
    RUNS.mkdir(exist_ok=True, mode=0o700)
    folder = secure(RUNS, True) / dt.datetime.now().strftime("day-%Y%m%d-%H%M%S-%f")
    folder.mkdir(mode=0o700)
    data = dict(
        version=2,
        id=folder.name,
        core=hashlib.sha256(DAY.read_bytes()).hexdigest(),
        owner=identity(profiles),
        profiles=profiles.info,
        plan=new_plan(profiles, items, notes),
        previous=previous,
        log=[],
        processes=[],
        status="created",
    )
    save(folder / "journal.json", encode(data))
    return folder


def check_owner(data, profiles):
    profiles.verify()
    if identity(profiles) != data["owner"] or data["profiles"] != profiles.info:
        raise Failed("profile_changed")


def restore(data, send):
    """Rehydrate exclusively through Blood. Do not launch a client during replay."""
    frame = send(data["plan"])
    active = {j["job"]["ticket"]: j for j in frame["jobs"]}
    issued = set()
    for entry in data["log"]:
        if entry["op"] == "start":
            ticket = entry["ticket"]
            if (
                ticket not in active
                or ticket in issued
                or digest(active[ticket]) != entry["input"]
            ):
                raise Failed("dispatch_mismatch")
            issued.add(ticket)
            continue
        if entry["op"] != "signal":
            raise Failed("invalid_journal")
        signal = entry["signal"]
        if signal["kind"] == "finish":
            ticket = signal["submissions"][0]["result"]["ticket"]
            if ticket not in issued:
                raise Failed("unexpected_result")
            issued.remove(ticket)
            del active[ticket]
        frame = send(signal)
        if digest(frame) != entry["output"]:
            raise Failed("replay_mismatch")
        active.update({j["job"]["ticket"]: j for j in frame["jobs"]})
    if data.get("frame") is not None and frame != data["frame"]:
        raise Failed("checkpoint_mismatch")
    return frame, {k: v for k, v in active.items() if k not in issued}


def runtime(data, extend=False):
    if not extend and "settle_core" not in data:
        return engine(DAY)
    fingerprint = hashlib.sha256(SETTLE.read_bytes()).hexdigest()
    if "settle_core" in data and data["settle_core"] != fingerprint:
        raise Failed("different_settlement_binary")
    return engine(SETTLE, hold_limit=True)


def run(
    folder,
    profiles,
    *,
    checkpoint=False,
    extra=None,
    seconds=420,
    listen=False,
    extend=False,
):
    with locked(folder), contextlib.ExitStack() as stack:
        data = load(folder)
        if (extend or "settle_core" in data) and (extra is not None or listen):
            raise Failed("no_new_work")
        check_owner(data, profiles)
        if extend:
            if data["status"] != "limit" or "settle_core" in data:
                raise Failed("extension_denied")
            before = inspect_day(folder)
            if (
                before["status"] != "limit"
                or before["calls"] != 12
                or before["pending"]
                or not any(not m["read_in"] for m in before["letters"])
            ):
                raise Failed("extension_denied")
        send = stack.enter_context(runtime(data, extend))
        frame, unissued = restore(data, send)
        if not extend and frame["status"] not in ("waiting", "running"):
            raise Failed("session_ended")
        inflight = {d["ticket"] for d in frame["desks"] if d["ticket"]}
        if inflight - set(unissued):
            raise Failed("interrupted_call_no_automatic_retry")
        process = dict(
            host=os.getpid(),
            blood=send.pid,
            at=now(),
            restored_calls=frame["calls"] - len(unissued),
            notes=[len(a["notes"]) for a in frame["agendas"]],
            pending=[e["id"] for e in frame["pending"]],
        )
        data["processes"].append(process)
        print(encode(process), flush=True)
        data["status"] = "running"
        stop = threading.Event()
        inbox = queue.Queue()
        deadline = time.monotonic() + seconds
        running = {}
        log = data["log"]

        def persist():
            data["frame"] = frame
            save(folder / "journal.json", encode(data))

        def submit(kind, submitted=None, updates=None):
            nonlocal frame
            check_owner(data, profiles)
            moment = max(millis(), log_time(data))
            signal = dict(
                kind=kind,
                now=moment,
                submissions=[] if submitted is None else [submitted],
                events=[],
            )
            if updates is not None:
                count = len(data["plan"]["events"]) + sum(
                    len(x["signal"]["events"]) for x in log if x["op"] == "signal"
                )
                signal["events"] = events(updates, moment, count)
            before = len(frame["letters"])
            start = time.perf_counter_ns()
            frame = send(signal)
            elapsed = time.perf_counter_ns() - start
            if kind == "extend":
                data["settle_core"] = hashlib.sha256(SETTLE.read_bytes()).hexdigest()
            log.append(
                dict(
                    op="signal",
                    at=now(),
                    signal=signal,
                    output=digest(frame),
                    elapsed_ns=elapsed,
                )
            )
            unissued.update({j["job"]["ticket"]: j for j in frame["jobs"]})
            persist()
            for letter in frame["letters"][before:]:
                print(encode(letter), flush=True)

        def read_events():
            # A daemon blocked on sys.stdin's buffered reader can abort CPython
            # at shutdown. Use the fd directly and never wait for the next line.
            buf = b""
            while not stop.is_set():
                chunk = os.read(sys.stdin.fileno(), 4096)
                if not chunk:
                    if buf.strip():
                        inbox.put(("event", buf))
                    return
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    if line.strip():
                        inbox.put(("event", line))
                if len(buf) > 32768:
                    inbox.put(("oversized", None))
                    return

        def start_jobs():
            for ticket in list(unissued):
                assignment = unissued.pop(ticket)
                job = model_input(assignment)
                check_owner(data, profiles)
                entry = dict(
                    op="start",
                    at=now(),
                    ticket=ticket,
                    name=job["name"],
                    event_id=assignment["event_id"],
                    reason=assignment["reason"],
                    notes=len(job["memory"]),
                    seen=[m["id"] for m in job["history"]],
                    input=digest(assignment),
                    process=len(data["processes"]),
                )
                log.append(entry)
                persist()  # Reserve before any possibly billable invocation.
                print(
                    encode({k: v for k, v in entry.items() if k != "input"}), flush=True
                )
                future = pool.submit(profiles.run, job, stop, instructions=PROMPT)
                running[future] = ticket
                future.add_done_callback(lambda f: inbox.put(("result", f)))

        with ThreadPoolExecutor(max_workers=len(TASKS)) as pool:
            try:
                if extend:
                    submit("extend")
                else:
                    persist()
                if listen:
                    threading.Thread(target=read_events, daemon=True).start()
                if extra is not None:
                    submit("append", updates=extra)
                if frame["next_at"] and frame["next_at"] <= millis():
                    submit("time")
                while frame["status"] in ("waiting", "running"):
                    start_jobs()
                    due = frame["next_at"]
                    idle = not running
                    if idle and not due:
                        raise Failed("stalled")
                    delay = max(0, (due - millis()) / 1000) if due else None
                    remaining = deadline - time.monotonic()
                    if idle and (
                        (checkpoint and all(d["calls"] > 0 for d in frame["desks"]))
                        or (not listen and delay >= remaining)
                    ):
                        break
                    if remaining <= 0:
                        raise Failed("deadline")
                    timeout = remaining if delay is None else min(remaining, delay)
                    try:
                        kind, payload = inbox.get(timeout=timeout)
                    except queue.Empty:
                        if due and millis() >= due:
                            submit("time")
                        elif idle:
                            break
                        else:
                            raise Failed("deadline") from None
                        continue
                    if kind == "oversized":
                        raise Failed("oversized_event")
                    if kind == "event":
                        submit(
                            "append",
                            updates=json.loads(payload, object_pairs_hook=unique),
                        )
                    else:
                        ticket = running.pop(payload)
                        result = submission(payload.result(), ticket)
                        submit("finish", submitted=result)
                data["status"] = frame["status"]
            except BaseException as exc:
                data["status"] = "interrupted"
                process["error"] = error_code(exc)
                raise
            finally:
                stop.set()
                process["ended"] = now()
                persist()
        return inspect_day(folder, write=True)


def log_time(data):
    for entry in reversed(data["log"]):
        if entry["op"] == "signal":
            return entry["signal"]["now"]
    return data["plan"]["now"]


def inspect_day(folder, write=False):
    data = load(folder)
    with runtime(data) as send:
        frame, _ = restore(data, send)
    if data["status"] == "interrupted":
        frame["status"] = "interrupted"
    if write:
        save(folder / "transcript.md", transcript(data, frame))
    return frame


def transcript(data, frame):
    started = {e["ticket"]: e for e in data["log"] if e["op"] == "start"}
    ended = {
        e["signal"]["submissions"][0]["result"]["ticket"]: e
        for e in data["log"]
        if e["op"] == "signal" and e["signal"]["kind"] == "finish"
    }

    def quote(text):
        return "\n".join("    " + line for line in text.split("\n"))

    lines = [
        "# Peer Core · 업무 기록",
        "",
        f"상태 {data['status']} · 모델 호출 {frame['calls']}/{18 if 'settle_core' in data else 12}회 · 메시지 {len(frame['letters'])}건",
        "",
        quote(data["plan"]["setup"]["topic"]),
        "",
        "## 프로세스 시작과 복구",
        "",
    ]
    for i, p in enumerate(data["processes"], 1):
        lines += [
            f"- {i}차 · {p['at']} · 호스트 {p['host']} · Blood {p['blood']} · 이전 호출 {p['restored_calls']}회 · 대기 업무 {p['pending']}"
        ]
    lines += [
        "",
        "## 업무별 실행 시각",
        "",
        "| 번호 | 프로세스 | 담당 | 시작 | 종료 | 계기 | 기억 수 | 대화 번호 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    causes = {
        "mail": "새 메시지",
        "task": "일정",
        "update": "업무 변경",
        "failure": "검증 실패",
        "follow_up": "자체 후속 작업",
    }
    for ticket, e in started.items():
        end = ended[ticket]["at"][11:23] if ticket in ended else "미확인"
        lines.append(
            f"| {ticket} | {e['process']} | {e['name']} | {e['at'][11:23]} | {end} | {causes[e['reason']]} | {e['notes']} | {e['seen']} |"
        )
    lines += ["", "## 실제 발신 순서", ""]
    for m in frame["letters"]:
        sent = ended[m["sent_in"]]["at"][11:23]
        reply = f"{m['reply_to']}번에 답글" if m["reply_to"] else "먼저 연락"
        lines += [
            f"### {m['id']}. {m['author']} → {m['to']} · {sent} · {reply}",
            "",
            quote(m["text"]),
            "",
        ]
    if not frame["letters"]:
        lines += ["아직 주고받은 메시지가 없습니다.", ""]
    lines += [
        "## 개인별 기억과 업무 결과",
        "",
        "소유자용 기록입니다. 다른 참여자의 작업에는 전달되지 않습니다.",
        "",
    ]
    for d, a in zip(frame["desks"], frame["agendas"]):
        lines += [f"### {d['name']} · {d['calls']}회", "", quote(d["work"]), ""]
        for note in a["notes"]:
            lines.extend([quote("기억 · " + note), ""])
    return "\n".join(lines)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--start", action="store_true", help="start one independent workday"
    )
    mode.add_argument("--resume", metavar="ID", help="continue the same day and budget")
    mode.add_argument(
        "--finish-mail",
        metavar="ID",
        help="owner-authorized only, one extra allowance of six calls on unread mail",
    )
    mode.add_argument(
        "--next",
        metavar="ID",
        help="new assignments from stdin, same scope, notes only",
    )
    mode.add_argument(
        "--replay", metavar="ID", help="offline verification and status, no calls"
    )
    parser.add_argument(
        "--checkpoint",
        action="store_true",
        help="stop at first idle gap after all three have worked",
    )
    parser.add_argument(
        "--events", action="store_true", help="read an array of assignments from stdin"
    )
    parser.add_argument(
        "--listen",
        action="store_true",
        help="accept additional arrays on stdin while running",
    )
    args = parser.parse_args()
    if args.replay:
        if args.events or args.checkpoint or args.listen:
            parser.error("replay is read only")
        folder = folder_for(args.replay)
        frame = inspect_day(folder)
    else:
        if args.listen and (args.events or args.next):
            parser.error("stdin must have one reader")
        items = (
            json.load(sys.stdin, object_pairs_hook=unique)
            if args.events or args.next
            else None
        )
        profiles = Profiles()
        folder = (
            folder_for(args.resume or args.finish_mail)
            if args.resume or args.finish_mail
            else create(profiles, EXAMPLE if items is None else items, args.next)
        )
        print(folder, flush=True)
        frame = run(
            folder,
            profiles,
            checkpoint=args.checkpoint,
            extra=items if args.resume or args.finish_mail else None,
            listen=args.listen,
            extend=bool(args.finish_mail),
        )
    print(
        encode(
            {
                "id": folder.name,
                "status": frame["status"],
                "calls": frame["calls"],
                "next_at": frame["next_at"],
                "messages": len(frame["letters"]),
                "replay": "matched",
            }
        )
    )
    return 0 if frame["status"] in ("closed", "waiting") else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (Exception, KeyboardInterrupt) as exc:
        sys.exit("stopped: " + error_code(exc))
