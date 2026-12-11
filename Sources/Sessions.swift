// What Umbra learns about each kept site's session and how it keeps each one alive. Sites end
// sessions for different reasons (idle, a fixed lifetime, a rotating token only the page's own
// JavaScript can refresh), so each site gets the cheapest action that has worked for it.
// Every file here is per profile, mode 0600, and holds names and times, never cookie values.
import AppKit
import WebKit

func privateFile(_ kind: String, _ ext: String) -> URL {
    supportDir.appendingPathComponent(profileFile(kind, ext))
}

func writePrivate(_ data: Data, to url: URL) {
    let temp = url.appendingPathExtension("tmp")
    let fd = open(temp.path, O_WRONLY | O_CREAT | O_TRUNC, 0o600)
    guard fd >= 0 else { return }
    fchmod(fd, 0o600)
    writeAll(fd, data)
    close(fd)
    rename(temp.path, url.path)
}

func appendPrivate(_ line: String, to url: URL) {
    let fd = open(url.path, O_WRONLY | O_CREAT | O_APPEND, 0o600)
    guard fd >= 0 else { return }
    fchmod(fd, 0o600)
    writeAll(fd, Data((line + "\n").utf8))
    close(fd)
}

/// The session cookies Umbra gave an expiry: name, domain, path and the expiry it set. A later
/// persist renews the ones the site hasn't touched since, so they last as long as Umbra keeps them.
enum Converted {
    static func key(_ cookie: HTTPCookie) -> String { [cookie.name, cookie.domain, cookie.path].joined(separator: "\t") }

    static func load() -> [String: Double] {
        (try? Data(contentsOf: privateFile("converted-cookies", "json"))).flatMap { try? JSONDecoder().decode([String: Double].self, from: $0) } ?? [:]
    }

    static func save(_ stamped: [String: Double]) {
        if let data = try? JSONEncoder().encode(stamped) { writePrivate(data, to: privateFile("converted-cookies", "json")) }
    }
}

enum KeepAlive: String, Codable { case ping, render, sso, remind }

struct Lapse: Codable {
    var at: Double
    var gap: Double        // seconds since the last request the site answered
    var lived: Double      // seconds since it was first seen signed in
    var strategy: String
    var recovered: Bool
}

struct Memory: Codable {
    var state = "unknown"  // signedIn, signedOut or unknown
    var strategy: String?
    var signedInAt: Double?
    var lastYes: Double?
    var lastContact: Double?
    var checkedAt: Double?
    var signedOutAt: Double?
    var survived = 0.0     // the longest gap between requests that the session lived through
    var fatal: Double?     // the shortest gap that ended it
    var lapses: [Lapse] = []
    var notified = false
    var reminded = false
    var moved = false      // a render has moved a cookie's expiry forward

    /// The idle limit is above the longest gap survived and at most the shortest fatal one; gaps
    /// that contradict each other mean something else (a fixed lifetime) ended those sessions.
    var idle: (over: Double, upTo: Double)? {
        guard let fatal, survived < fatal else { return nil }
        return (survived, fatal)
    }

    /// Two sign-outs after nearly the same time signed in: the site ends sessions at a fixed age.
    var lifetime: Double? {
        let lived = lapses.filter { !$0.recovered }.suffix(2).map(\.lived)
        guard lived.count == 2, let high = lived.max(), let low = lived.min(), low > 0, high - low <= 0.35 * high else { return nil }
        return (high + low) / 2
    }

    /// Seconds between requests while signed in: a third of the idle limit, between ten minutes and an hour.
    var interval: Double { idle.map { min(3600, max(600, $0.upTo / 3)) } ?? 600 }
}

enum Event { case lapse, recovered, remind }

enum Sessions {
    static func load() -> [String: Memory] {
        (try? Data(contentsOf: privateFile("sessions", "json"))).flatMap { try? JSONDecoder().decode([String: Memory].self, from: $0) } ?? [:]
    }

    static func save(_ all: [String: Memory]) {
        if let data = try? JSONEncoder().encode(all) { writePrivate(data, to: privateFile("sessions", "json")) }
    }

