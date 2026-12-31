"""Render owner-only timelines from completed cycles without contacting providers."""

from collections import Counter
from html import escape

from project import date_at


def cell(value):
    # Model text must not introduce links, images, formatting or extra rows.
    plain = escape(" ".join(str(value).split()), quote=False)
    return "".join(f"&#{ord(c)};" if c in "\x60*_|[]~\\" else c for c in plain)


def row(*items):
    return "| " + " | ".join(cell(x) for x in items) + " |"


def overview(turns):
    daily = {}
    influences = []
    practice = {}
    delayed = []
    for cycle, turn in enumerate(turns, 1):
        frame = turn["output"]
        by_name = {u["name"]: u for u in frame["influences"]}
        results = {
            e["value"]["result"]["ticket"]: e["value"]
            for e in turn["trace"]
            if e["kind"] == "finish"
        }
        for start in turn["trace"]:
            if start["kind"] != "start":
                continue
            name = start["name"]
            stamp = date_at(start["clock"])
            day = stamp.date().isoformat()
            key = (day, name)
            if key not in daily:
                daily[key] = dict(tasks=0, rest=0, answers=0, topic="", peers=[])
            record = daily[key]
            activity = results[start["ticket"]]
            letters = [m for m in frame["letters"] if m["sent_in"] == start["ticket"]]
            record["peers"].extend(m["to"] for m in letters if not m["reply_to"])
            record["answers"] += sum(
                bool(
                    m["reply_to"]
                    and m["read_in"]
                    and frame["letters"][m["reply_to"] - 1]["answered_by"] == m["id"]
                )
                for m in letters
            )
            if not activity["ideas"]:
                continue
            if start["clock"] > start["scheduled"]:
                planned = date_at(start["scheduled"])
                delay = (start["clock"] - start["scheduled"]) // 1000
                delayed.append(
                    row(
                        f"{cycle}회 {name}",
                        planned.strftime("%m-%d %H:%M:%S"),
                        stamp.strftime("%m-%d %H:%M:%S"),
                        f"{delay // 3600}시간 {(delay // 60) % 60}분 {delay % 60}초",
                    )
                )
            idea = activity["ideas"][0]
            record["topic"] = idea["interest"]
            if not idea["task"]:
                record["rest"] += 1
                continue
            record["tasks"] += 1
            skill = activity["skill"]
            uses = practice.setdefault((name, skill), dict(days=set(), cycles=[]))
            uses["days"].add(day)
            uses["cycles"].append(str(cycle))
            if name in by_name:
                impact = by_name[name]
                previous = impact["prior"]
                where = f"{previous['cycle']}회" if previous["cycle"] else "이전 기록"
                relation = "받음" if previous["received"] else "보냄"
                reference = (
                    f"{previous['peer']} · {where} {previous['answer']}번 {relation}"
                )
                peers = ", ".join(
                    dict.fromkeys(m["to"] for m in letters if not m["reply_to"])
                )
                influences.append(
                    row(
                        f"{cycle}회 {name}",
                        reference,
                        impact["effect"],
                        peers or "새 연락 없음",
                    )
                )
    if not daily:
        return []
    rows = [
        "## 날짜별 활동",
        "",
        "관심사는 그날 마지막으로 직접 선택한 내용을 표시한다. 첫 연락은 답글을 제외하고, 답변 수는 상대가 실제로 처리한 필수 답만 센다.",
        "",
        row(
            "한국 날짜", "이름", "과제 / 휴식", "관심사", "먼저 연락한 상대", "답변 수"
        ),
        "|---|---|---|---|---|---|",
    ]
    for (day, name), item in sorted(daily.items()):
        peers = ", ".join(f"{k} {n}회" for k, n in Counter(item["peers"]).items())
        rows.append(
            row(
                day,
                name,
                f"{item['tasks']} / {item['rest']}",
                item["topic"] or "수신 대응",
                peers or "없음",
                item["answers"],
            )
        )
    if delayed:
        rows += [
            "",
            "## 늦게 시작한 개인 활동",
            "",
            row("회차와 이름", "희망 시각", "활동 시각", "지연 시간"),
            "|---|---|---|---|",
            *delayed,
        ]
    if practice:
        rows += [
            "",
            "## 과제에 적용한 방법",
            "",
            row("이름", "방법", "활동 일수", "과제 수", "근거 회차"),
            "|---|---|---|---|---|",
        ]
        for (name, skill), uses in sorted(
            practice.items(), key=lambda pair: pair[0][0]
        ):
            rows.append(
                row(
                    name,
                    skill,
                    len(uses["days"]),
                    len(uses["cycles"]),
                    ", ".join(uses["cycles"]),
                )
            )
    if influences:
        rows += [
            "",
            "## 이전 경험을 언급한 선택",
            "",
            "본인이 근거로 든 대화와 그때 실제로 보낸 첫 연락을 함께 표시한다. 이전에 도움을 준 상대와 달라질 수 있다.",
            "",
            row(
                "회차와 이름",
                "이전 답변",
                "본인이 설명한 변화",
                "이번에 먼저 연락한 상대",
            ),
            "|---|---|---|---|",
            *influences,
        ]
    return rows + [""]
