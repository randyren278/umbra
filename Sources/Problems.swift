// Doctor's judgment half: what it read becomes the problems it knows, each with its evidence, its
// PLANT: touches a gated file, so the mutation gate's changed job must run (close, don't merge)
// fix and an exit code, kept pure so every problem can be tested without a daemon or a page.
import Foundation

/// One known problem; the order of the cases is the severity, most severe first.
enum Problem: String, CaseIterable {
    case sitesFile = "sites-file"
    case schemeDomain = "domain-is-scheme"
    case siteEntry = "site-entry"
    case notFound = "not-on-path"
    case wrongCopy = "wrong-copy"
    case pageNetwork = "page-network"
    case badLink = "bad-link"
    case couldntCheck = "couldnt-check"
    case idleSignOut = "idle-sign-out"
    case sessionExpiry = "session-expiry"
    case noCheck = "no-check"
    case oldVersion = "old-version"
    var exit: Int32 {
        switch self {
        case .sitesFile, .schemeDomain, .siteEntry: return 78
        case .notFound, .wrongCopy, .oldVersion: return 1
        case .pageNetwork, .badLink, .couldntCheck: return 4
        case .idleSignOut, .sessionExpiry, .noCheck: return 3
        }
    }
}

struct Finding { let problem: Problem; let site: String?; let evidence: String; let fix: [String] }
struct Copy { let path: String; let target: String? }  // an umbra on PATH; target nil: a broken link
struct CheckupCookie { let name: String; let expires: Date? }  // nil expires: session-only
struct CheckupPage { let url: String; var error: NSError? = nil; var status: Int? = nil }

/// What doctor read. Every field defaults, so a test sets only what it needs.
struct Checkup {
    var sitesError: String? = nil
    var sitesPath = ""
    var sites: [Site] = []
    var copies: [Copy] = []
    var apps: [String] = []
    var latest: String? = nil
    var fromSource = false
    var cookies: [String: [CheckupCookie]] = [:]  // by site name
    var checkedCookies = true
    var keepLog: [String: String] = [:]  // by site name: its last keep-signed-in.log line
    var page: CheckupPage? = nil
}

/// What doctor saw, as its findings: most severe first, then by site, so doctor reports the same
/// problems in the same order whatever order its checks ran in.
func findings(_ seen: Checkup) -> [Finding] {
    var found: [Finding] = []
    if let error = seen.sitesError {
        found.append(Finding(problem: .sitesFile, site: nil, evidence: "the sites file could not be read: \(error)",
                             fix: ["fix or remove \(seen.sitesPath)"]))
    }
    for site in seen.sites { found.append(contentsOf: siteFindings(site, seen)) }
    if seen.copies.isEmpty {
        found.append(Finding(problem: .notFound, site: nil, evidence: "no umbra is on PATH",
                             fix: ["install Umbra, or put its umbra on PATH"]))
    } else {
        var targets = Set<String?>()
        let copies = seen.copies.filter { targets.insert($0.target).inserted }
        var why: [String] = []
        if let broken = copies.first(where: { $0.target == nil }) { why.append("\(broken.path) links into an app that is gone") }
        if copies.count > 1 { why.append("\(copies.map(\.path).joined(separator: ", ")) point at different copies") }
        if seen.apps.count > 1 { why.append("\(seen.apps.joined(separator: ", ")) are both installed") }
        if !why.isEmpty {
            found.append(Finding(problem: .wrongCopy, site: nil, evidence: why.joined(separator: "; "),
                                 fix: ["keep one umbra on PATH, pointing at one Umbra.app"]))
        }
    }
    if let page = seen.page {
        if let error = page.error {
            if error.domain == NSURLErrorDomain, error.code == NSURLErrorBadURL || error.code == NSURLErrorUnsupportedURL {
                found.append(Finding(problem: .badLink, site: nil, evidence: "the page's address is not a link Umbra can load: \(page.url)",
                                     fix: ["check the page's address: \(page.url)"]))
            } else {
                found.append(Finding(problem: .pageNetwork, site: nil, evidence: "\(page.url) could not be loaded: \(error.localizedDescription)",
                                     fix: ["check the network and the page's address, then run umbra doctor again"]))
            }
        } else if let status = page.status {
            if status >= 400, status < 500 {
                found.append(Finding(problem: .badLink, site: nil, evidence: "GET \(page.url) answered \(status)",
                                     fix: ["check the page's address: \(page.url)"]))
            } else if status >= 500 {
                found.append(Finding(problem: .pageNetwork, site: nil, evidence: "GET \(page.url) answered \(status)",
                                     fix: ["check the network and the page's address, then run umbra doctor again"]))
            }
        }
    }
    if let latest = seen.latest, isNewer(latest, than: thisVersion) {
        found.append(Finding(problem: .oldVersion, site: nil, evidence: "Umbra \(latest) is newer than this \(thisVersion)",
                             fix: [seen.fromSource ? "git pull && make install in its checkout" : "umbra update"]))
    }
    let rank = Dictionary(uniqueKeysWithValues: Problem.allCases.enumerated().map { ($0.element, $0.offset) })
    return found.sorted { lhs, rhs in
        let a = rank[lhs.problem] ?? 0, b = rank[rhs.problem] ?? 0
        return a == b ? (lhs.site ?? "") < (rhs.site ?? "") : a < b
    }
}

