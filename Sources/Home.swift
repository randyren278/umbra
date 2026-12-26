// The app window's pages beside Accounts: what agents are doing now (live tabs, running commands),
// the habits it keeps, and the record of recent commands. All of it is read from the daemon that owns
// the window; nothing here is stored.
import AppKit
import WebKit

enum Section: String, CaseIterable {
    case home = "Home", habits = "Habits", activity = "Activity", settings = "Settings"
    var symbol: String { ["house", "clock.arrow.circlepath", "list.bullet.rectangle", "gearshape"][Self.allCases.firstIndex(of: self)!] }
    /// The sidebar's list; Settings is the gear at its foot.
    static let listed: [Section] = [.home, .habits, .activity]
}

func working(_ engine: Engine?) -> [Runtime.Job] { engine?.runtime.jobs.filter { !chores.contains($0.command.name) } ?? [] }

private func label(_ text: String, _ size: CGFloat, _ weight: NSFont.Weight = .regular, _ color: NSColor = .labelColor) -> NSTextField {
    let field = NSTextField(labelWithString: text)
    field.font = .systemFont(ofSize: size, weight: weight)
    field.textColor = color
    return field
}

private func code(_ text: String, _ size: CGFloat = 11, _ color: NSColor = .secondaryLabelColor) -> NSTextField {
    let field = NSTextField(labelWithString: text)
    field.font = .monospacedSystemFont(ofSize: size, weight: .regular)
    field.textColor = color
    field.lineBreakMode = .byTruncatingTail
    return field
}

/// A label that wraps to the width it is given instead of asking for its one-line width, which would
/// widen a resizable window to fit the sentence.
private func wrapping(_ field: NSTextField) -> NSTextField {
    field.lineBreakMode = .byWordWrapping
    field.maximumNumberOfLines = 0
    field.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
    return field
}

private func stack(_ views: [NSView], vertical: Bool = true, spacing: CGFloat = 8, align: NSLayoutConstraint.Attribute? = nil) -> NSStackView {
    let s = NSStackView(views: views)
    s.orientation = vertical ? .vertical : .horizontal
    s.spacing = spacing
    s.alignment = align ?? (vertical ? .leading : .centerY)
    return s
}

private func gap() -> NSView {
    let v = NSView()
    v.setContentHuggingPriority(.init(1), for: .horizontal)
    v.setContentCompressionResistancePriority(.init(1), for: .horizontal)
    return v
}

func ago(_ seconds: Double) -> String {
    let s = Int(max(0, seconds))
    return s < 60 ? "\(s) s" : s < 3600 ? "\(s / 60) min" : s < 86400 ? "\(s / 3600) h" : "\(s / 86400) d"
}

/// Whatever `view` shows next fades in over what it shows now, instead of jumping.
func crossfade(_ view: NSView) {
    guard !NSWorkspace.shared.accessibilityDisplayShouldReduceMotion else { return }
    view.wantsLayer = true
    let fade = CATransition()
    fade.type = .fade
    fade.duration = 0.35
    view.layer?.add(fade, forKey: "crossfade")
}

/// Covers a view and dissolves it away dot by dot, in the field's dither order, so new content
/// arrives the way the welcome's field does. Reduce Motion shows it at once.
final class Veil: NSView {
    private var t: CGFloat = 0
    private var timer: Timer?
    private static let bayer: [CGFloat] = [0, 8, 2, 10, 12, 4, 14, 6, 3, 11, 1, 9, 15, 7, 13, 5].map { ($0 + 0.5) / 16 }

    static func reveal(_ view: NSView, over duration: Double = 0.6) {
        guard !NSWorkspace.shared.accessibilityDisplayShouldReduceMotion else { return }
        let veil = Veil()
        veil.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(veil)
        NSLayoutConstraint.activate([veil.leadingAnchor.constraint(equalTo: view.leadingAnchor), veil.trailingAnchor.constraint(equalTo: view.trailingAnchor),
                                     veil.topAnchor.constraint(equalTo: view.topAnchor), veil.bottomAnchor.constraint(equalTo: view.bottomAnchor)])
        let start = CACurrentMediaTime()
        let timer = Timer(timeInterval: 1 / 60, repeats: true) { [weak veil] timer in
            guard let veil else { return timer.invalidate() }
            veil.t = min(1, (CACurrentMediaTime() - start) / duration)
            veil.needsDisplay = true
            if veil.t >= 1 { timer.invalidate(); veil.removeFromSuperview() }
        }
        veil.timer = timer
        RunLoop.main.add(timer, forMode: .common)
    }

    override func hitTest(_ point: NSPoint) -> NSView? { nil }
    override func draw(_ dirtyRect: NSRect) {
        tone(0xffffff, 0x0d0c12).setFill()  // the card's own surface, opaque
        var cells: [CGRect] = []
        let step: CGFloat = 3, cols = Int(bounds.width / step) + 1, rows = Int(bounds.height / step) + 1
        for r in 0..<rows { for c in 0..<cols {
            let n = sin(CGFloat(c) * 127.1 + CGFloat(r) * 311.7) * 43758.5453, jitter = (n - n.rounded(.down)) * 0.35
            if Self.bayer[(r & 3) * 4 + (c & 3)] * 0.65 + jitter >= t { cells.append(CGRect(x: CGFloat(c) * step, y: CGFloat(r) * step, width: step, height: step)) }
        } }
        NSGraphicsContext.current?.cgContext.fill(cells)
    }
}

