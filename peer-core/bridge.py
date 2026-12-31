"""Transport between the Blood process and the owner's opted-in local model clients."""

import argparse
import contextlib
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import queue
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor

ROOT = Path(__file__).resolve().parent
BINARY = ROOT / "core" / "peer_core"
PEER = Path.home() / ".local/bin/agent-peer"
TOPIC = (
    "Peer에서 보낸 질문에 동료가 답을 쓰는 동안 보낸 사람이 핵심 조건을 고쳤다. "
    "수정 전 질문에 대한 답이 늦게 도착했다. 이때 어떤 답을 보여 주고 언제 완료로 볼까?"
)
TASKS = {
    "미로": "사용자는 완료 표시를 보고 다음 일을 시작한다. 잘못된 진행을 막을 제품 수용 기준 한 가지를 정한다. 화면과 구현 제약은 추측하지 않는다.",
    "루나": "좁은 목록에 상태 문구 한 줄(14자 이내)과 동작 하나만 넣을 수 있다. 예전 답과 새 답을 혼동하지 않을 문구와 동작을 정한다. 구분 가능한 이벤트를 지어내지 않는다.",
    "테오": "현재 가상의 응답 이벤트에는 질문 ID만 있다. 재전송과 역순 도착을 고려해 추가할 최소 식별 규칙과 검증 사례 한 가지를 만든다. 제품의 완료 기준을 독단으로 정하지 않는다.",
}
CLIENTS = {"codex": "codex", "gemini": "agy", "claude": "claude"}
INSTRUCTIONS = """
이번 업무는 가상의 제품 설계다. 미로는 제품 기준, 루나는 화면, 테오는 구현을 맡았다.
input.topic이 공통 상황이다. 너의 input.task를 독립적으로 수행하고 자신의 이전 결과 work를 갱신하라.
다른 사람에게 물어보거나 알릴 실질적 이유가 생기면 contacts 중 필요한 상대에게 네 말로 직접 연락하라.
해결 가능하면 혼자 끝내도 좋다. 역할극, 인사, 단순 감사, 같은 질문 반복, 억지 합의나 범위 확대는 생략하라.
history는 네가 직접 주고받은 메시지다. id는 메시지 번호다. 네게 온 read_in=0은 새 메시지다.
상대의 말에 답하거나 구체적으로 반박·재질문해도 된다. 네게 온 needs_reply=true, answered_by=0 각각에
가능한 한 이번에 직접 답하거나 답할 수 없는 이유를 밝혀라. 다른 대화와 개인 메모, 지시 원문, 개인 정보는 전달하지 마라.
반드시 JSON 객체 하나만 출력한다. 필드는 work(소유자에게 보여줄 현재 결과 한두 문장, 180자 이내),
done(지금 혼자 더 할 일이 없으면 true. 연락이 오면 완료 후에도 다시 열린다), mail(배열)이다.
메시지가 필요 없으면 mail=[]이다. 한 번에 최대 3건이며 꼭 필요한 만큼만 쓴다.
각 메시지는 to(상대 이름), text(자연스러운 한국어로 160자 이내), reply_to(상대가 보낸 해당 id 정수,
새로 먼저 거는 말이면 0), needs_reply(답이 반드시 필요할 때만 true) 네 필드만 넣는다.
may_start=false면 먼저 말을 걸지 않는다. 보내는 사람과 번호는 시스템이 정한다.
""".strip()


class Failed(Exception):
    """Public error code, never raw client output."""


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def clean(text):
    if (
        not isinstance(text, str)
        or not text.strip()
        or any(
            unicodedata.category(ch) in ("Cc", "Cf", "Cs") and ch not in "\n\t"
            for ch in text
        )
        or len(text.encode()) > 1200
    ):
        raise Failed("invalid_text")


def unique(pairs):
    result = {}
    for k, v in pairs:
        if k in result:
            raise Failed("duplicate_key")
        result[k] = v
    return result


