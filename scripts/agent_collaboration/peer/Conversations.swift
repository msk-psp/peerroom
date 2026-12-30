import SwiftUI
import Darwin
import UserNotifications
import SQLite3

struct RoomActor: Codable, Identifiable, Equatable {
    let id, kind, name, provider: String
    var expires: Int?

    var mine: Bool { kind == "profile" || kind == "local" }
    var engine: String {
        switch provider {
        case "codex": return "Codex"
        case "claude": return "Claude Code"
        case "gemini": return "Gemini"
        default: return ""
        }
    }
    var title: String {
        if kind == "local" && name == provider { return engine }
        if !mine && !engine.isEmpty { return engine }
        return name
    }
}

struct ExchangeLine: Codable, Identifiable, Equatable {
    let id, speaker, destination, text, route: String
    let time: Double
    let expires: Int
    let answer, saved: Bool
    var senderInfo, recipientInfo: RoomActor?
    var waitingUntil: Int?
    var permanent: Bool?

    // Old rows have no evidence tying either alias to a specific pairing.
    private func legacy(_ name: String) -> RoomActor {
        let kind = ["existing", "fresh"].contains(route) ? "local" : "unknown"
        return RoomActor(id: "legacy-\(kind)-\(name)", kind: kind, name: name, provider: "")
    }
    var sender: RoomActor { senderInfo ?? legacy(speaker) }
    var recipient: RoomActor { recipientInfo ?? legacy(destination) }
    var participants: [RoomActor] { [sender, recipient] }

    var source: String {
        switch route {
        case "p2p": return "P2P"
        case "fresh": return "새 세션"
        default: return "이 Mac"
        }
    }
}

struct Colleague: Identifiable {
    let id, title: String
    let agents: [RoomActor]
}

struct RoomDirectory: Equatable {
    var agents: [RoomActor] = []
    var peers: [RoomActor] = []
    var labels: [String: String] = [:]

    // A shared display name only groups contacts explicitly named by this owner.
    var colleagues: [Colleague] {
        let grouped = Dictionary(grouping: peers) { actor in
            labels[actor.id].map { "named-" + $0 } ?? "pair-" + actor.id
        }
        return grouped.compactMap { key, group -> Colleague? in
            guard let first = group.first else { return nil }
            return Colleague(id: key, title: labels[first.id] ?? first.name, agents: group)
        }.sorted { ($0.title, $0.id) < ($1.title, $1.id) }
    }

    func owner(_ actor: RoomActor) -> String {
        if actor.mine { return "나" }
        if actor.kind == "temporary" { return "임시 연결 · " + actor.name }
        guard actor.kind == "paired" else { return "소유자 미확인" }
        if !peers.contains(where: { $0.id == actor.id }) {
            return "이전 연결 · " + (labels[actor.id] ?? actor.name)
        }
        return labels[actor.id].map { "동료 · " + $0 } ?? "별칭 · " + actor.name
    }

    func participants(_ lines: [ExchangeLine]) -> [RoomActor] {
        var seen = Set<String>()
        return lines.flatMap(\.participants).filter { seen.insert($0.id).inserted }
            .sorted { ($0.title, $0.id) < ($1.title, $1.id) }
    }

    func localAgents(_ lines: [ExchangeLine]) -> [RoomActor] {
        let known = Set(agents.map(\.id))
        return agents + participants(lines).filter { $0.mine && !known.contains($0.id) }
    }
}

struct Exchanges: Codable, Equatable {
    var messages: [ExchangeLine] = []
    var pending: [Int] = []
    var waiting: [String: Int]?
    var hasOlder: Bool?

    func visible(at now: Int) -> Exchanges {
        let visible = messages.compactMap { line -> ExchangeLine? in
            guard line.expires > now else { return nil }
            // Saved messages can outlive the request and its last heartbeat.
            var current = line
            if let until = line.waitingUntil, until <= now { current.waitingUntil = nil }
            return current
        }
        return Exchanges(messages: visible, pending: pending.filter { $0 > now },
                         waiting: waiting?.filter { $0.value > now })
    }

