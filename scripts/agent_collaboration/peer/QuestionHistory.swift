import SwiftUI
import SQLite3
import Darwin

// One immutable participant list per question. No live profile IDs, private
// instructions, credentials or model input jobs are needed for playback.
struct QuestionRecord: Identifiable, Codable {
    let id: UUID
    let started: Date
    let elapsed: Int
    let topic: String
    let members: [String]
    let select: Bool
    let phase: String
    let posts: [QuestionEvent]
    let output: QuestionEvent?
    let error: String?

    var complete: Bool { output?.event == "end" && output?.reason == "closed" }
    var status: String {
        guard complete else { return "중단됨" }
        if !select { return "토론 완료" }
        return output?.winner == nil ? "과반 미달" : "선정 완료"
    }

    func name(_ side: String) -> String {
        guard let n = Int(side.dropFirst()), n > 0, n <= members.count else { return "참여자" }
        return members[n - 1]
    }
}

struct QuestionSummary: Identifiable {
    let id: UUID
    let date: Date
    let topic, members, status: String
    let select: Bool
}

// Separate from the peer mailbox, its retention settings and any link capability.
// A committed row is also the recovery point if the app exits during a run.
struct QuestionArchive {
    let root: URL
    private var file: URL { root.appendingPathComponent("room-questions.sqlite3") }
    private static let transient = unsafeBitCast(-1, to: sqlite3_destructor_type.self)

    init(home: URL) {
        root = home.appendingPathComponent(".local/state/agent-peer")
    }

    private func openDatabase() throws -> OpaquePointer {
        var info = stat()
        guard lstat(root.path, &info) == 0, info.st_uid == getuid(),
              info.st_mode & S_IFMT == S_IFDIR, info.st_mode & 0o077 == 0
        else { throw CocoaError(.fileReadNoPermission) }
        let fd = Darwin.open(file.path, O_RDWR | O_CREAT | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC, 0o600)
        guard fd >= 0 else { throw CocoaError(.fileWriteNoPermission) }
        defer { Darwin.close(fd) }
        guard fstat(fd, &info) == 0, info.st_uid == getuid(), info.st_nlink == 1,
              info.st_mode & S_IFMT == S_IFREG, info.st_mode & 0o077 == 0
        else { throw CocoaError(.fileReadNoPermission) }
        var database: OpaquePointer?
        let schema = """
            PRAGMA trusted_schema = OFF;
            PRAGMA secure_delete = ON;
            CREATE TABLE IF NOT EXISTS questions (
                id TEXT PRIMARY KEY, started REAL NOT NULL, topic TEXT NOT NULL,
                members TEXT NOT NULL, selected INTEGER NOT NULL, status TEXT NOT NULL,
                body TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS byDate ON questions(started DESC);
            """
        guard sqlite3_open_v2(file.path, &database, SQLITE_OPEN_READWRITE | SQLITE_OPEN_NOFOLLOW, nil) == SQLITE_OK,
              let db = database, sqlite3_busy_timeout(db, 200) == SQLITE_OK,
              sqlite3_exec(db, schema, nil, nil, nil) == SQLITE_OK
        else {
            sqlite3_close(database)
            throw CocoaError(.fileReadCorruptFile)
        }
        return db
    }

    private func run<T>(_ sql: String, _ values: [String], read: (OpaquePointer) throws -> T) throws -> T {
        let db = try openDatabase()
        var handle: OpaquePointer?
        defer { sqlite3_finalize(handle); sqlite3_close(db) }
        guard sqlite3_prepare_v2(db, sql, -1, &handle, nil) == SQLITE_OK, let statement = handle
        else { throw CocoaError(.fileReadCorruptFile) }
        for (index, value) in values.enumerated() {
            guard sqlite3_bind_text(statement, Int32(index + 1), value, -1, Self.transient) == SQLITE_OK
            else { throw CocoaError(.fileWriteUnknown) }
        }
        return try read(statement)
    }

    private func text(_ statement: OpaquePointer, _ column: Int32) throws -> String {
        guard let value = sqlite3_column_text(statement, column) else { throw CocoaError(.fileReadCorruptFile) }
        let size = Int(sqlite3_column_bytes(statement, column))
        guard size < 2_000_000,
              let result = String(data: Data(bytes: value, count: size), encoding: .utf8)
        else { throw CocoaError(.fileReadCorruptFile) }
        return result
    }

