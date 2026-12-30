import SwiftUI
import Darwin

struct QuestionMember: Codable, Identifiable, Equatable {
    let id, revision, name, specialty, provider, mode: String
    let start, installed: Bool
    var engine: String { provider == "gemini" ? "Gemini" : "Codex" }
    var reference: [String: String] { ["id": id, "revision": revision] }

    func blocked(_ select: Bool) -> String? {
        if mode == "off" { return "참여 꺼짐" }
        if mode != "auto" { return "전송 승인 필요" }
        if !installed { return "CLI 설치 필요" }
        if select && !start { return "답장 전용" }
        return nil
    }
}

struct QuestionEvent: Codable {
    struct Reason: Codable { let answer, text: String }
    struct Ballot: Codable { let counts: [String: Int], reasons: [Reason] }
    let event: String
    var profiles: [QuestionMember]?
    var phase, side, from, text, line, reason, winner: String?
    var ready, waiting, checked: [String]?
    var results, drafts, answers, debate, errors: [String: String]?
    var feedback: [String: [String]]?
    var runoff: [String]?
    var rounds: [Ballot]?
    var counts: [String: Int]?
}

enum QuestionEngine {
    struct Request: Encodable {
        let action: String
        var mode, topic: String?
        var members: [[String: String]]?
    }

    // Use the interpreter chosen during CLI installation. Never run a shell or
    // substitute a peer's command. Only the app's own signed resource is loaded.
    static func process(home: URL, engine: URL) throws -> Process {
        let cli = home.appendingPathComponent(".local/bin/agent-peer")
        var info = stat()
        guard lstat(cli.path, &info) == 0, info.st_uid == getuid(),
              info.st_mode & S_IFMT == S_IFREG, info.st_mode & 0o022 == 0
        else { throw CocoaError(.fileReadNoPermission) }
        let file = try FileHandle(forReadingFrom: cli)
        defer { try? file.close() }
        let header = try file.read(upToCount: 1024) ?? Data()
        guard let line = String(data: header.prefix(while: { $0 != 10 }), encoding: .utf8),
              line.hasPrefix("#!/"), line.hasSuffix(" -I") else { throw CocoaError(.fileReadCorruptFile) }
        let python = String(line.dropFirst(2).dropLast(3))
        guard URL(fileURLWithPath: python).lastPathComponent.hasPrefix("python") else {
            throw CocoaError(.fileReadCorruptFile)
        }
        let process = Process()
        process.executableURL = URL(fileURLWithPath: python)
        process.arguments = ["-I", "-u", engine.path]
        process.environment = [
            "HOME": home.path, "USER": NSUserName(), "LANG": "en_US.UTF-8",
            "PATH": home.path + "/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
        ]
        process.currentDirectoryURL = home
        process.standardError = FileHandle.nullDevice
        return process
    }
}

@MainActor
final class QuestionSession: ObservableObject {
    @Published var topic = ""
    @Published var select = false
    @Published var profiles: [QuestionMember] = []
    @Published var picked: [QuestionMember] = []
    @Published var loading = false
    @Published var running = false
    @Published var stopping = false
    @Published var started: Date?
    @Published var elapsed = 0
    @Published var phase = "start"
    @Published var ready = Set<String>()
    @Published var waiting = Set<String>()
    @Published var checked = Set<String>()
    @Published var failed: String?
    @Published var error: String?
    @Published var posts: [QuestionEvent] = []
    @Published var progress = ""
    @Published var result: QuestionEvent?
    @Published private(set) var recordID: UUID?
    @Published private(set) var saveFailed = false
    private var partial: QuestionEvent?
    let archive: QuestionArchive
    private var process: Process?
    private let home: URL
    private let engine: URL?

    init(home: URL = FileManager.default.homeDirectoryForCurrentUser,
         engine: URL? = Bundle.main.url(forResource: "questions", withExtension: "pyz")) {
        self.home = home
        self.archive = QuestionArchive(home: home)
        self.engine = engine
    }