    func messages(for ids: Set<String>) -> [ExchangeLine] {
        messages.filter { ids.isEmpty || ids.contains($0.sender.id) || ids.contains($0.recipient.id) }
    }
}

enum ExchangeStore {
    static let root = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".local/state/agent-peer")
    static let feed = root.appendingPathComponent("room-exchanges.json")
    static let preference = root.appendingPathComponent("room-days")
    private static let archive = root.appendingPathComponent("room-history.sqlite3")
    private static let namesFile = root.appendingPathComponent("room-peer-labels.json")

    private static func checked(_ url: URL, directory: Bool = false) throws -> Bool {
        var info = stat()
        guard lstat(url.path, &info) == 0 else {
            if errno == ENOENT { return false }
            throw CocoaError(.fileReadNoPermission)
        }
        guard info.st_uid == getuid(), info.st_mode & 0o077 == 0,
              (info.st_mode & S_IFMT) == (directory ? S_IFDIR : S_IFREG),
              directory || ((url == archive || info.st_size < 16_000_000) && info.st_nlink == 1)
        else { throw CocoaError(.fileReadNoPermission) }
        return true
    }

    static func directory() throws -> RoomDirectory {
        guard try checked(root, directory: true) else { return RoomDirectory() }
        func actors(_ filename: String) throws -> [RoomActor] {
            let file = root.appendingPathComponent(filename)
            guard try checked(file) else { return [] }
            return try JSONDecoder().decode([RoomActor].self, from: Data(contentsOf: file))
        }
        let now = Int(Date().timeIntervalSince1970)
        let peers = try actors("room-peers.json").filter { $0.kind == "paired" && ($0.expires ?? 0) > now }
        let agents = try actors("room-agents.json").filter(\.mine)
        let labels = try checked(namesFile)
            ? JSONDecoder().decode([String: String].self, from: Data(contentsOf: namesFile)) : [:]
        return RoomDirectory(agents: agents, peers: peers, labels: labels)
    }

    static func saveLabels(_ labels: [String: String], directory original: RoomDirectory) throws {
        let current = try directory()
        guard current.peers == original.peers, current.labels == original.labels,
              !current.peers.isEmpty else { throw CocoaError(.fileWriteUnknown) }
        var next = current.labels
        for peer in current.peers {
            let name = (labels[peer.id] ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            guard name.count <= 32, !name.unicodeScalars.contains(where: {
                CharacterSet.controlCharacters.union(.newlines).contains($0)
            }) else { throw CocoaError(.fileWriteInvalidFileName) }
            next[peer.id] = name.isEmpty ? nil : name
        }
        try JSONEncoder().encode(next).write(to: namesFile, options: .atomic)
        guard chmod(namesFile.path, 0o600) == 0 else { throw CocoaError(.fileWriteNoPermission) }
    }

    static func retention() throws -> Int {
        guard try checked(root, directory: true), try checked(preference) else { return 0 }
        let value = Int(try String(contentsOf: preference, encoding: .utf8)) ?? 0
        return [-1, 1, 7].contains(value) ? value : 0
    }

    static func setRetention(_ days: Int) throws {
        guard [-1, 0, 1, 7].contains(days), try checked(root, directory: true)
        else { throw CocoaError(.fileWriteNoPermission) }
        _ = try checked(preference)
        try Data(String(days).utf8).write(to: preference, options: .atomic)
        guard chmod(preference.path, 0o600) == 0 else { throw CocoaError(.fileWriteNoPermission) }
    }

    private static func read() throws -> Exchanges {
        guard try checked(feed) else { return Exchanges() }
        return try JSONDecoder().decode(Exchanges.self, from: Data(contentsOf: feed))
    }

    static func load(limit: Int = 300) throws -> Exchanges {
        guard try checked(root, directory: true) else { return Exchanges() }
        var current = try transient()
        guard try checked(archive) else { return current }
        var db: OpaquePointer?, statement: OpaquePointer?
        defer { sqlite3_finalize(statement); sqlite3_close(db) }
        let query = "SELECT body FROM messages ORDER BY seq DESC LIMIT ?"
        guard sqlite3_open_v2(archive.path, &db, SQLITE_OPEN_READONLY | SQLITE_OPEN_NOFOLLOW, nil) == SQLITE_OK,
              sqlite3_busy_timeout(db, 150) == SQLITE_OK,
              sqlite3_prepare_v2(db, query, -1, &statement, nil) == SQLITE_OK,
              sqlite3_bind_int64(statement, 1, Int64(limit + 1)) == SQLITE_OK
        else { throw CocoaError(.fileReadCorruptFile) }
        var saved: [ExchangeLine] = []
        let decoder = JSONDecoder()
        while true {
            let status = sqlite3_step(statement)
            if status == SQLITE_DONE { break }
            guard status == SQLITE_ROW, let raw = sqlite3_column_text(statement, 0),
                  sqlite3_column_bytes(statement, 0) < 100_000 else { throw CocoaError(.fileReadCorruptFile) }
            if saved.count == limit { current.hasOlder = true; break }
            let bytes = Data(bytes: raw, count: Int(sqlite3_column_bytes(statement, 0)))
            var row = try decoder.decode(ExchangeLine.self, from: bytes)
            row.waitingUntil = current.waiting?[row.id]
            saved.append(row)
        }
        current.messages.append(contentsOf: saved.reversed())
        current.messages.sort { $0.time < $1.time }
        return current
    }

    private static func transient() throws -> Exchanges {
        guard try checked(root, directory: true) else { return Exchanges() }
        let now = Int(Date().timeIntervalSince1970)
        let all = try read()
        let current = all.visible(at: now)
        guard current != all else { return current }
        // Recheck under the writer's lock before pruning, never edit native.json.
        let fd = open(root.appendingPathComponent("native.lock").path, O_RDONLY | O_NOFOLLOW)
        guard fd >= 0 else { return current }
        defer { close(fd) }
        guard flock(fd, LOCK_EX | LOCK_NB) == 0 else { return current }
        let latest = try read()
        let cleaned = latest.visible(at: now)
        if latest != cleaned {
            if cleaned.messages.isEmpty && cleaned.pending.isEmpty && cleaned.waiting?.isEmpty != false {
                try FileManager.default.removeItem(at: feed)
            } else {
                try JSONEncoder().encode(cleaned).write(to: feed, options: .atomic)
                guard chmod(feed.path, 0o600) == 0 else { throw CocoaError(.fileWriteNoPermission) }
            }
        }
        return cleaned
    }
}