    func save(_ record: QuestionRecord) throws {
        let bytes = try JSONEncoder().encode(record)
        guard bytes.count < 2_000_000 else { throw CocoaError(.fileWriteUnknown) }
        let sql = """
            INSERT INTO questions (id, started, topic, members, selected, status, body)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET status = excluded.status, body = excluded.body
            """
        try run(sql, [record.id.uuidString, String(record.started.timeIntervalSince1970),
                      record.topic, record.members.joined(separator: " · "), record.select ? "1" : "0",
                      record.status, String(decoding: bytes, as: UTF8.self)]) { statement in
            guard sqlite3_step(statement) == SQLITE_DONE else { throw CocoaError(.fileWriteUnknown) }
        }
    }

    func list(search: String = "", limit: Int = 50) throws -> [QuestionSummary] {
        if !FileManager.default.fileExists(atPath: root.path) { return [] }
        let sql = """
            SELECT id, started, topic, members, selected, status FROM questions
            WHERE instr(lower(topic), lower(?1)) OR instr(lower(members), lower(?1))
            ORDER BY started DESC, id DESC LIMIT ?2
            """
        return try run(sql, [search, String(limit)]) { statement in
            var rows = [QuestionSummary]()
            while true {
                let result = sqlite3_step(statement)
                if result == SQLITE_DONE { return rows }
                guard result == SQLITE_ROW, let id = UUID(uuidString: try text(statement, 0))
                else { throw CocoaError(.fileReadCorruptFile) }
                rows.append(try QuestionSummary(
                    id: id, date: Date(timeIntervalSince1970: sqlite3_column_double(statement, 1)),
                    topic: text(statement, 2), members: text(statement, 3),
                    status: text(statement, 5), select: sqlite3_column_int(statement, 4) != 0))
            }
        }
    }

    func read(_ id: UUID) throws -> QuestionRecord {
        try run("SELECT body FROM questions WHERE id = ?", [id.uuidString]) { statement in
            guard sqlite3_step(statement) == SQLITE_ROW else { throw CocoaError(.fileReadNoSuchFile) }
            let data = try Data(text(statement, 0).utf8)
            let record = try JSONDecoder().decode(QuestionRecord.self, from: data)
            guard record.id == id else { throw CocoaError(.fileReadCorruptFile) }
            return record
        }
    }

    func delete(_ id: UUID) throws {
        try run("DELETE FROM questions WHERE id = ?", [id.uuidString]) { statement in
            guard sqlite3_step(statement) == SQLITE_DONE else { throw CocoaError(.fileWriteUnknown) }
        }
    }
}

struct QuestionHistoryView: View {
    @ObservedObject var session: QuestionSession
    let showActive: () -> Void
    @State private var rows: [QuestionSummary] = []
    @State private var selected: QuestionRecord?
    @State private var query = ""
    @State private var limit = 50
    @State private var older = false
    @State private var confirmDelete = false
    @State private var error: String?

    private func reload() {
        do {
            let matches = try session.archive.list(
                search: query.trimmingCharacters(in: .whitespacesAndNewlines), limit: limit + 1)
            older = matches.count > limit
            rows = Array(matches.prefix(limit))
            error = nil
        } catch {
            rows = []
            older = false
            self.error = "그룹 질문 기록을 읽지 못했습니다. 이 Mac의 파일 권한과 저장 공간을 확인하세요."
        }
    }

    private func open(_ id: UUID) {
        if id == session.recordID && session.running { showActive(); return }
        do {
            selected = try session.archive.read(id)
            error = nil
        } catch { self.error = "이 질문을 열 수 없습니다. 다른 기록은 계속 볼 수 있습니다." }
    }

    private func remove() {
        guard let id = selected?.id else { return }
        do {
            try session.delete(id)
            selected = nil
            reload()
        } catch { self.error = "이 질문을 삭제하지 못했습니다." }
    }

    private func mode(_ select: Bool) -> some View {
        Label(select ? "상호 평가·선정" : "자유 토론", systemImage: select ? "checkmark.seal" : "text.bubble")
            .font(.callout.weight(.semibold)).foregroundStyle(select ? Color.teal : .indigo)
    }

    private func row(_ item: QuestionSummary) -> some View {
        let active = session.running && item.id == session.recordID
        return Button { open(item.id) } label: {
            HStack(spacing: 14) {
                VStack(alignment: .leading, spacing: 7) {
                    HStack {
                        mode(item.select)
                        Text(active ? session.title : item.status).font(.caption.weight(.medium))
                            .padding(.horizontal, 7).padding(.vertical, 3)
                            .background(.quaternary, in: Capsule())
                        Spacer()
                        Text(item.date, format: .dateTime.year().month().day().hour().minute())
                            .font(.caption.monospacedDigit()).foregroundStyle(.secondary)
                    }
                    Text(verbatim: item.topic).font(.headline).lineLimit(2).multilineTextAlignment(.leading)
                    Text(verbatim: item.members).lineLimit(1).font(.callout).foregroundStyle(.secondary)
                }
                Image(systemName: "chevron.right").foregroundStyle(.secondary)
            }.frame(maxWidth: .infinity, alignment: .leading).padding(15)
                .background(.quaternary.opacity(0.45), in: RoundedRectangle(cornerRadius: 13))
                .overlay(RoundedRectangle(cornerRadius: 13).strokeBorder(.secondary.opacity(0.14)))
                .contentShape(Rectangle())
        }.buttonStyle(.plain)
    }

