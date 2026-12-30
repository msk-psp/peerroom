import SwiftUI
import CryptoKit
import Darwin

enum UpdateFailure: String, LocalizedError {
    case network = "GitHub에 연결할 수 없습니다. 잠시 후 다시 시도하세요."
    case invalid = "업데이트 파일 검증에 실패했습니다. 기존 앱을 유지합니다."
    case location = "사용자 응용 프로그램 폴더에 설치한 앱에서 다시 시도하세요."
    case busy = "진행 중인 Link 수신이 끝난 후 다시 시도하세요."
    case build = "Link 빌드에 실패했습니다. Python과 Xcode Command Line Tools를 확인하세요."
    case install = "앱을 교체할 수 없습니다. 설치 위치와 권한을 확인하세요."
    case restart = "새 버전을 열지 못해 이전 앱으로 복원했습니다."
    case recovery = "이전 앱을 복원할 수 없습니다. 응용 프로그램 폴더의 업데이트 사본을 확인하세요."
    var errorDescription: String? { rawValue }
}

struct RoomRelease: Decodable {
    static let publicKey = "BkH2GTsIGN7pmxkNHbfkDnp38hpYyaJ2rrFjPfdUya4="
    static let base = "https://github.com/msk-psp/peerroom/releases/"
    let version: String
    let app: String
    let link: String

    private struct Envelope: Decodable {
        let payload: Data
        let signature: Data
    }

    static func parts(_ version: String) throws -> [Int] {
        let fields = version.split(separator: ".", omittingEmptySubsequences: false)
        guard fields.count == 3 else { throw UpdateFailure.invalid }
        return try fields.map {
            guard $0.count <= 8, let n = Int($0), n >= 0, String(n) == $0 else {
                throw UpdateFailure.invalid
            }
            return n
        }
    }

    static func verified(_ data: Data) throws -> Self {
        let decoder = JSONDecoder()
        guard let envelope = try? decoder.decode(Envelope.self, from: data),
              let raw = Data(base64Encoded: publicKey),
              let key = try? Curve25519.Signing.PublicKey(rawRepresentation: raw),
              key.isValidSignature(envelope.signature, for: envelope.payload),
              let release = try? decoder.decode(Self.self, from: envelope.payload)
        else { throw UpdateFailure.invalid }
        _ = try parts(release.version)
        return release
    }

    func newer(than installed: String) throws -> Bool {
        try Self.parts(installed).lexicographicallyPrecedes(Self.parts(version))
    }

    func validate(_ archive: Data, isLink: Bool) throws {
        let digest = SHA256.hash(data: archive).map { String(format: "%02x", $0) }.joined()
        guard digest == (isLink ? link : app) else { throw UpdateFailure.invalid }
    }
}

// No GitHub credentials, persistent cache, custom feeds or launch-time network traffic.
private final class ReleaseClient: NSObject, URLSessionTaskDelegate {
    private static func allowed(_ url: URL?) -> Bool {
        guard let url, url.scheme == "https", let host = url.host,
              url.user == nil, url.password == nil, url.port == nil else { return false }
        return ["github.com", "release-assets.githubusercontent.com",
                "objects.githubusercontent.com"].contains(host)
    }

    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest,
                    completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(Self.allowed(request.url) ? request : nil)
    }

    static func get(_ path: String, limit: Int) async throws -> Data {
        guard let url = URL(string: RoomRelease.base + path), allowed(url) else { throw UpdateFailure.invalid }
        let config = URLSessionConfiguration.ephemeral
        config.httpShouldSetCookies = false
        config.urlCredentialStorage = nil
        config.timeoutIntervalForRequest = 20
        config.timeoutIntervalForResource = 90
        let session = URLSession(configuration: config, delegate: ReleaseClient(), delegateQueue: nil)
        defer { session.invalidateAndCancel() }
        do {
            let (bytes, response) = try await session.bytes(from: url)
            guard let http = response as? HTTPURLResponse, http.statusCode == 200,
                  allowed(http.url), http.expectedContentLength <= limit else { throw UpdateFailure.network }
            var data = Data()
            for try await byte in bytes {
                guard data.count < limit else { throw UpdateFailure.invalid }
                data.append(byte)
            }
            return data
        } catch let failure as UpdateFailure { throw failure }
        catch { throw UpdateFailure.network }
    }
}