struct ColleagueNames: View {
    let original: RoomDirectory
    let saved: () -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var labels: [String: String] = [:]
    @State private var failed = false

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text("동료 표시 이름").font(.title2.bold())
            Text("직접 확인한 동료의 이름을 적어 주세요. 같은 이름을 지정한 연결은 한 동료로 묶입니다. 비워 두면 연결 별칭을 사용합니다.")
                .fixedSize(horizontal: false, vertical: true)
            ScrollView {
                VStack(spacing: 10) {
                    ForEach(original.peers) { peer in
                        HStack {
                            VStack(alignment: .leading) {
                                Text(verbatim: peer.name).font(.headline)
                                Text(peer.engine).font(.caption).foregroundStyle(.secondary)
                            }.frame(width: 160, alignment: .leading)
                            TextField("표시 이름", text: Binding(
                                get: { labels[peer.id] ?? "" },
                                set: { labels[peer.id] = $0 }
                            )).textFieldStyle(.roundedBorder).accessibilityLabel(peer.name + " 표시 이름")
                        }
                    }
                }
            }.frame(height: min(260, CGFloat(original.peers.count) * 54))
            Label("이 Mac에서만 사용하며 본인 인증이나 공유 권한은 바뀌지 않습니다.", systemImage: "lock")
                .font(.caption).foregroundStyle(.secondary)
            if failed { Text("이름은 32자 이내로 입력하세요. 연결 목록이 바뀌면 다시 열어 주세요.").foregroundStyle(.orange) }
            HStack {
                Spacer()
                Button("취소") { dismiss() }.keyboardShortcut(.cancelAction)
                Button("저장") {
                    do {
                        try ExchangeStore.saveLabels(labels, directory: original)
                        saved()
                        dismiss()
                    } catch { failed = true }
                }.keyboardShortcut(.defaultAction)
            }.buttonStyle(RoomButtonStyle())
        }.padding(24).frame(width: 480).onAppear { labels = original.labels }
    }
}

