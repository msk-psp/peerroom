import SwiftUI
import UniformTypeIdentifiers
import Darwin

// Use one local, installed program. No peer strings in commands or shell arguments.
enum RoomCommand {
    struct Request: Encodable, Sendable {
        let action: String
        var id: String?
        var revision: String?
        var folder: String?
        var review: Bool?
        var topics: [String]?
        var ids: [String]?
    }

    struct Result: Decodable, Sendable {
        let status: String
        var reason, revision, folder, host: String?
        var topics: [String]?
        var active: Bool?
        var count: Int?
    }

    static func run(_ request: Request) async throws -> Result {
        let input = try JSONEncoder().encode(request)
        return try await Task.detached(priority: .userInitiated) {
            let home = FileManager.default.homeDirectoryForCurrentUser
            let url = home.appendingPathComponent(".local/bin/agent-peer")
            var info = stat()
            guard lstat(url.path, &info) == 0, info.st_uid == getuid(),
                  info.st_mode & S_IFMT == S_IFREG, info.st_mode & 0o022 == 0
            else { throw CocoaError(.fileReadNoPermission) }
            let task = Process()
            task.executableURL = url
            task.arguments = ["native", "room"]
            task.environment = ["HOME": home.path, "PATH": "/usr/bin:/bin"]
            task.currentDirectoryURL = home
            let writer = Pipe(), reader = Pipe()
            task.standardInput = writer
            task.standardOutput = reader
            task.standardError = FileHandle.nullDevice
            try task.run()
            try writer.fileHandleForWriting.write(contentsOf: input)
            try writer.fileHandleForWriting.close()
            let data = try reader.fileHandleForReading.readToEnd() ?? Data()
            task.waitUntilExit()
            return try JSONDecoder().decode(Result.self, from: data)
        }.value
    }
}

struct SharingSheet: View {
    let group: Colleague
    @Environment(\.dismiss) private var dismiss
    @State private var selection = ""
    @State private var current: RoomCommand.Result?
    @State private var enabled = false
    @State private var folder = ""
    @State private var review = true
    @State private var topics = ""
    @State private var error = ""
    @State private var choosing = false
    @State private var saving = false

    private var contact: RoomActor { group.agents.first { $0.id == selection } ?? group.agents[0] }

    private var values: [String] {
        if !enabled || review { return [] }
        return topics.split(whereSeparator: \.isNewline).map {
            $0.trimmingCharacters(in: .whitespaces)
        }.filter { !$0.isEmpty }
    }

    private var valid: Bool {
        current != nil && (!enabled || (!folder.isEmpty && (review ||
            ((1...8).contains(values.count) && Set(values).count == values.count &&
             values.allSatisfy { $0.unicodeScalars.count <= 120 && !$0.hasPrefix("-") }))))
    }

    private func load(_ id: String) async {
        current = nil
        error = ""
        do {
            let data = try await RoomCommand.run(.init(action: "get", id: id))
            guard !Task.isCancelled, contact.id == id else { return }
            guard data.status == "ready" else {
                error = "동료 등록이 변경되었습니다. 창을 닫고 다시 선택해 주세요."
                return
            }
            current = data
            folder = data.folder ?? ""
            enabled = !folder.isEmpty
            topics = (data.topics ?? []).joined(separator: "\n")
            review = topics.isEmpty
        } catch {
            if !Task.isCancelled { self.error = "협업 설정을 읽을 수 없습니다. Peer 설치를 확인해 주세요." }
        }
    }