    private var list: some View {
        VStack(spacing: 14) {
            HStack {
                Image(systemName: "magnifyingglass").foregroundStyle(.secondary)
                TextField("질문 또는 참여자 이름 검색", text: $query).textFieldStyle(.plain)
                if !query.isEmpty {
                    Button("검색 지우기", systemImage: "xmark.circle.fill") { query = "" }
                        .labelStyle(.iconOnly).buttonStyle(.borderless)
                }
            }.padding(10).background(.quaternary.opacity(0.55), in: RoundedRectangle(cornerRadius: 10))
                .padding(.horizontal, 24)
            if rows.isEmpty {
                if error == nil {
                    ContentUnavailableView(
                        query.isEmpty ? "아직 저장된 그룹 질문이 없습니다" : "검색 결과가 없습니다",
                        systemImage: query.isEmpty ? "bubble.left.and.bubble.right" : "magnifyingglass",
                        description: Text(query.isEmpty ? "새 질문에서 토론을 시작하면 여기에 기록됩니다." : "질문 내용이나 참여자 이름을 확인하세요."))
                } else { Spacer() }
            } else {
                ScrollView {
                    LazyVStack(spacing: 10) {
                        ForEach(rows) { row($0) }
                        if older {
                            Button("이전 기록 더 보기") { limit += 50; reload() }.padding(.vertical, 10)
                        }
                    }.padding(.horizontal, 24).padding(.bottom, 10)
                }
            }
            Label("직접 삭제할 때까지 이 Mac에만 보관합니다. 기록을 열어도 모델을 실행하지 않습니다.", systemImage: "lock")
                .foregroundStyle(.secondary).font(.caption).padding(.bottom, 16)
        }.padding(.top, 16)
    }

    private func detail(_ item: QuestionRecord) -> some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 17) {
                HStack {
                    mode(item.select)
                    Text(item.status).fontWeight(.medium)
                    Spacer()
                    Text(item.started, format: .dateTime.year().month().day().hour().minute())
                    Text("· \(item.elapsed)초")
                }.font(.callout).foregroundStyle(.secondary)
                Text(verbatim: item.topic).font(.title3.bold()).textSelection(.enabled)
                Label(item.members.joined(separator: " · "), systemImage: "person.2")
                    .foregroundStyle(.secondary)
                Divider()
                if !item.complete {
                    Label(item.error ?? "도중에 종료된 질문입니다. 마지막으로 저장된 내용만 표시합니다.",
                          systemImage: "exclamationmark.circle").foregroundStyle(.orange)
                }
                QuestionTranscript(record: item)
            }.frame(maxWidth: 840, alignment: .leading).padding(24).frame(maxWidth: .infinity)
        }
    }

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                if selected != nil {
                    Button("기록 목록", systemImage: "chevron.left") { selected = nil; reload() }
                    Spacer()
                    Button("기록 삭제", systemImage: "trash", role: .destructive) { confirmDelete = true }
                } else {
                    Label("그룹 질문 기록", systemImage: "clock.arrow.circlepath").font(.title2.bold())
                    Spacer()
                    Button("새로 고침", systemImage: "arrow.clockwise") { reload() }.labelStyle(.iconOnly)
                }
            }.padding(.horizontal, 24).padding(.vertical, 17)
            Divider()
            if let error { Text(error).foregroundStyle(.orange).padding() }
            if let selected { detail(selected) } else { list }
        }.frame(maxWidth: .infinity, maxHeight: .infinity)
            .onAppear { reload() }
            .onChange(of: session.running) { _, _ in if selected == nil { reload() } }
            .onChange(of: query) { _, _ in limit = 50; reload() }
            .alert("이 그룹 질문을 삭제할까요?", isPresented: $confirmDelete) {
                Button("취소", role: .cancel) {}
                Button("삭제", role: .destructive, action: remove)
            } message: {
                Text("이 질문의 토론과 평가, 선정 결과를 함께 삭제합니다. 삭제한 기록은 복구할 수 없습니다.")
            }
    }
}