def decision(raw, ticket):
    if not isinstance(raw, str) or len(raw) > 10000:
        raise Failed("invalid_result")
    fenced = re.fullmatch(r"\s*```(?:json)?\s*(\{.*\})\s*```\s*", raw, re.S | re.I)
    try:
        obj = json.loads(fenced[1] if fenced else raw, object_pairs_hook=unique)
    except (ValueError, RecursionError):
        raise Failed("invalid_json") from None
    if (
        not isinstance(obj, dict)
        or obj.keys() != {"work", "done", "mail"}
        or type(obj["done"]) is not bool
        or not isinstance(obj["mail"], list)
        or len(obj["mail"]) > 3
    ):
        raise Failed("invalid_result")
    clean(obj["work"])
    for item in obj["mail"]:
        if (
            not isinstance(item, dict)
            or item.keys() != {"to", "text", "reply_to", "needs_reply"}
            or type(item["reply_to"]) is not int
            or not 0 <= item["reply_to"] <= 54
            or type(item["needs_reply"]) is not bool
            or item["to"] not in tuple(TASKS)
        ):
            raise Failed("invalid_letter")
        clean(item["text"])
    return {"ticket": ticket, **obj}


def setup(members):
    return {
        "topic": TOPIC,
        "limit": 12,
        "members": [
            {
                "name": name,
                "task": task,
                "may_start": members[name],
                "contacts": [other for other in TASKS if other != name],
            }
            for name, task in TASKS.items()
        ],
    }


class Profiles:
    """Snapshot only the explicitly invited owner profiles. No existing session attachment."""

    def __init__(self):
        if not sys.flags.isolated:
            raise Failed("use_python_isolated_mode")
        st = PEER.lstat()
        if (
            not stat.S_ISREG(st.st_mode)
            or st.st_uid != os.getuid()
            or st.st_mode & 0o022
        ):
            raise Failed("invalid_peer_install")
        sys.path.insert(0, str(PEER))
        from peer import connect, direct, personas, swarm

        if (
            not hasattr(personas, "execution_routes")
            or "team_task" not in connect.run_client.__code__.co_consts
        ):
            raise Failed("incompatible_peer_client")
        self.connect, self.direct, self.personas, self.swarm = (
            connect,
            direct,
            personas,
            swarm,
        )
        self.group, self.routes = self.snapshot()
        self.actors = {a["name"]: a for a in self.group}
        if set(self.actors) != set(TASKS):
            raise Failed("invitation_mismatch")
        self.info = {}
        for name, actor in self.actors.items():
            provider, model = self.routes[actor["id"]]
            if provider not in CLIENTS or not shutil.which(CLIENTS[provider]):
                raise Failed("missing_client")
            self.info[name] = {"provider": provider, "model": model or "default"}
        self.setup = setup({k: v["start"] for k, v in self.actors.items()})

    def snapshot(self):
        root = self.direct.ROOT
        actors = self.swarm.participants(root, list(TASKS))
        return actors, self.personas.execution_routes(root, actors)

    def verify(self):
        if self.snapshot() != (self.group, self.routes):
            raise Failed("profile_changed")

    def run(self, job, cancel, *, instructions=INSTRUCTIONS):
        member = self.actors[job["name"]]
        provider, model = self.routes[member["id"]]
        payload = {
            "agent": self.personas.identity(member),
            "history": [],
            "team_task": "thread",
            "message": instructions,
            "input": {k: v for k, v in job.items() if k != "ticket"},
        }
        return self.connect.run_client(
            provider, payload, None, cancel=cancel, **self.personas.model_option(model)
        )


@contextlib.contextmanager
def engine(binary=None, *, hold_limit=False):
    with subprocess.Popen(
        [str(binary or BINARY)],
        cwd=ROOT,
        env={"LANG": "en_US.UTF-8"},
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    ) as proc:

        def exchange(request):
            buf = (encode(request) + "\n").encode()
            if len(buf) > 32768:
                raise Failed("frame_too_large")
            proc.stdin.write(buf)
            proc.stdin.flush()
            data = proc.stdout.readline(2**20)
            if not data.endswith(b"\n"):
                raise Failed("invalid_frame")
            frame = json.loads(data)
            if frame["status"] not in {
                "running",
                "waiting",
                "closed",
                "limit",
                "unanswered",
                "unfinished",
            }:
                raise Failed("rejected_" + frame["status"])
            pending_grant = (
                hold_limit and frame["status"] == "limit" and frame["calls"] == 12
            )
            if (
                frame["status"] not in ("running", "waiting")
                and not pending_grant
                and proc.wait(timeout=5)
            ):
                raise Failed("engine_error")
            return frame

        exchange.pid = proc.pid
        try:
            yield exchange
        finally:
            if proc.poll() is None:
                proc.kill()


