// The welcome: once per version, the first time a person opens Umbra's window after installing or
// updating. A black window, the braille field fading in from the eclipse's rim, and the icon and one
// line in the corner; any key or click fades it into Home. It rides only on the person's own
// window, on the default profile.
import AppKit

enum Welcome {
    enum Kind: String { case first, update }

    /// What changed, in one line, for the update copy.
    static let news = "Page habits and a new look."

    static var marker: URL {
        environment["UMBRA_WELCOME_FILE"].map { URL(fileURLWithPath: $0) } ?? supportDir.appendingPathComponent("welcomed")
    }

    /// The welcome due for `version`, given the last version welcomed: none, then the first-launch
    /// copy; an older one, the update copy; this one or a newer one, nothing.
    static func due(_ version: String, after seen: String?) -> Kind? {
        guard let seen = seen?.trimmingCharacters(in: .whitespacesAndNewlines), !seen.isEmpty else { return .first }
        let parts = { (v: String) in v.split(separator: ".").map { Int($0) ?? 0 } }
        let a = parts(version), b = parts(seen)
        for i in 0..<max(a.count, b.count) where (i < a.count ? a[i] : 0) != (i < b.count ? b[i] : 0) {
            return (i < a.count ? a[i] : 0) > (i < b.count ? b[i] : 0) ? .update : nil
        }
        return nil
    }

    /// Whether this request may show it: the person's own window on the default profile, seen on
    /// screen. UMBRA_WELCOME=1 lets a test have one (invisible under UMBRA_UNSEEN); =0 turns it off.
    static func kind() -> Kind? {
        let opt = environment["UMBRA_WELCOME"]
        let testing = opt == "1" && profile != nil && unseen && environment["UMBRA_WELCOME_FILE"] != nil
        guard opt != "0", testing || (profile == nil && !unseen) else { return nil }
        return due(thisVersion, after: try? String(contentsOf: marker, encoding: .utf8))
    }

    private static func remember() {
        let dir = marker.deletingLastPathComponent()
        let temp = dir.appendingPathComponent(".welcomed-\(UUID().uuidString)")
        let files = FileManager.default
        try? files.createDirectory(at: dir, withIntermediateDirectories: true)
        guard files.createFile(atPath: temp.path, contents: Data((thisVersion + "\n").utf8),
                               attributes: [.posixPermissions: 0o600]) else { return }
        if rename(temp.path, marker.path) != 0 { unlink(temp.path) }
    }

    private static var shown: NSWindow?
    private static var fading = false
    static var isShowing: Bool { shown != nil }

    static func close() {
        guard let window = shown else { return }
        shown = nil
        fading = false
        window.orderOut(nil)
        window.contentView = nil
    }

