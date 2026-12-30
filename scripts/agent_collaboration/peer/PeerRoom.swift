import SwiftUI
import Darwin

// Keep the hit area and every feedback layer on the same padded label.
struct RoomButtonStyle: ButtonStyle {
    enum Kind { case row, segment, control }
    var kind: Kind = .control
    var selected = false
    var tint: Color = .indigo

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .padding(.horizontal, kind == .row ? 11 : 9)
            .padding(.vertical, kind == .row ? 10 : 5)
            .frame(maxWidth: kind == .row ? .infinity : nil, minHeight: kind == .row ? 40 : 28)
            .modifier(Feedback(style: self, pressed: configuration.isPressed))
            .accessibilityAddTraits(selected ? .isSelected : [])
    }

    private struct Feedback: ViewModifier {
        let style: RoomButtonStyle
        let pressed: Bool
        @Environment(\.isEnabled) private var enabled
        @Environment(\.accessibilityReduceMotion) private var reduceMotion
        @State private var hovering = false

        func body(content: Content) -> some View {
            let shape = RoundedRectangle(cornerRadius: style.kind == .row ? 10 : 7, style: .continuous)
            let hover = enabled && hovering
            let accent = style.tint
            let resting = style.kind == .control ? 0.055 : 0.0
            content
                .background {
                    shape.fill(Color.primary.opacity(hover ? 0.11 : resting))
                    shape.fill(accent.opacity(pressed ? 0.36 : style.selected ? 0.19 : 0))
                    shape.strokeBorder(pressed ? accent : Color.primary.opacity(hover ? 0.24 : 0), lineWidth: 1)
                    if style.kind == .row && style.selected {
                        Capsule().fill(accent).frame(width: 3)
                            .padding(.vertical, 9).padding(.leading, 3)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                }
                .contentShape(shape)
                .onHover { hovering = $0 }
                .animation(reduceMotion ? nil : .easeOut(duration: 0.10), value: hover)
        }
    }
}

struct FollowButton: View {
    let title: String
    @Binding var isOn: Bool

    var body: some View {
        Button { isOn.toggle() } label: {
            // One target for the caption, the gap and the switch, including VoiceOver.
            Toggle(title, isOn: .constant(isOn))
                .toggleStyle(.switch).controlSize(.small).font(.caption)
                .allowsHitTesting(false).focusable(false)
        }
        .buttonStyle(RoomButtonStyle())
        .accessibilityRepresentation { Toggle(title, isOn: $isOn).toggleStyle(.switch) }
    }
}

private struct Member: Identifiable {
    let id: String, defaultName: String, role: String, engine: String, symbol: String
    let color: Color
    // Machine-specific labels stay outside the signed, replaceable app bundle.
    private static let labels = UserDefaults.standard.dictionary(forKey: "PeerTeamDisplayNames") as? [String: String] ?? [:]
    var name: String {
        guard let value = Self.labels[id]?.trimmingCharacters(in: .whitespacesAndNewlines),
              !value.isEmpty, value.count <= 24, !value.contains(where: { $0.isNewline }) else { return defaultName }
        return value
    }
}
private let members = [
    Member(id: "p1", defaultName: "Planner", role: "기획", engine: "Codex", symbol: "safari.fill", color: .indigo),
    Member(id: "p2", defaultName: "Designer", role: "사용자 경험", engine: "Gemini", symbol: "moon.stars.fill", color: .purple),
    Member(id: "p3", defaultName: "Developer", role: "개발", engine: "Codex", symbol: "hammer.fill", color: .teal),
    Member(id: "p4", defaultName: "Reviewer", role: "검증", engine: "Codex", symbol: "checkmark.seal.fill", color: .pink)
]

