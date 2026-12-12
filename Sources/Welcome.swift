// The welcome: once per version, the first time a person opens Umbra's window after installing or
// updating. A window of night, the braille field fading in from the eclipse's rim, and the icon and one
// line in the corner; any key or click dissolves it into Home. It rides only on the person's own
// window, on the default profile.
import AppKit

enum Welcome {
    enum Kind: String { case first, update }

    /// What changed, in one line, for the update copy.
    static let news = "Settings, a light theme and full screen."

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
    /// screen. UMBRA_WELCOME=1 with UMBRA_WELCOME_FILE lets a throwaway profile have one, to try it or
    /// test it (invisible under UMBRA_UNSEEN); =0 turns it off.
    static func kind() -> Kind? {
        let opt = environment["UMBRA_WELCOME"]
        let testing = opt == "1" && profile != nil && environment["UMBRA_WELCOME_FILE"] != nil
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

    /// What the welcome becomes: the app's window (up, still transparent), the field behind its pages,
    /// and how to bring the pages in once the welcome's own field has turned into that one.
    struct Handoff {
        let window: NSWindow
        let field: Flow
        let reveal: () -> Void
    }

    /// Shows the welcome in `frame`, the app window's own; when it ends, `next` hands over to that window.
    static func show(_ kind: Kind, in frame: NSRect, into next: @escaping () -> Handoff?) {
        let window = NSWindow(contentRect: frame,
                              styleMask: [.titled, .fullSizeContentView], backing: .buffered, defer: false)
        window.titlebarAppearsTransparent = true
        window.titleVisibility = .hidden
        [.closeButton, .miniaturizeButton, .zoomButton].forEach { window.standardWindowButton($0)?.isHidden = true }
        window.appearance = Theme.chosen.appearance  // the app's, so the two fields match at the cut
        window.backgroundColor = night
        window.isReleasedWhenClosed = false
        let stage = Stage(kind) { [weak window] in
            if let window { finish(window, next) }
        }
        window.contentView = stage
        window.setFrame(frame, display: false)
        shown = window
        if unseen {  // only a test that asked: nobody can dismiss it, so it goes once revealed
            window.alphaValue = 0
            window.ignoresMouseEvents = true
            window.orderFrontRegardless()
            DispatchQueue.main.asyncAfter(deadline: .now() + 3) { finish(window, next) }
            return
        }
        NSApp.setActivationPolicy(.regular)
        window.makeKeyAndOrderFront(nil)
        window.makeFirstResponder(stage)
        NSApp.activate(ignoringOtherApps: true)
    }

    /// A match cut rather than a fade: the words leave, the eclipse glides and shrinks into the place
    /// the app's field has it, and once the two fields are the same picture the app's window, in the
    /// same frame, takes over and its pages come in over the field. Reduce Motion gets a plain crossfade.
    private static func finish(_ window: NSWindow, _ next: @escaping () -> Handoff?) {
        guard shown === window, !fading else { return }
        fading = true
        remember()
        let hand = next()
        guard let hand, !unseen, let stage = window.contentView as? Stage else {
            NSAnimationContext.runAnimationGroup({ $0.duration = unseen ? 0 : 0.5; window.animator().alphaValue = 0 }) {
                if shown === window { close() }
            }
            return
        }
        stage.quiet()
        if NSWorkspace.shared.accessibilityDisplayShouldReduceMotion {
            return NSAnimationContext.runAnimationGroup({ $0.duration = 0.4; hand.window.animator().alphaValue = 1 }) {
                if shown === window { close() }
            }
        }
        stage.flow.live = hand.field.live
        stage.flow.glide(to: hand.field.center, size: hand.field.size, calm: hand.field.calm, hush: hand.field.hush, after: 0.3, over: 1.1) {
            hand.field.phase = stage.flow.phase
            hand.field.display()
            hand.reveal()
            hand.window.alphaValue = 1
            DispatchQueue.main.async { if shown === window { close() } }  // once the app's frame is on screen
        }
    }

    /// The stage: the field, the corner mark and the hint; any key or click ends it.
    private final class Stage: NSView {
        let end: () -> Void
        let flow = Flow()
        let corner: NSStackView
        let hint = NSTextField(labelWithString: "press any key")
        private var quieted = false  // once ending, the opening's late beats must not undo the cut

        init(_ kind: Kind, end: @escaping () -> Void) {
            self.end = end
            let icon = NSImageView(image: NSApp.applicationIconImage ?? NSImage())
            icon.imageScaling = .scaleProportionallyUpOrDown
            let name = NSTextField(labelWithString: "Umbra")
            name.font = .systemFont(ofSize: 22, weight: .semibold)
            name.textColor = .labelColor
            let brand = NSStackView(views: [icon, name])
            brand.spacing = 10
            let (lead, rest) = kind == .first
                ? ("Your browser, signed in and out of sight.", " Agents use it while you keep your screen.")
                : ("Umbra \(thisVersion).", " \(Welcome.news) Everything you signed in to is still here.")
            let text = NSMutableAttributedString(string: lead, attributes: [.foregroundColor: NSColor.labelColor])
            text.append(NSAttributedString(string: rest, attributes: [.foregroundColor: muted]))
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
            hint.textColor = .tertiaryLabelColor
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
                guard let self, !self.quieted else { return }
                NSAnimationContext.runAnimationGroup { $0.duration = 1.2; self.corner.animator().alphaValue = 1; self.hint.animator().alphaValue = 1 }
            }
            DispatchQueue.main.asyncAfter(deadline: .now() + 2.4) { [weak self] in if self?.quieted == false { self?.flow.live = true } }
        }

        required init?(coder: NSCoder) { nil }

        /// The words go first, so the field alone carries into the app.
        func quiet() {
            quieted = true
            NSAnimationContext.runAnimationGroup { context in
                context.duration = 0.45
                context.timingFunction = CAMediaTimingFunction(name: .easeIn)
                corner.animator().alphaValue = 0
                hint.animator().alphaValue = 0
            }
        }

        override func draw(_ dirtyRect: NSRect) {  // night: in dark, the disc's own black, so only its rim shows it
            night.setFill()
            dirtyRect.fill()
        }
        override var acceptsFirstResponder: Bool { true }
        override func keyDown(with event: NSEvent) { end() }
        override func mouseDown(with event: NSEvent) { end() }
    }
}
