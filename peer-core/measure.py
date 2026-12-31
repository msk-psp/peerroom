"""Offline benchmarks of the shared scheduling subset, with no model or live profile calls."""

import argparse
from datetime import datetime
import gc
import hashlib
import json
from pathlib import Path
import py_compile
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parent
PEER = Path.home() / ".local/bin/agent-peer"
TOOL = ROOT / ".tools/home/.blood/default/blood"
NAMES = ("미로", "루나", "테오")
T0 = 1798680000
TICKET_NAMES = (*NAMES, "미로", "테오")


def workload(n):
    members = [
        dict(
            name=k,
            task="승인 상태 확인",
            may_start=True,
            contacts=[j for j in NAMES if j != k],
        )
        for k in NAMES
    ]
    events = [
        dict(id=i + 1, name=k, kind="task", at=(T0 + i) * 1000, text="승인 상태 확인")
        for i, k in enumerate(NAMES)
    ]
    plan = dict(
        setup=dict(topic="알림 조건", members=members, limit=12),
        events=events,
        notebooks=[dict(name=k, notes=[]) for k in NAMES],
        now=T0 * 1000,
    )
    steps = []
    for i, owner in enumerate(TICKET_NAMES):
        at = (T0 + min(i, 2)) * 1000
        if i in (1, 2):
            steps.append(dict(kind="time", now=at, events=[], submissions=[]))
        mail = []
        if i == 2:
            mail = [
                dict(
                    to="미로",
                    text="변경 시 바로 알릴까요?",
                    reply_to=0,
                    needs_reply=True,
                )
            ]
        if i == 3:
            mail = [
                dict(
                    to="테오", text="변경 즉시 알립니다.", reply_to=1, needs_reply=False
                )
            ]
        result = dict(ticket=i + 1, work=f"{owner} 처리 {i}", done=True, mail=mail)
        steps.append(
            dict(
                kind="finish",
                now=at,
                events=[],
                submissions=[dict(result=result, memory=f"업무 결정 {i}", after_s=0)],
            )
        )
    return dict(plan=plan, steps=steps, loops=n)


