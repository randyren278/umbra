// The app window's pages beside Accounts: what agents are doing now (live tabs, running commands),
// the tasks Umbra has learned from agents, the habits it keeps, and the record of recent commands. All of it is
// read from the daemon that owns the window; nothing here is stored.
import AppKit
import WebKit

enum Section: String, CaseIterable {
    case home = "Home", recipes = "Learned", habits = "Habits", activity = "Activity"
    var symbol: String { ["house", "wand.and.stars", "clock.arrow.circlepath", "list.bullet.rectangle"][Self.allCases.firstIndex(of: self)!] }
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
        let none = label(empty, 12, .regular, .secondaryLabelColor)
        none.lineBreakMode = .byWordWrapping
        return none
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

final class Sidebar: NSVisualEffectView {
    var pick: (Section) -> Void = { _ in }
    private var buttons: [Section: NSButton] = [:]
    private let foot = NSStackView()

    init(selected: Section, counts: [Section: Int], status: NSAttributedString, extra: NSView?) {
        super.init(frame: .zero)
        material = .sidebar
        blendingMode = .behindWindow
        let icon = NSImageView(image: NSApp.applicationIconImage ?? NSImage())
        icon.widthAnchor.constraint(equalToConstant: 22).isActive = true
        icon.heightAnchor.constraint(equalToConstant: 22).isActive = true
        let name = label("Umbra", 14, .semibold)
        let brand = stack([icon, name], vertical: false, spacing: 8)
        var views: [NSView] = [brand]
        for section in Section.allCases where section != .recipes || Recipes.enabled {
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
            b.layer?.backgroundColor = section == selected ? NSColor.labelColor.withAlphaComponent(0.08).cgColor : nil
            buttons[section] = b
            views.append(b)
        }
        let live = NSTextField(labelWithAttributedString: status)
        live.lineBreakMode = .byWordWrapping
        let top = stack(views, spacing: 2)
        top.setCustomSpacing(18, after: brand)
        for v in top.arrangedSubviews where v !== brand { v.widthAnchor.constraint(equalTo: top.widthAnchor).isActive = true }
        brand.edgeInsets = NSEdgeInsets(top: 0, left: 8, bottom: 0, right: 0)
        let bottom = stack([live] + (extra.map { [$0] } ?? []), spacing: 8)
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
    @objc private func tap(_ sender: NSButton) { pick(Section.allCases[sender.tag]) }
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
/// one streamline; idle, there is none. Animates at 24 fps only while the window is visible.
final class Flow: NSView {
    var live = false
    var phase: CGFloat = 3.2  // seconds; the timer advances it
    var revealFrom: CGFloat?  // the phase a dithered fade-in started at: dots appear from the rim outward
    var center = CGPoint(x: 0.66, y: 0.5), size: CGFloat = 0.24
    var calm = CGPoint(x: 0.62, y: 0.5), hush: CGFloat = 0.6  // the quiet corner under words, and how quiet
    private var timer: Timer?
    private let flow = tone(0x6258b8, 0x9a92d6)
    private let disc = tone(0x121116, 0x050507)
    private let rim = tone(0x141318, 0xebe9f3)
    private static let bayer: [CGFloat] = [0, 8, 2, 10, 12, 4, 14, 6, 3, 11, 1, 9, 15, 7, 13, 5].map { ($0 + 0.5) / 16 }

    override var isFlipped: Bool { true }
    override var clipsToBounds: Bool { get { true } set {} }

    private var watchers: [(NotificationCenter, NSObjectProtocol)] = []

    override func viewDidMoveToWindow() {
        watchers.forEach { $0.0.removeObserver($0.1) }
        watchers = []
        if let window {  // runs only while it can be seen: hidden, covered or Reduce Motion stops the timer
            for name in [NSWindow.didChangeOcclusionStateNotification, NSWindow.willCloseNotification, NSWindow.didMiniaturizeNotification, NSWindow.didDeminiaturizeNotification] {
                watchers.append((NotificationCenter.default, NotificationCenter.default.addObserver(forName: name, object: window, queue: .main) { [weak self] _ in self?.animate() }))
            }
            let workspace = NSWorkspace.shared.notificationCenter
            watchers.append((workspace, workspace.addObserver(forName: NSWorkspace.accessibilityDisplayOptionsDidChangeNotification, object: nil, queue: .main) { [weak self] _ in self?.animate() }))
        }
        animate()
    }

    deinit { watchers.forEach { $0.0.removeObserver($0.1) } }

    private func animate() {
        let run = window.map { $0.isVisible && $0.occlusionState.contains(.visible) && !$0.isMiniaturized } == true
            && !NSWorkspace.shared.accessibilityDisplayShouldReduceMotion
        guard run != (timer != nil) else { return }
        timer?.invalidate()
        timer = nil
        guard run else { return needsDisplay = true }
        timer = Timer.scheduledTimer(withTimeInterval: 1 / 24, repeats: true) { [weak self] _ in
            guard let self else { return }
            self.phase += 1 / 24
            self.needsDisplay = true
        }
    }

    override func draw(_ dirtyRect: NSRect) {
        guard let ctx = NSGraphicsContext.current?.cgContext else { return }
        let w = bounds.width, h = bounds.height, t = phase, bayer = Self.bayer
        let cx = w * (center.x + 0.02 * sin(t * 0.23)), cy = h * center.y, R = min(h * size, w * 0.17 * size / 0.24), R2 = R * R
        let far = hypot(w, h), reveal = revealFrom.map { t - $0 }
        let th = -0.5 + 0.04 * sin(t * 0.17), co = cos(th), si = sin(th), sp: CGFloat = 11
        let head = (t * 240).truncatingRemainder(dividingBy: w * 2.4) - w * 0.9, trail = -sp * 3
        var lv: [[CGRect]] = [[], [], [], []], amberDots: [CGRect] = [], edge: [CGRect] = []
        func dot(_ x: CGFloat, _ y: CGFloat, _ s: CGFloat = 1.5) -> CGRect { CGRect(x: x, y: y, width: s, height: s) }
        let cols = Int((w / 7).rounded(.up)), rows = Int((h / 13).rounded(.up))
        for r in 0..<rows { for c in 0..<cols { for j in 0..<4 { for i in 0..<2 {
            let x = CGFloat(c) * 7 + CGFloat(i) * 2.6 + 1, y = CGFloat(r) * 13 + CGFloat(j) * 2.9 + 1
            let X = x - cx, Y = y - cy, u = X * co + Y * si, v = -X * si + Y * co, r2 = u * u + v * v
            guard r2 >= R2 else { continue }
            let threshold = bayer[((r * 4 + j) & 3) * 4 + ((c * 2 + i) & 3)]
            let rr = r2.squareRoot(), out = rr - R, k = R2 / r2, psi = v * (1 - k), phi = u * (1 + k)
            if let reveal {  // rim first, then outward, with a little jitter so it shimmers in
                let n = sin(CGFloat(c * 2 + i) * 127.1 + CGFloat(r * 4 + j) * 311.7) * 43758.5453, jitter = n - n.rounded(.down)
                guard min(1, max(0, (reveal - 0.35 - 2.2 * out / far - 0.5 * jitter) / 0.9)) >= threshold else { continue }
            }
            if out < 14 {  // the lit rim, shimmering, with the amber bead at its upper right
                let ang = atan2(Y, X), bead = exp(-(ang + 0.85) * (ang + 0.85) * 20)
                let g = exp(-out / 3.2) * (0.8 + 0.2 * sin(ang * 11 + t * 1.6)) + bead * exp(-out / 7)
                if g > threshold { bead > 0.4 && out < 8 ? amberDots.append(dot(x, y, 1.7)) : edge.append(dot(x, y)); continue }
            }
            let off = abs((psi / sp + 0.5) - (psi / sp + 0.5).rounded(.down) - 0.5) * sp, ink = min(1, max(0, 1.4 - off / 1.1))
            guard ink > 0 else { continue }
            let tx = min(1, max(0, (w * calm.x - x) / (w * 0.1))), ty = min(1, max(0, (y - h * calm.y) / (h * 0.14))), quiet = tx * ty
            if live, revealFrom == nil || quiet < 0.2, abs(psi - trail) < sp * 0.5, phi < head, phi > head - w * 0.7 { if ink > 0.4 { amberDots.append(dot(x, y, 1.7)) }; continue }
            let wave = 0.5 + 0.5 * sin(phi / 150 - t * 1.6 + psi / 70), pulse = wave * wave * wave
            let vig = min(1, max(0.25, 1.15 - hypot((x - w / 2) / w, (y - h / 2) / h) * 1.3))
            let b = min(1, (0.5 + 0.32 * pulse + 0.4 * exp(-out / (R * 1.4))) * vig * (1 - hush * quiet))  // quieter under the words
            guard ink * b >= threshold * 0.45 else { continue }
            lv[b > 0.72 ? 3 : b > 0.5 ? 2 : b > 0.34 ? 1 : 0].append(dot(x, y))
        } } } }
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

func nowStrip(_ engine: Engine?) -> NSView {
    let tabs = engine?.tabs ?? [], jobs = working(engine)
    guard !tabs.isEmpty else {
        let none = label("No tabs open. Agents open invisible tabs as they work, and you'll see each one here as it looks.", 12, .regular, .secondaryLabelColor)
        none.lineBreakMode = .byWordWrapping
        return none
    }
    var cards: [NSView] = []
    for tab in tabs.prefix(4) {
        let image = NSImageView()
        image.imageScaling = .scaleProportionallyUpOrDown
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
        cards.append(column)
    }
    let strip = NSStackView(views: cards)
    strip.distribution = .fillEqually
    strip.alignment = .top
    strip.spacing = 12
    if tabs.count < 4 { for _ in tabs.count..<4 { strip.addArrangedSubview(NSView()) } }
    return strip
}

// MARK: Recipes

func recipeList() -> [[String: Any]] {
    Recipes.all().values.sorted { ($0["last"] as? Double ?? $0["created"] as? Double ?? 0) > ($1["last"] as? Double ?? $1["created"] as? Double ?? 0) }
}

private func step(_ s: [String: Any]) -> String {
    let command = s["command"] as? String ?? ""
    if command == "open" { return "open \(s["path"] as? String ?? "/")" }
    if command == "dialog" { return "dialog \(s["action"] as? String ?? "")" }
    if command == "signin" { return "sign in (you or keep-signed-in; never a saved password)" }
    let name = (s["names"] as? [String])?.first ?? ""
    var text = "\(command) \(s["role"] as? String ?? "") “\(name)”"
    if let value = s["value"] as? String { text += " ← \(value)" }
    return text
}

/// Minutes or hours, as a person says it.
func span(_ seconds: Double) -> String {
    seconds < 60 ? "\(Int(seconds.rounded())) s" : seconds < 3600 ? "\(Int((seconds / 60).rounded())) min" : String(format: "%.1f h", seconds / 3600)
}

/// The … menu on a learned task: pause or resume it, check it on a schedule, or forget it.
final class RecipeActions: NSObject {
    static let shared = RecipeActions()
    var refresh: () -> Void = {}

    func menu(_ r: [String: Any]) -> NSMenu {
        let name = r["name"] as? String ?? "", menu = NSMenu()
        let image = NSImage(systemSymbolName: "ellipsis", accessibilityDescription: "More")?
            .withSymbolConfiguration(NSImage.SymbolConfiguration(pointSize: 13, weight: .medium).applying(.init(hierarchicalColor: .tertiaryLabelColor)))
        menu.addItem(withTitle: "", action: nil, keyEquivalent: "").image = image
        menu.addItem(withTitle: r["paused"] as? Bool == true ? "Resume" : "Pause", action: #selector(pause(_:)), keyEquivalent: "")
        menu.addItem(.separator())
        let every = r["monitor"] as? Double ?? (r["monitor"] as? Int).map(Double.init) ?? 0
        let values = !(r["vars"] as? [String] ?? []).isEmpty  // a check needs its values: recipe monitor NAME --vars
        for (title, minutes) in [("Check Every Hour", 60.0), ("Check Every 6 Hours", 360), ("Check Daily", 1440)] {
            let item = menu.addItem(withTitle: title, action: values ? nil : #selector(schedule(_:)), keyEquivalent: "")
            item.tag = Int(minutes); item.state = every == minutes ? .on : .off
            if values { item.toolTip = "This task needs its values: umbra recipe monitor NAME --every MINUTES --vars '{...}'" }
        }
        if every > 0 { menu.addItem(withTitle: "Stop Checking", action: #selector(schedule(_:)), keyEquivalent: "").tag = 0 }
        menu.addItem(.separator())
        menu.addItem(withTitle: "Forget", action: #selector(forget(_:)), keyEquivalent: "")
        for item in menu.items.dropFirst() { item.target = self; item.representedObject = name }
        return menu
    }

    @objc func pause(_ item: NSMenuItem) {
        guard let name = item.representedObject as? String, var r = Recipes.all()[name] else { return }
        r["paused"] = r["paused"] as? Bool == true ? nil : true
        Recipes.save(name, r)
        refresh()
    }

    @objc func schedule(_ item: NSMenuItem) {
        guard let name = item.representedObject as? String else { return }
        let minutes = item.tag
        setAgent(Recipes.monitorLabel(name), minutes > 0 ? ["recipe", "check", name] : nil, ["StartInterval": minutes * 60]) { [weak self] error in
            guard error == nil, var r = Recipes.all()[name] else { return }
            r["monitor"] = minutes > 0 ? Double(minutes) : nil
            Recipes.save(name, r)
            self?.refresh()
        }
    }

    @objc func forget(_ item: NSMenuItem) {
        guard let name = item.representedObject as? String else { return }
        Recipes.forget(name)
        setAgent(Recipes.monitorLabel(name), nil) { [weak self] _ in self?.refresh() }
    }
}

/// A learned task as a row: its name and request, whether it's trusted yet, its replays and the time
/// they saved; with `controls`, the … menu.
func recipeRow(_ r: [String: Any], steps showSteps: Bool, controls: Bool = false) -> NSView {
    let steps = r["steps"] as? [[String: Any]] ?? [], runs = r["runs"] as? Int ?? 0, clean = r["clean"] as? Int ?? 0
    let paused = r["paused"] as? Bool == true, trusted = clean >= 1
    let name = code(r["name"] as? String ?? "", 12.5, .labelColor)
    name.font = .monospacedSystemFont(ofSize: 12.5, weight: .medium)
    let intent = label(r["intent"] as? String ?? "", 12, .regular, .secondaryLabelColor)
    intent.lineBreakMode = .byTruncatingTail
    let badge = NSTextField(labelWithAttributedString: {
        let (mark, color, words): (String, NSColor, String) = paused ? ("○ ", .tertiaryLabelColor, "Paused")
            : trusted ? ("● ", .systemGreen, "Trusted") : ("◐ ", amber, "Learning · first replay is checked")
        let s = NSMutableAttributedString(string: mark, attributes: [.foregroundColor: color, .font: NSFont.systemFont(ofSize: 10, weight: .bold)])
        s.append(NSAttributedString(string: words, attributes: [.foregroundColor: NSColor.labelColor, .font: NSFont.systemFont(ofSize: 11.5)]))
        return s
    }())
    badge.setContentCompressionResistancePriority(.required, for: .horizontal)
    intent.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
    var facts = ["learned from \(r["learned"] as? Int ?? 2) runs", "\(steps.count) step\(steps.count == 1 ? "" : "s")", "\(runs) replay\(runs == 1 ? "" : "s")"]
    if let saved = r["saved"] as? Double, saved >= 1 { facts.append("≈ \(span(saved)) saved") }
    if let every = r["monitor"] as? Double ?? (r["monitor"] as? Int).map(Double.init) { facts.append("checked every \(ago(every * 60))") }
    if let last = r["last"] as? Double { facts.append("last \(ago(Date().timeIntervalSince1970 - last)) ago") }
    let meta = code(facts.joined(separator: " · "), 10.5)
    let left = stack([stack([name, intent], vertical: false, spacing: 10), meta], spacing: 3)
    var top: [NSView] = [left, gap(), badge]
    if controls {
        let more = NSPopUpButton(frame: .zero, pullsDown: true)
        more.menu = RecipeActions.shared.menu(r)
        more.isBordered = false
        more.imagePosition = .imageOnly
        (more.cell as? NSPopUpButtonCell)?.arrowPosition = .noArrow
        more.toolTip = "More"
        more.setAccessibilityLabel("More for \(r["name"] as? String ?? "")")
        NSLayoutConstraint.activate([more.widthAnchor.constraint(equalToConstant: 22), more.heightAnchor.constraint(equalToConstant: 22)])
        top.append(more)
    }
    var lines: [NSView] = [stack(top, vertical: false, spacing: 12)]
    if showSteps, !steps.isEmpty {
        let list = steps.prefix(5).enumerated().map { "\($0.offset + 1)  \(step($0.element))" } + (steps.count > 5 ? ["   … \(steps.count - 5) more"] : [])
        let text = code(list.joined(separator: "\n"), 10.5, .secondaryLabelColor)
        text.maximumNumberOfLines = 0
        text.lineBreakMode = .byTruncatingTail
        let well = Fill(tone(0xf0eff5, 0x2c2c31), radius: 6)
        well.addSubview(text)
        text.translatesAutoresizingMaskIntoConstraints = false
        NSLayoutConstraint.activate([text.leadingAnchor.constraint(equalTo: well.leadingAnchor, constant: 10), text.trailingAnchor.constraint(lessThanOrEqualTo: well.trailingAnchor, constant: -10),
                                     text.topAnchor.constraint(equalTo: well.topAnchor, constant: 8), text.bottomAnchor.constraint(equalTo: well.bottomAnchor, constant: -8)])
        lines.append(well)
    }
    let s = stack(lines, spacing: 8)
    for v in s.arrangedSubviews { v.widthAnchor.constraint(equalTo: s.widthAnchor).isActive = true }
    s.edgeInsets = NSEdgeInsets(top: 10, left: 0, bottom: 10, right: 0)
    return s
}

func recipesPage() -> [NSView] {
    let all = recipeList()
    let runs = all.reduce(0) { $0 + ($1["runs"] as? Int ?? 0) }
    let saved = all.reduce(0.0) { $0 + ($1["saved"] as? Double ?? 0) }
    let trusted = all.filter { ($0["clean"] as? Int ?? 0) >= 1 && $0["paused"] as? Bool != true }.count
    let tiles = [("Learned", "\(all.count)"), ("Trusted", "\(trusted)"), ("Replays", "\(runs)"), ("Time saved", saved >= 1 ? span(saved) : saved > 0 ? "< 1 s" : "—")].map { title, value -> NSView in
        let big = label(value, 26, .semibold)
        big.font = .monospacedDigitSystemFont(ofSize: 26, weight: .semibold)
        return card(title, stack([big]))
    }
    let row = NSStackView(views: tiles)
    row.distribution = .fillEqually
    row.spacing = 12
    let list = card("From your agents", trailing: code(Recipes.learning ? "learned after 2 successful runs · checked after every step" : "learning is off", 10.5, .tertiaryLabelColor),
                    rows(all.map { recipeRow($0, steps: true, controls: true) },
                         empty: Recipes.learning ? "Nothing learned yet. When an agent does the same task through Umbra twice, it shows up here and replays without the agent deciding each step."
                                                 : "Learning is off. umbra recipe learning on starts it again."))
    return [row, list]
}

// MARK: Habits

private func bare(_ origin: String) -> String { origin.replacing(#/^https?:\/\//#, with: "") }

private func padded(_ s: NSStackView) -> NSStackView {
    s.edgeInsets = NSEdgeInsets(top: 6, left: 0, bottom: 6, right: 0)
    return s
}

func habitsPage() -> [NSView] {
    let hour = Calendar.current.component(.hour, from: Date())
    let usual = Habits.usual(at: hour, least: 1).prefix(6).map { site, uses in
        padded(stack([code(bare(site), 12, .labelColor), gap(), code("\(uses)× around \(hour % 12 == 0 ? 12 : hour % 12) \(hour < 12 ? "am" : "pm")", 10.5)], vertical: false))
    }
    let week = Date().timeIntervalSince1970 - 7 * 86400
    var counts: [String: Int] = [:], tasks: [String: Int] = [:]
    for e in Habits.entries() where (e["t"] as? Double ?? 0) > week {
        if let s = e["site"] as? String { counts[bare(s) + (e["path"] as? String ?? ""), default: 0] += 1 }
        if let t = e["task"] as? String { tasks[t, default: 0] += 1 }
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
    guard Recipes.enabled else { return [usualSites, pages] }
    let monitors = recipeList().filter { $0["monitor"] != nil }.map { recipeRow($0, steps: false) }
    let taskRows = tasks.sorted { $0.value > $1.value }.prefix(6).map { padded(stack([code($0.key, 12, .labelColor), gap(), code("\($0.value)× this week", 10.5)], vertical: false)) }
    let pair = NSStackView(views: [usualSites, card("Tasks this week", rows(taskRows, empty: "No learned tasks replayed this week."))])
    pair.distribution = .fillEqually
    pair.alignment = .top
    pair.spacing = 12
    return [pair, pages,
            card("Monitors", trailing: code("learned tasks replayed on a schedule", 10.5, .tertiaryLabelColor), rows(monitors, empty: "No monitors. In Learned, a task's … menu checks it on a schedule and tells you when the result changes."))]
}

// MARK: Activity

func activityRows(_ engine: Engine?, limit: Int) -> [NSView] {
    let clock = DateFormatter()
    clock.dateFormat = "HH:mm:ss"
    var out: [NSView] = []
    for job in working(engine) {
        let mark = NSTextField(labelWithAttributedString: NSAttributedString(string: "◐", attributes: [.foregroundColor: amber, .font: NSFont.systemFont(ofSize: 11, weight: .bold)]))
        out.append(line(mark, clock.string(from: job.accepted), job.command.name, job.tab?.name, job.args.string("agent"), job.args.string("task"), "running", .labelColor))
    }
    var day: String?, session: Double?
    for record in Activity.recent(limit).reversed() {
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
        let mark = NSTextField(labelWithAttributedString: NSAttributedString(string: failed ? "!" : cut ? "○" : "●", attributes: [.foregroundColor: failed ? NSColor.systemOrange : cut ? NSColor.secondaryLabelColor : NSColor.systemGreen, .font: NSFont.systemFont(ofSize: failed ? 11 : 8, weight: .bold)]))
        let ms = record["ms"] as? Double ?? 0
        out.append(line(mark, clock.string(from: when), record["command"] as? String ?? "", record["tab"] as? String, record["agent"] as? String, record["task"] as? String,
                        failed ? "exit \(record["exit"]!)" : cut ? "stopped" : ms < 1000 ? "\(Int(ms)) ms" : String(format: "%.1f s", ms / 1000), failed ? .systemOrange : .secondaryLabelColor))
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
    let s = stack([mark, when, what, whereTab, who, gap(), outcome], vertical: false, spacing: 12)
    s.edgeInsets = NSEdgeInsets(top: 7, left: 0, bottom: 7, right: 0)
    return s
}

func activityPage(_ engine: Engine?) -> [NSView] {
    let total = Activity.count
    return [card("Commands", trailing: code(total > 200 ? "the latest 200 of \(total) · kept 30 days" : "newest first · kept 30 days", 10.5, .tertiaryLabelColor),
          rows(activityRows(engine, limit: 200), empty: "Nothing yet. Every command an agent sends shows here as it runs, and stays for 30 days."))]
}