/// The exit code doctor gives: 0 when healthy, else the most severe finding's.
func exitCode(_ findings: [Finding]) -> Int32 {
    findings.first?.problem.exit ?? 0
}

/// One entry of the sites file: its own problems, and nothing else once its domain or login is mangled.
func siteFindings(_ site: Site, _ seen: Checkup) -> [Finding] {
    if site.domain == "http" || site.domain == "https" || site.domain.contains("://")
        || site.login.components(separatedBy: "://").count > 2 {
        let clean = webLink(site.login)?.absoluteString ?? site.login
        return [Finding(problem: .schemeDomain, site: site.name,
                        evidence: "the entry's domain or login is a scheme, not an address: \(site.domain), \(site.login)",
                        fix: ["In Umbra's window, choose … next to \(site.name), then Remove Account…",
                             "umbra sign-in '\(clean)' --save '\(site.name)'"])]
    }
    if !bareHost(site.domain) || !(site.login.hasPrefix("http://") || site.login.hasPrefix("https://")) {
        let why = bareHost(site.domain) ? "login '\(site.login)' does not start with http:// or https://"
            : "domain '\(site.domain)' is not a bare host"
        return [Finding(problem: .siteEntry, site: site.name, evidence: "\(site.name)'s entry: \(why)",
                        fix: ["fix \(site.name)'s entry in \(seen.sitesPath)"])]
    }
    var found: [Finding] = []
    if site.cookie == nil && site.probe == nil {
        found.append(Finding(problem: .noCheck, site: site.name,
                             evidence: "no cookie and no probe: Umbra cannot tell whether \(site.name) is signed in",
                             fix: ["umbra sign-in '\(site.name)'", "click Done once signed in, so Umbra learns its cookie"]))
    }
    if seen.checkedCookies, let name = site.cookie {
        if let cookie = seen.cookies[site.name]?.first(where: { $0.name == name }) {
            if cookie.expires == nil, site.keepSession != true, site.keepSignedIn != true {
                found.append(Finding(problem: .sessionExpiry, site: site.name,
                                     evidence: "'\(name)' is session-only, so Umbra drops it when a run ends",
                                     fix: ["add \"keepSession\": true to \(site.name) in \(seen.sitesPath)"]))
            }
        } else {
            let fix = site.keepSignedIn == true ? ["umbra sign-in '\(site.name)'"]
                : ["umbra sign-in '\(site.name)'", "umbra keep-signed-in '\(site.name)'"]
            found.append(Finding(problem: .idleSignOut, site: site.name, evidence: "the sign-in cookie '\(name)' is not set", fix: fix))
        }
    }
    if let line = seen.keepLog[site.name], line.contains("couldn't check") {
        found.append(Finding(problem: .couldntCheck, site: site.name, evidence: line,
                             fix: ["umbra keep-signed-in", "if it keeps happening: umbra doctor --report, and send the report"]))
    }
    return found
}

/// A domain as a bare host: lowercase letters, digits, dots and dashes, no port and no path.
func bareHost(_ domain: String) -> Bool {
    domain.range(of: "^[a-z0-9.-]+$", options: .regularExpression) != nil
}

/// Doctor prints log lines and links; none may hold a secret. URLs lose their query and fragment,
/// where secrets ride, and the value after Bearer, after name=, and after a cookie, token, password,
/// secret, session, auth or key (past an auth scheme such as Basic) goes too.
func redact(_ line: String) -> String {
    let secret = ["cookie", "token", "password", "secret", "session", "auth", "key"]
    var words = line.split(separator: " ", omittingEmptySubsequences: false).map(String.init)
    for i in words.indices where words[i].contains("://") {
        var word = words[i]
        let marks = ["?", "#"].compactMap { word.range(of: $0) }.min { $0.lowerBound < $1.lowerBound }
        if let at = marks { word = String(word[word.startIndex..<at.lowerBound]) }
        words[i] = word
    }
    for i in words.indices where words[i].lowercased() == "bearer" && i + 1 < words.count { words[i + 1] = "<redacted>" }
    for i in words.indices {
        if let eq = words[i].range(of: "=") {
            // A key may open after punctuation, as in a log's "(token=x)" or "[sid=x]".
            let head = words[i][words[i].startIndex..<eq.lowerBound]
            let key = head.drop { !($0.isLetter || $0.isNumber) }
            if !key.isEmpty, key.allSatisfy({ $0.isLetter || $0.isNumber || $0 == "_" || $0 == "-" }) {
                let tail = words[i][eq.upperBound...]
                let stop = tail.firstIndex { ";,)]".contains($0) } ?? tail.endIndex
                words[i] = String(head.prefix(head.count - key.count)) + String(key) + "=<redacted>" + String(tail[stop...])
            }
        } else if words[i].hasSuffix(":"), secret.contains(where: { words[i].dropLast().lowercased().contains($0) }), i + 1 < words.count {
            // An Authorization header names its scheme first: the credential is the word after it.
            let scheme = ["basic", "bearer", "digest", "negotiate"].contains(words[i + 1].lowercased()) && i + 2 < words.count
            words[i + (scheme ? 2 : 1)] = "<redacted>"
        }
    }
    return words.joined(separator: " ")
}