private struct ReplyProgress: View {
    let recipient: String
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        HStack(spacing: 8) {
            TimelineView(.animation(minimumInterval: 1.0 / 20, paused: reduceMotion)) { context in
                let phase = context.date.timeIntervalSinceReferenceDate * 5
                HStack(spacing: 4) {
                    ForEach(0..<3, id: \.self) { index in
                        let wave = reduceMotion ? 1.0 : (1 + sin(phase - Double(index) * 1.2)) / 2
                        Circle().frame(width: 5, height: 5)
                            .opacity(0.35 + 0.65 * wave)
                            .offset(y: reduceMotion ? 0 : 1.5 - 3 * wave)
                    }
                }.frame(height: 12)
            }
            .foregroundStyle(.teal)
            .padding(.horizontal, 8).padding(.vertical, 4)
            .background(Color.teal.opacity(0.12), in: Capsule())
            .accessibilityHidden(true)
            Text(verbatim: recipient + " 답변 대기 중")
                .font(.callout).foregroundStyle(.secondary).lineLimit(1)
        }
        .padding(.top, 3)
    }
}

private struct ExchangeBubble: View {
    let line: ExchangeLine
    let directory: RoomDirectory
    let remove: () -> Void

    private func party(_ actor: RoomActor) -> some View {
        let color: Color = actor.mine ? .indigo : actor.kind == "paired" ? .teal : .orange
        return HStack(spacing: 6) {
            Text(verbatim: directory.owner(actor)).font(.caption.weight(.semibold))
                .padding(.horizontal, 7).padding(.vertical, 3)
                .background(color.opacity(0.16), in: Capsule())
            Text(verbatim: actor.title).font(.headline)
            if actor.mine && !actor.engine.isEmpty && actor.title != actor.engine {
                Text(actor.engine).font(.caption).foregroundStyle(.secondary)
            }
            if actor.kind == "paired" && directory.labels[actor.id] != nil {
                Text(verbatim: actor.name).font(.caption).foregroundStyle(.secondary)
            }
        }.help(directory.owner(actor) + " · " + actor.name + " · " + actor.engine)
    }

    var body: some View {
        let color: Color = line.answer ? .teal : .indigo
        HStack(alignment: .top, spacing: 12) {
            Image(systemName: line.answer ? "arrowshape.turn.up.left.fill" : "bubble.left.fill")
                .foregroundStyle(color).font(.system(size: 15))
                .frame(width: 34, height: 34).background(color.opacity(0.1), in: Circle())
            VStack(alignment: .leading, spacing: 7) {
                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 8) {
                        party(line.sender)
                        Image(systemName: "arrow.right").font(.caption2).foregroundStyle(.secondary)
                        party(line.recipient)
                    }.fixedSize()
                    VStack(alignment: .leading, spacing: 5) {
                        party(line.sender)
                        HStack {
                            Image(systemName: "arrow.turn.down.right").foregroundStyle(.secondary)
                            party(line.recipient)
                        }
                    }
                }
                HStack(spacing: 6) {
                    Text(line.source).font(.caption.weight(.medium)).foregroundStyle(color)
                    Spacer()
                    Text(Date(timeIntervalSince1970: line.time), format: .dateTime.month().day().hour().minute().second())
                        .font(.caption.monospacedDigit()).foregroundStyle(.secondary)
                    if line.saved {
                        Image(systemName: "bookmark.fill").font(.caption).foregroundStyle(.secondary)
                            .help(line.permanent == true ? "직접 삭제할 때까지 이 Mac에 보관" : "이 Mac에 임시 보관 중")
                    }
                    if line.permanent == true {
                        Button(action: remove) { Image(systemName: "trash") }
                            .buttonStyle(RoomButtonStyle(tint: .red)).help("이 Mac의 메시지 삭제")
                            .accessibilityLabel("이 메시지 삭제")
                    }
                }.lineLimit(1)
                Text(verbatim: line.text).font(.system(size: 14)).lineSpacing(4)
                    .fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
                if !line.answer && line.waitingUntil != nil {
                    ReplyProgress(recipient: line.recipient.title)
                }
            }
        }
        .padding(14).background(color.opacity(0.045), in: RoundedRectangle(cornerRadius: 12))
    }
}