private struct Event: Decodable {
    let time: String, actor: String, kind: String, label: String, text: String
    var member: Member? { members.first { $0.id == actor } }
    var shortTime: String { String(time.dropFirst(11).prefix(8)) }
    var tint: Color {
        if label.contains("반려") || label.contains("실패") || label.contains("대기") || label.contains("필요") { return .orange }
        if label.contains("승인") || label.contains("통과") { return .green }
        return member?.color ?? .secondary
    }
}
private struct Round: Decodable {
    let receipts: [[String: Int]]
    let finished_by: [String]
    let reason: String
}
private struct Board: Decodable {
    let mode: String, started: String, updated: String
    var status: String, phase: String, tasks: [String: String]
    let events: [Event], rounds: [Round]
    var posts: Int { events.filter { $0.kind == "post" }.count }
    var deliveries: Int { rounds.flatMap { $0.receipts }.reduce(0) { $0 + $1.count } }
    var live: Bool { status == "running" }
    var tint: Color {
        switch status {
        case "applied","verified": return .green
        case "running": return .indigo
        case "error","interrupted","exhausted","approval_required","would_ask": return .orange
        default: return .secondary
        }
    }
    static func load() throws -> Board? {
        let fm = FileManager.default
        let root = fm.homeDirectoryForCurrentUser.appendingPathComponent(".local/state/agent-peer")
        let feed = root.appendingPathComponent("team-room.json")
        guard fm.fileExists(atPath: feed.path) else { return nil }
        guard try feed.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey]).isRegularFile == true,
              try feed.resourceValues(forKeys: [.isSymbolicLinkKey]).isSymbolicLink != true
        else { throw CocoaError(.fileReadNoPermission) }
        var board = try JSONDecoder().decode(Board.self, from: Data(contentsOf: feed))
        if board.live {
            let fd = open(root.appendingPathComponent("team.lock").path, O_RDONLY | O_NOFOLLOW)
            defer { if fd >= 0 { close(fd) } }
            if fd < 0 || flock(fd, LOCK_SH | LOCK_NB) == 0 {
                board.status = "interrupted"
                board.phase = "실행 중단"
                board.tasks = [:]
            }
        }
        return board
    }
}

private struct Portrait: View {
    let member: Member
    var body: some View {
        Image(systemName: member.symbol)
            .accessibilityHidden(true)
            .font(.system(size: 17, weight: .medium))
            .foregroundStyle(member.color)
            .frame(width: 38, height: 38)
            .background(member.color.opacity(0.13), in: Circle())
    }
}

private struct Entry: View {
    let item: Event
    var body: some View {
        if let person = item.member {
            HStack(alignment: .top, spacing: 12) {
                Portrait(member: person)
                VStack(alignment: .leading, spacing: 6) {
                    HStack(spacing: 8) {
                        Text(person.name).font(.headline)
                        Text("나 · \(person.engine)").font(.caption.weight(.medium))
                            .padding(.horizontal, 6).padding(.vertical, 2)
                            .background(person.color.opacity(0.14), in: Capsule())
                        Text(item.label).font(.caption.bold()).foregroundStyle(item.tint)
                        Text(item.shortTime).font(.caption.monospacedDigit()).foregroundStyle(.secondary)
                    }
                    if !item.text.isEmpty {
                        Text(verbatim: item.text).font(.system(size: 14)).lineSpacing(4)
                            .fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
                    }
                }.frame(maxWidth: .infinity, alignment: .leading)
            }
            .padding(12)
            .background(item.kind == "test" ? item.tint.opacity(0.075) : Color.clear,
                        in: RoundedRectangle(cornerRadius: 13))
        } else {
            HStack(alignment: .firstTextBaseline, spacing: 10) {
                Image(systemName: item.kind == "test" ? "checklist" : "circle.fill")
                    .font(.system(size: item.kind == "test" ? 12 : 6))
                    .foregroundStyle(item.tint).frame(width: 18)
                VStack(alignment: .leading, spacing: 4) {
                    Text(item.label).font(.subheadline.bold())
                    if !item.text.isEmpty {
                        Text(verbatim: item.text).foregroundStyle(.secondary).lineSpacing(3)
                            .fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
                    }
                }
                Spacer()
                Text(item.shortTime).font(.caption.monospacedDigit()).foregroundStyle(.secondary)
            }.padding(.horizontal, 14).padding(.vertical, 10)
             .background(Color.secondary.opacity(0.065), in: RoundedRectangle(cornerRadius: 10))
        }
    }
}

private enum RoomPage: Hashable {
    case all, mine(String), colleague(String), team, question, history
}