    static let stages = ["draft", "review", "debate", "revise", "vote", "runoff", "revote"]
    static let titles = ["start": "참여자 확인 중", "free": "자유 토론 중", "summary": "최종 의견 작성 중",
                         "draft": "독립 답변 생성 중", "review": "다른 답변 평가 중", "debate": "반론 작성 중",
                         "revise": "답변 수정 중", "vote": "투표 중", "runoff": "결선 토론 중", "revote": "결선 투표 중"]
    var title: String {
        if stopping { return "중단 중" }
        if running { return Self.titles[phase] ?? "진행 중" }
        if let result { return select ? (result.winner == nil ? "과반 미달" : "선정 완료") : "토론 완료" }
        return error == nil ? "새 질문" : "질문 중단"
    }
    var trimmed: String { topic.trimmingCharacters(in: .whitespacesAndNewlines) }
    var valid: Bool {
        !loading && !running && !trimmed.isEmpty && topic.unicodeScalars.count <= 2000 &&
        ((select ? 3 : 2)...4).contains(picked.count) && picked.contains { $0.start } &&
        picked.allSatisfy { $0.blocked(select) == nil && profiles.contains($0) }
    }

    func load() {
        guard !loading, !running, started == nil else { return }
        loading = true
        error = nil
        Task { await execute(.init(action: "profiles")) }
    }

    var record: QuestionRecord? {
        guard let recordID, let started else { return nil }
        return QuestionRecord(
            id: recordID, started: started, elapsed: running ? max(0, Int(-started.timeIntervalSinceNow)) : elapsed,
            topic: trimmed, members: picked.map(\.name), select: select, phase: phase, posts: posts,
            output: result ?? partial, error: error)
    }

    func save() {
        guard let record else { return }
        do {
            try archive.save(record)
            saveFailed = false
        } catch { saveFailed = true }
    }

    func delete(_ id: UUID) throws {
        guard recordID != id || !running else { throw CocoaError(.fileWriteNoPermission) }
        try archive.delete(id)
        if recordID == id { reset(clear: true, reload: false) }
    }

    func ask() {
        guard valid else { return }
        running = true
        started = Date()
        phase = "start"
        error = nil
        recordID = UUID()
        save()
        guard !saveFailed else {
            running = false
            started = nil
            recordID = nil
            error = "기록을 저장할 수 없어 질문을 보내지 않았습니다. 이 Mac의 저장 공간과 권한을 확인하세요."
            return
        }
        let input = QuestionEngine.Request(action: "ask", mode: select ? "select" : "free",
                                           topic: trimmed, members: picked.map(\.reference))
        Task { await execute(input) }
    }

    func reset(clear: Bool, reload: Bool = true) {
        guard !running else { return }
        recordID = nil
        saveFailed = false
        partial = nil
        error = nil
        if clear { topic = "" }
        started = nil
        result = nil
        failed = nil
        ready = []
        waiting = []
        checked = []
        posts = []
        progress = ""
        if reload { load() }
    }

    func stop() {
        guard running, !stopping else { return }
        stopping = true
        if let process, process.isRunning { process.terminate() }
    }

    private func execute(_ request: QuestionEngine.Request) async {
        defer {
            if let started { elapsed = Int(-started.timeIntervalSinceNow) }
            if stopping { result = nil; error = "중단했습니다. 최종 결과를 확정하지 않았습니다." }
            if request.action == "ask" { save() }
            process = nil
            running = false
            stopping = false
            loading = false
        }
        guard !stopping else { return }
        do {
            guard let engine
            else { throw CocoaError(.fileNoSuchFile) }
            let task = try QuestionEngine.process(home: home, engine: engine)
            process = task
            let input = Pipe(), output = Pipe()
            task.standardInput = input
            task.standardOutput = output
            let data = try JSONEncoder().encode(request)
            try task.run()
            try await Task.detached {
                defer { try? input.fileHandleForWriting.close() }
                try input.fileHandleForWriting.write(contentsOf: data)
            }.value
            var received = false
            for try await line in output.fileHandleForReading.bytes.lines {
                let event = try JSONDecoder().decode(QuestionEvent.self, from: Data(line.utf8))
                if !stopping { accept(event) }
                received = received || ["profiles", "error", "end"].contains(event.event)
            }
            if !received { throw CocoaError(.fileReadUnknown) }
        } catch {
            if let process, process.isRunning { process.terminate() }
            self.error = "실행기를 열 수 없습니다. Python 3.11 이상과 agent-peer 설치를 확인하세요."
        }
    }