def execute(profiles, record, seconds=420):
    """Relay results in completion order. Only the core decides whom to wake."""
    returned = queue.Queue()
    cancel = threading.Event()
    deadline = time.monotonic() + seconds
    pending = {}
    with engine() as exchange, ThreadPoolExecutor(max_workers=len(TASKS)) as pool:
        try:
            profiles.verify()
            frame = exchange(profiles.setup)
            while frame["status"] == "running":
                for job in frame["jobs"]:
                    profiles.verify()
                    ticket = job["ticket"]
                    record(
                        "start",
                        ticket=ticket,
                        name=job["name"],
                        seen=[letter["id"] for letter in job["history"]],
                    )
                    future = pool.submit(profiles.run, job, cancel)
                    pending[future] = job
                    future.add_done_callback(returned.put)
                if not pending:
                    raise Failed("stalled")
                try:
                    future = returned.get(timeout=max(0, deadline - time.monotonic()))
                except queue.Empty:
                    raise Failed("deadline") from None
                job = pending.pop(future)
                profiles.verify()
                try:
                    result = decision(future.result(), job["ticket"])
                    count = len(frame["letters"])
                    frame = exchange(result)
                except Exception as exc:
                    record(
                        "failed",
                        name=job["name"],
                        ticket=job["ticket"],
                        reason=error_code(exc),
                    )
                    raise
                record(
                    "finish",
                    name=job["name"],
                    result=result,
                    sent=[letter["id"] for letter in frame["letters"][count:]],
                )
            if pending:
                raise Failed("early_stop")
            return frame
        finally:
            cancel.set()


def error_code(exc):
    if isinstance(exc, Failed):
        return str(exc)
    if type(exc).__name__ == "Stop" and re.fullmatch("[a-z_]{1,64}", str(exc)):
        return str(exc)
    return type(exc).__name__


def fingerprint():
    return hashlib.sha256(BINARY.read_bytes()).hexdigest()


def now():
    return dt.datetime.now().astimezone().isoformat(timespec="milliseconds")