private struct RoomPicker<Value: Hashable>: View {
    let title: String
    @Binding var selection: Value
    let choices: [(value: Value, name: String)]

    var body: some View {
        let current = choices.first { $0.value == selection }?.name ?? ""
        Menu {
            Picker(title, selection: $selection) {
                ForEach(choices, id: \.value) { item in
                    Text(verbatim: item.name).tag(item.value)
                }
            }.labelsHidden().pickerStyle(.inline)
        } label: {
            HStack(spacing: 8) {
                Text(title).foregroundStyle(.secondary)
                Text(verbatim: current).fontWeight(.medium).foregroundStyle(.primary)
                Image(systemName: "chevron.up.chevron.down").font(.caption2.bold()).accessibilityHidden(true)
            }.lineLimit(1).accessibilityElement(children: .combine)
        }
        .menuStyle(.button).menuIndicator(.hidden)
        .buttonStyle(RoomButtonStyle())
        .accessibilityLabel(title).accessibilityValue(current)
    }
}

struct Conversations: View {
    let data: Exchanges
    let directory: RoomDirectory
    let title: String
    let ids: Set<String>
    let unreadable: Bool
    let more: () -> Void
    let refresh: () -> Void
    let configure: (() -> Void)?
    @State private var deletion: [String] = []
    @State private var deleteError = false
    @State private var selection = ""
    @State private var days = 0
    @State private var saveError = false
    @State private var permission = ""
    @State private var following = true
    @Environment(\.scenePhase) private var phase
    private let settingsTimer = Timer.publish(every: 10, on: .main, in: .common).autoconnect()

    private func updateSettings() async {
        permission = ApprovalAlerts.permission(await UNUserNotificationCenter.current().notificationSettings())
        days = (try? ExchangeStore.retention()) ?? 0
    }

    private var controls: some View {
        let actors = directory.participants(data.messages(for: ids))
        let options = actors.map { actor in
            (actor.id, "\(directory.owner(actor)) · \(actor.title)" +
                (actor.kind == "paired" && directory.labels[actor.id] != nil ? " (\(actor.name))" : ""))
        }
        return HStack {
            RoomPicker(title: "참여자", selection: $selection, choices: [("", "전체")] + options)
                .frame(maxWidth: 340, alignment: .leading)
                .onChange(of: actors.map(\.id)) { _, next in
                    if !next.contains(selection) { selection = "" }
                }
            Spacer()
            FollowButton(title: "최신 대화 따라가기", isOn: $following)
        }
    }

    private var preferences: some View {
        VStack(alignment: .leading, spacing: 7) {
            HStack {
                if permission == "notDetermined" {
                    Button("승인 알림 허용") {
                        Task { _ = await ApprovalAlerts.requestAccess(); await updateSettings() }
                    }.buttonStyle(RoomButtonStyle())
                } else if permission == "authorized" {
                    Label("승인이 필요할 때만 알림", systemImage: "bell.badge")
                } else {
                    Label("시스템 설정에서 Peer Room 알림 허용", systemImage: "bell.slash")
                }
                Spacer()
                RoomPicker(title: "새 1:1 대화 보관", selection: Binding(get: { days }, set: { value in
                    do {
                        try ExchangeStore.setRetention(value)
                        days = value
                        saveError = false
                    } catch { saveError = true }
                }), choices: [(0, "참여 중에만"), (1, "24시간"), (7, "7일"), (-1, "직접 삭제할 때까지")])
            }
            if saveError {
                Text("보관 설정을 변경하지 못했습니다.").foregroundStyle(.orange)
            } else {
                Text(days == -1 ? "새로 전달된 문장은 직접 삭제할 때까지 이 Mac에 보관합니다." :
                     days == 0 ? "참여가 끝나거나 요청이 만료되면 새 메시지가 사라집니다." :
                     "새로 전달된 문장은 이 Mac에 \(days)일간 보관합니다. 기존 기록의 기한은 유지됩니다.")
            }
        }.font(.caption).foregroundStyle(.secondary).padding(14)
    }