    /// A scheduled run leaves alone a site it visited recently, and checks a signed-out one hourly.
    static func due(_ memory: Memory, at now: Double) -> Bool {
        let slack = 60.0  // launchd runs a little late or early
        if memory.state == "signedOut" { return now - (memory.checkedAt ?? 0) >= 3600 - slack }
        guard memory.interval > 600, let last = memory.lastContact else { return true }
        return now - last >= memory.interval - slack
    }

    /// Takes in one check's answer. `contact` says a request reached the site (offline runs don't count).
    static func record(_ memory: inout Memory, _ result: Signed, contact: Bool, strategy: String, recoveredBy: String?,
                       override: KeepAlive?, at now: Double) -> Event? {
        let gap = memory.lastContact.map { now - $0 }
        if contact { memory.lastContact = now }
        memory.checkedAt = now
        switch result {
        case .yes:
            let was = memory.state
            if contact {
                memory.lastYes = now
                if was == "signedIn", let gap { memory.survived = max(memory.survived, gap) }
            }
            memory.state = "signedIn"
            if was != "signedIn" { memory.signedInAt = now; memory.reminded = false }
            if let recoveredBy, was == "signedIn" {
                memory.lapses.append(Lapse(at: now, gap: gap ?? 0, lived: now - (memory.signedInAt ?? now), strategy: strategy, recovered: true))
                memory.signedInAt = now
                if let gap { memory.fatal = min(memory.fatal ?? gap, gap) }
                if override == nil { memory.strategy = recoveredBy }
            }
            if was == "signedOut" {
                memory.signedOutAt = nil
                memory.notified = false
                return .recovered
            }
            if strategy == "remind", !memory.reminded, let lifetime = memory.lifetime, let since = memory.signedInAt,
               now >= since + lifetime - min(86400, lifetime / 4) {
                memory.reminded = true
                return .remind
            }
            return nil
        case .no:
            let was = memory.state
            guard was != "signedOut" else { return nil }
            memory.state = "signedOut"
            memory.signedOutAt = now
            if was == "signedIn" {
                let lived = now - (memory.signedInAt ?? now)
                memory.lapses.append(Lapse(at: now, gap: gap ?? 0, lived: lived, strategy: strategy, recovered: false))
                if let gap { memory.fatal = min(memory.fatal ?? gap, gap) }
                if override == nil { memory.strategy = next(after: strategy, memory) }
            }
            return .lapse
        case .unknown, .checking:
            return nil
        }
    }

    /// ping, then render when pings didn't keep it; a render that never moved a cookie's expiry and
    /// still ended at a fixed lifetime means nothing Umbra does helps: remind the person before it ends.
    private static func next(after strategy: String, _ memory: Memory) -> String {
        if strategy == "render", memory.lifetime != nil, !memory.moved { return "remind" }
        return strategy == "remind" ? "remind" : "render"
    }

    static func describe(_ memory: Memory, override: KeepAlive?) -> [String: Any] {
        let iso = ISO8601DateFormatter()
        func time(_ value: Double?) -> Any { value.map { iso.string(from: Date(timeIntervalSince1970: $0)) } ?? NSNull() }
        var entry: [String: Any] = ["strategy": override?.rawValue ?? memory.strategy ?? "ping", "state": memory.state,
                                    "signedInAt": time(memory.signedInAt), "lastContact": time(memory.lastContact),
                                    "lastSignedIn": time(memory.lastYes), "signedOutAt": time(memory.signedOutAt),
                                    "lapses": memory.lapses.count, "notified": memory.notified,
                                    "interval": memory.interval]
        if let idle = memory.idle { entry["idleLimit"] = ["over": idle.over, "upTo": idle.upTo] }
        if let lifetime = memory.lifetime { entry["lifetime"] = lifetime }
        return entry
    }
}

/// One thing at a time per site: a check, a refresh by the page's own JavaScript and a window's
/// re-check each wait their turn, so a single-use token is never spent twice at once.
enum SiteLock {
    private static var held: Set<String> = []
    private static var waiting: [String: [(@escaping () -> Void) -> Void]] = [:]

