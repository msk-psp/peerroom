// Run on the release Mac only. No signing material is included in the app.
import CryptoKit
import Foundation
import Darwin

func fail(_ message: String) -> Never {
    FileHandle.standardError.write(Data((message + "\n").utf8))
    exit(1)
}
umask(0o077)
let fm = FileManager.default
let location = fm.homeDirectoryForCurrentUser.appendingPathComponent(".config/peerroom-release")
let path = location.appendingPathComponent("signing.key")
let args = Array(CommandLine.arguments.dropFirst())
if args == ["--init"] {
    try fm.createDirectory(at: location, withIntermediateDirectories: true,
                           attributes: [.posixPermissions: 0o700])
    let key = Curve25519.Signing.PrivateKey()
    try key.rawRepresentation.write(to: path, options: .withoutOverwriting)
    print(key.publicKey.rawRepresentation.base64EncodedString())
    exit(0)
}
guard args.count == 2 else { fail("Usage: swift tools/sign-release.swift VERSION DIST") }
let version = args[0]
let folder = URL(fileURLWithPath: args[1], isDirectory: true)
let attrs = try fm.attributesOfItem(atPath: path.path)
guard attrs[.type] as? FileAttributeType == .typeRegular,
      attrs[.ownerAccountID] as? UInt32 == getuid(),
      attrs[.posixPermissions] as? Int == 0o600 else { fail("Check release key ownership and permissions.") }
let key = try Curve25519.Signing.PrivateKey(rawRepresentation: Data(contentsOf: path))
let source = try String(contentsOfFile: "scripts/agent_collaboration/peer/Updates.swift", encoding: .utf8)
guard source.contains("static let publicKey = \"\(key.publicKey.rawRepresentation.base64EncodedString())\"")
else { fail("Release key does not match this app.") }
func digest(_ name: String) throws -> String {
    SHA256.hash(data: try Data(contentsOf: folder.appendingPathComponent(name)))
        .map { String(format: "%02x", $0) }.joined()
}
let payload = try JSONSerialization.data(withJSONObject: [
    "version": version,
    "app": try digest("Peer-Room-macOS-universal.zip"),
    "link": try digest("Peer-Room-Link.zip")
], options: [.sortedKeys])
let manifest = try JSONSerialization.data(withJSONObject: [
    "payload": payload.base64EncodedString(),
    "signature": try key.signature(for: payload).base64EncodedString()
], options: [.sortedKeys])
try manifest.write(to: folder.appendingPathComponent("PeerRoom-update.json"), options: .withoutOverwriting)