private struct RosterSection<Rows: View>: View {
    let title: String, symbol: String, tint: Color, count: Int
    var editNames: (() -> Void)? = nil
    @ViewBuilder var rows: () -> Rows
    @State private var expanded = true

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 5) {
                Button { expanded.toggle() } label: {
                    HStack(spacing: 8) {
                        Image(systemName: symbol).foregroundStyle(tint).frame(width: 18)
                        Text(title).font(.body.weight(.semibold))
                        Text("\(count)").font(.caption.bold().monospacedDigit())
                            .padding(.horizontal, 6).padding(.vertical, 2)
                            .background(tint.opacity(0.18), in: Capsule())
                        Spacer(minLength: 2)
                        Image(systemName: expanded ? "chevron.down" : "chevron.right")
                            .font(.caption.bold()).foregroundStyle(.secondary).frame(width: 12)
                    }.lineLimit(1)
                }
                .buttonStyle(RoomButtonStyle(tint: tint))
                .accessibilityLabel("\(title) \(count)")
                .accessibilityValue(expanded ? "펼쳐짐" : "접힘")
                .help("\(title) 목록 " + (expanded ? "접기" : "펼치기"))
                if let editNames {
                    Button(action: editNames) {
                        Label("이름 설정", systemImage: "pencil").labelStyle(.iconOnly)
                    }.buttonStyle(RoomButtonStyle()).help("이 Mac에서 사용할 동료 이름 설정")
                }
            }
            if expanded {
                // Scroll only overflowing rows. All three headings stay outside the scroll views.
                let list = VStack(alignment: .leading, spacing: 3, content: rows)
                    .frame(maxWidth: .infinity, alignment: .leading)
                ViewThatFits(in: .vertical) {
                    list.fixedSize(horizontal: false, vertical: true)
                    ScrollView { list }.frame(minHeight: 54)
                }
            }
        }
    }
}

private struct Lounge: View {
    @StateObject private var question = QuestionSession()
    @State private var board: Board?
    @State private var page: RoomPage = .team
    @State private var directory = RoomDirectory()
    @State private var directoryError = false
    @State private var editing: RoomDirectory?
    @State private var sharing: Colleague?
    @State private var historyLimit = 300
    @State private var exchanges = Exchanges()
    @State private var exchangeError = false
    @State private var lastCleanup = Date.distantPast
    @State private var error = false
    @State private var person: String?
    @State private var filter = 0
    @State private var follow = true
    private let timer = Timer.publish(every: 2, on: .main, in: .common).autoconnect()

    private func reload() {
        do {
            let next = try ExchangeStore.directory()
            if directory != next { directory = next }
            directoryError = false
        } catch {
            directory = RoomDirectory()
            directoryError = true
        }
        do {
            let next = try ExchangeStore.load(limit: historyLimit)
            if exchanges != next { exchanges = next }
            exchangeError = false
        } catch {
            exchanges = Exchanges()
            exchangeError = true
        }
        if Date().timeIntervalSince(lastCleanup) >= 60 {
            lastCleanup = Date()
            Task { await ApprovalAlerts.prune() }
        }
        do {
            let next = try Board.load()
            if next == nil && page == .team { page = .all }
            if board?.started != next?.started {
                person = nil
                filter = 0
                follow = true
            }
            if board?.updated != next?.updated || board?.events.count != next?.events.count ||
                board?.status != next?.status || board?.rounds.count != next?.rounds.count {
                board = next
            }
            error = false
        } catch {
            self.error = true
        }
    }

    private func selectActivity(_ id: String?) {
        if page != .team || person != id { filter = 0 }
        page = .team
        person = id
    }


    private var mine: [RoomActor] { directory.localAgents(exchanges.messages) }

    private func agentRow(_ agent: RoomActor) -> some View {
        let old = agent.kind == "profile" && !directory.agents.contains(where: { $0.id == agent.id })
        let member = agent.kind == "profile" && !old ? members.first { $0.name == agent.name } : nil
        let color = member?.color ?? .indigo
        let count = exchanges.messages(for: [agent.id]).count
        let label = member?.role ?? (agent.kind == "profile" ? "프로필" : agent.title == agent.engine ? "도구" : "작업창")
        return Button { page = .mine(agent.id) } label: {
            HStack(spacing: 9) {
                Image(systemName: member?.symbol ?? (agent.kind == "profile" ? "person.fill" : "terminal"))
                    .foregroundStyle(color).frame(width: 20).accessibilityHidden(true)
                Text(verbatim: agent.title).fontWeight(.medium).lineLimit(1)
                Spacer(minLength: 2)
                Text(old ? "이전 프로필" : agent.engine.isEmpty || agent.title == agent.engine ? label : agent.engine)
                    .font(.caption).foregroundStyle(.secondary).lineLimit(1)
                if count > 0 { Text("\(count)").font(.caption.monospacedDigit()) }
            }
        }.buttonStyle(RoomButtonStyle(kind: .row, selected: page == .mine(agent.id), tint: color))
            .help("내 에이전트 · \(agent.title) · \(label) · 주고받은 메시지 \(count)개")
    }