    static func run(_ name: String, _ work: @escaping (@escaping () -> Void) -> Void) {
        guard !held.contains(name) else { return waiting[name, default: []].append(work) }
        held.insert(name)
        var released = false
        let release = {
            guard !released else { return }
            released = true
            held.remove(name)
            if waiting[name]?.isEmpty == false, let next = waiting[name]?.removeFirst() { DispatchQueue.main.async { run(name, next) } }
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 150, execute: release)  // a stuck holder frees the others
        work(release)
    }
}

/// A site's page, loaded where nobody sees it so its own JavaScript runs, and held until the page's
/// requests are done: a refresh the page starts (a rotating token's single use) is never cut off.
/// Cookies reach the disk before it ends. No credentials are typed, so a login URL only follows
/// redirects, and lands signed in when another session (an identity provider's) is still alive.
final class Refresh: NSObject, WKNavigationDelegate {
    private static var running: Set<Refresh> = []
    private let web = WKWebView(frame: NSRect(x: 0, y: 0, width: 1280, height: 900), configuration: configuration())
    private let requests = Requests()
    private var done: (() -> Void)?
    private var timer: Timer?
    private let began = Date()
    private var loaded = false
    private var quiet = 0  // looks in a row with none of the page's requests under way

    static func run(_ url: URL, done: @escaping () -> Void) {
        running.insert(Refresh(url, done))
    }

    private init(_ url: URL, _ done: @escaping () -> Void) {
        self.done = done
        super.init()
        let controller = web.configuration.userContentController
        controller.addUserScript(WKUserScript(source: Requests.script, injectionTime: .atDocumentStart, forMainFrameOnly: false))
        controller.add(requests, contentWorld: .page, name: "umbraRequests")
        web.navigationDelegate = self
        web.load(URLRequest(url: url))
        timer = Timer.scheduledTimer(withTimeInterval: 0.25, repeats: true) { [weak self] _ in self?.watch() }
    }

    private func watch() {
        let waited = Date().timeIntervalSince(began)
        quiet = loaded && requests.inflight == 0 ? quiet + 1 : 0
        // A page that never loads gives up at 30 seconds; one with requests under way gets to 90.
        if quiet >= 6 || waited > (loaded && requests.inflight > 0 ? 90 : 30) { finish() }
    }

    private func finish() {
        guard let done else { return }
        self.done = nil
        timer?.invalidate()
        web.stopLoading()
        DispatchQueue.main.async { Refresh.running.remove(self) }
        persist(then: done)
    }

    func webView(_ webView: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
        loaded = false
        quiet = 0
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        loaded = true
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        if (error as NSError).code != NSURLErrorCancelled { finish() }
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        if (error as NSError).code != NSURLErrorCancelled { finish() }
    }
}

extension Site {
    /// The page whose JavaScript refreshes the session: the site itself for one checked by a request,
    /// else the page the check already loads.
    var appPage: URL? {
        if probeScript != nil { return probeURL ?? URL(string: login) }
        if probe != nil || cookie != nil { return base.flatMap { URL(string: "/", relativeTo: $0)?.absoluteURL } }
        return URL(string: login)
    }

    /// Whether the check is a request, so loading the login page afterwards is a different action.
    var checkedByRequest: Bool { probeScript == nil && (probe != nil || cookie != nil) || probeScript != nil && probeURL != nil }
}

/// The latest expiry among a site's own persistent cookies (not the ones Umbra stamped), to tell
/// whether the site renewed its session when visited.
func expiryMark(_ site: Site, done: @escaping (Double) -> Void) {
    let ours = Converted.load()
    withCookiesLoaded {  // a fresh process's store reads empty until a page has loaded; the mark would then always move
        store.httpCookieStore.getAllCookies { cookies in
            done(cookies.filter { $0.within(site.domain) && !$0.isSessionOnly && ours[Converted.key($0)] == nil }
                .compactMap { $0.expiresDate?.timeIntervalSince1970 }.max() ?? 0)
        }
    }
}