    func accept(_ event: QuestionEvent) {
        switch event.event {
        case "profiles":
            profiles = (event.profiles ?? []).sorted { $0.name < $1.name }
            picked.removeAll { !profiles.contains($0) }
        case "phase", "live":
            phase = event.phase ?? "start"
            ready = Set(event.ready ?? [])
            checked = Set(event.checked ?? [])
            waiting = Set(event.waiting ?? [])
        case "ready": if let side = event.side { ready.insert(side) }
        case "failed": failed = event.side
        case "checkpoint":
            var snapshot = partial ?? QuestionEvent(event: "checkpoint")
            snapshot.drafts = event.drafts ?? snapshot.drafts
            snapshot.feedback = event.feedback ?? snapshot.feedback
            snapshot.debate = event.debate ?? snapshot.debate
            snapshot.answers = event.answers ?? snapshot.answers
            snapshot.rounds = event.rounds ?? snapshot.rounds
            snapshot.runoff = event.runoff ?? snapshot.runoff
            partial = snapshot
        case "post": posts.append(event)
        case "progress": progress = event.line ?? ""
        case "tally": progress = "투표 집계  ·  " + Self.tally(event.counts ?? [:])
        case "end" where event.reason == "closed": result = event
        case "end", "error":
            let cause = event.errors?.first { $0.value != "cancelled" }
            if let cause { failed = cause.key }
            error = Self.message(cause?.value ?? event.reason ?? "")
        default: break
        }
        if ["phase", "live", "checkpoint", "post", "end", "error"].contains(event.event) { save() }
    }

    static func tally(_ counts: [String: Int]) -> String {
        counts.keys.sorted().map { "\($0) \(counts[$0] ?? 0)표" }.joined(separator: "   ·   ")
    }

    static func message(_ code: String) -> String {
        switch code {
        case "contact_denied": return "서로 연락을 허용한 에이전트만 함께 참여할 수 있습니다."
        case "settings_changed", "unknown_profile": return "참여자 설정이 바뀌었습니다. 목록을 새로 고친 뒤 다시 선택하세요."
        case "existing_session": return "이미 다른 작업창에서 활동 중인 참여자가 있습니다."
        case "review_required", "reply_only", "no_initiator": return "참여자별 자동 전송과 먼저 발언하기 설정을 확인하세요."
        case "missing_client", "python_version": return "모델 CLI와 Python 3.11 이상이 필요합니다."
        case "quota": return "모델 사용량 한도에 도달했습니다."
        case "authentication", "not logged in", "permission": return "모델 CLI 로그인과 실행 권한을 확인하세요."
        case "invalid_vote", "invalid_revote": return "유효하지 않은 표가 있어 선정하지 않았습니다."
        case "invalid_review": return "평가 형식이나 평가 대상이 올바르지 않습니다."
        case "timeout", "timed out", "expired": return "응답 제한 시간을 넘겼습니다."
        case "invalid_text": return "질문의 길이와 특수 문자를 확인하세요."
        case "no_discussion", "early_exit": return "서로 발언을 주고받지 못했습니다. agent_peer MCP 연결을 확인하세요."
        default: return "응답을 끝까지 받지 못했습니다. 모델 CLI와 Peer 연결 상태를 확인하세요."
        }
    }

    func status(_ side: String) -> String {
        if side == failed { return "응답 실패" }
        if stopping { return "중단 중" }
        if !running { return result == nil ? "중단됨" : "완료" }
        if ready.contains(side) { return phase == "summary" ? "작성 완료" : "제출 완료 · 대기" }
        if phase == "summary" { return side == "p1" ? "종합 답변 생성 중" : "최종 의견 작성 중" }
        if phase == "free" {
            if waiting.contains(side) { return "종료 제안 · 대기" }
            if !checked.contains(side) { return "첫 응답 대기" }
            return "의견 교환 중"
        }
        return title
    }
}

