"""Drive the Blood project scheduler from a pinned local first-parent Git history."""

import argparse
import copy
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import queue
import re
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from bridge import (
    ROOT,
    Failed,
    Profiles,
    clean,
    decision,
    encode,
    engine,
    error_code,
    unique,
)
from workday import digest, identity, locked, millis, now, save, secure

BIN = ROOT / "core/peer_project"
RUNS = ROOT / "runs"
REPO = ROOT.parent
KST = dt.timezone(dt.timedelta(hours=9))
TOPIC = (
    "Peer에서 장기 업무에 필요한 협업을 놓치지 않으면서 모델 호출을 줄인다. "
    "아침 후속 업무와 저장소 변경을 묶고, 참고 메시지는 다음 업무로 미룬다. "
    "검토가 끝났는데 상대가 아직 메시지를 확인하지 않았다면 무엇을 완료로 볼지, 사용자에게 어떻게 보여줄지 개선한다."
)
ROLES = {
    "미로": "무엇을 완료로 볼지, 어떤 경우 사용자 판단이 필요한지 제품 관점에서 맡는다.",
    "루나": "좁은 목록에서 12자 이내로 상태와 다음 동작을 안내한다. 제품의 완료 기준이나 검출 가능한 상태를 지어내지 않는다.",
    "테오": "이벤트 중복, 중단과 복구, 호출 예산의 검증을 맡는다. 제품의 완료 기준은 임의로 확정하지 않는다.",
}
AREAS = ("core", "tests", "interface", "guide", "performance", "distribution")
BASE = """
너는 Peer 저장소를 함께 개선하는 독립 에이전트다. 미로는 제품, 루나는 사용 경험, 테오는 구현과 검증 담당이다.
제공된 변경 분야는 실제 로컬 커밋을 분류한 사실이다. 코드, 변경 내용, CI 결과는 보지 못한다.
볼 수 없는 내용을 추측하지 마라. 구현·검증을 실행했다고 주장하지 마라. 실현 가능한 구체적인 업무 결과를 작성하라.
input에 포함된 개인 기억과 목표는 너만 받는다. memory에는 재사용할 결정 한 줄만 쓴다. 타인의 말, 개인 정보,
추론 과정, 업무 지시, 코드나 원문은 적지 마라. 동료에게 개인 기록을 전달하거나 다른 상대의 대화를 전달하지 마라.
history는 직접 주고받은 말이다. 네게 온 needs_reply=true, answered_by=0에 각각 정확한 reply_to로 답하라.
상대의 판단이 없으면 네 결정을 내릴 수 없을 때 필요한 동료에게 스스로 직접 질문하라. 답이 이미 있으면 묻지 마라.
혼자 해결할 수 있으면 mail=[]로 마쳐라. 수신 확인, 인사, 추임새나 단순 업무 보고는 생략한다.
의견이 다르면 근거를 들어 반박하거나 재질문해도 된다. 같은 질문을 되풀이하지 마라.
메시지마다 to(contacts의 이름), text(한국어 150자 이내), reply_to(첫 연락 0, 답글은 상대가 보낸 id 정수),
needs_reply(상대의 답이 필수일 때만 true)를 넣는다. 참고나 답변은 다음 업무에 전달되고, 필수 질문만 즉시 호출한다.
may_start=false인 경우 새로 연락하지 않는다. 외부 작업·명령·도구 요청을 하지 마라.
출력은 JSON 객체 하나다. work(현재 독립 업무 결과 180자 이내), memory(90자 이내, 없으면 빈 문자열),
mail(0~2개 메시지 배열)을 포함한다.
"""
INIT = """
네 역할과 이번 변경에 맞춰 스스로 일주일 이상 추구할 장기 목표 한 가지를 세워라.
work에 오늘 할 수 있는 첫 작업의 결과를 담고 내일 그 위에서 실행할 독립적인 후속 작업을 남겨라.
goal(장기 목표), measure(관찰 가능한 완료 기준), next_step(내일 할 구체적인 일), watch(변경 관심 분야 배열)를
추가하라. 문자열은 각 90자 이내다. watch는 core, tests, interface, guide, distribution, performance 중
실제로 작업에 영향을 주는 1~3가지만 스스로 선택한다.
"""
CONTINUE = """
입력의 goal, measure는 네가 전에 세운 장기 목표와 기준이다. 네 next_step과 기억에서 이어서 이번 결과를 내라.
아직 확인하지 못한 내용은 구분하라. 추가 필드는 next_step 하나다. 내일 실제로 할 구체적 미결 작업이 있으면
90자 이내로 쓰고, 외부 변화가 필요하거나 후속 작업이 없으면 빈 문자열로 마쳐라. 목표를 초기화하지 마라.
"""
REPLY = """
이번에는 다른 사람이 보낸 미해결 질문을 처리한다. 현재 계획과 기존 결과를 참고하고 상대의 말에 직접 답하라.
새 계획을 만들지 말고 work, memory, mail 세 필드만 반환하라.
"""