/// Calls `step` with the eased progress, 0 to 1, a frame at a time, so a number that changes reads as
/// counting to its new value. Reduce Motion goes straight to 1.
func ease(over duration: Double = 0.45, _ step: @escaping (Double) -> Void) {
    guard !NSWorkspace.shared.accessibilityDisplayShouldReduceMotion else { return step(1) }
    let start = CACurrentMediaTime()
    let timer = Timer(timeInterval: 1 / 30, repeats: true) { timer in
        let x = min(1, (CACurrentMediaTime() - start) / duration)
        step(1 - pow(1 - x, 3))
        if x >= 1 { timer.invalidate() }
    }
    RunLoop.main.add(timer, forMode: .common)
    step(0)
}

/// A titled card: a small caps heading, an optional trailing view, then the content.
func card(_ title: String, trailing: NSView? = nil, _ content: NSView, inset: Bool = true) -> NSView {
    let head = label(title.uppercased(), 10.5, .semibold, .secondaryLabelColor)
    head.attributedStringValue = NSAttributedString(string: title.uppercased(), attributes: [.kern: 0.8, .font: NSFont.systemFont(ofSize: 10.5, weight: .semibold), .foregroundColor: NSColor.secondaryLabelColor])
    let top = stack([head, gap()] + (trailing.map { [$0] } ?? []), vertical: false)
    let body = stack([top, content], spacing: 10, align: .leading)
    let pad: CGFloat = inset ? 14 : 0
    body.edgeInsets = NSEdgeInsets(top: 12, left: pad, bottom: inset ? 14 : 4, right: pad)
    top.edgeInsets = NSEdgeInsets(top: 0, left: 14 - pad, bottom: 0, right: 14 - pad)
    for view in body.arrangedSubviews { view.widthAnchor.constraint(equalTo: body.widthAnchor, constant: -2 * pad).isActive = true }
    let rest = NSView()  // a card stretched beside a taller one keeps its content at the top
    rest.setContentHuggingPriority(.init(1), for: .vertical)
    body.setCustomSpacing(0, after: content)
    body.addArrangedSubview(rest)
    let box = Fill(surface, radius: 10)
    box.border = true
    box.setContentHuggingPriority(.required, for: .vertical)
    body.setHuggingPriority(.required, for: .vertical)
    box.addSubview(body)
    body.translatesAutoresizingMaskIntoConstraints = false
    NSLayoutConstraint.activate([body.leadingAnchor.constraint(equalTo: box.leadingAnchor), body.trailingAnchor.constraint(equalTo: box.trailingAnchor),
                                 body.topAnchor.constraint(equalTo: box.topAnchor), body.bottomAnchor.constraint(equalTo: box.bottomAnchor)])
    return box
}

private func rule() -> NSView {
    let line = Fill(.separatorColor, radius: 0)
    line.heightAnchor.constraint(equalToConstant: 1 / (NSScreen.main?.backingScaleFactor ?? 2)).isActive = true
    return line
}

/// A column of rows with hairlines between them, or a quiet line when there are none.
private func rows(_ items: [NSView], empty: String) -> NSView {
    guard !items.isEmpty else {
        return wrapping(label(empty, 12, .regular, .secondaryLabelColor))
    }
    var views: [NSView] = []
    for (i, item) in items.enumerated() {
        if i > 0 { views.append(rule()) }
        views.append(item)
    }
    let s = stack(views, spacing: 0)
    for v in s.arrangedSubviews { v.widthAnchor.constraint(equalTo: s.widthAnchor).isActive = true }
    return s
}

// MARK: The sidebar

final class Sidebar: NSView {
    var pick: (Section) -> Void = { _ in }
    private var buttons: [Section: NSButton] = [:]
    private let foot = NSStackView()
    private var lit: [NSView] = []  // the selected item, filled in updateLayer so the fill follows the theme
    private let live = NSTextField(labelWithString: "")

