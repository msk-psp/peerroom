import AppKit
import SwiftUI
import UserNotifications

// Notification text and actions are local constants, never message content.
enum ApprovalAlerts {
    static let prefix = "peer.approval."
    static let category = "PEER_REVIEW"

    static func permission(_ settings: UNNotificationSettings) -> String {
        switch settings.authorizationStatus {
        case .authorized: return "authorized"
        case .provisional: return "provisional"
        case .denied: return "denied"
        case .notDetermined: return "notDetermined"
        default: return "unavailable"
        }
    }

    static func requestAccess() async -> Bool {
        let center = UNUserNotificationCenter.current()
        let status = await center.notificationSettings()
        if status.authorizationStatus == .notDetermined {
            return (try? await center.requestAuthorization(options: [.alert])) == true
        }
        return status.authorizationStatus == .authorized
    }

    static func clear(_ ids: [String]) {
        guard !ids.isEmpty else { return }
        let center = UNUserNotificationCenter.current()
        center.removePendingNotificationRequests(withIdentifiers: ids)
        center.removeDeliveredNotifications(withIdentifiers: ids)
    }

    static func prune() async {
        let delivered = await UNUserNotificationCenter.current().deliveredNotifications()
        let now = Date().timeIntervalSince1970
        clear(delivered.compactMap { notice in
            let r = notice.request
            guard r.identifier.hasPrefix(prefix),
                  let deadline = r.content.userInfo["expiry"] as? NSNumber,
                  deadline.doubleValue <= now else { return nil }
            return r.identifier
        })
    }

    // Run from the installed bundle even if no viewer window is open.
    static func command(_ action: String) async throws -> [String: Any] {
        let center = UNUserNotificationCenter.current()
        if action == "authorize" { _ = await requestAccess() }
        let settings = await center.notificationSettings()
        var result: [String: Any] = ["permission": permission(settings),
                                     "alerts": settings.alertSetting == .enabled,
                                     "notificationCenter": settings.notificationCenterSetting == .enabled]
        if action == "authorize" || action == "status" {
            let delivered = await center.deliveredNotifications()
            result["delivered"] = delivered.filter { $0.request.identifier.hasPrefix(prefix) }.count
            return result
        }
        struct Input: Decodable {
            let token: String
            let expiry: Int
            let kind: String
        }
        let data = FileHandle.standardInput.readData(ofLength: 513)
        guard data.count <= 512 else { throw CocoaError(.fileReadCorruptFile) }
        let input = try JSONDecoder().decode(Input.self, from: data)
        guard input.token.utf8.count == 64, input.token.utf8.allSatisfy({
            (48...57).contains($0) || (97...102).contains($0)
        }), ["ask", "reply", "team", "test"].contains(input.kind)
        else { throw CocoaError(.fileReadCorruptFile) }
        let id = prefix + input.token
        switch action {
        case "clear":
            clear([id])
            result["cleared"] = true
        case "check":
            let delivered = await center.deliveredNotifications()
            result["present"] = delivered.contains {
                $0.request.identifier == id && $0.request.content.categoryIdentifier == category
            }
        case "post":
            guard settings.authorizationStatus == .authorized,
                  Double(input.expiry) > Date().timeIntervalSince1970 else {
                result["submitted"] = false
                return result
            }
            let content = UNMutableNotificationContent()
            content.categoryIdentifier = category
            content.userInfo = ["expiry": input.expiry, "team": input.kind == "team"]
            content.title = "Peer · 승인 필요"
            switch input.kind {
            case "test":
                content.title = "Peer · 승인 알림 테스트"
                content.body = "시험용 요청입니다. 실제 전송이나 승인은 필요하지 않습니다."
            case "team":
                content.body = "변경안이 기다리고 있습니다. Codex에서 내용을 검토해 주세요."
            default:
                content.body = "메시지 전송 전 확인이 필요합니다. 원래 작업창에서 검토해 주세요."
            }
            try await center.add(UNNotificationRequest(identifier: id, content: content, trigger: nil))
            result["submitted"] = true
        default: throw CocoaError(.fileReadCorruptFile)
        }
        return result
    }
}

extension Notification.Name {
    static let peerReview = Notification.Name("PeerShowReview")
}

final class AlertDelegate: NSObject, NSApplicationDelegate, UNUserNotificationCenterDelegate {
    func applicationWillFinishLaunching(_ notification: Notification) {
        UNUserNotificationCenter.current().delegate = self
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification,
                                withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void) {
        completionHandler(notification.request.content.categoryIdentifier == ApprovalAlerts.category ? [.banner, .list] : [])
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
                                withCompletionHandler completionHandler: @escaping () -> Void) {
        if response.actionIdentifier == UNNotificationDefaultActionIdentifier &&
            response.notification.request.content.categoryIdentifier == ApprovalAlerts.category {
            DispatchQueue.main.async {
                NSApp.activate(ignoringOtherApps: true)
                NSApp.windows.first(where: { $0.canBecomeKey })?.makeKeyAndOrderFront(nil)
                NotificationCenter.default.post(name: .peerReview, object: response.notification.request.content.userInfo["team"])
            }
        }
        completionHandler()
    }
}

#if !PEER_UPDATE_TESTS
@main
#endif
struct PeerRoomEntry {
    @MainActor static func main() {
        umask(0o077)
        let arguments = CommandLine.arguments
        if arguments.count == 3 && arguments[1] == "--alerts" {
            let application = NSApplication.shared
            application.setActivationPolicy(.accessory)
            let delegate = AlertDelegate()
            application.delegate = delegate
            Task { @MainActor in
                do {
                    let result = try await ApprovalAlerts.command(arguments[2])
                    let output = try JSONSerialization.data(withJSONObject: result, options: .sortedKeys)
                    print(String(decoding: output, as: UTF8.self))
                    exit(0)
                } catch {
                    print("{\"status\":\"notification_unavailable\"}")
                    exit(2)
                }
            }
            withExtendedLifetime(delegate) { application.run() }
        } else {
            PeerRoom.main()
        }
    }
}