def baseline(old, trial):
    # Translate the same five outcomes before starting the timer. The old
    # implementation serves four profiles. Remove only its unused fourth one.
    names = {name: key for key, name in old.PEOPLE.items() if name in NAMES}
    if tuple(names) != NAMES:
        raise ValueError("incompatible peer.workday")
    events = trial["plan"]["events"]
    results = []
    for signal in trial["steps"]:
        if signal["kind"] != "finish":
            continue
        v = signal["submissions"][0]
        outcome = v["result"]
        mail = outcome["mail"][0] if outcome["mail"] else {}
        result = dict(
            summary=outcome["work"],
            memory=v["memory"],
            next="",
            hours=1,
            to=mail.get("to", ""),
            message=mail.get("text", ""),
        )
        results.append(
            (signal["now"] // 1000, names[TICKET_NAMES[len(results)]], result)
        )

    def exercise():
        state = old._new(T0)
        del state["people"]["p4"]
        for e in events:
            actor = state["people"][names[e["name"]]]
            actor["due"] = e["at"] // 1000
            actor["tasks"] = [e["text"]]
        for now, expected, result in results:
            key, incoming = old._choose(state, (), now)
            if key != expected:
                raise RuntimeError("different dispatch order")
            state["calls"] += 1
            state["people"][key]["calls"] += 1
            old._apply(state, key, incoming, result, now)
        if (
            len(state["mail"]) != 2
            or any(m["status"] != "read" for m in state["mail"])
            or old._choose(state, (), now) is not None
        ):
            raise RuntimeError("incomplete fixture")
        return state["calls"]

    return exercise


def stats(values):
    ordered = sorted(values)
    return {
        "n": len(values),
        "median": round(statistics.median(values), 4),
        "min": round(ordered[0], 4),
        "max": round(ordered[-1], 4),
    }


def session_cost(day_id):
    """Intervals overlap. Report the union rather than summing parallel calls."""
    import workday

    folder = workday.folder_for(day_id)
    workday.inspect_day(folder)
    data = workday.load(folder)
    when = datetime.fromisoformat
    elapsed = sum(
        (when(p["ended"]) - when(p["at"])).total_seconds() for p in data["processes"]
    )
    updates = [e for e in data["log"] if e["op"] == "signal"]
    pipe = [e["elapsed_ns"] / 1e6 for e in updates]
    started = {e["ticket"]: when(e["at"]) for e in data["log"] if e["op"] == "start"}
    spans = sorted(
        (started[e["signal"]["submissions"][0]["result"]["ticket"]], when(e["at"]))
        for e in updates
        if e["signal"]["kind"] == "finish"
    )
    end = spans[0][0]
    active = 0
    for begin, finish in spans:
        active += max(0, (finish - max(begin, end)).total_seconds())
        end = max(end, finish)
    return dict(
        live_seconds=round(elapsed, 3),
        calls=len(spans),
        any_client_seconds=round(active, 3),
        signal_total_ms=round(sum(pipe), 4),
        signal_ms=stats(pipe),
    )


def wire(rounds):
    from bridge import engine

    sample = workload(1)
    total = []
    for _ in range(rounds):
        start = time.perf_counter_ns()
        with engine(ROOT / "core/peer_day") as send:
            send(sample["plan"])
            for step in sample["steps"]:
                frame = send(step)
        total.append((time.perf_counter_ns() - start) / 1e6)
        if (
            frame["status"] != "closed"
            or frame["calls"] != 5
            or len(frame["letters"]) != 2
            or frame["letters"][1]["read_in"] != 5
        ):
            raise RuntimeError("transport outcome mismatch")
    return stats(total)


def timing(n, rounds):
    sys.path.insert(0, str(PEER))
    from peer import workday as old

    trial = workload(n)
    execute = baseline(old, trial)
    buf = (json.dumps(trial, ensure_ascii=False, separators=(",", ":")) + "\n").encode()

    def native():
        out = subprocess.run(
            [ROOT / "core/peer_bench"],
            input=buf,
            stdout=subprocess.PIPE,
            check=True,
            env={"LANG": "en_US.UTF-8"},
        )
        return int(out.stdout) / n / 1000

    def python():
        start = time.perf_counter_ns()
        count = sum(execute() for _ in range(n))
        elapsed = time.perf_counter_ns() - start
        if count != 5 * n:
            raise RuntimeError("fixture mismatch")
        return elapsed / n / 1000

    native()
    python()
    paired = []
    for i in range(rounds):
        gc.collect()
        a, b = (native, python) if i % 2 == 0 else (python, native)
        paired.append({a.__name__: a(), b.__name__: b()})
    blood = stats([p["native"] for p in paired])
    py = stats([p["python"] for p in paired])
    return dict(
        loops=n,
        blood_us=blood,
        original_python_us=py,
        ratio_of_medians=round(py["median"] / blood["median"], 3),
        paired_us=paired,
    )


def build(trials):
    compiler = TOOL if TOOL.is_file() else Path(shutil.which("blood")).resolve()
    samples = {k: [] for k in ("clean", "unchanged", "edit", "python_bytecode")}
    with ZipFile(PEER) as z:
        code = z.read("peer/workday.py")
    for _ in range(trials):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            src = root / "src"
            for sub in (src, root / "home", root / "tmp"):
                sub.mkdir()
            for f in (ROOT / "core").glob("*.blood"):
                shutil.copyfile(f, src / f.name)
            env = dict(
                HOME=str(root / "home"),
                TMPDIR=str(root / "tmp"),
                PATH="/usr/bin:/bin:/usr/sbin:/sbin",
                BLOOD_TOOLCHAIN="local",
                BLOOD_CALLS="off",
                BLOOD_TOOLCHAIN_AUTO="0",
                LC_ALL="en_US.UTF-8",
            )
            cmd = [
                compiler,
                "--db",
                root / "db",
                "build",
                "peer_core.daily.main",
                "--release",
                "--offline",
                "-o",
                "peer_day",
            ]
            for key in ("clean", "unchanged", "edit"):
                if key == "edit":
                    target = src / "workday.blood"
                    s = target.read_text()
                    if s.count('"invalid_clock"') != 1:
                        raise RuntimeError("benchmark edit target changed")
                    target.write_text(
                        s.replace('"invalid_clock"', '"invalid_clock_bench"')
                    )
                start = time.perf_counter_ns()
                subprocess.run(
                    cmd, cwd=src, env=env, check=True, stdout=subprocess.PIPE
                )
                samples[key].append((time.perf_counter_ns() - start) / 1e6)
            module = root / "workday.py"
            module.write_bytes(code)
            start = time.perf_counter_ns()
            py_compile.compile(str(module), doraise=True)
            samples["python_bytecode"].append((time.perf_counter_ns() - start) / 1e6)
    return {key: stats(values) for key, values in samples.items()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--builds", type=int, default=5)
    parser.add_argument("--rounds", type=int, default=16)
    parser.add_argument("--loops", type=int, default=2000)
    parser.add_argument("--run", help="also summarize timing from one existing workday")
    args = parser.parse_args()
    if (
        not sys.flags.isolated
        or not 1 <= args.loops <= 100000
        or args.rounds <= 0
        or args.rounds % 2
    ):
        parser.error(
            "use isolated Python with positive loops and an even number of rounds"
        )
    sys.path.insert(0, str(ROOT))
    result = {
        "python": sys.version.split()[0],
        "peer": hashlib.sha256(PEER.read_bytes()).hexdigest(),
    }
    if args.builds > 0:
        result["build_ms"] = build(args.builds)
    result["runtime"] = timing(args.loops, args.rounds)
    result["day_process_and_io_ms"] = wire(args.rounds)
    if args.run:
        result["real_run"] = session_cost(args.run)
    print(json.dumps(result, indent=2))
