// Compile with -D PEER_UPDATE_TESTS and the app sources. Pass a release directory.
import Foundation

@main
struct UpdateChecks {
    static func reject(_ expected: UpdateFailure = .invalid, _ work: () throws -> Void) throws {
        do {
            try work()
            fatalError("Accepted invalid input")
        } catch let error as UpdateFailure {
            precondition(error == expected)
        }
    }

    @MainActor static func main() async throws {
        let root = URL(fileURLWithPath: CommandLine.arguments[1]).resolvingSymlinksInPath()
        let feed = try Data(contentsOf: root.appendingPathComponent("PeerRoom-update.json"))
        let release = try RoomRelease.verified(feed)
        let app = try Data(contentsOf: root.appendingPathComponent("Peer-Room-macOS-universal.zip"))
        let link = try Data(contentsOf: root.appendingPathComponent("Peer-Room-Link.zip"))
        try release.validate(app, isLink: false)
        try release.validate(link, isLink: true)
        try reject { try release.validate(link, isLink: false) }
        try reject { try release.validate(app + Data([0]), isLink: false) }
        var envelope = try JSONDecoder().decode([String: Data].self, from: feed)
        for field in ["payload", "signature"] {
            let saved = envelope[field]!
            envelope[field]![0] ^= 1
            try reject { _ = try RoomRelease.verified(JSONEncoder().encode(envelope)) }
            envelope[field] = saved
        }
        for malformed in ["1.2", "1.2.3-beta", "1.01.2", "-1.2.3", "1.2.3/other", "1.2.3.4"] {
            try reject { _ = try RoomRelease.parts(malformed) }
        }
        let next = RoomRelease(version: "1.10.0", app: "", link: "")
        let newer = try next.newer(than: "1.9.9")
        let equal = try next.newer(than: "1.10.0")
        let older = try next.newer(than: "2.0.0")
        precondition(newer && !equal && !older)

        let fm = FileManager.default
        let temp = fm.temporaryDirectory.resolvingSymlinksInPath().appendingPathComponent(UUID().uuidString)
        try fm.createDirectory(at: temp, withIntermediateDirectories: false)
        defer { try? fm.removeItem(at: temp) }
        try RoomUpdater.run("/usr/bin/ditto", ["-x", "-k", root.appendingPathComponent("Peer-Room-macOS-universal.zip").path, temp.path])
        let bundle = temp.appendingPathComponent("Peer Room.app")
        try RoomUpdater.validateBundle(bundle, id: "local.agent-peer.room", version: release.version)
        try reject { try RoomUpdater.validateBundle(bundle, id: "local.agent-peer.room.link", version: release.version) }
        try reject { try RoomUpdater.validateBundle(bundle, id: "local.agent-peer.room", version: "0.0.0") }
        let icon = bundle.appendingPathComponent("Contents/Resources/PeerRoom.icns")
        try Data("changed".utf8).write(to: icon)
        try reject { try RoomUpdater.validateBundle(bundle, id: "local.agent-peer.room", version: release.version) }

        let a = temp.appendingPathComponent("a")
        let b = temp.appendingPathComponent("b")
        for folder in [a, b] {
            try fm.createDirectory(at: folder, withIntermediateDirectories: false)
            try Data().write(to: folder.appendingPathComponent(folder.lastPathComponent))
        }
        func isNew(_ url: URL) -> Bool { fm.fileExists(atPath: url.appendingPathComponent("b").path) }
        do {
            try await RoomUpdater.replace(a, with: b) { path in
                precondition(isNew(path))
                throw UpdateFailure.restart
            }
            fatalError("Missed restart error")
        } catch UpdateFailure.restart {
            precondition(!isNew(a) && isNew(b))
        }
        try await RoomUpdater.replace(a, with: b) { path in precondition(isNew(path)) }
        precondition(isNew(a) && !isNew(b))
        print("PASS v\(release.version): signed feed, both ZIPs, version ordering, app validation, swap and rollback")
    }
}