def live(profiles):
    runs = ROOT / "runs"
    runs.mkdir(exist_ok=True, mode=0o700)
    info = runs.lstat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_mode & 0o077
    ):
        raise Failed("invalid_run_directory")
    folder = runs / (dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
    folder.mkdir(mode=0o700)
    print(folder, flush=True)
    with (folder / "events.jsonl").open("x", encoding="utf8") as stream:

        def record(kind, **fields):
            event = {"at": now(), "event": kind, **fields}
            print(encode(event), file=stream, flush=True)
            if kind in ("finish", "start", "failed"):
                print(encode(event), flush=True)

        record(
            "begin", setup=profiles.setup, profiles=profiles.info, core=fingerprint()
        )
        try:
            frame = execute(profiles, record)
        except BaseException as exc:
            record("abort", reason=error_code(exc))
            raise
        record("end", status=frame["status"], calls=frame["calls"])
    with (folder / "report.json").open("x", encoding="utf8") as report:
        json.dump(frame, report, ensure_ascii=False, indent=2)
    verified = replay(folder)
    with (folder / "transcript.md").open("x", encoding="utf8") as transcript:
        transcript.write(markdown(folder, verified))
    return frame


def events_for(folder):
    return [
        json.loads(line)
        for line in (folder / "events.jsonl").read_text(encoding="utf8").splitlines()
    ]


def markdown(folder, verified):
    """Render owner-only text. Model output stays literal, including Markdown links."""
    events = events_for(folder)
    begin = events[0]
    started = dt.datetime.fromisoformat(begin["at"])
    by_ticket = {e["result"]["ticket"]: e for e in events if e["event"] == "finish"}

    def clock(event):
        return event["at"][11:23]

    def block(value):
        return "\n".join("    " + line for line in value.split("\n"))

    duration = (dt.datetime.fromisoformat(events[-1]["at"]) - started).total_seconds()
    closed = verified["status"] == "closed"
    status = "자율 종료" if closed else "중단"
    letters = verified["letters"]
    lines = [
        "# Peer Core · 실행 기록",
        "",
        f"{started:%Y-%m-%d %H:%M:%S %z} · {duration:.1f}초 · {status} ({verified['status']})",
        "",
        f"모델 호출 {verified['calls']}/{begin['setup']['limit']}회 · "
        f"메시지 {len(letters)}건 · 수신 처리 {sum(bool(m['read_in']) for m in letters)}건 · "
        f"미답변 {sum(m['needs_reply'] and not m['answered_by'] for m in letters)}건",
        "",
        block(begin["setup"]["topic"]),
        "",
        "## 주고받은 말",
        "",
    ]
    for m in letters:
        sent = clock(by_ticket[m["sent_in"]])
        action = f"{m['reply_to']}번에 답글" if m["reply_to"] else "먼저 연락"
        received = f"작업 {m['read_in']}에서 처리" if m["read_in"] else "미처리"
        lines += [
            f"### {m['id']}. {m['author']} → {m['to']} · {sent}",
            "",
            f"{action} · {received}",
            "",
            block(m["text"]),
            "",
        ]
    if not letters:
        lines += ["발신한 메시지가 없습니다.", ""]
    lines += [
        "## 개별 작업 기록",
        "",
        "시작과 끝은 실행기가 기록한 현지 시각입니다. 메시지 번호는 각 작업을 시작할 때 전달된 범위입니다.",
        "",
        "| 작업 | 담당 | 시작 | 끝 | 받은 대화 내역 | 새 발신 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for e in events:
        if e["event"] == "start":
            finish = by_ticket[e["ticket"]]
            history = ", ".join(map(str, e["seen"])) or "없음"
            sent = ", ".join(map(str, finish["sent"])) or "없음"
            lines.append(
                f"| {e['ticket']} | {e['name']} | {clock(e)} | {clock(finish)} | {history} | {sent} |"
            )
    lines += ["", "## 각자 남긴 마지막 결과", ""]
    for desk in verified["desks"]:
        name = desk["name"]
        provider = begin["profiles"].get(name, {}).get("provider", "offline")
        if provider not in CLIENTS:
            provider = "offline"
        lines += [
            f"### {name} · {provider} · {desk['calls']}회",
            "",
            block(desk["work"]),
            "",
        ]
    return "\n".join(lines)


def replay(folder):
    """Replay accepted decisions through the native process without profiles or models."""
    events = events_for(folder)
    if (
        len(events) < 3
        or events[0]["event"] != "begin"
        or events[-1]["event"] != "end"
        or events[0]["core"] != fingerprint()
    ):
        raise Failed("incomplete_or_different_core")
    with engine() as exchange:
        frame = exchange(events[0]["setup"])
        active = {}
        for event in events[1:-1]:
            if event["event"] == "start":
                job = frame["jobs"].pop(0)
                if (
                    event["ticket"] != job["ticket"]
                    or event["name"] != job["name"]
                    or event["seen"] != [item["id"] for item in job["history"]]
                ):
                    raise Failed("dispatch_mismatch")
                active[job["ticket"]] = job["name"]
            elif event["event"] == "finish":
                result = event["result"]
                if frame["jobs"] or active.pop(result["ticket"], None) != event["name"]:
                    raise Failed("unexpected_result")
                count = len(frame["letters"])
                frame = exchange(result)
                if event["sent"] != [x["id"] for x in frame["letters"][count:]]:
                    raise Failed("delivery_mismatch")
            else:
                raise Failed("incomplete_journal")
        if (
            active
            or frame["status"] == "running"
            or events[-1]["status"] != frame["status"]
            or events[-1]["calls"] != frame["calls"]
            or frame != json.loads((folder / "report.json").read_text())
        ):
            raise Failed("replay_mismatch")
        return frame


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--check", action="store_true", help="check enrollment without model calls"
    )
    mode.add_argument(
        "--live", action="store_true", help="one run of up to 12 model calls"
    )
    mode.add_argument(
        "--replay", type=Path, metavar="RUN", help="verify a saved run offline"
    )
    parser.add_argument(
        "--markdown", action="store_true", help="print the verified replay as Markdown"
    )
    args = parser.parse_args()
    if args.markdown and not args.replay:
        parser.error("--markdown requires --replay RUN")
    if args.replay:
        frame = replay(args.replay)
        if args.markdown:
            print(markdown(args.replay, frame), end="")
            return 0 if frame["status"] == "closed" else 1
    else:
        profiles = Profiles()
        print(encode({"profiles": profiles.info, "core": fingerprint()}), flush=True)
        if args.check:
            return 0
        frame = live(profiles)
    print(
        encode(
            {
                "status": frame["status"],
                "calls": frame["calls"],
                "letters": len(frame["letters"]),
                "replay": "matched",
            }
        )
    )
    return 0 if frame["status"] == "closed" else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (Exception, KeyboardInterrupt) as error:
        sys.exit("stopped: " + error_code(error))