struct QuestionView: View {
    @ObservedObject var session: QuestionSession
    private var tint: Color { session.select ? .teal : .indigo }
    private var columns: [GridItem] { Array(repeating: GridItem(.flexible(), spacing: 10), count: 2) }

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                Label(session.started == nil ? "새 질문" : (session.select ? "상호 평가·선정" : "자유 토론"),
                      systemImage: session.select ? "checkmark.seal" : "bubble.left.and.bubble.right")
                    .font(.title2.bold())
                Spacer()
                if session.running {
                    Button("중단", systemImage: "stop.fill") { session.stop() }
                        .disabled(session.stopping).buttonStyle(.bordered).tint(.red)
                } else if session.started != nil {
                    Button("다시 편집") { session.reset(clear: false) }
                    Button("새 질문", systemImage: "plus") { session.reset(clear: true) }.buttonStyle(.borderedProminent)
                }
            }.padding(.horizontal, 24).padding(.vertical, 17)
            Divider()
            ScrollView {
                VStack(alignment: .leading, spacing: 18) {
                    if session.started == nil {
                        composer
                    } else if let record = session.record {
                        Text(verbatim: record.topic).font(.headline).textSelection(.enabled)
                        timeline
                        if session.saveFailed {
                            HStack {
                                Label("최신 내용이 저장되지 않았습니다.", systemImage: "exclamationmark.triangle")
                                    .foregroundStyle(.orange)
                                Button("저장 다시 시도") { session.save() }
                            }
                        } else if !session.running {
                            Label("그룹 질문 기록에 저장됨", systemImage: "checkmark.circle")
                                .font(.callout).foregroundStyle(.secondary)
                        }
                        QuestionTranscript(record: record, live: session.running)
                    }
                    if let error = session.error {
                        Label(error, systemImage: "exclamationmark.circle").foregroundStyle(.orange)
                    }
                }.frame(maxWidth: 840, alignment: .leading).padding(24).frame(maxWidth: .infinity)
            }
        }
        .onAppear { if session.started == nil { session.load() } }
        .onChange(of: session.select) { _, value in
            session.picked.removeAll { $0.blocked(value) != nil }
        }
    }

    private func mode(_ select: Bool) -> some View {
        let active = session.select == select
        let color: Color = select ? .teal : .indigo
        return Button { session.select = select } label: {
            VStack(alignment: .leading, spacing: 7) {
                HStack {
                    Label(select ? "상호 평가·선정" : "자유 토론", systemImage: select ? "checkmark.seal" : "text.bubble")
                        .font(.headline)
                    Spacer()
                    Image(systemName: active ? "checkmark.circle.fill" : "circle")
                        .foregroundStyle(active ? color : Color.secondary)
                }
                Text(select ? "3~4명  ·  익명 평가 후 과반으로 선정" : "2~4명  ·  첫 참여자가 의견과 이견 정리")
                    .font(.callout).foregroundStyle(.secondary)
            }.padding(14).frame(maxWidth: .infinity, alignment: .leading)
                .background(color.opacity(active ? 0.09 : 0.02), in: RoundedRectangle(cornerRadius: 12))
                .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(active ? color : .secondary.opacity(0.22), lineWidth: active ? 1.5 : 1))
                .contentShape(Rectangle())
        }.buttonStyle(.plain).accessibilityAddTraits(active ? .isSelected : [])
    }

    private func profile(_ member: QuestionMember) -> some View {
        let index = session.picked.firstIndex(of: member)
        let reason = member.blocked(session.select)
        return Button {
            if let index { session.picked.remove(at: index) }
            else if session.picked.count < 4 { session.picked.append(member) }
        } label: {
            HStack(spacing: 9) {
                Image(systemName: index == nil ? "circle" : "checkmark.circle.fill")
                    .font(.title3).foregroundStyle(index == nil ? Color.secondary : tint)
                VStack(alignment: .leading, spacing: 3) {
                    Text(verbatim: member.name).fontWeight(.medium)
                    Text(verbatim: reason ?? "\(member.engine) · \(member.specialty)")
                        .foregroundStyle(.secondary).font(.caption)
                }.lineLimit(1)
                Spacer()
                if !session.select && index == 0 { Text("종합").font(.caption).foregroundStyle(tint) }
            }.padding(10).contentShape(Rectangle())
                .background(.quaternary.opacity(0.5), in: RoundedRectangle(cornerRadius: 10))
        }.buttonStyle(.plain).disabled(reason != nil || (index == nil && session.picked.count == 4))
            .accessibilityAddTraits(index == nil ? [] : .isSelected)
    }

    @ViewBuilder private var composer: some View {
        HStack(spacing: 10) { mode(false); mode(true) }
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text("참여자").font(.headline)
                Text("\(session.picked.count) / 4").font(.callout.monospacedDigit()).foregroundStyle(.secondary)
                Spacer()
                if session.loading { ProgressView().controlSize(.small) }
                Button("새로 고침", systemImage: "arrow.clockwise") { session.load() }
                    .labelStyle(.iconOnly).buttonStyle(.borderless).disabled(session.loading)
            }
            LazyVGrid(columns: columns, spacing: 10) {
                ForEach(session.profiles) { profile($0) }
            }
            if session.profiles.isEmpty && !session.loading {
                Text("터미널에서 ~/.local/bin/agent-peer gui를 열고 ‘내 에이전트’에 프로필을 등록하세요.")
                    .foregroundStyle(.secondary).textSelection(.enabled)
            } else if !session.picked.isEmpty && !session.picked.contains(where: { $0.start }) {
                Text("먼저 발언할 수 있는 참여자가 필요합니다.").foregroundStyle(.orange)
            }
        }
        VStack(alignment: .leading, spacing: 10) {
            Text("함께 답할 질문").font(.headline)
            TextField("선택한 에이전트에게 보낼 질문을 입력하세요", text: $session.topic, axis: .vertical)
                .textFieldStyle(.plain).font(.body).lineLimit(4...8).padding(13)
                .background(Color(nsColor: .textBackgroundColor), in: RoundedRectangle(cornerRadius: 12))
                .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(.secondary.opacity(0.25)))
            HStack {
                Text(session.select ? "본인 답 제외 · 과반 미달 시 결선 1회" : "최대 8회 발언 · 토론 종료와 합의는 별개입니다.")
                Spacer()
                Text("\(session.topic.unicodeScalars.count) / 2000").monospacedDigit()
                    .foregroundStyle(session.topic.unicodeScalars.count > 2000 ? Color.red : .secondary)
            }.font(.callout).foregroundStyle(.secondary)
        }
        Divider()
        HStack(spacing: 18) {
            VStack(alignment: .leading, spacing: 4) {
                Text(session.select ? "선택한 모델을 1인당 5회, 결선 시 7회 호출합니다." : "선택한 모델을 각각 새 세션에서 실행합니다.")
                Text("모델 사용량이 발생합니다. 1:1 기록은 공유하지 않습니다.")
            }.font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            Spacer()
            Button("질문하기", systemImage: "arrow.up.circle.fill") { session.ask() }
                .keyboardShortcut(.return, modifiers: [.command]).controlSize(.large)
                .buttonStyle(.borderedProminent).tint(tint).disabled(!session.valid)
        }
        Label("질문과 결과는 직접 삭제할 때까지 이 Mac의 ‘그룹 질문 기록’에 보관합니다.", systemImage: "lock")
            .font(.caption).foregroundStyle(.secondary)
    }

    private var timeline: some View {
        VStack(alignment: .leading, spacing: 13) {
            HStack {
                if session.running { ProgressView().controlSize(.small) }
                else {
                    Image(systemName: session.result == nil ? "stop.circle" :
                            (session.select && session.result?.winner == nil ? "equal.circle" : "checkmark.circle.fill"))
                        .foregroundStyle(tint)
                }
                Text(session.title).font(.headline)
                if session.running && session.select && session.phase != "start" {
                    Text("\(session.ready.count)/\(session.picked.count)명 제출").font(.callout).foregroundStyle(.secondary)
                }
                Spacer()
                if let started = session.started, session.running {
                    Text(started, style: .timer).monospacedDigit().foregroundStyle(.secondary)
                        .multilineTextAlignment(.trailing).frame(width: 74)
                } else { Text("\(session.elapsed)초 소요").foregroundStyle(.secondary) }
            }
            if session.select {
                let phases = QuestionSession.stages
                let current = phases.firstIndex(of: session.phase) ?? -1
                HStack(spacing: 5) {
                    ForEach(0..<(current >= 5 ? 7 : 5), id: \.self) { index in
                        VStack(spacing: 5) {
                            Capsule().fill(index <= current ? tint : Color.secondary.opacity(0.18)).frame(height: 4)
                            Text(["독립 답변", "상호 평가", "반론", "수정", "투표", "결선 토론", "재투표"][index])
                                .font(.caption).fontWeight(index == current ? .bold : .regular)
                                .foregroundStyle(index == current ? Color.primary : .secondary)
                        }
                    }
                }
            }
            LazyVGrid(columns: columns, spacing: 10) {
                ForEach(session.picked.indices, id: \.self) { i in
                    let side = "p\(i + 1)"
                    let submitted = session.ready.contains(side)
                    HStack {
                        if session.running && !submitted && (session.phase != "free" || !session.waiting.contains(side)) {
                            ProgressView().controlSize(.mini)
                        } else {
                            Image(systemName: session.result != nil || submitted ? "checkmark.circle.fill" :
                                    session.running ? "clock" : "minus.circle").foregroundStyle(tint)
                        }
                        Text(verbatim: session.picked[i].name).lineLimit(1)
                        Spacer()
                        Text(session.status(side)).font(.caption).foregroundStyle(.secondary)
                    }
                }
            }
            if !session.progress.isEmpty && session.running {
                Text(session.progress).font(.callout).foregroundStyle(.secondary)
            }
        }.padding(15).background(tint.opacity(0.065), in: RoundedRectangle(cornerRadius: 13))
    }

}