    private func colleagueRow(_ group: Colleague) -> some View {
        let engines = group.agents.map(\.engine).joined(separator: " · ")
        let named = group.agents.first.map { directory.labels[$0.id] != nil } ?? false
        return Button { page = .colleague(group.id) } label: {
            HStack(spacing: 9) {
                Image(systemName: "person.crop.circle").font(.title3).foregroundStyle(.teal)
                VStack(alignment: .leading, spacing: 3) {
                    Text(verbatim: group.title).fontWeight(.semibold)
                    Text(verbatim: (named ? "" : "연결 별칭 · ") + engines)
                        .font(.caption).foregroundStyle(.secondary)
                }.lineLimit(1)
                Spacer(minLength: 2)
                Text("\(group.agents.count)").font(.caption.monospacedDigit()).foregroundStyle(.secondary)
            }
        }.buttonStyle(RoomButtonStyle(kind: .row, selected: page == .colleague(group.id), tint: .teal))
            .help("페어링한 에이전트 · " + group.agents.map(\.name).joined(separator: ", "))
    }

    private func reviewBadge(_ text: String) -> some View {
        Text(text).font(.caption.bold()).foregroundStyle(.orange)
            .padding(.horizontal, 6).padding(.vertical, 2).background(.orange.opacity(0.14), in: Capsule())
    }