    private func save() async {
        guard let current, valid, !saving else { return }
        saving = true
        defer { saving = false }
        do {
            let result = try await RoomCommand.run(.init(
                action: "save", id: contact.id, revision: current.revision,
                folder: enabled ? folder : "", review: !enabled || review, topics: values
            ))
            switch result.reason {
            case "folder_busy": error = "이 폴더에서는 이미 다른 동료와 자동 참여합니다."
            case "invalid_topics": error = "주제는 중복 없이 한 줄에 하나씩 입력해 주세요."
            case "pair_changed": error = "등록이나 설정이 변경되었습니다. 창을 닫고 다시 열어 주세요."
            default:
                if result.status == "saved" { dismiss() }
                else { error = "폴더와 등록 상태를 확인한 뒤 다시 시도해 주세요." }
            }
        } catch {
            self.error = "설정을 저장할 수 없습니다. 설치 상태를 확인해 주세요."
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 15) {
            HStack {
                Image(systemName: "slider.horizontal.3").foregroundStyle(.teal)
                Text("협업 설정").font(.title2.bold())
                Spacer()
                Text(verbatim: group.title).font(.headline).lineLimit(1)
            }
            if group.agents.count > 1 {
                Picker("연결", selection: Binding(get: { contact.id }, set: { current = nil; selection = $0 })) {
                    ForEach(group.agents) { agent in Text(verbatim: agent.name + " · " + agent.engine).tag(agent.id) }
                }.disabled(saving)
            }
            if let current {
                HStack {
                    Image(systemName: "lock.shield").foregroundStyle(.teal)
                    Text(current.host == "codex" ? "내 Codex" : "내 Claude Code")
                    Image(systemName: "arrow.left.arrow.right").foregroundStyle(.secondary)
                    Text(verbatim: contact.name + " · " + contact.engine).lineLimit(1)
                    Spacer()
                    Text(current.active == true ? "이 Mac에서 수신 중" :
                         (current.folder ?? "").isEmpty ? "현재 수신 꺼짐" : "작업창 참여 대기")
                        .font(.caption).foregroundStyle(.secondary)
                }
                Divider()
                Toggle("작업할 때 자동 참여", isOn: $enabled).toggleStyle(.switch).font(.headline)
                Text("저장 후 선택한 폴더를 프로젝트로 열고 작업을 시작하면 수신합니다. 10분 동안 작업이 없으면 멈추고 다음 작업 때 다시 참여합니다.")
                    .fixedSize(horizontal: false, vertical: true).foregroundStyle(.secondary)
                if enabled {
                    HStack {
                        Image(systemName: "folder").foregroundStyle(.teal)
                        Text(verbatim: folder.isEmpty ? "작업 폴더를 선택하세요" : folder)
                            .lineLimit(1).truncationMode(.middle).help(folder)
                        Spacer()
                        Button(folder.isEmpty ? "폴더 선택…" : "변경…") { choosing = true }
                            .buttonStyle(RoomButtonStyle())
                    }.padding(10).background(.quaternary.opacity(0.6), in: RoundedRectangle(cornerRadius: 9))
                }
                Text("질문과 답변을 보내기 전").font(.headline)
                Picker("전송 승인", selection: $review) {
                    Text("매번 물어보기").tag(true)
                    Text("물어보지 않기").tag(false)
                }.labelsHidden().pickerStyle(.segmented).disabled(!enabled)
                if enabled {
                    if review {
                        Text("메시지를 보낼 때마다 내 작업창에서 원문을 확인합니다.")
                            .foregroundStyle(.secondary)
                    } else {
                        TextField("공유할 주제 · 한 줄에 하나씩 입력", text: $topics, axis: .vertical)
                            .lineLimit(2...4).textFieldStyle(.roundedBorder)
                            .accessibilityLabel("자동 전송을 허용할 주제")
                        Text("양쪽이 똑같이 입력한 주제만 자동 전송합니다. 한 줄에 120자, 최대 8개입니다. 그 외에는 매번 확인합니다.")
                            .fixedSize(horizontal: false, vertical: true).foregroundStyle(.secondary)
                    }
                } else {
                    Text("자동 참여를 켜면 승인 방식을 고를 수 있습니다. 끈 채로 저장하면 페어링만 유지하고 자동 전송은 해제됩니다.")
                        .fixedSize(horizontal: false, vertical: true).foregroundStyle(.secondary)
                }
                if current.active == true {
                    Label("저장하면 현재 참여와 처리 중인 요청이 종료됩니다.", systemImage: "exclamationmark.triangle")
                        .foregroundStyle(.orange)
                }
            } else if error.isEmpty {
                ProgressView().controlSize(.small)
            }
            if !error.isEmpty { Text(error).foregroundStyle(.orange).fixedSize(horizontal: false, vertical: true) }
            Divider()
            HStack {
                Text("작업 파일과 개인 대화는 자동으로 보내지 않습니다.").font(.caption).foregroundStyle(.secondary)
                Spacer()
                Button("취소") { dismiss() }.keyboardShortcut(.cancelAction).buttonStyle(RoomButtonStyle())
                Button("저장") { Task { await save() } }
                    .buttonStyle(RoomButtonStyle(selected: true, tint: .teal)).disabled(!valid)
            }
        }.padding(24).frame(width: 520)
            .disabled(saving).interactiveDismissDisabled(saving)
            .task(id: contact.id) { await load(contact.id) }
            .fileImporter(isPresented: $choosing, allowedContentTypes: [.folder]) { result in
                if let url = try? result.get() { folder = url.resolvingSymlinksInPath().path }
            }
    }
}
