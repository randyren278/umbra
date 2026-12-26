// What Umbra learns about each kept site's session and how it keeps each one alive. Sites end
// sessions for different reasons (idle, a fixed lifetime, a rotating token only the page's own
// JavaScript can refresh), so each site gets the cheapest action that has worked for it.
// Every file here is per profile, mode 0600, and holds names and times, never cookie values.
import AppKit
import CryptoKit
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

/// Through 0.8.0, session records had no idpDomains key. Keep the array format and default only a missing key.
@propertyWrapper
struct IdpDomains: Codable {
    var wrappedValue: [String] = []

    init() {}
    init(from decoder: Decoder) throws { wrappedValue = try [String](from: decoder) }
    func encode(to encoder: Encoder) throws { try wrappedValue.encode(to: encoder) }
}

private extension KeyedDecodingContainer {
    func decode(_ type: IdpDomains.Type, forKey key: Key) throws -> IdpDomains {
        guard contains(key) else { return IdpDomains() }
        return try type.init(from: superDecoder(forKey: key))
    }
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
    var moved = false      // a render has moved a cookie's expiry, cookie digest or localStorage digest
    var reason: String?    // classified cause of the latest lapse or inconclusive check
    @IdpDomains var idpDomains: [String]  // upstream SSO/IdP domains learned from top-level login redirects
    var storageHash: String?       // one-way SHA-256 of site localStorage state (never raw values)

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

    /// Writes one site's memory over what the file holds now: a run never puts back another site's
    /// entry as it was when the run began, nor drops an identity provider its own pages met meanwhile.
    /// The caller holds the site's turn.
    static func save(_ name: String, _ memory: Memory) -> Memory {
        var all = load()
        var memory = memory
        if let met = all[name]?.idpDomains { memory.idpDomains += met.filter { !memory.idpDomains.contains($0) } }
        all[name] = memory
        if let data = try? JSONEncoder().encode(all) { writePrivate(data, to: privateFile("sessions", "json")) }
        return memory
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
                       override: KeepAlive?, at now: Double, reason: String? = nil) -> Event? {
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
            memory.reason = nil
            if was != "signedIn" { memory.signedInAt = now; memory.reminded = false }
            if let recoveredBy {
                if was == "signedIn" {
                    let recordedGap: Double
                    if let gap { recordedGap = gap } else { recordedGap = 0 }
                    let since: Double
                    if let signedInAt = memory.signedInAt { since = signedInAt } else { since = now }
                    memory.lapses.append(Lapse(at: now, gap: recordedGap, lived: now - since, strategy: strategy, recovered: true))
                    memory.signedInAt = now
                    if let gap { memory.fatal = min(memory.fatal ?? gap, gap) }
                }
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
            if let reason { memory.reason = reason }
            guard was != "signedOut" else { return nil }
            memory.state = "signedOut"
            memory.signedOutAt = now
            if was == "signedIn" {
                let since: Double
                if let signedInAt = memory.signedInAt { since = signedInAt } else { since = now }
                let lived = now - since
                let recordedGap: Double
                if let gap { recordedGap = gap } else { recordedGap = 0 }
                memory.lapses.append(Lapse(at: now, gap: recordedGap, lived: lived, strategy: strategy, recovered: false))
                if let gap { memory.fatal = min(memory.fatal ?? gap, gap) }
                if override == nil { memory.strategy = next(after: strategy, memory) }
                if memory.reason == nil || memory.reason == "unauthorized" {
                    if memory.lifetime != nil && !memory.moved { memory.reason = "absolute_expired" }
                    else if memory.idle != nil { memory.reason = "idle_expired" }
                }
            }
            return .lapse
        case .unknown, .checking:
            if let reason { memory.reason = reason }
            return nil
        }
    }

    private static let ignoredIdpSuffixes = [
        "google-analytics.com", "googletagmanager.com", "doubleclick.net", "googlesyndication.com",
        "facebook.net", "fbcdn.net", "cloudfront.net", "fastly.net", "akamaihd.net", "jsdelivr.net", "unpkg.com",
    ]

    /// Records a cross-origin top-level IdP/SSO domain learned for `site` so its session-only cookies
    /// survive daemon restarts alongside the relying-party app's cookies.
    static func recordIdpDomain(_ site: Site, host: String) {
        let bare = host.lowercased().trimmingCharacters(in: CharacterSet(charactersIn: "."))
        guard !bare.isEmpty, bare != site.domain.lowercased(), !bare.hasSuffix("." + site.domain.lowercased()),
              !ignoredIdpSuffixes.contains(where: { bare == $0 || bare.hasSuffix("." + $0) }) else { return }
        var all = load()
        var memory = all[site.name] ?? Memory()
        guard !memory.idpDomains.contains(bare) else { return }
        memory.idpDomains.append(bare)
        all[site.name] = memory
        if let data = try? JSONEncoder().encode(all) { writePrivate(data, to: privateFile("sessions", "json")) }
    }

    static func allIdpDomains(for sites: [Site]) -> Set<String> {
        let all = load()
        var domains = Set<String>()
        for site in sites where site.keepSignedIn == true || site.keepSession == true {
            guard let entry = all[site.name] else { continue }
            for host in entry.idpDomains { domains.insert(host) }
        }
        return domains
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
                                    "lastKnownState": memory.state,
                                    "signedInAt": time(memory.signedInAt), "lastContact": time(memory.lastContact),
                                    "lastSignedIn": time(memory.lastYes), "signedOutAt": time(memory.signedOutAt),
                                    "lapses": memory.lapses.count, "notified": memory.notified,
                                    "interval": memory.interval]
        if let reason = memory.reason { entry["reason"] = reason }
        if !memory.idpDomains.isEmpty { entry["idpDomains"] = memory.idpDomains }
        if let idle = memory.idle { entry["idleLimit"] = ["over": idle.over, "upTo": idle.upTo] }
        if let lifetime = memory.lifetime { entry["lifetime"] = lifetime }
        return entry
    }
}