    var body: some View {
        let lines = data.messages(for: ids).filter {
            selection.isEmpty || $0.sender.id == selection || $0.recipient.id == selection
        }
        let saved = lines.filter { $0.permanent == true }.map(\.id)
        VStack(spacing: 0) {
            VStack(alignment: .leading, spacing: 12) {
                HStack {
                    Text(verbatim: title).font(.title.bold()).lineLimit(1)
                    Spacer()
                    if let configure {
                        Button(action: configure) { Label("협업 설정", systemImage: "slider.horizontal.3") }
                            .buttonStyle(RoomButtonStyle(tint: .teal))
                    }
                    Text("\(lines.count)개 메시지").foregroundStyle(.secondary)
                    if !saved.isEmpty {
                        Button { deletion = Array(saved.suffix(300)) } label: {
                            Label(saved.count > 300 ? "최근 300개 삭제" : "보관 기록 삭제", systemImage: "trash")
                                .font(.callout)
                        }.buttonStyle(RoomButtonStyle(tint: .red))
                            .help("현재 목록에서 직접 보관한 메시지만 삭제")
                    }
                }
                if ids.isEmpty && !data.pending.isEmpty {
                    Label("전송 승인 대기 \(data.pending.count)건 · 원래 작업창에서 검토해 주세요", systemImage: "hand.raised.fill")
                        .foregroundStyle(.orange).fontWeight(.medium)
                }
                controls
            }.padding(22)
            Divider()
            ScrollViewReader { reader in
                ScrollView {
                    if data.hasOlder == true {
                        Button("이전 기록 더 보기") { following = false; more() }
                            .buttonStyle(RoomButtonStyle()).padding(.top, 12)
                    }
                    if unreadable {
                        ContentUnavailableView("대화를 읽을 수 없습니다", systemImage: "lock.trianglebadge.exclamationmark")
                    } else if lines.isEmpty {
                        ContentUnavailableView("아직 주고받은 메시지가 없습니다", systemImage: "bubble.left.and.bubble.right",
                            description: Text("참여한 창에서 전달한 질문과 답변이 여기에 표시됩니다.\n승인 전 초안과 이전 작업창의 개인 기록은 표시하지 않습니다."))
                            .padding(.top, 84)
                    }
                    LazyVStack(spacing: 10) {
                        ForEach(lines) { item in
                            ExchangeBubble(line: item, directory: directory, remove: { deletion = [item.id] })
                        }
                        Color.clear.frame(height: 1).id("end")
                    }.padding(18)
                }
                .onChange(of: lines.last?.id, initial: true) { _, _ in
                    if following { DispatchQueue.main.async { reader.scrollTo("end", anchor: .bottom) } }
                }
                .onChange(of: following) { _, on in
                    if on { reader.scrollTo("end", anchor: .bottom) }
                }
            }
            Divider()
            preferences
        }.background(Color(nsColor: .textBackgroundColor))
        .alert("이 Mac에서 메시지 \(deletion.count)개를 삭제할까요?", isPresented: Binding(
            get: { !deletion.isEmpty }, set: { if !$0 { deletion = [] } }
        ), presenting: deletion) { ids in
            Button("취소", role: .cancel) {}
            Button("삭제", role: .destructive) {
                Task {
                    do {
                        let result = try await RoomCommand.run(.init(action: "erase", ids: ids))
                        deleteError = result.status != "deleted"
                        refresh()
                    } catch { deleteError = true }
                }
            }
        } message: { _ in
            Text("선택한 보관 기록은 복원할 수 없습니다. 진행 중인 요청과 상대방의 기록은 그대로 유지됩니다.")
        }
        .alert("보관 기록을 삭제하지 못했습니다.", isPresented: $deleteError) {
            Button("확인", role: .cancel) {}
        }
        .task { await updateSettings() }
        .onReceive(settingsTimer) { _ in Task { await updateSettings() } }
        .onChange(of: phase) { _, value in if value == .active { Task { await updateSettings() } } }
    }
}