def git(*args):
    # No remote fetch, hooks, text conversions or user-supplied refs.
    child = subprocess.run(
        ["/usr/bin/git", "-C", str(REPO), "-c", "core.fsmonitor=false", *args],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=15,
        env={
            "LANG": "C",
            "PATH": "/usr/bin:/bin",
            "GIT_NO_LAZY_FETCH": "1",
            "GIT_NO_REPLACE_OBJECTS": "1",
            "GIT_OPTIONAL_LOCKS": "0",
            "GIT_TERMINAL_PROMPT": "0",
        },
    )
    if child.returncode:
        raise Failed("git_read_failed")
    return child.stdout


def oid(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{40}", value):
        raise Failed("invalid_commit")
    return value


def ref():
    root = Path(git("rev-parse", "--show-toplevel").decode().strip()).resolve()
    origin = git("config", "--get", "remote.origin.url").decode().strip()
    branch = git("symbolic-ref", "--quiet", "HEAD").decode().strip()
    if (
        root != REPO.resolve()
        or not re.fullmatch(
            r"(?:ssh://git@github\.com(?:-personal)?/|git@github\.com(?:-personal)?:|https://github\.com/)msk-psp/peerroom(?:\.git)?",
            origin,
        )
        or not branch.startswith("refs/heads/")
    ):
        raise Failed("wrong_repository")
    return digest([str(root), origin, branch]), oid(
        git("rev-parse", "--verify", "HEAD").decode().strip()
    )


def area(path):
    # Filenames are transient bytes. The model only gets fixed categories.
    p = path.lower()
    if p.startswith((b"runs/", b"peer-core/runs/", b"peer-core/.tools/", b".git/")):
        return None
    if p.endswith((b".pem", b".key", b".env", b".jsonl", b".sqlite", b".zip")):
        return None
    if p.startswith(b"tests/") or b"/test_" in p or p.endswith(b"_tests.blood"):
        return "tests"
    if p.startswith(
        (b"peer-core/measure.", b"peer-core/core/bench", b"peer-core/performance.")
    ):
        return "performance"
    if p.endswith((b".md", b".rst")):
        return "guide"
    if p.endswith((b".swift", b"/gui.py", b".css", b".html")) or p in (
        b"peer-core/project.py",
        b"peer-core/workday.py",
    ):
        return "interface"
    if p.endswith(
        (b".sh", b".plist", b"/package.blood", b"/install_peer.py")
    ) or p.startswith(b"tools/"):
        return "distribution"
    if p.startswith((b"peer-core/", b"scripts/agent_collaboration/")) and p.endswith(
        (b".py", b".blood")
    ):
        return "core"
    return None


def commits_since(base, head):
    if oid(base) == oid(head):
        return []
    ids = (
        git("rev-list", "--first-parent", "--max-count=257", base + ".." + head)
        .decode()
        .splitlines()
    )
    if (
        not ids
        or len(ids) > 256
        or git("rev-parse", oid(ids[-1]) + "^1").decode().strip() != base
    ):
        raise Failed("history_diverged_or_too_long")
    entries = []
    parent = base
    for tip in reversed(ids):
        paths = git(
            "diff-tree",
            "--no-ext-diff",
            "--no-textconv",
            "--no-renames",
            "-r",
            "--name-only",
            "-z",
            parent,
            oid(tip),
        )
        kinds = set(filter(None, (area(p) for p in paths.split(b"\0") if p)))
        entries.append(dict(commit=tip, areas=sorted(kinds)))
        parent = tip
    return entries


def date_at(ts):
    return dt.datetime.fromtimestamp(ts / 1000, KST)


def clock_for(data, tomorrow):
    if tomorrow:
        if not data["demo"] or data["index"] == 0 or data["advanced"]:
            raise Failed("demo_only_once")
        next_morning = (date_at(data["clock"]) + dt.timedelta(days=1)).replace(
            hour=10, minute=0, second=0, microsecond=0
        )
        return int(next_morning.timestamp() * 1000)
    return data["clock"] if data["advanced"] else millis()


def purpose(assignment):
    if "goal" in assignment["reasons"]:
        return "goal"
    if assignment["reasons"] == ["question"]:
        return "question"
    return "continue"


def context(assignment):
    mode = purpose(assignment)
    plan = assignment["plan"]
    job = {
        **assignment["job"],
        "reasons": assignment["reasons"],
        **{
            key: plan[key]
            for key in ("goal", "measure", "next_step", "notes", "changes", "watch")
        },
    }
    return job, BASE + {"goal": INIT, "question": REPLY, "continue": CONTINUE}[mode]


def parse_answer(raw, assignment):
    if not isinstance(raw, str) or len(raw) > 10000:
        raise Failed("invalid_result")
    fence = re.fullmatch(
        r"\s*\x60{3}(?:json)?\s*(\{.*\})\s*\x60{3}\s*", raw, re.I | re.S
    )
    obj = json.loads(fence[1] if fence else raw, object_pairs_hook=unique)
    if not isinstance(obj, dict):
        raise Failed("invalid_result")
    mode = purpose(assignment)
    fields = {name: obj.pop(name) for name in ("work", "mail")}
    memory = obj.pop("memory", "")
    if memory != "":
        clean(memory)
    if not isinstance(fields["mail"], list) or len(fields["mail"]) > 2:
        raise Failed("invalid_mail")
    result = decision(encode(dict(**fields, done=True)), assignment["job"]["ticket"])
    plans = []
    if mode != "question":
        plan = assignment["plan"]
        fixed = {
            k: (obj.pop(k) if mode == "goal" else plan[k])
            for k in ("goal", "measure", "watch")
        }
        for k in ("goal", "measure"):
            clean(fixed[k])
        watch = fixed["watch"]
        if (
            not isinstance(watch, list)
            or not 1 <= len(watch) <= 3
            or any(x not in AREAS for x in watch)
        ):
            raise Failed("invalid_watch")
        step = obj.pop("next_step")
        if step != "":
            clean(step)
        plans = [dict(**fixed, next_step=step)]
    if obj:
        raise Failed("invalid_fields")
    return dict(result=result, memory=memory, plans=plans)


def bind(profiles):
    setup = copy.deepcopy(profiles.setup)
    setup["topic"] = TOPIC
    for m in setup["members"]:
        m["task"] = ROLES[m["name"]]
    return setup


def make_folder(profiles, since=None, demo=False):
    profiles.verify()
    repo, head = ref()
    base = oid(since) if since is not None else head
    commits_since(base, head)
    people = [
        dict(
            name=n,
            goal="",
            measure="",
            next_step="",
            due_day=0,
            watch=[],
            work="",
            notes=[],
            changes=[],
        )
        for n in ROLES
    ]
    RUNS.mkdir(mode=0o700, exist_ok=True)
    folder = secure(RUNS, True) / dt.datetime.now(KST).strftime(
        "project-%Y%m%d-%H%M%S-%f"
    )
    folder.mkdir(mode=0o700)
    state = dict(
        version=3,
        id=folder.name,
        owner=identity(profiles),
        routes=profiles.info,
        setup=bind(profiles),
        core=hashlib.sha256(BIN.read_bytes()).hexdigest(),
        repo=repo,
        baseline=base,
        head=base,
        clock=millis(),
        demo=demo,
        advanced=False,
        index=0,
        checks=0,
        empty=0,
        active=None,
        book=dict(day=0, used=0, cursor=0, people=people, inbox=[]),
    )
    save(folder / "project.json", encode(state))
    return folder


def location(run_id):
    if not re.fullmatch(r"project-\d{8}-\d{6}-\d{6}", run_id):
        raise Failed("invalid_project")
    return secure(secure(RUNS, True) / run_id, True)


def read(path):
    if secure(path).stat().st_size > 8_000_000:
        raise Failed("invalid_file_size")
    return json.loads(path.read_text(encoding="utf8"), object_pairs_hook=unique)


def load(folder):
    data = read(folder / "project.json")
    if (
        data["version"] != 3
        or data["id"] != folder.name
        or data["core"] != hashlib.sha256(BIN.read_bytes()).hexdigest()
    ):
        raise Failed("different_project_or_binary")
    return data


def require_current(data, profiles):
    profiles.verify()
    if (
        data["owner"] != identity(profiles)
        or data["setup"] != bind(profiles)
        or data["routes"] != profiles.info
    ):
        raise Failed("profile_changed")
    if ref()[0] != data["repo"]:
        raise Failed("wrong_branch")


def usage():
    # Call only under the RUNS lock. Never use a supplied or simulated clock.
    path = RUNS / ".project-usage.json"
    date = date_at(millis()).date().isoformat()
    current = read(path) if path.exists() else {"day": date, "used": 0}
    if current["day"] < date:
        current = dict(day=date, used=0)
    if (
        current["day"] != date
        or type(current["used"]) is not int
        or not 0 <= current["used"] <= 24
    ):
        raise Failed("daily_limit")
    return path, current


def allowance(scope, extra):
    # The explicit one-off increase belongs to one cycle, never to watch,
    # another ID, a second run on that day, or the next real Korean day.
    with locked(RUNS):
        path, current = usage()
        if extra:
            if (
                not scope
                or type(extra) is not int
                or not 1 <= extra <= 12
                or "extra" in current
            ):
                raise Failed("extension_denied")
            current["extra"] = dict(scope=scope, count=extra)
            save(path, encode(current))
        return min(12, max(0, 12 + extra - current["used"])), current["day"]


def reserve(scope=None, day=None):
    with locked(RUNS):
        path, current = usage()
        grant = current.get("extra", {})
        limit = 12
        if scope and grant.get("scope") == scope and current["day"] == day:
            count = grant["count"]
            if type(count) is not int or not 1 <= count <= 12:
                raise Failed("invalid_extension")
            limit += count
        if (day and current["day"] != day) or current["used"] >= limit:
            raise Failed("daily_limit")
        current["used"] += 1
        save(path, encode(current))


def drive(data, cycle, profiles, send, persist, seconds):
    def prepare(assignment):
        item, instructions = context(assignment)
        summary = dict(
            reason=item["reasons"], notes=len(item["notes"]), changes=item["changes"]
        )
        return item, instructions, summary

    return drive_models(
        cycle,
        profiles,
        send,
        persist,
        seconds,
        current=lambda: require_current(data, profiles),
        prepare=prepare,
        parse=parse_answer,
        charge=reserve,
    )


def drive_models(
    cycle, profiles, send, persist, seconds, *, current, prepare, parse, charge
):
    frame = send(cycle["input"])
    returned = queue.Queue()
    running = {}
    cancel = threading.Event()
    deadline = time.monotonic() + seconds
    with ThreadPoolExecutor(max_workers=3) as pool:
        try:
            while frame["status"] == "running":
                for assignment in frame["jobs"]:
                    current()
                    item, instructions, summary = prepare(assignment)
                    event = dict(
                        kind="start",
                        at=now(),
                        ticket=item["ticket"],
                        name=item["name"],
                        **summary,
                        seen=[m["id"] for m in item["history"]],
                        signature=digest(assignment),
                    )
                    charge()
                    cycle["trace"].append(event)
                    persist()
                    print(
                        encode({k: v for k, v in event.items() if k != "signature"}),
                        flush=True,
                    )
                    future = pool.submit(
                        profiles.run, item, cancel, instructions=instructions
                    )
                    running[future] = assignment
                    future.add_done_callback(returned.put)
                if not running:
                    raise Failed("stalled")
                try:
                    done = returned.get(timeout=max(0, deadline - time.monotonic()))
                except queue.Empty:
                    raise Failed("deadline") from None
                assignment = running.pop(done)
                result = parse(done.result(), assignment)
                current()
                first = len(frame["letters"])
                frame = send(result)
                cycle["trace"].append(
                    dict(kind="finish", at=now(), value=result, signature=digest(frame))
                )
                persist()
                for m in frame["letters"][first:]:
                    print(encode(m), flush=True)
            if running:
                raise Failed("premature_shutdown")
            return frame
        finally:
            cancel.set()


def tick(folder, profiles, *, tomorrow=False, seconds=420):
    with locked(folder):
        data = load(folder)
        if data["active"] is not None:
            raise Failed("interrupted_no_automatic_retry")
        require_current(data, profiles)
        repo, head = ref()
        if repo != data["repo"]:
            raise Failed("wrong_branch")
        entries = commits_since(data["head"], head)
        clock = clock_for(data, tomorrow)
        packet = dict(
            setup=data["setup"],
            previous=data["book"],
            now=clock,
            cursor=data["book"]["cursor"] + len(entries),
            areas=sorted({k for item in entries for k in item["areas"]}),
        )
        cycle = dict(input=packet, events=entries, trace=[], at=now(), pid=os.getpid())
        print(encode(dict(when=date_at(clock).isoformat(), events=entries)), flush=True)

        def persist():
            data["active"] = cycle
            save(folder / "project.json", encode(data))

        with engine(BIN) as send:
            cycle["blood"] = send.pid
            try:
                frame = drive(data, cycle, profiles, send, persist, seconds)
            except BaseException as exc:
                if cycle["trace"]:
                    cycle["error"] = error_code(exc)
                    persist()
                raise
        calls = sum(e["kind"] == "start" for e in cycle["trace"])
        data["checks"] += 1
        if not calls:
            data["empty"] += 1
        if calls or entries or frame["saved"] != data["book"] or tomorrow:
            data["index"] += 1
            cycle.update(ended=now(), output=frame, calls=calls)
            save(folder / f"cycle-{data['index']:06d}.json", encode(cycle))
        data.update(
            book=frame["saved"],
            head=head,
            active=None,
            clock=clock,
            advanced=data["advanced"] or tomorrow,
            status=frame["status"],
        )
        save(folder / "project.json", encode(data))
        save(folder / "transcript.md", report(folder, data))
        print(
            encode(
                dict(
                    id=folder.name,
                    status=frame["status"],
                    new_calls=calls,
                    day_calls=frame["calls"],
                    deferred=len(frame["saved"]["inbox"]),
                )
            ),
            flush=True,
        )
        return frame


def cycles(folder, data):
    for i in range(1, data["index"] + 1):
        yield read(folder / f"cycle-{i:06d}.json")


def replay_cycle(cycle, binary, *, describe=None):
    total = 0
    with engine(binary) as send:
        frame = send(cycle["input"])
        active = {}
        expected = list(frame["jobs"])
        for entry in cycle["trace"]:
            if entry["kind"] == "start":
                if not expected:
                    raise Failed("unexpected_start")
                current = expected.pop(0)
                job = current.get("job", current)
                if describe is not None and any(
                    entry.get(k) != v for k, v in describe(current).items()
                ):
                    raise Failed("context_mismatch")
                if (
                    job["ticket"] != entry["ticket"]
                    or job["name"] != entry["name"]
                    or entry["seen"] != [m["id"] for m in job["history"]]
                    or digest(current) != entry["signature"]
                ):
                    raise Failed("input_mismatch")
                active[entry["ticket"]] = current
                total += 1
            elif entry["kind"] == "finish":
                ticket = entry["value"]["result"]["ticket"]
                if expected or ticket not in active:
                    raise Failed("unknown_ticket")
                del active[ticket]
                frame = send(entry["value"])
                if digest(frame) != entry["signature"]:
                    raise Failed("output_mismatch")
                expected = list(frame["jobs"])
            else:
                raise Failed("unknown_entry")
        if expected or active or frame != cycle["output"]:
            raise Failed("snapshot_mismatch")
        return frame["saved"], total


def verify(folder):
    data = load(folder)
    book = None
    total = 0
    head = data["baseline"]
    for cycle in cycles(folder, data):
        if book is not None and cycle["input"]["previous"] != book:
            raise Failed("carry_mismatch")
        expected_cursor = cycle["input"]["previous"]["cursor"] + len(cycle["events"])
        categories = sorted({k for e in cycle["events"] for k in e["areas"]})
        if (
            cycle["input"]["cursor"] != expected_cursor
            or cycle["input"]["areas"] != categories
            or cycle["input"]["setup"] != data["setup"]
        ):
            raise Failed("event_mismatch")
        if cycle["events"]:
            head = cycle["events"][-1]["commit"]
        book, count = replay_cycle(cycle, BIN)
        total += count
    if (book is not None and book != data["book"]) or head != data["head"]:
        raise Failed("portfolio_mismatch")
    if data["active"] is not None:
        raise Failed("interrupted_no_automatic_retry")
    return dict(
        status=data.get("status", "new"),
        checks=data["checks"],
        empty=data["empty"],
        cycles=data["index"],
        calls=total,
        replay="matched",
    )


def compare_first(folder):
    """Count dispatches before any hypothetical extra client could respond."""
    from workday import DAY

    verify(folder)
    data = load(folder)
    cycle = next(cycles(folder, data), None)
    if cycle is None or cycle["input"]["previous"]["inbox"]:
        raise Failed("no_initial_sample")
    initial = cycle["input"]
    members = initial["setup"]["members"]
    plan = dict(
        setup=initial["setup"],
        now=initial["now"],
        events=[
            dict(
                id=i + 1, name=m["name"], kind="task", at=initial["now"], text=m["task"]
            )
            for i, m in enumerate(members)
        ],
        notebooks=[dict(name=m["name"], notes=[]) for m in members],
    )
    names = {e["ticket"]: e["name"] for e in cycle["trace"] if e["kind"] == "start"}
    with engine(DAY) as send:
        f = send(plan)
        for entry in cycle["trace"]:
            if entry["kind"] != "finish":
                continue
            value = entry["value"]
            result = value["result"]
            desk = next(d for d in f["desks"] if d["name"] == names[result["ticket"]])
            if not desk["ticket"]:
                raise Failed("not_comparable")
            submitted = dict(
                result={**result, "ticket": desk["ticket"]},
                memory=value["memory"],
                after_s=0,
            )
            f = send(
                dict(
                    kind="finish",
                    now=initial["now"],
                    events=[],
                    submissions=[submitted],
                )
            )
        fields = ("author", "to", "text", "reply_to", "needs_reply")

        def messages(frame):
            return [tuple(m[k] for k in fields) for m in frame["letters"]]

        if messages(f) != messages(cycle["output"]):
            raise Failed("different_messages")
        return dict(
            shared_messages=len(f["letters"]),
            prior_dispatches=f["calls"],
            actual_calls=cycle["calls"],
            outstanding_in_prior=[d["name"] for d in f["desks"] if d["ticket"]],
            models_invoked_by_comparison=0,
        )


def report(folder, data):
    def block(text):
        return "\n".join("    " + s for s in text.split("\n"))

    label = "날짜 전환 시험" if data["demo"] else "실제 날짜"
    lines = [
        f"# Peer Core · {label}",
        "",
        f"확인 {data['checks']}회 · 모델 호출 없이 처리 {data['empty']}회 · 참고용 보관 {len(data['book']['inbox'])}건",
        "",
    ]
    if data["advanced"]:
        lines += [
            "둘째 날에는 업무 날짜만 시험 시계로 옮겼습니다. 메시지 시각은 실제 호출 시각입니다.",
            "",
        ]
    history = list(cycles(folder, data))
    numbers = {}
    carried = []
    seen = {}
    serial = 0
    for i, c in enumerate(history, 1):
        pending = []
        for m in c["output"]["letters"]:
            if m["sent_in"]:
                serial += 1
                number = serial
            else:
                number = carried[m["id"] - 1]
            numbers[i, m["id"]] = number
            if m["read_in"]:
                seen[number] = i
            if not m["read_in"] or (m["needs_reply"] and not m["answered_by"]):
                pending.append(number)
        carried = pending
    for i, c in enumerate(history, 1):
        f = c["output"]
        lines += [
            f"## {i}차 · {date_at(c['input']['now']):%Y-%m-%d %H:%M} KST · {c['calls']}회 · {f['status']}",
            "",
        ]
        for event in c["events"]:
            lines += [
                f"- 커밋 {event['commit'][:8]} · {', '.join(event['areas']) or '관심 분야 외'}"
            ]
        lines += [
            "",
            "| 담당 | 실제 시작 시각 | 계기 | 전달한 기억 | 대화 번호 |",
            "|---|---|---|---|---|",
        ]
        causes = {
            "goal": "목표 수립",
            "morning": "아침 후속 업무",
            "commit": "커밋",
            "question": "필수 질문",
        }
        for entry in c["trace"]:
            if entry["kind"] == "start":
                ids = ", ".join(str(numbers[i, k]) for k in entry["seen"]) or "없음"
                lines.append(
                    f"| {entry['name']} | {entry['at'][11:19]} | {', '.join(causes[k] for k in entry['reason'])} | {entry['notes']}건 | {ids} |"
                )
        lines += ["", "### 새 대화", ""]
        messages = [m for m in f["letters"] if m["sent_in"]]
        if not messages:
            lines += ["새로 보낸 말이 없습니다.", ""]
        for m in messages:
            num = numbers[i, m["id"]]
            part = (
                f"{numbers[i, m['reply_to']]}번에 답글"
                if m["reply_to"]
                else "먼저 연락"
            )
            state = (
                f"{seen[num]}차 업무에서 처리"
                if num in seen
                else "다음 업무에 전달 예정"
            )
            lines += [
                f"**{num}. {m['author']} → {m['to']}** · {part} · {state}",
                "",
                block(m["text"]),
                "",
            ]
        lines += ["### 각자의 목표와 업무", ""]
        for before, after in zip(
            c["input"]["previous"]["people"], f["saved"]["people"]
        ):
            lines += [
                f"#### {after['name']}",
                "",
                "장기 목표",
                "",
                block(after["goal"]),
                "",
                "완료 기준",
                "",
                block(after["measure"]),
                "",
            ]
            if before["next_step"]:
                lines += ["이어받은 일", "", block(before["next_step"]), ""]
            lines += [
                "작업 결과",
                "",
                block(after["work"]),
                "",
                "다음 일",
                "",
                block(after["next_step"] or "관련 이벤트 대기"),
                "",
            ]
    return "\n".join(lines)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    init = commands.add_parser("new", help="enroll this branch without model calls")
    init.add_argument("--since", help="optional full first-parent baseline SHA")
    init.add_argument(
        "--demo", action="store_true", help="allow one isolated calendar advance"
    )
    for name in ("tick", "tomorrow", "watch", "verify", "show", "compare"):
        cmd = commands.add_parser(name)
        cmd.add_argument("id")
    args = parser.parse_args()
    if args.action == "new":
        print(make_folder(Profiles(), args.since, args.demo))
        return 0
    folder = location(args.id)
    if args.action == "verify":
        print(encode(verify(folder)))
        return 0
    if args.action == "compare":
        print(encode(compare_first(folder)))
        return 0
    if args.action == "show":
        print(report(folder, load(folder)))
        return 0
    if args.action == "watch" and load(folder)["demo"]:
        raise Failed("demo_not_watchable")
    profiles = Profiles()
    while True:
        frame = tick(folder, profiles, tomorrow=args.action == "tomorrow")
        if frame["status"] != "closed":
            return 1
        if args.action != "watch":
            return 0
        time.sleep(60)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (Exception, KeyboardInterrupt) as exc:
        sys.exit("stopped: " + error_code(exc))