/// One thing at a time per site: a check, a refresh by the page's own JavaScript and a window's
/// re-check each wait their turn, so a single-use token is never spent twice at once. A stuck holder
/// loses its turn after 150 seconds.
let siteTurns = Gate()

/// A site's page, loaded where nobody sees it so its own JavaScript runs, and held until the page's
/// requests are done: a refresh the page starts (a rotating token's single use) is never cut off.
/// Cookies reach the disk before it ends. No credentials are typed, so a login URL only follows
/// redirects, and lands signed in when another session (an identity provider's) is still alive.
final class Refresh: NSObject, WKNavigationDelegate {
    private static var running: Set<Refresh> = []
    private let web = WKWebView(frame: NSRect(x: 0, y: 0, width: 1280, height: 900), configuration: configuration())
    private let requests = Requests()
    private let site: Site?
    private var done: ((String?, Bool) -> Void)?
    private var timer: Alarm?
    private let began = wallClock.now
    private var loaded = false
    private var quiet = 0  // looks in a row with none of the page's requests under way

    static func run(_ url: URL, site: Site? = nil, done: @escaping () -> Void) {
        running.insert(Refresh(url, site: site) { _, _ in done() })
    }

    static func runMeasuring(_ url: URL, site: Site, done: @escaping (_ storageHash: String?, _ loaded: Bool) -> Void) {
        running.insert(Refresh(url, site: site, done))
    }

    private init(_ url: URL, site: Site?, _ done: @escaping (String?, Bool) -> Void) {
        self.site = site
        self.done = done
        super.init()
        let controller = web.configuration.userContentController
        controller.addUserScript(WKUserScript(source: Requests.script, injectionTime: .atDocumentStart, forMainFrameOnly: false))
        controller.add(requests, contentWorld: .page, name: "umbraRequests")
        web.navigationDelegate = self
        web.load(URLRequest(url: url))
        timer = wallClock.every(0.25, on: .main) { [weak self] in self?.watch() }
    }

    private func watch() {
        let renewing = loaded && requests.renewing(since: began)
        quiet = loaded && !renewing ? quiet + 1 : 0
        // A page that never loads gives up at 30 seconds; a request begun by then is waited for, up to 20 more.
        if quiet >= 6 || !renewing && wallClock.now.timeIntervalSince(began) > 30 { finish() }
    }

    private func finish() {
        guard let done else { return }
        self.done = nil
        timer?.cancel()
        let loaded = self.loaded
        let reading = Race()
        let complete = { [weak self] (hash: String?) in
            guard let self, reading.win() else { return }
            self.web.stopLoading()
            DispatchQueue.main.async { Refresh.running.remove(self) }
            persist { done(hash, loaded) }
        }
        guard loaded, let site, site.owns(web.url) else { return complete(nil) }
        let script = "(() => { try { const pairs = []; for (let i = 0; i < localStorage.length; i++) { const k = localStorage.key(i); pairs.push(k + '\\t' + (localStorage.getItem(k) ?? '')); } pairs.sort(); return pairs.join('\\n'); } catch { return ''; } })()"
        // Reading a storage mark is optional. A page stuck in JavaScript must not hold up a visit.
        wallClock.after(4, on: .main) { complete(nil) }
        web.evaluateJavaScript(script, in: nil, in: .defaultClient) { result in
            guard case .success(let value) = result, let text = value as? String, !text.isEmpty else { return complete(nil) }
            complete(sha256Hex(text))
        }
    }

    func webView(_ webView: WKWebView, didReceiveServerRedirectForProvisionalNavigation navigation: WKNavigation!) {
        if let site, let host = webView.url?.host { Sessions.recordIdpDomain(site, host: host) }
    }

    func webView(_ webView: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
        loaded = false
        quiet = 0
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        loaded = true
        if let site, let host = webView.url?.host { Sessions.recordIdpDomain(site, host: host) }
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        if (error as NSError).code != NSURLErrorCancelled { finish() }
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        if (error as NSError).code != NSURLErrorCancelled { finish() }
    }
}

func sha256Hex(_ text: String) -> String {
    SHA256.hash(data: Data(text.utf8)).map { String(format: "%02x", $0) }.joined()
}

struct SessionMark {
    let maxExpiry: Double
    let cookieHash: String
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

/// Snapshot of a site's persistent cookie max expiry plus an in-memory SHA-256 digest of its cookie
/// state (never logged or saved), so rotating session cookies and SPA renewals count as movement.
func sessionMark(_ site: Site, done: @escaping (SessionMark) -> Void) {
    let ours = Converted.load()
    withCookiesLoaded {  // a fresh process's store reads empty until a page has loaded; the mark would then always move
        store.httpCookieStore.getAllCookies { cookies in
            let scoped = cookies.filter { $0.within(site.domain) }
            let maxExpiry: Double
            if let latest = scoped.filter({ !$0.isSessionOnly && ours[Converted.key($0)] == nil })
                .compactMap({ $0.expiresDate?.timeIntervalSince1970 }).max() {
                maxExpiry = latest
            } else {
                maxExpiry = 0
            }
            let lines = scoped.map {
                let exp: String
                if let date = $0.expiresDate { exp = String(Int(date.timeIntervalSince1970)) } else { exp = "session" }
                return "\($0.name)\t\($0.domain)\t\($0.path)\t\(exp)"
            }.sorted()
            done(SessionMark(maxExpiry: maxExpiry, cookieHash: sha256Hex(lines.joined(separator: "\n"))))
        }
    }
}