struct RoomUpdater {
    let current: URL
    let identifier: String
    let version: String
    let python: String?
    var isLink: Bool { identifier == "local.agent-peer.room.link" }

    init(bundle: Bundle = .main) throws {
        guard let id = bundle.bundleIdentifier, ["local.agent-peer.room", "local.agent-peer.room.link"].contains(id),
              let installed = bundle.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String
        else { throw UpdateFailure.location }
        identifier = id
        version = installed
        current = bundle.bundleURL.standardizedFileURL
        python = bundle.object(forInfoDictionaryKey: "PeerPython") as? String
    }

    private func validateLocation() throws {
        let home = FileManager.default.homeDirectoryForCurrentUser
        let apps = home.appendingPathComponent("Applications", isDirectory: true)
        let target = apps.appendingPathComponent(isLink ? "Peer Room Link.app" : "Peer Room.app", isDirectory: true)
        guard current.path == target.path, current.resolvingSymlinksInPath().path == target.path,
              FileManager.default.isWritableFile(atPath: apps.path),
              let attrs = try? FileManager.default.attributesOfItem(atPath: current.path),
              attrs[.ownerAccountID] as? UInt32 == getuid()
        else { throw UpdateFailure.location }
        if isLink && FileManager.default.fileExists(atPath:
            home.appendingPathComponent(".local/state/agent-peer-p2p/native.json").path) {
            throw UpdateFailure.busy
        }
    }

