// The cookie store, profiles, sites and locks every Umbra mode shares.
import AppKit
import CryptoKit
import WebKit

/// Umbra's own messages. A one-shot run points the process's stderr at /dev/null, because WebKit
/// prints internal chatter there ("sandbox_extension_issue_file failed…") that callers would
/// mistake for errors.
let messages = FileHandle(fileDescriptor: dup(STDERR_FILENO), closeOnDealloc: true)

func silenceWebKit() {
    _ = messages
    let null = open("/dev/null", O_WRONLY)
    dup2(null, STDERR_FILENO)
    close(null)
}

func say(_ message: String) {
    messages.write(Data((message + "\n").utf8))
}

func fail(_ code: Int32, _ message: String) -> Never {
    say(message)
    exit(code)
}

/// "3 seconds", "0.5 seconds".
func duration(_ seconds: Double) -> String {
    String(format: "%g second%@", seconds, seconds == 1 ? "" : "s")
}

let environment = ProcessInfo.processInfo.environment
/// UMBRA_TIME_SCALE multiplies the waits of explore (load cap, settle, pacing, deadline margins) and of a
/// replayed step, so tests can prove them in seconds rather than minutes. Unset, it is 1.
let timeScale = Double(environment["UMBRA_TIME_SCALE"] ?? "").flatMap { $0 > 0 ? $0 : nil } ?? 1
let profile = environment["UMBRA_PROFILE"].flatMap { $0.isEmpty ? nil : $0 }

// The default profile is the owner's signed-in store, which scheduled jobs use. A build inside a
// git checkout is a developer's or an agent's, so it gets a throwaway profile or nothing;
// installed copies live outside any checkout and keep the default.
func refuseDefaultProfile() {
    guard profile == nil else { return }
    let checkout = sequence(first: Bundle.main.bundleURL) { $0.pathComponents.count > 1 ? $0.deletingLastPathComponent() : nil }
        .contains { FileManager.default.fileExists(atPath: $0.appendingPathComponent(".git").path) }
    if checkout || environment["UMBRA_CHECK"] == "1" {
        fail(1, "umbra: set UMBRA_PROFILE=<name> (a throwaway profile); a build in a checkout never opens the default profile")
    }
}

/// The names of sites, programs and triggers.
func validName(_ name: String) -> Bool {
    name.range(of: "^[a-z0-9][a-z0-9-]{0,31}\\z", options: .regularExpression) != nil
}

func uuid(named name: String) -> UUID {
    let hex = Array(SHA256.hash(data: Data(name.utf8)).map { String(format: "%02X", $0) }.joined())
    return UUID(uuidString: [0..<8, 8..<12, 12..<16, 16..<20, 20..<32].map { String(hex[$0]) }.joined(separator: "-"))!
}

// The store is keyed by this identifier and the bundle identifier in Info.plist, which is
// embedded in the binary: changing either signs every site out. The default identifier came
// from FIRST's helper so its store could move here intact.
var profileStoreUsed = false
let store: WKWebsiteDataStore = {
    profileStoreUsed = true
    return WKWebsiteDataStore(forIdentifier: profile.map { uuid(named: "umbra profile " + $0) }
                               ?? UUID(uuidString: "6F1C7A52-3D0B-4E8F-9A61-F1A57C0DE001")!)
}()

struct Site: Decodable {
    let name, domain, login: String
    var cookie: String? = nil     // signed in while this cookie is set (HttpOnly ones included)
    var probe: String? = nil      // or while this same-origin path answers 2xx
    var probeScript: String? = nil // render probe (or login), then await this JS body returning a signed-in boolean
    var keepSession: Bool? = nil  // persist session-only cookies, which WebKit drops when a run ends
    var keepSignedIn: Bool? = nil // visited every ten minutes so the session never idles out; implies keepSession
    var keepAlive: KeepAlive? = nil // ping, render, sso or remind; unset, Umbra learns which one this site needs
}

