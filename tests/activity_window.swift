// Check the window against real loopback history. Never send input to the desktop.
import AppKit

var args: [String] = []  // The command line normally lives in main.swift.

@main
enum ActivityWindow {
    static func main() throws {
        guard unseen, profile?.hasPrefix("test-") == true, environment["UMBRA_UPDATES"] == "off" else { exit(1) }
        let app = NSApplication.shared
        app.setActivationPolicy(.prohibited)
        SignInWindow.request(try readSites(), timeout: 5) { _ in }
        guard let shown = SignInWindow.shown, let window = app.windows.first(where: { $0.delegate === shown }) else { exit(2) }
        func descendants(_ root: NSView) -> [NSView] { [root] + root.subviews.flatMap(descendants) }
        func views() -> [NSView] { window.contentView.map(descendants) ?? [] }
        func labels() -> [String] { views().compactMap { ($0 as? NSTextField)?.stringValue } }
        func buttons() -> [NSButton] { views().compactMap { $0 as? NSButton } }
        guard let activity = buttons().first(where: { $0.accessibilityLabel() == "Activity" }) else { exit(3) }
        guard window.makeFirstResponder(activity) else { exit(6) }
        activity.performClick(nil)
        window.contentView?.layoutSubtreeIfNeeded()
        let list = labels()
        let actions = buttons().filter { $0.title == "Open Accounts" }
        guard let action = actions.first, !action.visibleRect.isEmpty else { exit(4) }
        guard window.firstResponder === action, action.accessibilityLabel() == "Open Accounts" else { exit(7) }
        guard let button = NSAccessibility.unignoredDescendant(of: action) as? NSAccessibilityProtocol,
              button.isAccessibilityElement(), button.accessibilityRole() == .button, button.isAccessibilityEnabled(),
              button.accessibilityTitle() == "Open Accounts" || button.accessibilityLabel() == "Open Accounts" else { exit(8) }
        action.performClick(nil)
        window.contentView?.layoutSubtreeIfNeeded()
        guard let add = buttons().first(where: { $0.title == "Add Account…" }), !add.visibleRect.isEmpty else { exit(5) }
        let menu = window.firstResponder as? NSPopUpButton
        let canCheck = menu?.menu?.item(withTitle: "Check Again")?.action != nil
        let report: [String: Any] = [
            "reads": list.filter { $0 == "read" }.count,
            "stopped": list.filter { $0 == "Sign-in check · exit 3" }.count,
            "otherError": list.filter { $0 == "exit 2" }.count,
            "summary": list.filter { $0 == "2 reads stopped at the sign-in check" }.count,
            "emptyAdvice": list.contains { $0.contains("choose Add Account") } && !list.contains { $0.contains("Check Again") },
            "savedAdvice": list.contains { $0.contains("Choose Check Again") },
            "menuFocused": menu?.accessibilityLabel() == "More for Library" && menu?.visibleRect.isEmpty == false && canCheck,
            "focused": window.firstResponder === add,
            "actions": actions.count,
            "accounts": labels().contains("No accounts yet")
        ]
        FileHandle.standardOutput.write(try JSONSerialization.data(withJSONObject: report))
    }
}