    init(selected: Section, counts: [Section: Int], status: NSAttributedString) {
        super.init(frame: .zero)
        wantsLayer = true
        let edge = Fill(.separatorColor, radius: 0)
        edge.translatesAutoresizingMaskIntoConstraints = false
        addSubview(edge)
        NSLayoutConstraint.activate([edge.trailingAnchor.constraint(equalTo: trailingAnchor), edge.topAnchor.constraint(equalTo: topAnchor),
                                     edge.bottomAnchor.constraint(equalTo: bottomAnchor), edge.widthAnchor.constraint(equalToConstant: 1 / (NSScreen.main?.backingScaleFactor ?? 2))])
        let icon = NSImageView(image: NSApp.applicationIconImage ?? NSImage())
        icon.widthAnchor.constraint(equalToConstant: 22).isActive = true
        icon.heightAnchor.constraint(equalToConstant: 22).isActive = true
        let name = label("Umbra", 14, .semibold)
        let brand = stack([icon, name], vertical: false, spacing: 8)
        var views: [NSView] = [brand]
        for section in Section.listed {
            let b = NSButton(title: "", target: self, action: #selector(tap(_:)))
            b.isBordered = false
            b.wantsLayer = true
            b.layer?.cornerRadius = 6
            b.layer?.cornerCurve = .continuous
            b.tag = Section.allCases.firstIndex(of: section)!
            b.setAccessibilityLabel(section.rawValue)
            let symbol = NSImageView(image: NSImage(systemSymbolName: section.symbol, accessibilityDescription: nil)!)
            symbol.symbolConfiguration = .init(pointSize: 12, weight: .medium)
            symbol.contentTintColor = section == selected ? .labelColor : .secondaryLabelColor
            let title = label(section.rawValue, 13, section == selected ? .semibold : .regular)
            let count = code(counts[section].map(String.init) ?? "", 10.5, .tertiaryLabelColor)
            let line = stack([symbol, title, gap(), count], vertical: false, spacing: 8)
            line.edgeInsets = NSEdgeInsets(top: 0, left: 8, bottom: 0, right: 8)
            b.addSubview(line)
            line.translatesAutoresizingMaskIntoConstraints = false
            NSLayoutConstraint.activate([line.leadingAnchor.constraint(equalTo: b.leadingAnchor), line.trailingAnchor.constraint(equalTo: b.trailingAnchor),
                                         line.centerYAnchor.constraint(equalTo: b.centerYAnchor), b.heightAnchor.constraint(equalToConstant: 28),
                                         symbol.widthAnchor.constraint(equalToConstant: 16)])
            if section == selected { lit.append(b) }
            buttons[section] = b
            views.append(b)
        }
        live.attributedStringValue = status
        live.lineBreakMode = .byWordWrapping
        let top = stack(views, spacing: 2)
        top.setCustomSpacing(18, after: brand)
        for v in top.arrangedSubviews where v !== brand { v.widthAnchor.constraint(equalTo: top.widthAnchor).isActive = true }
        brand.edgeInsets = NSEdgeInsets(top: 0, left: 8, bottom: 0, right: 0)
        let gear = NSButton(image: NSImage(systemSymbolName: Section.settings.symbol, accessibilityDescription: nil) ?? NSImage(), target: self, action: #selector(openSettings))
        gear.isBordered = false
        gear.symbolConfiguration = .init(pointSize: 13, weight: .medium)
        gear.contentTintColor = selected == .settings ? .labelColor : .secondaryLabelColor
        gear.toolTip = "Settings"
        gear.setAccessibilityLabel("Settings")
        gear.wantsLayer = true
        gear.layer?.cornerRadius = 6
        gear.layer?.cornerCurve = .continuous
        if selected == .settings { lit.append(gear) }
        NSLayoutConstraint.activate([gear.widthAnchor.constraint(equalToConstant: 26), gear.heightAnchor.constraint(equalToConstant: 26)])
        let bottom = stack([live, gap(), gear], vertical: false, spacing: 8)
        bottom.edgeInsets = NSEdgeInsets(top: 0, left: 8, bottom: 0, right: 8)
        for v in [top, bottom] {
            v.translatesAutoresizingMaskIntoConstraints = false
            addSubview(v)
        }
        NSLayoutConstraint.activate([top.topAnchor.constraint(equalTo: topAnchor, constant: 46),
                                     top.leadingAnchor.constraint(equalTo: leadingAnchor, constant: 10),
                                     top.trailingAnchor.constraint(equalTo: trailingAnchor, constant: -10),
                                     bottom.leadingAnchor.constraint(equalTo: leadingAnchor, constant: 10),
                                     bottom.trailingAnchor.constraint(equalTo: trailingAnchor, constant: -10),
                                     bottom.bottomAnchor.constraint(equalTo: bottomAnchor, constant: -14),
                                     widthAnchor.constraint(equalToConstant: 196)])
    }

    required init?(coder: NSCoder) { fatalError() }
    override var wantsUpdateLayer: Bool { true }
    override func updateLayer() {
        layer?.backgroundColor = night.withAlphaComponent(0.62).cgColor  // tinted glass: the field stays, quieter
        lit.forEach { $0.layer?.backgroundColor = NSColor.labelColor.withAlphaComponent(0.08).cgColor }
    }
    func hasFocus(on section: Section) -> Bool {
        guard let button = buttons[section] else { return false }
        return window?.firstResponder === button
    }

    @objc private func tap(_ sender: NSButton) { pick(Section.allCases[sender.tag]) }
    @objc private func openSettings() { pick(.settings) }

    /// The foot's line, kept current while the window is up.
    func show(_ status: NSAttributedString) {
        guard live.attributedStringValue != status else { return }
        crossfade(live)
        live.attributedStringValue = status
    }
}

/// What the sidebar's foot says: agents at work (amber, moving) or quiet.
func liveStatus(_ engine: Engine?) -> NSAttributedString {
    let jobs = working(engine), tabs = engine?.tabs.count ?? 0
    let text = NSMutableAttributedString()
    let mark = jobs.isEmpty ? "○ " : "◐ "
    text.append(NSAttributedString(string: mark, attributes: [.foregroundColor: jobs.isEmpty ? NSColor.tertiaryLabelColor : amber, .font: NSFont.systemFont(ofSize: 11, weight: .bold)]))
    let words = jobs.isEmpty ? "Idle" : jobs.count == 1 ? "1 command running" : "\(jobs.count) commands running"
    text.append(NSAttributedString(string: words, attributes: [.foregroundColor: NSColor.labelColor, .font: NSFont.systemFont(ofSize: 11.5, weight: .medium)]))
    text.append(NSAttributedString(string: "\n\(tabs) invisible tab\(tabs == 1 ? "" : "s")", attributes: [.foregroundColor: NSColor.secondaryLabelColor, .font: NSFont.systemFont(ofSize: 11)]))
    return text
}

// MARK: The hero

/// The brand's penumbra, as on the site: a dense braille flow (2×4 dots in 7×13 pt cells) bending round
/// an eclipse, with a shimmering lit rim and the amber bead. While agents work, an amber path runs along
/// one streamline; idle, there is none. Animates only while seen: the window on screen, and Umbra in front or an agent working.
final class Flow: NSView {
    var live = false { didSet { if live != oldValue { animate(force: true) } } }
    /// Frames a second while no agent is working. The welcome is a show and keeps 24; the app's own
    /// field drifts slowly enough at 12, and redrawing the whole window costs per frame.
    var idleRate: Double = 24
    var phase: CGFloat = 3.2  // seconds; the timer advances it
    var revealFrom: CGFloat?  // the phase a dithered fade-in started at: dots appear from the rim outward
    var center = CGPoint(x: 0.66, y: 0.5), size: CGFloat = 0.24
    var calm = CGPoint(x: 0.62, y: 0.5), hush: CGFloat = 0.6  // the quiet corner under words, and how quiet
    private var timer: Timer?
    private var travel: Timer?
    private let flow = tone(0x6258b8, 0x9a92d6)
    private let disc = tone(0x16151c, 0x050507)
    private let rim = tone(0x8a80ea, 0xebe9f3)  // on paper the rim is the field's violet, so it shows against the ink disc
    private static let bayer: [CGFloat] = [0, 8, 2, 10, 12, 4, 14, 6, 3, 11, 1, 9, 15, 7, 13, 5].map { ($0 + 0.5) / 16 }

    override init(frame: NSRect) {
        super.init(frame: frame)
        wantsLayer = true  // its own layer: only its clock redraws it, not every change in the views laid over it
    }

    required init?(coder: NSCoder) { nil }
    override var isFlipped: Bool { true }
    override var clipsToBounds: Bool { get { true } set {} }

    private var watchers: [(NotificationCenter, NSObjectProtocol)] = []

    override func viewDidMoveToWindow() {
        watchers.forEach { $0.0.removeObserver($0.1) }
        watchers = []
        if let window {  // runs only while it is seen: hidden, covered, Reduce Motion or another app in front stops the timer
            for name in [NSWindow.didChangeOcclusionStateNotification, NSWindow.willCloseNotification, NSWindow.didMiniaturizeNotification, NSWindow.didDeminiaturizeNotification] {
                watchers.append((NotificationCenter.default, NotificationCenter.default.addObserver(forName: name, object: window, queue: .main) { [weak self] _ in self?.animate() }))
            }
            for name in [NSApplication.didBecomeActiveNotification, NSApplication.didResignActiveNotification] {
                watchers.append((NotificationCenter.default, NotificationCenter.default.addObserver(forName: name, object: nil, queue: .main) { [weak self] _ in self?.animate() }))
            }
            let workspace = NSWorkspace.shared.notificationCenter
            watchers.append((workspace, workspace.addObserver(forName: NSWorkspace.accessibilityDisplayOptionsDidChangeNotification, object: nil, queue: .main) { [weak self] _ in self?.animate() }))
        }
        animate()
    }

    deinit { watchers.forEach { $0.0.removeObserver($0.1) } }

    private func animate(force: Bool = false) {
        // While the person is in another app and no agent works, the field holds still: motion in a
        // window nobody is using only spends their battery.
        let run = window.map { $0.isVisible && $0.occlusionState.contains(.visible) && !$0.isMiniaturized } == true
            && !NSWorkspace.shared.accessibilityDisplayShouldReduceMotion && (NSApp.isActive || live)
        guard force || run != (timer != nil) else { return }
        timer?.invalidate()
        timer = nil
        guard run else { return needsDisplay = true }
        let rate = live ? 24 : idleRate
        timer = Timer.scheduledTimer(withTimeInterval: 1 / rate, repeats: true) { [weak self] _ in
            guard let self else { return }
            self.phase += 1 / rate
            self.needsDisplay = true
        }
    }

    /// Moves the eclipse and the quiet under the words on a spring with no bounce, at the display's rate
    /// (the drift timer is for the dots, not for travel). A new glide starts from wherever this one is.
    func glide(to center: CGPoint, size: CGFloat, calm: CGPoint, hush: CGFloat, after delay: Double = 0, over duration: Double,
               done: @escaping () -> Void = {}) {
        travel?.invalidate()
        let duration = NSWorkspace.shared.accessibilityDisplayShouldReduceMotion ? 0.001 : duration  // Reduce Motion: there at once
        let from = (self.center, self.size, self.calm, self.hush), start = CACurrentMediaTime() + delay
        let mix = { (a: CGFloat, b: CGFloat, p: CGFloat) in a + (b - a) * p }
        let timer = Timer(timeInterval: 1 / 60, repeats: true) { [weak self] timer in
            guard let self else { return timer.invalidate() }
            let x = max(0, (CACurrentMediaTime() - start) / duration), p = x >= 1 ? 1 : 1 - (1 + 9 * x) * exp(-9 * x)
            self.center = CGPoint(x: mix(from.0.x, center.x, p), y: mix(from.0.y, center.y, p))
            self.size = mix(from.1, size, p)
            self.calm = CGPoint(x: mix(from.2.x, calm.x, p), y: mix(from.2.y, calm.y, p))
            self.hush = mix(from.3, hush, p)
            needsDisplay = true
            if x >= 1 { timer.invalidate(); done() }
        }
        travel = timer
        RunLoop.main.add(timer, forMode: .common)
    }

    /// What each dot keeps from frame to frame at one size: where it is, its dither threshold, how much
    /// the vignette dims it and its shimmer. Computed once per size, not 60,000 times a frame.
    private struct Grid {
        let size: CGSize
        var x: [CGFloat] = [], y: [CGFloat] = [], threshold: [CGFloat] = [], vig: [CGFloat] = [], jitter: [CGFloat] = []
        init(_ size: CGSize, bayer: [CGFloat]) {
            self.size = size
            let w = size.width, h = size.height, cols = Int((w / 7).rounded(.up)), rows = Int((h / 13).rounded(.up))
            for r in 0..<rows { for c in 0..<cols { for j in 0..<4 { for i in 0..<2 {
                let x = CGFloat(c) * 7 + CGFloat(i) * 2.6 + 1, y = CGFloat(r) * 13 + CGFloat(j) * 2.9 + 1
                let n = sin(CGFloat(c * 2 + i) * 127.1 + CGFloat(r * 4 + j) * 311.7) * 43758.5453
                self.x.append(x)
                self.y.append(y)
                threshold.append(bayer[((r * 4 + j) & 3) * 4 + ((c * 2 + i) & 3)])
                vig.append(min(1, max(0.25, 1.15 - hypot((x - w / 2) / w, (y - h / 2) / h) * 1.3)))
                jitter.append(n - n.rounded(.down))
            } } } }
        }
    }
    private var grid: Grid?

    override func draw(_ dirtyRect: NSRect) {
        guard let ctx = NSGraphicsContext.current?.cgContext else { return }
        let w = bounds.width, h = bounds.height, t = phase
        if grid?.size != bounds.size { grid = Grid(bounds.size, bayer: Self.bayer) }
        guard let grid else { return }
        let (center, size, calm, hush, live, revealing) = (center, size, calm, hush, live, revealFrom != nil)  // read once, not per dot
        let cx = w * (center.x + 0.02 * sin(t * 0.23)), cy = h * center.y, R = min(h * size, w * 0.17 * size / 0.24), R2 = R * R
        let far = hypot(w, h), reveal = revealFrom.map { t - $0 }
        let th = -0.5 + 0.04 * sin(t * 0.17), co = cos(th), si = sin(th), sp: CGFloat = 11
        let head = (t * 240).truncatingRemainder(dividingBy: w * 2.4) - w * 0.9, trail = -sp * 3
        let calmX = w * calm.x, calmY = h * calm.y, pathOK = live && !revealing
        var lv: [[CGRect]] = [[], [], [], []], amberDots: [CGRect] = [], edge: [CGRect] = []
        func dot(_ x: CGFloat, _ y: CGFloat, _ s: CGFloat = 1.5) -> CGRect { CGRect(x: x, y: y, width: s, height: s) }
        for n in grid.x.indices {
            let x = grid.x[n], y = grid.y[n]
            let X = x - cx, Y = y - cy, u = X * co + Y * si, v = -X * si + Y * co, r2 = u * u + v * v
            guard r2 >= R2 else { continue }
            let threshold = grid.threshold[n]
            let rr = r2.squareRoot(), out = rr - R
            if let reveal {  // rim first, then outward, with a little jitter so it shimmers in
                guard min(1, max(0, (reveal - 0.35 - 2.2 * out / far - 0.5 * grid.jitter[n]) / 0.9)) >= threshold else { continue }
            }
            if out < 14 {  // the lit rim, shimmering, with the amber bead at its upper right
                let ang = atan2(Y, X), bead = exp(-(ang + 0.85) * (ang + 0.85) * 20)
                let g = exp(-out / 3.2) * (0.8 + 0.2 * sin(ang * 11 + t * 1.6)) + bead * exp(-out / 7)
                if g > threshold { bead > 0.4 && out < 8 ? amberDots.append(dot(x, y, 1.7)) : edge.append(dot(x, y)); continue }
            }
            let tx = min(1, max(0, (calmX - x) / (w * 0.1))), ty = min(1, max(0, (y - calmY) / (h * 0.14))), quiet = tx * ty
            let vig = grid.vig[n]
            // The brightest this dot could be (b below at its peak) still under its threshold: skip the
            // streamline math. Most dots under the words and cards end here; the amber path is exempt.
            if !(live && (pathOK || quiet < 0.2)), 1.22 * vig * (1 - hush * quiet) < threshold * 0.45 { continue }
            let k = R2 / r2, psi = v * (1 - k), phi = u * (1 + k)
            let off = abs((psi / sp + 0.5) - (psi / sp + 0.5).rounded(.down) - 0.5) * sp, ink = min(1, max(0, 1.4 - off / 1.1))
            guard ink > 0 else { continue }
            if live, pathOK || quiet < 0.2, abs(psi - trail) < sp * 0.5, phi < head, phi > head - w * 0.7 { if ink > 0.4 { amberDots.append(dot(x, y, 1.7)) }; continue }
            let wave = 0.5 + 0.5 * sin(phi / 150 - t * 1.6 + psi / 70), pulse = wave * wave * wave
            let b = min(1, (0.5 + 0.32 * pulse + 0.4 * exp(-out / (R * 1.4))) * vig * (1 - hush * quiet))  // quieter under the words
            guard ink * b >= threshold * 0.45 else { continue }
            lv[b > 0.72 ? 3 : b > 0.5 ? 2 : b > 0.34 ? 1 : 0].append(dot(x, y))
        }
        for (n, alpha) in [0.3, 0.52, 0.78, 0.96].enumerated() {
            ctx.setFillColor(flow.withAlphaComponent(alpha).cgColor)
            ctx.fill(lv[n])
        }
        ctx.setFillColor(disc.cgColor)
        ctx.fillEllipse(in: CGRect(x: cx - R, y: cy - R, width: 2 * R, height: 2 * R))
        ctx.setFillColor(rim.cgColor)
        ctx.fill(edge)
        ctx.setFillColor(amber.cgColor)
        ctx.fill(amberDots)
    }
}

// MARK: Now: the invisible tabs, as they look

/// The latest picture of each tab, kept so a refresh doesn't flash an empty frame.
private var pictures: [UUID: NSImage] = [:]
/// The tabs Now has shown, so one that opens since arrives dot by dot; nil until Now first draws.
private var seenTabs: Set<UUID>?

func nowStrip(_ engine: Engine?) -> NSView {
    let tabs = engine?.tabs ?? [], jobs = working(engine)
    guard !tabs.isEmpty else {
        seenTabs = []
        return wrapping(label("No tabs open. Agents open invisible tabs as they work, and you'll see each one here as it looks.", 12, .regular, .secondaryLabelColor))
    }
    var cards: [NSView] = []
    for tab in tabs.prefix(4) {
        let image = NSImageView()
        image.imageScaling = .scaleProportionallyUpOrDown
        for axis in [NSLayoutConstraint.Orientation.horizontal, .vertical] {  // a snapshot's own size never widens the window
            image.setContentCompressionResistancePriority(.init(1), for: axis)
            image.setContentHuggingPriority(.init(1), for: axis)
        }
        image.image = pictures[tab.id]
        image.wantsLayer = true
        let frame = Fill(.quaternaryLabelColor.withAlphaComponent(0.08), radius: 6)
        frame.border = true
        frame.addSubview(image)
        image.translatesAutoresizingMaskIntoConstraints = false
        NSLayoutConstraint.activate([image.leadingAnchor.constraint(equalTo: frame.leadingAnchor), image.trailingAnchor.constraint(equalTo: frame.trailingAnchor),
                                     image.topAnchor.constraint(equalTo: frame.topAnchor), image.bottomAnchor.constraint(equalTo: frame.bottomAnchor),
                                     frame.heightAnchor.constraint(equalTo: frame.widthAnchor, multiplier: 0.62)])
        let snap = WKSnapshotConfiguration()
        snap.snapshotWidth = 360
        snap.afterScreenUpdates = false
        tab.web.takeSnapshot(with: snap) { picture, _ in
            guard let picture else { return }
            pictures[tab.id] = picture
            image.image = picture
        }
        let job = jobs.first { $0.tab === tab }
        let host = tab.web.url?.host ?? "blank"
        let name = code(tab.name, 11.5, .labelColor)
        let state = NSTextField(labelWithAttributedString: {
            let s = NSMutableAttributedString()
            if let job {
                s.append(NSAttributedString(string: "◐ ", attributes: [.foregroundColor: amber, .font: NSFont.systemFont(ofSize: 10, weight: .bold)]))
                let who = job.args.string("agent").map { " · \($0)" } ?? ""
                s.append(NSAttributedString(string: job.command.name + who, attributes: [.foregroundColor: NSColor.labelColor, .font: NSFont.monospacedSystemFont(ofSize: 10.5, weight: .medium)]))
            } else {
                s.append(NSAttributedString(string: "idle \(ago(-tab.lastUsed.timeIntervalSinceNow))", attributes: [.foregroundColor: NSColor.tertiaryLabelColor, .font: NSFont.monospacedSystemFont(ofSize: 10.5, weight: .regular)]))
            }
            return s
        }())
        let line = stack([name, gap(), state], vertical: false, spacing: 6)
        let column = stack([frame, line, code(host, 10.5)], spacing: 5)
        for v in [frame, line] { v.widthAnchor.constraint(equalTo: column.widthAnchor).isActive = true }
        if let seen = seenTabs, !seen.contains(tab.id) { Veil.reveal(column) }
        cards.append(column)
    }
    seenTabs = Set(tabs.map(\.id))
    let strip = NSStackView(views: cards)
    strip.distribution = .fillEqually
    strip.alignment = .top
    strip.spacing = 12
    if tabs.count < 4 { for _ in tabs.count..<4 { strip.addArrangedSubview(NSView()) } }
    return strip
}

// MARK: Habits

private func bare(_ origin: String) -> String { origin.replacing(#/^https?:\/\//#, with: "") }

/// One setting: what it is, a quiet line on what it does or where it stands, and its control at the right.
func setting(_ title: NSTextField, _ note: NSTextField, _ controls: [NSView]) -> NSView {
    title.font = .systemFont(ofSize: 13, weight: .medium)
    note.font = .systemFont(ofSize: 11.5)
    note.textColor = muted
    let words = stack([title, wrapping(note)], spacing: 3)
    let row = stack([words, gap()] + controls, vertical: false, spacing: 10)
    row.edgeInsets = NSEdgeInsets(top: 10, left: 0, bottom: 10, right: 0)
    return row
}

func settings(_ title: String, _ items: [NSView]) -> NSView {
    card(title, rows(items, empty: ""))
}

private func padded(_ s: NSStackView) -> NSStackView {
    s.edgeInsets = NSEdgeInsets(top: 6, left: 0, bottom: 6, right: 0)
    return s
}

func habitsPage() -> [NSView] {
    let hour = Calendar.current.component(.hour, from: clock.now)
    let usual = Habits.usual(at: hour, least: 1).prefix(6).map { site, uses in
        padded(stack([code(bare(site), 12, .labelColor), gap(), code("\(uses)× around \(hour % 12 == 0 ? 12 : hour % 12) \(hour < 12 ? "am" : "pm")", 10.5)], vertical: false))
    }
    let week = clock.now.timeIntervalSince1970 - 7 * 86400
    var counts: [String: Int] = [:]
    for e in Habits.entries() where (e["t"] as? Double ?? 0) > week {
        if let s = e["site"] as? String { counts[bare(s) + (e["path"] as? String ?? ""), default: 0] += 1 }
    }
    let most = max(1, counts.values.max() ?? 1)
    let bars = counts.sorted { $0.value > $1.value }.prefix(8).map { site, n -> NSView in
        let bar = Fill(tone(0x6258b8, 0x9a92d6, alpha: 0.75), radius: 2)
        bar.heightAnchor.constraint(equalToConstant: 6).isActive = true
        let track = NSView()
        track.addSubview(bar)
        bar.translatesAutoresizingMaskIntoConstraints = false
        NSLayoutConstraint.activate([bar.leadingAnchor.constraint(equalTo: track.leadingAnchor), bar.centerYAnchor.constraint(equalTo: track.centerYAnchor),
                                     bar.widthAnchor.constraint(equalTo: track.widthAnchor, multiplier: CGFloat(n) / CGFloat(most)),
                                     track.heightAnchor.constraint(equalToConstant: 14), track.widthAnchor.constraint(equalToConstant: 200)])
        let name = code(site, 11.5, .labelColor)
        name.widthAnchor.constraint(equalToConstant: 300).isActive = true
        return padded(stack([name, track, gap(), code("\(n)", 11)], vertical: false, spacing: 12))
    }
    let usualSites = card("Usual around now", rows(usual, empty: "Nothing yet. Umbra learns which sites you use at this hour."))
    let pages = card("Pages this week", trailing: code("addresses only · never queries or content", 10.5, .tertiaryLabelColor), rows(bars, empty: "No pages opened this week."))
    return [usualSites, pages]
}

// MARK: Activity

private func stoppedRead(_ record: [String: Any]) -> Bool {
    record["command"] as? String == "read" && record["exit"] as? Int == 3
}

private func activityRows(_ engine: Engine?, _ records: [[String: Any]]) -> [NSView] {
    let warning = tone(0x954300, 0xff9f43)
    let clock = DateFormatter()
    clock.dateFormat = "HH:mm:ss"
    var out: [NSView] = []
    for job in working(engine) {
        let mark = NSTextField(labelWithAttributedString: NSAttributedString(string: "◐", attributes: [.foregroundColor: amber, .font: NSFont.systemFont(ofSize: 11, weight: .bold)]))
        out.append(line(mark, clock.string(from: job.accepted), job.command.name, job.tab?.name, job.args.string("agent"), job.args.string("task"), "running", .labelColor))
    }
    var day: String?, session: Double?
    for record in records.reversed() {
        let when = Date(timeIntervalSince1970: record["t"] as? Double ?? 0)
        let name = dayName(when)
        if name != day {
            out.append(divider(name, strong: true))
            day = name
        } else if let s = record["session"] as? Double, let was = session, s != was {
            out.append(divider("Earlier session", strong: false))
        }
        session = record["session"] as? Double
        let failed = record["exit"] != nil, cut = record["interrupted"] as? Bool == true
        let mark = NSTextField(labelWithAttributedString: NSAttributedString(string: failed ? "!" : cut ? "○" : "●", attributes: [.foregroundColor: failed ? warning : cut ? NSColor.secondaryLabelColor : NSColor.systemGreen, .font: NSFont.systemFont(ofSize: failed ? 11 : 8, weight: .bold)]))
        let ms = record["ms"] as? Double ?? 0
        let outcome: String
        if let status = record["exit"] {
            outcome = stoppedRead(record) ? "Sign-in check · exit 3" : "exit \(status)"
        } else {
            outcome = cut ? "stopped" : ms < 1000 ? "\(Int(ms)) ms" : String(format: "%.1f s", ms / 1000)
        }
        out.append(line(mark, clock.string(from: when), record["command"] as? String ?? "", record["tab"] as? String, record["agent"] as? String, record["task"] as? String,
                        outcome, failed ? warning : .secondaryLabelColor))
    }
    return out
}

private func dayName(_ date: Date) -> String {
    let calendar = Calendar.current
    if calendar.isDateInToday(date) { return "Today" }
    if calendar.isDateInYesterday(date) { return "Yesterday" }
    let format = DateFormatter()
    format.setLocalizedDateFormatFromTemplate("EEEE d MMM")
    return format.string(from: date)
}

private func divider(_ text: String, strong: Bool) -> NSView {
    let title = label(strong ? text.uppercased() : text, strong ? 10 : 10.5, strong ? .semibold : .regular, strong ? .secondaryLabelColor : .tertiaryLabelColor)
    if strong { title.attributedStringValue = NSAttributedString(string: text.uppercased(), attributes: [.kern: 0.6, .font: NSFont.systemFont(ofSize: 10, weight: .semibold), .foregroundColor: NSColor.secondaryLabelColor]) }
    let s = stack([title], vertical: false)
    s.edgeInsets = NSEdgeInsets(top: strong ? 14 : 8, left: 0, bottom: 6, right: 0)
    return s
}

private func line(_ mark: NSTextField, _ time: String, _ command: String, _ tab: String?, _ agent: String?, _ task: String?, _ result: String, _ tint: NSColor) -> NSView {
    mark.alignment = .center
    mark.widthAnchor.constraint(equalToConstant: 12).isActive = true
    let when = code(time, 11, .tertiaryLabelColor)
    let what = code(command, 12, .labelColor)
    what.font = .monospacedSystemFont(ofSize: 12, weight: .medium)
    what.widthAnchor.constraint(equalToConstant: 110).isActive = true
    let whereTab = code(tab ?? "—", 11)
    whereTab.widthAnchor.constraint(equalToConstant: 120).isActive = true
    let who = code([agent, task].compactMap { $0?.isEmpty == false ? $0 : nil }.joined(separator: " · "), 11)
    who.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
    let outcome = code(result, 11, tint)
    outcome.setContentCompressionResistancePriority(.required, for: .horizontal)
    let s = stack([mark, when, what, whereTab, who, gap(), outcome], vertical: false, spacing: 12)
    s.edgeInsets = NSEdgeInsets(top: 7, left: 0, bottom: 7, right: 0)
    return s
}

func activityPage(_ engine: Engine?, accounts: NSButton, hasSites: Bool) -> [NSView] {
    let total = Activity.count
    let records = Activity.recent(200)
    var commands = activityRows(engine, records)
    let count = records.filter(stoppedRead).count
    if count > 0 {
        let title = label("\(count) \(count == 1 ? "read" : "reads") stopped at the sign-in check", 13, .semibold)
        let guidance = hasSites
            ? "Choose Check Again from the site’s menu in Accounts. If the site isn’t listed, choose Add Account."
            : "No sites are listed in Accounts. If the site needs a sign-in, choose Add Account."
        let note = wrapping(label(guidance, 12, .regular, .secondaryLabelColor))
        let explanation = stack([title, note], spacing: 3)
        let summary = stack([explanation, gap(), accounts], vertical: false, spacing: 12)
        summary.edgeInsets = NSEdgeInsets(top: 4, left: 0, bottom: 12, right: 0)
        commands.insert(summary, at: 0)
    }
    return [card("Commands", trailing: code(total > 200 ? "the latest 200 of \(total) · kept 30 days" : "newest first · kept 30 days", 10.5, .tertiaryLabelColor),
          rows(commands, empty: "Nothing yet. Every command an agent sends shows here as it runs, and stays for 30 days."))]
}