    /// Shows the welcome, then calls `done` once it has faded out.
    static func show(_ kind: Kind, done: @escaping () -> Void) {
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 960, height: 600),
                              styleMask: [.titled, .fullSizeContentView], backing: .buffered, defer: false)
        window.titlebarAppearsTransparent = true
        window.titleVisibility = .hidden
        [.closeButton, .miniaturizeButton, .zoomButton].forEach { window.standardWindowButton($0)?.isHidden = true }
        window.appearance = NSAppearance(named: .darkAqua)
        window.backgroundColor = NSColor(srgbRed: 0x05 / 255, green: 0x05 / 255, blue: 0x07 / 255, alpha: 1)
        window.isReleasedWhenClosed = false
        let stage = Stage(kind) { [weak window] in
            if let window { finish(window, done) }
        }
        window.contentView = stage
        window.center()
        shown = window
        if unseen {  // only a test that asked: nobody can dismiss it, so it goes once revealed
            window.alphaValue = 0
            window.ignoresMouseEvents = true
            window.orderFrontRegardless()
            DispatchQueue.main.asyncAfter(deadline: .now() + 3) { finish(window, done) }
            return
        }
        NSApp.setActivationPolicy(.regular)
        window.makeKeyAndOrderFront(nil)
        window.makeFirstResponder(stage)
        NSApp.activate(ignoringOtherApps: true)
    }

    private static func finish(_ window: NSWindow, _ done: @escaping () -> Void) {
        guard shown === window, !fading else { return }
        fading = true
        remember()
        NSAnimationContext.runAnimationGroup({ $0.duration = unseen ? 0 : 0.4; window.animator().alphaValue = 0 }) {
            guard shown === window else { return }
            close()
            done()
        }
    }

    /// The black stage: the field, the corner mark and the hint; any key or click ends it.
    private final class Stage: NSView {
        let end: () -> Void
        let flow = Flow()
        let corner: NSStackView
        let hint = NSTextField(labelWithString: "press any key")

        init(_ kind: Kind, end: @escaping () -> Void) {
            self.end = end
            let icon = NSImageView(image: NSApp.applicationIconImage ?? NSImage())
            icon.imageScaling = .scaleProportionallyUpOrDown
            let name = NSTextField(labelWithString: "Umbra")
            name.font = .systemFont(ofSize: 22, weight: .semibold)
            name.textColor = NSColor(white: 0.93, alpha: 1)
            let brand = NSStackView(views: [icon, name])
            brand.spacing = 10
            let (lead, rest) = kind == .first
                ? ("Your browser, signed in and out of sight.", " Agents use it while you keep your screen.")
                : ("Umbra \(thisVersion).", " \(Welcome.news) Everything you signed in to is still here.")
            let text = NSMutableAttributedString(string: lead, attributes: [.foregroundColor: NSColor(white: 0.93, alpha: 1)])
            text.append(NSAttributedString(string: rest, attributes: [.foregroundColor: NSColor(srgbRed: 0.56, green: 0.55, blue: 0.62, alpha: 1)]))
            text.addAttribute(.font, value: NSFont.systemFont(ofSize: 15), range: NSRange(location: 0, length: text.length))
            let line = NSTextField(labelWithAttributedString: text)
            line.lineBreakMode = .byWordWrapping
            line.preferredMaxLayoutWidth = 400
            corner = NSStackView(views: [brand, line])
            corner.orientation = .vertical
            corner.alignment = .leading
            corner.spacing = 10
            super.init(frame: .zero)
            flow.center = CGPoint(x: 0.64, y: 0.44)
            flow.size = 0.22
            flow.calm = CGPoint(x: 0.46, y: 0.62)
            flow.hush = 0.7
            let still = NSWorkspace.shared.accessibilityDisplayShouldReduceMotion
            if !still { flow.revealFrom = flow.phase }
            hint.font = .monospacedSystemFont(ofSize: 11, weight: .regular)
            hint.textColor = NSColor(white: 1, alpha: 0.28)
            for view in [flow, corner, hint] as [NSView] {
                view.translatesAutoresizingMaskIntoConstraints = false
                addSubview(view)
            }
            NSLayoutConstraint.activate([
                flow.leadingAnchor.constraint(equalTo: leadingAnchor), flow.trailingAnchor.constraint(equalTo: trailingAnchor),
                flow.topAnchor.constraint(equalTo: topAnchor), flow.bottomAnchor.constraint(equalTo: bottomAnchor),
                icon.widthAnchor.constraint(equalToConstant: 32), icon.heightAnchor.constraint(equalToConstant: 32),
                corner.leadingAnchor.constraint(equalTo: leadingAnchor, constant: 40), corner.bottomAnchor.constraint(equalTo: bottomAnchor, constant: -40),
                line.widthAnchor.constraint(lessThanOrEqualToConstant: 400),
                hint.trailingAnchor.constraint(equalTo: trailingAnchor, constant: -40), hint.bottomAnchor.constraint(equalTo: bottomAnchor, constant: -44),
            ])
            [corner, hint].forEach { $0.alphaValue = still ? 1 : 0 }
            guard !still else { return }
            DispatchQueue.main.asyncAfter(deadline: .now() + 1.9) { [weak self] in
                guard let self else { return }
                NSAnimationContext.runAnimationGroup { $0.duration = 1.2; self.corner.animator().alphaValue = 1; self.hint.animator().alphaValue = 1 }
            }
            DispatchQueue.main.asyncAfter(deadline: .now() + 2.4) { [weak self] in self?.flow.live = true }
        }

        required init?(coder: NSCoder) { nil }
        override func draw(_ dirtyRect: NSRect) {  // the disc's own black, so only its rim shows it
            tone(0x121116, 0x050507).setFill()
            dirtyRect.fill()
        }
        override var acceptsFirstResponder: Bool { true }
        override func keyDown(with event: NSEvent) { end() }
        override func mouseDown(with event: NSEvent) { end() }
    }
}