/// One help line per field of a sites file entry, in Site's order: `umbra help sites` prints them.
let siteFields: [(name: String, help: String)] = [
    ("name", "what the window shows and `umbra sign-in NAME` takes, in any case"),
    ("domain", "the site's domain, such as linkedin.com; its subdomains count"),
    ("login", "the login page the window opens"),
    ("cookie", "a cookie set only while signed in, HttpOnly ones included; `umbra cookies DOMAIN` lists the names"),
    ("probe", "a same-origin path that answers 2xx, without a redirect, only while signed in; with cookie too, both must pass, and with neither Umbra watches whether the login page moves you on"),
    ("probeScript", "an async JavaScript body run in the rendered probe (or login) page, returning true only after it verifies the session; it overrides cookie and probe, so keep it and the site's URLs trusted, and never return credentials"),
    ("keepSession", "true keeps the domain's session-only cookies on disk for 30 days, renewed on each use; anyone who can read your home folder could reuse them, so only for sites that need it, on a Mac you trust"),
    ("keepSignedIn", "true visits the site every ten minutes so it never idles out, sending your cookies each time, and implies keepSession; only for sites that sign you out too soon, on a Mac you trust"),
    ("keepAlive", "ping, render, sso or remind: what a keepSignedIn visit does; unset, Umbra learns which one the site needs"),
]

let sitesFile = environment["UMBRA_SITES"].map { URL(fileURLWithPath: $0) }
    ?? FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".config/umbra/sites.json")

/// A sites file as it is now; no file means no sites.
func readSites(_ file: URL = sitesFile) throws -> [Site] {
    guard let data = try? Data(contentsOf: file) else { return [] }
    return try JSONDecoder().decode([Site].self, from: data)
}

/// The sites file when this process started: a malformed one stops every command (exit 78).
let sites: [Site] = {
    do { return try readSites() } catch { fail(78, "could not read \(sitesFile.path): \(error)") }
}()

extension HTTPCookie {
    var bareDomain: String { domain.trimmingCharacters(in: ["."]) }
    func sent(to host: String) -> Bool { host == bareDomain || host.hasSuffix("." + bareDomain) }
    func within(_ domain: String) -> Bool { bareDomain == domain || bareDomain.hasSuffix("." + domain) }
}

/// A protected read checks the page it reached. A redirect can take it away from a valid session.
func readSessionProblem(_ url: URL, on host: String) -> String {
    guard let site = url.host, !site.isEmpty else { return "The required session cookie is missing on the page this read reached." }
    let landing = host.isEmpty || host.caseInsensitiveCompare(site) == .orderedSame ? "" : " on \(host)"
    return "You may be signed out of \(site). The required session cookie is missing\(landing)."
}

let safariVersion = Bundle(path: "/Applications/Safari.app")?.infoDictionary?["CFBundleShortVersionString"] as? String ?? "26.0"

// Typing into a page asks the system spell checker, grammar checker and candidate list about every
// edit, and when its server is slow each ask waits out a timeout (670 "NSSpellServer ... timed out"
// lines in a daemon log). The argument domain is read first and never written to disk, so the
// owner's own settings stay as they are for every other app.
private let quietText: Void = {
    let off = ["NSAutomaticTextCompletionEnabled", "NSAutomaticSpellingCorrectionEnabled", "NSAutomaticQuoteSubstitutionEnabled",
               "NSAutomaticDashSubstitutionEnabled", "NSAutomaticPeriodSubstitutionEnabled", "NSAutomaticCapitalizationEnabled",
               "NSAutomaticTextReplacementEnabled", "WebContinuousSpellCheckingEnabled", "WebGrammarCheckingEnabled",
               "WebAutomaticSpellingCorrectionEnabled", "WebAutomaticQuoteSubstitutionEnabled", "WebAutomaticDashSubstitutionEnabled",
               "WebAutomaticTextReplacementEnabled", "WebAutomaticLinkDetectionEnabled"]
    UserDefaults.standard.setVolatileDomain(Dictionary(uniqueKeysWithValues: off.map { ($0, false) }), forName: UserDefaults.argumentDomain)
}()

