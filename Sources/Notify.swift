// Tells the person when a kept site signs out, or is about to: a macOS notification from Umbra.app,
// once per lapse. Each one is also a line in the profile's notifications log, which is where tests
// (UMBRA_NOTIFY=log posts nothing to the screen) and anyone without a screen look.
import AppKit
import UserNotifications

enum Notify {
    static func post(_ kind: String, site: String, title: String, body: String, done: @escaping () -> Void) {
        let at = ISO8601DateFormatter().string(from: Date())
        appendPrivate([at, kind, site, body].joined(separator: "\t"), to: privateFile("notifications", "log"))
        guard kind != "recovered", environment["UMBRA_NOTIFY"] != "log" else { return done() }
        var finished = false
        let finish = { if !finished { finished = true; done() } }
        DispatchQueue.main.asyncAfter(deadline: .now() + 5, execute: finish)  // a refused or slow center never holds a run
        let center = UNUserNotificationCenter.current()
        center.requestAuthorization(options: [.alert, .sound]) { granted, _ in
            guard granted else { return DispatchQueue.main.async(execute: finish) }
            let content = UNMutableNotificationContent()
            content.title = title
            content.body = body
            content.sound = .default
            center.add(UNNotificationRequest(identifier: "umbra.\(profile ?? "default").\(kind).\(site)", content: content, trigger: nil)) { _ in
                DispatchQueue.main.async(execute: finish)
            }
        }
    }
}