    private var roster: some View {
        let local = mine
        let colleagues = directory.colleagues
        return VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 10) {
                Image(systemName: "circle.hexagongrid.fill").font(.title).foregroundStyle(.indigo)
                Text("Peer Room").font(.system(size: 21, weight: .bold, design: .rounded))
                if let version = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String {
                    Text(verbatim: "v" + version).font(.caption.monospacedDigit()).foregroundStyle(.secondary)
                        .padding(.horizontal, 6).padding(.vertical, 3)
                        .background(.quaternary, in: Capsule()).help("설치된 Peer 버전")
                }
            }.padding(.horizontal, 7).padding(.bottom, 6)
            if Bundle.main.bundleIdentifier == "local.agent-peer.room" {
                Button { page = .question } label: {
                    HStack {
                        Label(question.started == nil ? "새 질문" : "그룹 질문", systemImage: "square.and.pencil")
                            .fontWeight(.semibold)
                        Spacer()
                        if question.running { ProgressView().controlSize(.mini) }
                        if question.started != nil {
                            Text(question.title).font(.caption).lineLimit(1).foregroundStyle(.secondary)
                        }
                    }
                }.buttonStyle(RoomButtonStyle(kind: .row, selected: page == .question))
                Button { page = .history } label: {
                    HStack {
                        Label("그룹 질문 기록", systemImage: "clock.arrow.circlepath")
                        Spacer()
                    }
                }.buttonStyle(RoomButtonStyle(kind: .row, selected: page == .history))
            }
            Button { page = .all } label: {
                HStack {
                    Label("모든 대화", systemImage: "bubble.left.and.bubble.right.fill")
                    Spacer()
                    if !exchanges.pending.isEmpty {
                        reviewBadge("승인 대기 \(exchanges.pending.count)")
                    }
                }
            }.buttonStyle(RoomButtonStyle(kind: .row, selected: page == .all))
            Divider()
            if directoryError {
                Label("목록을 읽을 수 없습니다", systemImage: "exclamationmark.triangle")
                    .font(.caption).foregroundStyle(.orange)
            }
            RosterSection(title: "내 에이전트", symbol: "cpu", tint: .indigo, count: local.count) {
                ForEach(local) { agentRow($0) }
                if local.isEmpty {
                    Text("등록된 에이전트가 없습니다").font(.callout).foregroundStyle(.secondary).padding(8)
                }
            }
            RosterSection(title: "연결된 동료", symbol: "person.2.fill", tint: .teal,
                          count: colleagues.count, editNames: colleagues.isEmpty ? nil : { editing = directory }) {
                if colleagues.isEmpty {
                    Text("페어링을 마치면 동료가 표시됩니다.")
                        .font(.callout).foregroundStyle(.secondary).padding(8)
                }
                ForEach(colleagues) { group in
                    HStack(spacing: 2) {
                        colleagueRow(group)
                        Button { sharing = group } label: {
                            Image(systemName: "slider.horizontal.3").font(.body).foregroundStyle(.teal)
                        }.buttonStyle(RoomButtonStyle(tint: .teal))
                            .accessibilityLabel(group.title + " 협업 설정")
                            .help("협업 설정 · 자동 참여와 전송 승인")
                    }
                }
            }
            RosterSection(title: "협업 그룹", symbol: "rectangle.3.group.fill", tint: .orange,
                          count: board == nil ? 0 : 1) {
                if board != nil {
                    Button { selectActivity(nil) } label: {
                        HStack {
                            Label("Peer 개발팀", systemImage: "person.3.fill")
                            Spacer()
                            if board?.status == "approval_required" { reviewBadge("승인 대기") }
                            Text("\(members.count)명").font(.caption.monospacedDigit()).foregroundStyle(.secondary)
                        }
                    }.buttonStyle(RoomButtonStyle(kind: .row, selected: page == .team))
                } else {
                    Text(error ? "팀 활동을 읽을 수 없습니다" : "아직 기록된 그룹 활동이 없습니다.")
                        .font(.callout).foregroundStyle(.secondary).padding(8)
                }
            }
            Spacer(minLength: 0)
            Divider()
            UpdateButton().disabled(question.running)
            Label("이 Mac에서만 표시", systemImage: "lock")
                .font(.caption).foregroundStyle(.secondary).padding(.leading, 7)
        }.font(.callout).padding(.vertical, 18).padding(.horizontal, 14)
            .frame(width: 258).background(.regularMaterial)
    }

    private var teamMembers: some View {
        HStack(spacing: 4) {
            Button("팀 전체") { selectActivity(nil) }
                .buttonStyle(RoomButtonStyle(kind: .segment, selected: person == nil))
            ForEach(members) { agent in
                let stage = board?.tasks[agent.id] ?? "대기"
                let posts = board?.events.filter { $0.kind == "post" && $0.actor == agent.id }.count ?? 0
                Button { selectActivity(agent.id) } label: {
                    HStack(spacing: 5) {
                        Image(systemName: agent.symbol).foregroundStyle(agent.color).accessibilityHidden(true)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(agent.name).fontWeight(.semibold)
                            Text(board?.live == true ? stage : agent.role)
                                .font(.caption2).foregroundStyle(.secondary).lineLimit(1)
                        }
                        Text("\(posts)").font(.caption.monospacedDigit()).foregroundStyle(.secondary)
                    }
                }.buttonStyle(RoomButtonStyle(kind: .segment, selected: person == agent.id, tint: agent.color))
                    .help("\(agent.role) · \(agent.engine) · \(stage)")
            }
        }.padding(3).background(Color.primary.opacity(0.055), in: RoundedRectangle(cornerRadius: 10))
    }

    private var conversationScope: (title: String, ids: Set<String>)? {
        switch page {
        case .all: return ("모든 대화", [])
        case .mine(let id):
            guard let actor = mine.first(where: { $0.id == id }) else { return nil }
            return ("나 · " + actor.title, [id])
        case .colleague(let id):
            guard let group = directory.colleagues.first(where: { $0.id == id }) else { return nil }
            return ("연결된 동료 · " + group.title, Set(group.agents.map(\.id)))
        case .team, .question, .history: return nil
        }
    }

    private var configure: (() -> Void)? {
        guard case .colleague(let id) = page,
              let group = directory.colleagues.first(where: { $0.id == id }) else { return nil }
        return { sharing = group }
    }

    private func feed(_ data: Board) -> some View {
        let filters = ["전체", "대화", "검증"]
        let rows = data.events.indices.filter { i in
            let e = data.events[i]
            return (person == nil || e.actor == person) &&
                (filter == 0 || (filter == 1 && e.kind == "post") || (filter == 2 && e.kind == "test"))
        }
        return VStack(spacing: 0) {
            VStack(alignment: .leading, spacing: 12) {
                HStack {
                    Text(data.mode).font(.subheadline.bold()).foregroundStyle(.indigo)
                    Text(String(data.started.prefix(10))).foregroundStyle(.secondary)
                    Spacer()
                    Circle().fill(data.tint).frame(width: 8, height: 8)
                    Text(data.phase).fontWeight(.semibold)
                }
                HStack(alignment: .firstTextBaseline) {
                    Text("Peer 개발팀").font(.title.bold())
                    Spacer()
                    Text("발언 \(data.posts)  ·  수신 확인 \(data.deliveries)  ·  토론 종료 \(data.rounds.filter { $0.reason == "closed" }.count)회")
                        .monospacedDigit().foregroundStyle(.secondary)
                }
                teamMembers
                HStack {
                    HStack(spacing: 2) {
                        ForEach(filters.indices, id: \.self) { index in
                            Button { filter = index } label: {
                                Text(filters[index]).frame(width: 48)
                            }
                            .buttonStyle(RoomButtonStyle(kind: .segment, selected: filter == index))
                        }
                    }
                    .padding(3).background(Color.primary.opacity(0.06), in: RoundedRectangle(cornerRadius: 10))
                    .accessibilityElement(children: .contain).accessibilityLabel("보기")
                    Spacer()
                    FollowButton(title: "최신 활동 따라가기", isOn: $follow)
                }
            }.padding(22)
            Divider()
            ScrollViewReader { reader in
                ScrollView {
                    if rows.isEmpty {
                        ContentUnavailableView("표시할 활동이 없습니다",systemImage:"line.3.horizontal.decrease.circle",
                            description:Text("팀 전체나 다른 필터를 선택해 보세요.")).padding(.top,80)
                    }
                    LazyVStack(alignment: .leading, spacing: 9) {
                        ForEach(rows, id: \.self) { i in
                            Entry(item: data.events[i]).id(i)
                        }
                        Color.clear.frame(height: 1).id(-1)
                    }.padding(17)
                }
                .onChange(of: rows, initial: true) { _, _ in
                    if follow { DispatchQueue.main.async { reader.scrollTo(-1, anchor: .bottom) } }
                }
                .onChange(of: follow) { _, value in
                    if value { reader.scrollTo(-1, anchor: .bottom) }
                }
            }
            Divider()
            HStack {
                Text("최근 활동 \(String(data.updated.dropFirst(11).prefix(8))) KST")
                Spacer()
                if data.status == "approval_required" {
                    Label("Codex에서 변경 내용을 확인하고 결정해 주세요", systemImage: "hand.raised").foregroundStyle(.orange)
                } else if data.mode != "일일 개선" {
                    Text("이번 실행은 원본을 변경하지 않습니다")
                }
            }.font(.caption).foregroundStyle(.secondary).padding(12)
        }.background(Color(nsColor:.textBackgroundColor))
    }

    var body: some View {
        HStack(spacing: 0) {
            roster
            Divider()
            if page == .question {
                QuestionView(session: question)
            } else if page == .history {
                QuestionHistoryView(session: question) { page = .question }
            } else if let scope = conversationScope {
                Conversations(data: exchanges, directory: directory, title: scope.title,
                              ids: scope.ids, unreadable: exchangeError,
                              more: { historyLimit += 300; reload() }, refresh: reload, configure: configure)
                    .id(page)
            } else if page != .team {
                ContentUnavailableView("목록이 변경되었습니다", systemImage: "person.crop.circle.badge.questionmark",
                    description: Text("왼쪽에서 대화 상대를 다시 선택해 주세요."))
            } else if error {
                ContentUnavailableView("활동 기록을 읽을 수 없습니다", systemImage:"exclamationmark.triangle")
            } else if let board {
                feed(board)
            } else {
                ContentUnavailableView("아직 기록된 활동이 없습니다", systemImage:"bubble.left.and.bubble.right",
                    description:Text("네 명이 점검을 시작하면 여기에 표시됩니다."))
            }
        }.frame(minWidth: 900, minHeight: 630)
         .sheet(item: $sharing) { group in SharingSheet(group: group) }
         .sheet(isPresented: Binding(get: { editing != nil }, set: { if !$0 { editing = nil } })) {
             if let original = editing {
                 ColleagueNames(original: original) {
                     let selected = conversationScope?.ids ?? []
                     reload()
                     if case .colleague = page,
                        let group = directory.colleagues.first(where: { group in
                            group.agents.contains { selected.contains($0.id) }
                        }) {
                         page = .colleague(group.id)
                     }
                 }
             }
         }
         .onReceive(NotificationCenter.default.publisher(for: NSApplication.willTerminateNotification)) { _ in
             question.stop()
         }
         .onAppear(perform:reload).onReceive(timer) { _ in reload() }
         .onReceive(NotificationCenter.default.publisher(for: .peerReview)) { event in
             page = (event.object as? Bool) == true ? .team : .all
             person = nil
             filter = 0
             reload()
         }
    }
}

struct PeerRoom: App {
    @NSApplicationDelegateAdaptor(AlertDelegate.self) var alerts
    var body: some Scene {
        Window("Peer Room", id: "room") {
            Lounge()
        }.defaultSize(width: 1010, height: 730)
    }
}