func configuration(dataStore: WKWebsiteDataStore? = nil) -> WKWebViewConfiguration {
    quietText
    let config = WKWebViewConfiguration()
    config.websiteDataStore = dataStore ?? store
    // WebKit writes the rest of Safari's user agent around this, so sites see Safari.
    config.applicationNameForUserAgent = "Version/\(safariVersion) Safari/605.1.15"
    // No back-forward cache: it keeps each page a tab leaves frozen in memory, often in a process of
    // its own, in case the tab goes back (4 tabs after 6 pages each held 3.4 GB with it, 1.3 GB
    // without). Going back loads the page again instead, from the HTTP cache where it can.
    if config.preferences.responds(to: NSSelectorFromString("_setUsesPageCache:")) {
        config.preferences.setValue(false, forKey: "usesPageCache")
    }
    // No WebGPU: the GPU process never frees the WebGPU objects of a page whose process ends before
    // they are garbage-collected (Instagram's scripts ask for an adapter on every page), and each
    // keeps the page's GPU connection and every tile it painted. A day of closed tabs used up the GPU
    // process's IOSurfaces, and video stopped decoding in every tab.
    disable("WebGPUEnabled", in: config.preferences)
    // No incremental PDF loading: while a PDF is still arriving, WebKit asks for its rest by repeating the
    // request, and for a form's answer that sent the form a second time.
    disable("IncrementalPDFLoadingEnabled", in: config.preferences)
    return config
}

private func disable(_ feature: String, in preferences: WKPreferences) {
    let type: AnyObject = WKPreferences.self, set = NSSelectorFromString("_setEnabled:forFeature:")
    guard type.responds(to: NSSelectorFromString("_features")), preferences.responds(to: set),
          let match = (type.perform(NSSelectorFromString("_features"))?.takeUnretainedValue() as? [NSObject])?
            .first(where: { $0.value(forKey: "key") as? String == feature }) else { return }
    typealias Setter = @convention(c) (AnyObject, Selector, Bool, AnyObject) -> Void
    unsafeBitCast(preferences.method(for: set), to: Setter.self)(preferences, set, false, match)
}

/// Sites files that sign-in requests named besides this process's own (a client may use another).
var requestSitesFiles: Set<URL> = []

/// The sites as they are now: a daemon outlives edits to the sites file, and requests may name another file.
func knownSites() -> [Site] {
    ((try? readSites()) ?? sites) + requestSitesFiles.flatMap { (try? readSites($0)) ?? [] }
}

func noteIdpDomain(_ site: Site, host: String) {
    Sessions.recordIdpDomain(site, host: host)
}

/// Gives the session-only cookies of kept sites a 30-day expiry, which WebKit would otherwise drop
/// at the end of a run, and renews the ones given earlier (a site that never sets them again would
/// otherwise end the session 30 days after the first stamp).
func keepSessions(then done: @escaping () -> Void) {
    let kept = knownSites()
    let idpDomains = Sessions.allIdpDomains(for: kept)
    let converted = Converted.load()
    store.httpCookieStore.getAllCookies { cookies in
        var stamped: [String: Double] = [:]
        let expiry = clock.now.addingTimeInterval(30 * 86400)
        let lasting = cookies.compactMap { cookie -> HTTPCookie? in
            let matchesSite = kept.contains(where: { ($0.keepSession == true || $0.keepSignedIn == true) && cookie.within($0.domain) })
            let matchesIdp = idpDomains.contains(where: { cookie.within($0) })
            guard matchesSite || matchesIdp else { return nil }
            let key = Converted.key(cookie)
            let ours = converted[key].map { abs((cookie.expiresDate?.timeIntervalSince1970 ?? 0) - $0) < 5 } ?? false
            guard cookie.isSessionOnly || ours else { return nil }
            var properties = cookie.properties ?? [:]
            properties[.discard] = nil
            properties[.expires] = expiry
            stamped[key] = expiry.timeIntervalSince1970
            return HTTPCookie(properties: properties)
        }
        if stamped != converted { Converted.save(stamped) }
        let group = DispatchGroup()
        for cookie in lasting {
            group.enter()
            store.httpCookieStore.setCookie(cookie) { group.leave() }
        }
        group.notify(queue: .main, execute: done)
    }
}