struct QuestionTranscript: View {
    let record: QuestionRecord
    var live = false
    private var tint: Color { record.select ? .teal : .indigo }

    @ViewBuilder private func answer(_ title: String, _ text: String) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(verbatim: title).font(.headline).foregroundStyle(tint)
            Text(verbatim: text).lineSpacing(4).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
        }.frame(maxWidth: .infinity, alignment: .leading)
    }

    @ViewBuilder private func selection(_ result: QuestionEvent) -> some View {
        let answers = result.answers ?? [:]
        if let winner = result.winner, let value = answers[winner] {
            let votes = result.rounds?.last?.counts[winner] ?? 0
            answer("선정 답변 \(winner)  ·  \(votes)/\(record.members.count)표", value)
        } else if record.complete {
            Text("결선에서도 과반에 도달한 답변이 없습니다. 후보별 답변과 이견을 비교해 보세요.")
        }
        ForEach(Array((result.rounds ?? []).enumerated()), id: \.offset) { index, round in
            VStack(alignment: .leading, spacing: 8) {
                Text((index == 0 ? "1차 투표" : "결선 투표") + "   ·   " + QuestionSession.tally(round.counts))
                    .font(.headline)
                ForEach(round.reasons.indices, id: \.self) { i in
                    let reason = round.reasons[i]
                    Text(verbatim: (reason.answer == "-" ? "기권" : reason.answer) + "  ·  " + reason.text)
                        .textSelection(.enabled)
                }
            }
        }
        if let runoff = result.runoff, !runoff.isEmpty {
            DisclosureGroup("결선 토론") {
                ForEach(runoff.indices, id: \.self) { i in
                    Text(verbatim: runoff[i]).frame(maxWidth: .infinity, alignment: .leading)
                        .textSelection(.enabled).padding(.vertical, 4)
                }
            }
        }
        let candidates = result.drafts ?? answers
        ForEach(candidates.keys.sorted(), id: \.self) { key in
            Divider()
            if key != result.winner, let revised = answers[key] { answer("답변 " + key, revised) }
            DisclosureGroup("답변 \(key) · 초안과 평가, 반론") {
                VStack(alignment: .leading, spacing: 8) {
                    if let draft = result.drafts?[key] { answer("독립 답변", draft) }
                    ForEach(Array((result.feedback?[key] ?? []).enumerated()), id: \.offset) { i, value in
                        answer("평가 \(i + 1)", value)
                    }
                    if let value = result.debate?[key] { answer("반론", value) }
                }.padding(.vertical, 8)
            }
        }
    }

    @ViewBuilder var body: some View {
        if let result = record.output, !live || record.complete {
            if record.select { selection(result) }
            else {
                ForEach((result.results ?? [:]).keys.sorted(), id: \.self) { key in
                    answer((key == "p1" ? "종합  ·  " : "개별 의견  ·  ") + record.name(key), result.results?[key] ?? "")
                }
            }
        }
        if !record.posts.isEmpty {
            Divider()
            Text("토론 기록").font(.headline)
            ForEach(record.posts.indices, id: \.self) { i in
                let post = record.posts[i]
                answer("\(i + 1)   " + record.name(post.from ?? ""), post.text ?? "")
            }
        }
    }
}