    static func run(_ program: String, _ args: [String], failure: UpdateFailure = .invalid) throws {
        let task = Process()
        task.executableURL = URL(fileURLWithPath: program)
        task.arguments = args
        task.standardOutput = FileHandle.nullDevice
        task.standardError = FileHandle.nullDevice
        task.standardInput = FileHandle.nullDevice
        task.environment = ["HOME": NSHomeDirectory(), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LANG": "en_US.UTF-8"]
        do { try task.run() } catch { throw failure }
        task.waitUntilExit()
        guard task.terminationStatus == 0 else { throw failure }
    }

    static func validateBundle(_ url: URL, id: String, version: String) throws {
        let file = url.appendingPathComponent("Contents/Info.plist")
        guard url.standardizedFileURL.path == url.resolvingSymlinksInPath().path,
              let data = try? Data(contentsOf: file),
              let info = try? PropertyListSerialization.propertyList(from: data, format: nil) as? [String: Any],
              info["CFBundleIdentifier"] as? String == id,
              info["CFBundleShortVersionString"] as? String == version,
              info["CFBundleExecutable"] as? String == "PeerRoom",
              FileManager.default.isExecutableFile(atPath: url.appendingPathComponent("Contents/MacOS/PeerRoom").path)
        else { throw UpdateFailure.invalid }
        try run("/usr/bin/codesign", ["--verify", "--strict", "--all-architectures", url.path])
    }

    func prepare(_ release: RoomRelease, in folder: URL) async throws -> URL {
        let name = isLink ? "Peer-Room-Link.zip" : "Peer-Room-macOS-universal.zip"
        let data = try await ReleaseClient.get("download/v\(release.version)/\(name)", limit: 32_000_000)
        try release.validate(data, isLink: isLink)
        let zip = folder.appendingPathComponent(name)
        try data.write(to: zip, options: .withoutOverwriting)
        try Self.run("/usr/bin/ditto", ["-x", "-k", zip.path, folder.path])
        var root = folder
        if isLink {
            root = folder.appendingPathComponent("Peer-Room-Link", isDirectory: true)
            guard let python, python.hasPrefix("/") else { throw UpdateFailure.build }
            try Self.run(python, ["-I", root.appendingPathComponent("install.py").path, "--stage-only"], failure: .build)
        }
        let candidate = root.appendingPathComponent(current.lastPathComponent, isDirectory: true)
        try Self.validateBundle(candidate, id: identifier, version: release.version)
        return candidate
    }

    // Keep the old bundle in the private staging folder until the new process starts.
    @MainActor static func replace(_ current: URL, with candidate: URL,
                                   launch: (URL) async throws -> Void) async throws {
        guard renamex_np(current.path, candidate.path, UInt32(RENAME_SWAP)) == 0 else { throw UpdateFailure.install }
        do {
            try await launch(current)
        } catch {
            guard renamex_np(current.path, candidate.path, UInt32(RENAME_SWAP)) == 0 else {
                throw UpdateFailure.recovery
            }
            throw UpdateFailure.restart
        }
    }

    @MainActor static func launch(_ url: URL) async throws {
        let config = NSWorkspace.OpenConfiguration()
        config.createsNewApplicationInstance = true
        config.activates = true
        let next = try await NSWorkspace.shared.openApplication(at: url, configuration: config)
        guard next.processIdentifier != getpid(), next.bundleURL?.path == url.path else { throw UpdateFailure.restart }
        for _ in 0..<100 {
            if next.isTerminated { throw UpdateFailure.restart }
            if next.isFinishedLaunching { return }
            try await Task.sleep(nanoseconds: 100_000_000)
        }
        next.terminate()
        throw UpdateFailure.restart
    }

    @MainActor func update(progress: (String) -> Void) async throws -> Bool {
        let manifest = try await ReleaseClient.get("latest/download/PeerRoom-update.json", limit: 8192)
        let release = try RoomRelease.verified(manifest)
        guard try release.newer(than: version) else { return false }
        try validateLocation()
        let folder = current.deletingLastPathComponent()
            .appendingPathComponent(".peer-update-" + UUID().uuidString, isDirectory: true)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: false,
                                                attributes: [.posixPermissions: 0o700])
        var cleanup = true
        defer { if cleanup { try? FileManager.default.removeItem(at: folder) } }
        progress(isLink ? "v\(release.version) 다운로드 및 빌드 중" : "v\(release.version) 다운로드 중")
        let candidate = try await prepare(release, in: folder)
        try validateLocation()
        try Self.validateBundle(current, id: identifier, version: version)
        progress("업데이트 후 다시 여는 중")
        do {
            try await Self.replace(current, with: candidate, launch: Self.launch)
        } catch UpdateFailure.recovery {
            cleanup = false
            throw UpdateFailure.recovery
        }
        return true
    }
}

struct UpdateButton: View {
    @State private var busy = false
    @State private var label = "업데이트"
    @State private var error: UpdateFailure?

    var body: some View {
        Button {
            guard !busy else { return }
            busy = true
            label = "새 버전 확인 중"
            Task { @MainActor in
                defer { busy = false }
                do {
                    if try await RoomUpdater().update(progress: { label = $0 }) {
                        NSApp.terminate(nil)
                    } else {
                        label = "최신 버전입니다"
                    }
                } catch {
                    self.error = error as? UpdateFailure ?? .install
                    label = "업데이트 다시 시도"
                }
            }
        } label: {
            HStack(spacing: 8) {
                if busy {
                    ProgressView().controlSize(.small)
                } else {
                    Image(systemName: label == "최신 버전입니다" ? "checkmark.circle.fill" : "arrow.down.circle")
                }
                Text(label).font(.callout.weight(.medium))
                Spacer()
            }
        }
        .buttonStyle(RoomButtonStyle(kind: .row, tint: .indigo))
        .foregroundStyle(.indigo)
        .disabled(busy)
        .help("GitHub에 새 버전이 있으면 설치하고 앱을 다시 엽니다.")
        .alert("업데이트하지 못했습니다", isPresented: Binding(get: { error != nil }, set: { if !$0 { error = nil } })) {
            Button("확인") { error = nil }
        } message: { Text(error?.rawValue ?? "") }
    }
}