/// keepSessions, then has WebKit write every cookie to disk before the process exits. The network
/// process otherwise writes them on its own schedule, and a quick exit on a busy machine loses
/// them: a sign-in made during the run would be gone on the next one.
func persist(then done: @escaping () -> Void) {
    guard profileStoreUsed else { return done() }
    keepSessions {
        let flush = NSSelectorFromString("_flushCookiesToDiskWithCompletionHandler:")
        let cookies = store.httpCookieStore
        guard cookies.responds(to: flush) else { return done() }
        typealias Flush = @convention(c) (AnyObject, Selector, @escaping @convention(block) () -> Void) -> Void
        unsafeBitCast(cookies.method(for: flush), to: Flush.self)(cookies, flush) { DispatchQueue.main.async(execute: done) }
    }
}

let supportDir: URL = {
    let dir = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support/Umbra")
    try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
    return dir
}()

/// A file name for this profile's lock, socket or log; long profile names are hashed so a
/// socket path stays under the 104-byte limit.
func profileFile(_ kind: String, _ ext: String) -> String {
    guard let profile else { return "\(kind).\(ext)" }
    let safe = profile.replacingOccurrences(of: "/", with: "_")
    if kind == "daemon", ext == "sock", safe.count > 24 {
        return "daemon-" + uuid(named: safe).uuidString.prefix(12).lowercased() + ".sock"
    }
    return "\(kind)-\(safe).\(ext)"
}

/// Runs a read-change-write of `file` while holding its lock, so writers in other processes (other
/// profiles' daemons, the CLI) never erase each other's change.
func withFileLock<T>(_ file: URL, _ edit: (URL) throws -> T) throws -> T {
    let file = file.resolvingSymlinksInPath()
    let directory = file.deletingLastPathComponent()
    try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
    let lock = directory.appendingPathComponent(".\(file.lastPathComponent).lock")
    let fd = open(lock.path, O_RDWR | O_CREAT | O_CLOEXEC | O_NOFOLLOW, 0o600)
    guard fd >= 0 else { throw UmbraError(1, "could not open the lock for \(file.path): \(String(cString: strerror(errno)))") }
    defer { close(fd) }
    while flock(fd, LOCK_EX) != 0 {
        guard errno == EINTR else { throw UmbraError(1, "could not lock \(file.path): \(String(cString: strerror(errno)))") }
    }
    return try edit(file)
}

private var held: [String: Int32] = [:]

/// Opens a lock file and takes it; nil when `wait` is false and someone else holds it. The
/// descriptor stays open, so the lock lasts until the process exits; taking it again is a no-op.
@discardableResult
func takeLock(_ kind: String = "store", wait: Bool = true) -> Int32? {
    if let fd = held[kind] { return fd }
    let fd = open(supportDir.appendingPathComponent(profileFile(kind, "lock")).path, O_RDWR | O_CREAT, 0o600)
    if fd < 0 { fail(1, "could not open Umbra's \(kind) lock") }
    if flock(fd, wait ? LOCK_EX : LOCK_EX | LOCK_NB) == 0 {
        held[kind] = fd
        return fd
    }
    close(fd)
    if wait { fail(1, "could not lock Umbra's cookie store") }
    return nil
}

func exceptionText(_ error: Error) -> String {
    let info = (error as NSError).userInfo
    return info["WKJavaScriptExceptionMessage"] as? String ?? error.localizedDescription
}
