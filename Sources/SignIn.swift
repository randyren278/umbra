// The sign-in window, the one place a person sees Umbra. It lists the sites from the sites file and
// whether each is signed in, and never loads a site that is: a site's page appears only to sign
// in, and is gone the moment the sign-in lands, so the window can't be used to browse. The daemon
// shows it, so agents keep working while a person signs in.
import AppKit
import WebKit

enum Signed { case checking, yes, no, unknown }

extension Site {
    /// The site itself: the login page's origin when that is on the site's domain (keeping its
    /// scheme and port), else https on the domain. Probes and visits go there.
    var base: URL? {
        guard let login = URL(string: login) else { return nil }
        return owns(login) ? login : URL(string: "https://" + domain)
    }

    var probeURL: URL? {
        guard let probe, let base else { return nil }
        return URL(string: probe, relativeTo: base)?.absoluteURL
    }

    var checkable: Bool { cookie != nil || probe != nil || probeScript != nil }

    func owns(_ url: URL?) -> Bool {
        url?.host.map { $0 == domain || $0.hasSuffix("." + domain) } ?? false
    }

    func matches(_ site: Site) -> Bool {
        name == site.name && domain == site.domain && login == site.login
    }
}

/// A login URL named on the command line: one with a scheme, read as a pasted link is.
private func loginURL(_ name: String) -> URL? {
    name.contains("://") ? webLink(name) : nil
}

/// The link in what a person pasted: the first word with "://", else the first that names a host
/// ("canvas.ubc.ca/login", not "e.g." or an email address), less the quotes, brackets and punctuation
/// around it, with a scheme typed twice ("https://https://…") taken once and https added when there
/// is none. Nil unless it names a host.
func webLink(_ text: String) -> URL? {
    func link(_ word: String) -> URL? {
        var word = word
        if let scheme = word.range(of: "https?:/", options: [.regularExpression, .caseInsensitive]) {
            word = String(word[scheme.lowerBound...])  // "[login](https://…)", "url:https://…"
        }
        word = word.trimmingCharacters(in: CharacterSet(charactersIn: "<>\"'“”‘’([{,;.!"))
        while let last = word.last, ")]}".contains(last), !word.contains(["(": ")", "[": "]", "{": "}"].first { $0.value == last }!.key) {
            word.removeLast()
            word = word.trimmingCharacters(in: CharacterSet(charactersIn: "\"'“”‘’,;.!"))
        }
        var scheme = "https"
        while let prefix = word.range(of: "^https?(:/{0,2}|//)", options: [.regularExpression, .caseInsensitive]) {
            scheme = word[prefix].lowercased().hasPrefix("https") ? "https" : "http"
            word.removeSubrange(prefix)
        }
        guard let url = URL(string: "\(scheme)://\(word)"), let host = url.host,
              host.contains(".") || host.contains(":") || host == "localhost" else { return nil }
        return untracked(url)
    }
    let words = text.split(whereSeparator: \.isWhitespace).map(String.init)
    if let word = words.first(where: { $0.contains("://") }) { return link(word) }
    // Without a scheme, a word counts only if it ends in a name like "ca" or "com", or is localhost.
    return words.lazy.filter { !$0.contains("@") }.compactMap(link).first { url in
        guard let host = url.host?.lowercased(), url.user == nil else { return false }
        let top = host.split(separator: ".").last ?? ""
        let labels = host.split(separator: ".")
        return host == "localhost" || (labels.count == 4 && labels.allSatisfy { UInt8($0) != nil })
            || (host.contains(".") && top.count >= 2 && top.allSatisfy(\.isLetter))
    }
}

/// The tracking parameters a pasted link doesn't need: utm_* in any case, and the ad-click ids.
private func tracked(_ name: String) -> Bool {
    name.hasPrefix("utm_") || ["fbclid", "gclid", "dclid", "msclkid", "mc_cid", "mc_eid", "igshid", "yclid", "_ga", "_gl"].contains(name)
}

/// The link less its tracking parameters, every other one kept in order; the query goes when none is left.
private func untracked(_ url: URL) -> URL? {
    guard var parts = URLComponents(url: url, resolvingAgainstBaseURL: false), let items = parts.percentEncodedQueryItems else { return url }
    let kept = items.filter { !tracked($0.name.lowercased()) }
    guard kept.count != items.count else { return url }
    parts.percentEncodedQueryItems = kept.isEmpty ? nil : kept
    return parts.url ?? url
}

/// Sites by name from the sites file, read again (it may have changed since the daemon started),
/// or ad hoc sites from login URLs; every site in the file when none are named. The file is the
/// caller's: a client sends its own, since the daemon may have started with another.
func resolveSites(_ names: [String], file: URL = sitesFile) -> Result<[Site], UmbraError> {
    let known: [Site]
    do { known = try readSites(file) } catch { return .failure(UmbraError(78, "could not read \(file.path): \(error)")) }
    if names.isEmpty { return .success(known) }  // none yet: the window opens empty, with Add Account
    var chosen: [Site] = []
    for name in names {
        if let url = loginURL(name), let host = url.host {
            chosen.append(Site(name: host, domain: host, login: url.absoluteString))
        } else if let site = known.first(where: { $0.name.caseInsensitiveCompare(name) == .orderedSame }) {
            chosen.append(site)
        } else {
            return .failure(UmbraError(64, "no site named \(name) in \(file.path); known: \(known.map(\.name).joined(separator: ", "))"))
        }
    }
    return .success(chosen)
}

/// A site for a login link: the site's host (the link's, unless the sign-in starts on another one)
/// without "www." as the domain, and unless one is given, a name from the host ("github.com" →
/// "Github", "app.slack.com" → "Slack").
func account(link: String, name: String?, site: String? = nil, file: URL = sitesFile) -> Result<Site, UmbraError> {
    guard let url = webLink(link), let host = (site ?? url.host)?.lowercased() else {
        return .failure(UmbraError(64, "\(link) is not a web link: type the site's address, such as github.com, or paste its login page"))
    }
    if LoginPage.isShared(host) {
        return .failure(UmbraError(64, "\(host) is a sign-in page many sites share: type the address of the site you sign in to, such as canvas.ubc.ca"))
    }
    let domain = host.hasPrefix("www.") ? String(host.dropFirst(4)) : host
    let labels = domain.split(separator: ".").map(String.init)
    let generic: Set = ["app", "login", "accounts", "account", "auth", "my", "signin", "sso", "id", "secure", "portal", "web", "m"]
    let label = labels.count > 2 ? labels.first { !generic.contains($0) } ?? labels[0] : labels[0]
    let chosen = name?.trimmingCharacters(in: .whitespaces).isEmpty == false ? name!.trimmingCharacters(in: .whitespaces)
        : label.prefix(1).uppercased() + label.dropFirst()
    let known = (try? readSites(file)) ?? []
    if let same = known.first(where: { $0.name.caseInsensitiveCompare(chosen) == .orderedSame || $0.domain == domain }) {
        return .failure(UmbraError(64, "\(same.name) (\(same.domain)) is already one of your sites"))
    }
    return .success(Site(name: chosen, domain: domain, login: url.absoluteString))
}

/// Adds a site to the sites file, or updates the entry with its name, leaving every other entry as
/// it was. One site per line, name first, as the file is written by hand.
func saveSite(_ site: Site, to file: URL = sitesFile, onlyIfSaved: Bool = false) throws {
    try withFileLock(file) { try saveSiteWhileLocked(site, to: $0, onlyIfSaved: onlyIfSaved) }
}

/// Profiles may share a sites file. Lock its canonical path across reads and atomic replacements.
func saveSiteWhileLocked(_ site: Site, to file: URL, onlyIfSaved: Bool) throws {
    var list: [[String: Any]] = []
    let data: Data
    do { data = try Data(contentsOf: file) }
    catch let error as CocoaError where error.code == .fileReadNoSuchFile { data = Data() }
    if !data.allSatisfy({ [9, 10, 13, 32].contains($0) }) {
        guard let parsed = try JSONSerialization.jsonObject(with: data) as? [[String: Any]] else {
            throw UmbraError(78, "\(file.path) is not a list of sites")
        }
        list = parsed
    }
    var entry: [String: Any] = ["name": site.name, "domain": site.domain, "login": site.login]
    entry["cookie"] = site.cookie
    entry["probe"] = site.probe
    entry["probeScript"] = site.probeScript
    entry["keepSession"] = site.keepSession
    entry["keepSignedIn"] = site.keepSignedIn == true ? true : nil
    let index = list.firstIndex { entry in
        let name = entry["name"] as? String
        if onlyIfSaved {
            return name == site.name && (entry["domain"] as? String) == site.domain && (entry["login"] as? String) == site.login
        }
        return name?.caseInsensitiveCompare(site.name) == .orderedSame
    }
    if let index {
        list[index].merge(entry) { $1 }
        if site.keepSignedIn == false { list[index]["keepSignedIn"] = nil }  // turned off: the key goes
    } else {
        guard !onlyIfSaved else { return }
        list.append(entry)
    }
    try writeSites(list, to: file)
}

private func writeSites(_ list: [[String: Any]], to file: URL) throws {
    let order = ["name", "domain", "login", "cookie", "probe", "probeScript", "keepSession", "keepSignedIn"]
    let lines = try list.map { item -> String in
        let keys = order.filter { item[$0] != nil } + item.keys.filter { !order.contains($0) }.sorted()
        let fields = try keys.map { key -> String in
            let pair = try [key, item[key]!].map {
                String(decoding: try JSONSerialization.data(withJSONObject: $0, options: [.fragmentsAllowed, .withoutEscapingSlashes]), as: UTF8.self)
            }
            return pair.joined(separator: ": ")
        }
        return "  {" + fields.joined(separator: ", ") + "}"
    }
    try Data(("[\n" + lines.joined(separator: ",\n") + "\n]\n").utf8).write(to: file, options: .atomic)
}

/// Removes exactly the row that was confirmed, even if the sites file has changed since it was shown.
private func removeSite(_ site: Site, from file: URL) throws {
    let data = try Data(contentsOf: file)
    let saved = try JSONDecoder().decode([Site].self, from: data)
    let positions = saved.indices.filter { site.matches(saved[$0]) }
    guard positions.count == 1, let position = positions.first,
          var entries = try JSONSerialization.jsonObject(with: data) as? [[String: Any]] else {
        throw UmbraError(1, "Couldn't find a unique saved entry for \(site.name) in \(file.path). Reopen Umbra to reload your accounts.")
    }
    entries.remove(at: position)
    try writeSites(entries, to: file)
}

/// The cookie a first sign-in set, to recognise the account by from then on: one that appeared on
/// the site's domain after its login page loaded, preferring session-like names, or else the only
/// new HttpOnly one.
func learnedCookie(_ cookies: [HTTPCookie], _ site: Site, since baseline: Set<String>) -> String? {
    let ignored = "csrf|xsrf|^_ga|^_gid|consent|^__cf|^cf_|^_fb|lang|locale|theme|timezone|^tz"
    let fresh = cookies.filter {
        $0.within(site.domain) && !baseline.contains($0.name) && !$0.value.isEmpty
            && $0.name.range(of: ignored, options: [.regularExpression, .caseInsensitive]) == nil
    }
    for hint in ["sess", "auth", "token", "sid", "login", "user", "jwt"] {
        if let found = fresh.first(where: { $0.name.lowercased().contains(hint) }) { return found.name }
    }
    let httpOnly = fresh.filter(\.isHTTPOnly)
    return httpOnly.count == 1 ? httpOnly[0].name : nil
}

private var cookiesLoaded = false
private var waitingForCookies: [() -> Void] = []
private var warming: Page?

/// Runs once this process's store has read its cookies from disk. A store no web view has used yet
/// may not have (seen on fresh CI runners: a cookie set by the last run looked absent), so a blank
/// page loads first, once per process.
func withCookiesLoaded(_ done: @escaping () -> Void) {
    if cookiesLoaded { return done() }
    waitingForCookies.append(done)
    guard warming == nil else { return }
    warming = Page(URL(string: "about:blank")!) { _ in
        cookiesLoaded = true
        warming = nil
        let waiting = waitingForCookies
        waitingForCookies = []
        waiting.forEach { $0() }
    }
}

/// Whether the store is signed in to a site, found without showing or rendering anything: its
/// cookie, and a top-level request for its probe, cancelled as soon as the status is known. With
/// both, the cookie answers "signed out" cheaply and the probe catches a session the site ended
/// while its cookie stayed.
final class Check: NSObject, WKNavigationDelegate {
    private static var running: Set<Check> = []
    /// Why the latest check of each site couldn't tell ("HTTP 503"), for the window and the log.
    static var why: [String: String] = [:]
    /// Classified cause of the latest failed or inconclusive check per site.
    static var lastReason: [String: String] = [:]
    /// Sites (or, for a bare visit, URLs) whose latest request got an answer: the site was reached, even if the answer settled nothing.
    static var heard: Set<String> = []
    /// Sites (or URLs, as in `heard`) whose latest request never left the Mac or found no host, as just after a wake.
    static var offline: Set<String> = []
    /// Where a bare visit's request ended up, by its URL, after any redirects.
    private static var landed: [String: URL] = [:]
    private let web = WKWebView(frame: .zero, configuration: configuration())
    private let target: URL
    private let site: String?
    private var done: ((Signed) -> Void)?

    /// One check of a site at a time: a refresh in progress (or another check) finishes first. With
    /// `returning`, a "no" is asked once more after the login page has loaded, as Sign In would load it:
    /// the site may start a lapsed session again by itself, from an identity provider's or a refresh token.
    static func run(_ site: Site, returning: Bool = false, done: @escaping (Signed) -> Void) {
        siteTurns.run(site.name, timeout: 150) { turn in
            let settle = { (result: Signed) in
                let finish = { turn.release(); done(result) }
                guard fault("slow-check") else { return finish() }
                DispatchQueue.main.asyncAfter(deadline: .now() + faultSeconds("slow-check"), execute: finish)  // a slow site's answer
            }
            runNow(site) { result in
                // A site with no check was just asked through its login page.
                guard returning, result == .no, site.checkable, lastReason[site.name] != "interaction_required",
                      let login = URL(string: site.login) else { return settle(result) }
                Refresh.run(login, site: site) { runNow(site, done: settle) }
            }
        }
    }

    /// The check itself, for a caller already holding the site's lock.
    static func runNow(_ site: Site, done: @escaping (Signed) -> Void) {
        let done = { (result: Signed) in
            if result != .unknown { why[site.name] = nil }
            if result == .yes { lastReason[site.name] = nil }
            done(result)
        }
        if site.probeScript != nil {
            return Arrival.run(site) { result, reason in
                if result == .unknown { why[site.name] = reason }
                done(result)
            }
        }
        guard let url = site.probeURL else {
            guard let name = site.cookie else {
                return Arrival.run(site) { result, reason in
                    if result == .unknown { why[site.name] = reason }
                    done(result)
                }
            }
            return withCookiesLoaded {
                store.httpCookieStore.getAllCookies { cookies in
                    done(cookies.contains { $0.name == name && $0.within(site.domain) } ? .yes : .no)
                }
            }
        }
        guard let name = site.cookie else {
            running.insert(Check(url, site.name, done))
            return
        }
        withCookiesLoaded {
            store.httpCookieStore.getAllCookies { cookies in
                guard cookies.contains(where: { $0.name == name && $0.within(site.domain) }) else { return done(.no) }
                running.insert(Check(url, site.name, done))
            }
        }
    }

    enum Visit { case answered, sentToSignIn, unsettled, offline }

    /// A request for one of the site's pages, cancelled once the site answers, and what that answer says of the session.
    static func visit(_ site: Site, _ url: URL, done: @escaping (Visit) -> Void) {
        let key = url.absoluteString
        running.insert(Check(url, nil) { _ in
            let end = landed.removeValue(forKey: key)
            if offline.remove(key) != nil { return done(.offline) }
            guard heard.remove(key) != nil else { return done(.unsettled) }
            done(end.map { $0.path != url.path && Landing.isSignIn($0, site) } == true ? .sentToSignIn : .answered)
        })
    }

    static let offlineCodes: Set<Int> = [NSURLErrorNotConnectedToInternet, NSURLErrorNetworkConnectionLost, NSURLErrorCannotConnectToHost,
                                         NSURLErrorCannotFindHost, NSURLErrorDNSLookupFailed]

    private init(_ url: URL, _ site: String?, _ done: @escaping (Signed) -> Void) {
        target = url
        self.site = site
        self.done = done
        super.init()
        web.navigationDelegate = self
        web.load(URLRequest(url: url))
        DispatchQueue.main.asyncAfter(deadline: .now() + 20) { [weak self] in self?.finish(.unknown, "no answer in 20 seconds") }
    }

    private func finish(_ result: Signed, _ reason: String? = nil) {
        guard let done else { return }
        self.done = nil
        if let site, result == .unknown { Check.why[site] = reason }
        web.stopLoading()
        // Released on the next turn: freeing a web view inside its own policy callback crashes WebKit.
        DispatchQueue.main.async { Check.running.remove(self) }
        done(result)
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationResponse: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        let status = (navigationResponse.response as? HTTPURLResponse)?.statusCode ?? 0
        let finalURL = navigationResponse.response.url
        decisionHandler(.cancel)
        // Only treat non-5xx/non-429 responses as reachable auth contact.
        let transient = status == 429 || (500..<600).contains(status)
        if !transient { Check.heard.insert(site ?? target.absoluteString) }
        if site == nil { Check.landed[target.absoluteString] = finalURL }
        // Redirected (to a login page, say) or refused means signed out, whatever that page answered;
        // any other answer (a 503, a 429, a bot check) can't tell.
        let redirected = finalURL?.path != target.path
        let reason: String?
        if let finalURL, redirected {
            if let siteName = site, let host = finalURL.host, host != target.host {
                if let matched = knownSites().first(where: { $0.name == siteName }) {
                    Sessions.recordIdpDomain(matched, host: host)
                }
            }
            if Landing.needsPerson(finalURL) { reason = "interaction_required" }
            else { reason = "redirected_to_login" }
        } else if status == 401 { reason = "unauthorized" }
        else if status == 403 { reason = "forbidden_or_waf" }
        else if status == 429 { reason = "rate_limited" }
        else if (500..<600).contains(status) { reason = "server_error" }
        else if (200..<300).contains(status) { reason = nil }
        else { reason = "http_\(status)" }
        if let site { Check.lastReason[site] = reason }
        finish(redirected || [401, 403].contains(status) ? .no : (200..<300).contains(status) ? .yes : .unknown, "HTTP \(status)")
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        if let site { Check.lastReason[site] = "unreachable" }
        if Check.offlineCodes.contains((error as NSError).code) { Check.offline.insert(site ?? target.absoluteString) }
        finish(.unknown, error.localizedDescription)
    }
}

/// How a site's page looks to someone who may already be signed in: a site takes a signed-in
/// person off its login page into itself, or offers them a way to sign out, and keeps anyone else
/// at a sign-in step.
enum Landing {
    private static let steps = #/log-?[io]n|sign-?in|sign_in|sso|saml|oauth|openid|auth|session|password|verif|mfa|2fa|two-?factor|otp|challenge|checkpoint|consent|captcha/#.ignoresCase()
    private static let signIn = #/(^|[/_.-])(log|sign)[-_]?(in|on)([/_.-]|$)/#.ignoresCase()
    // Whole words of the path only: every OAuth redirect's query carries a code_challenge.
    private static let personSteps = #/(^|[/_.-])(mfa|2fa|two-?factor|otp|verify|verification|challenge|checkpoint)([/_.-]|$)/#.ignoresCase()

    /// A page that waits for the person (a second factor, a human check), which no revisit gets past.
    static func needsPerson(_ url: URL) -> Bool {
        url.path.firstMatch(of: personSteps) != nil || url.absoluteString.contains("interaction_required")
    }

    /// A page named as a sign-in page, or the site's saved login page unless that is a page of the app itself.
    static func isSignIn(_ url: URL, _ site: Site) -> Bool {
        url.path.firstMatch(of: signIn) != nil || url.path == URL(string: site.login)?.path && url.path.firstMatch(of: steps) != nil
    }

    /// Whether a redirect ended on a sign-in step, for a page that shows one field, for an email or username:
    /// a part of its title is "Sign in", "Log in to X" or "Log in or sign up", or its path ends in a sign-in step.
    static func asksForUser(_ url: URL?, title: String?, from requested: URL?) -> Bool {
        func page(_ url: URL) -> [String?] { [url.host?.lowercased(), url.path.isEmpty ? "/" : url.path] }
        guard let url, let title, let requested, page(url) != page(requested),
              ![url.path, title].contains(where: { $0.firstMatch(of: elsewhere) != nil }) else { return false }
        return title.split(separator: #/\s+[-|·–—]\s+|:\s/#).contains { $0.wholeMatch(of: signInTitle) != nil }
            || url.path.firstMatch(of: signInPath) != nil
    }
    private static let elsewhere = #/\b(forgot|reset|recover|comment|guest)|(log|sign)[-_ ]?out/#.ignoresCase()
    private static let signInTitle = #/\s*(log|sign)[- ]?(in( (to|or) .+)?|on)\s*/#.ignoresCase()
    private static let signInPath = #/(^|/)(log|sign)[-_]?(in|on)(\.[a-z]+)?(/[^/]+)?/?$/#.ignoresCase()

    enum Look {
        case signedIn, signedOut
        case stayed  // still at the saved address, which is a page inside the app, with nothing on it asking anyone to sign in
    }

    // Run every quarter second in the same page, so nothing it declares may outlive the call.
    private static let script = #"""
        (() => {
          const shown = e => e.getClientRects().length > 0;
          const path = u => { try { return new URL(u, location.href).pathname } catch { return '' } };
          const exit = /(^|[/_.-])(log|sign)[-_]?(out|off)\b/i;
          return [location.href, document.readyState == 'complete',
            [...document.querySelectorAll('input[type=password]')].some(shown),
            [...document.querySelectorAll('a[href], form[action]')].some(e => shown(e) && exit.test(path(e.getAttribute('href') ?? e.getAttribute('action'))))
              || [...document.querySelectorAll('a, button, input[type=submit], [role=button], [role=menuitem]')]
                   .some(e => shown(e) && /^(log|sign) ?-?(out|off)$/i.test((e.innerText || e.value || '').trim())),
            !(document.body?.innerText || '').trim() || /^(log|sign)[ -]?(in|on)\b/i.test(document.title.trim())
              || [...document.querySelectorAll('input[type=email], input[autocomplete~=username], input[name=user], input[name=username], input[name=email], input[name=login]')].some(shown)
              || [...document.querySelectorAll('a, button, input[type=submit], [role=button]')]
                   .some(e => shown(e) && /^(log|sign)[ -]?(in|on)( (to|with) .*)?$/i.test((e.innerText || e.value || '').trim()))];
        })()
        """#

    /// .signedIn on one of the site's own pages that asks for no password and either offers to sign out
    /// (a site may keep someone signed in on its login page, as WRDS does) or has moved off the login
    /// page to one that isn't a sign-in step; .stayed when the saved address is itself inside the app (a mail
    /// app's inbox) and still shows it; .signedOut on anything else; nil while the page is still loading.
    static func look(_ web: WKWebView, _ site: Site, done: @escaping (Look?) -> Void) {
        web.evaluateJavaScript(script, in: nil, in: .defaultClient) { result in
            guard case .success(let value) = result, let parts = value as? [Any], parts.count == 5, parts[1] as? Bool == true,
                  let url = (parts[0] as? String).flatMap(URL.init(string:)) else { return done(nil) }
            let login = URL(string: site.login)?.path ?? ""
            let moved = url.path.trimmingCharacters(in: ["/"]) != login.trimmingCharacters(in: ["/"])
            let inside = parts[3] as? Bool == true || moved && url.path.firstMatch(of: steps) == nil
            guard parts[2] as? Bool != true, site.owns(url) else { return done(.signedOut) }
            if inside { return done(.signedIn) }
            // A site's root greets anyone, so staying there says nothing.
            let deep = !url.path.trimmingCharacters(in: ["/"]).isEmpty && url.path.firstMatch(of: steps) == nil
            done(!moved && deep && parts[4] as? Bool == false ? .stayed : .signedOut)
        }
    }
}

/// Requests in a sign-in page, including fetch bodies that may carry the renewed session.
final class Requests: NSObject, WKScriptMessageHandler {
    static let script = #"""
    (() => {
      const handler = window.webkit?.messageHandlers?.umbraRequests;
      if (!handler || location.protocol === 'about:') return;
      const post = kind => handler.postMessage(kind);
      const frame = Math.random().toString(36).slice(2);
      let count = 0;
      post('doc');
      const fetch0 = window.fetch;
      if (fetch0) window.fetch = function (...args) {
        const id = frame + count++;
        post('start ' + id);
        return fetch0.apply(this, args).then(response => {
          const end = () => post('end ' + id);
          try {
            const body = response.clone().body;
            if (body) body.pipeTo(new WritableStream()).then(end, end);
            else end();
          } catch { end(); }
          return response;
        }, error => { post('end ' + id); throw error; });
      };
      const send0 = XMLHttpRequest.prototype.send;
      XMLHttpRequest.prototype.send = function (...args) {
        const id = frame + count++;
        post('start ' + id);
        const end = () => post('end ' + id);
        this.addEventListener('loadend', end, {once: true});
        try { return send0.apply(this, args); }
        catch (error) { this.removeEventListener('loadend', end); end(); throw error; }
      };
    })();
    """#

    private var started: [String: Date] = [:]
    var inflight: Int { started.count }

    /// Requests that may still be renewing the session: under way for less than 20 seconds (a feed or a
    /// long poll never ends) and, once the page has had 30 seconds, begun within them (a poller always has one more).
    func renewing(since began: Date) -> Bool {
        let now = wallClock.now
        return started.values.contains { now.timeIntervalSince($0) < 20 && $0.timeIntervalSince(began) < 30 }
    }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let words = (message.body as? String)?.split(separator: " ").map(String.init) else { return }
        switch words.first {
        case "start" where words.count == 2: started[words[1]] = wallClock.now
        case "end" where words.count == 2: started[words[1]] = nil
        case "doc" where message.frameInfo.isMainFrame: started = [:]
        default: break
        }
    }
}

/// Whether a site with no cookie or probe is signed in, asked as a person would: its login page,
/// loaded where nobody sees it, watched until it lets the person in (a second) or stays at a
/// sign-in step (two and a half), and until the page's own requests are done. A site's app may
/// renew its session as it starts (Wealthsimple spends a single-use refresh token): closing the
/// page mid-request loses the renewal, and answering then misses the app hearing the session is over.
final class Arrival: NSObject, WKNavigationDelegate {
    private static var running: Set<Arrival> = []
    private let web = WKWebView(frame: NSRect(x: 0, y: 0, width: 1280, height: 900), configuration: configuration())
    private let requests = Requests()
    private let site: Site
    private var done: ((Signed, String?) -> Void)?
    private var seen: (look: Landing.Look, times: Int)?
    private var answer: (result: Signed, reason: String?)?
    private var quiet = 0  // looks in a row with none of the page's requests under way
    private var page = 0   // navigations begun so far
    private var timer: Timer?
    private var probing = false
    private var loaded = false

    static func run(_ site: Site, done: @escaping (Signed, String?) -> Void) {
        guard let url = site.probeScript == nil ? URL(string: site.login) : site.probeURL ?? URL(string: site.login) else {
            return done(.unknown, "its login page isn't a link")
        }
        running.insert(Arrival(site, url, done))
    }

    private init(_ site: Site, _ url: URL, _ done: @escaping (Signed, String?) -> Void) {
        self.site = site
        self.done = done
        super.init()
        let controller = web.configuration.userContentController
        controller.addUserScript(WKUserScript(source: Requests.script, injectionTime: .atDocumentStart, forMainFrameOnly: false))
        controller.add(requests, contentWorld: .page, name: "umbraRequests")
        web.navigationDelegate = self
        web.load(URLRequest(url: url))
        timer = Timer.scheduledTimer(withTimeInterval: 0.25, repeats: true) { [weak self] _ in self?.watch() }
        let timeout = site.probeScript == nil ? 15 : 30
        DispatchQueue.main.asyncAfter(deadline: .now() + .seconds(timeout)) { [weak self] in
            guard let self else { return }
            // A page whose requests never stop still gives the answer it settled on.
            let (result, reason) = self.answer ?? (.unknown, "no answer in \(timeout) seconds")
            self.finish(result, reason)
        }
    }

    private func watch() {
        guard loaded else { return }
        quiet = requests.inflight == 0 ? quiet + 1 : 0
        if let answer, quiet >= 2 { return finish(answer.result, answer.reason) }
        let page = self.page
        if let script = site.probeScript {
            guard !probing else { return }
            probing = true
            return web.evaluateJavaScript("document.readyState === 'complete'", in: nil, in: .defaultClient) { [weak self] result in
                guard let self, self.done != nil, self.page == page else { return }
                guard case .success(let ready) = result, ready as? Bool == true else {
                    self.probing = false
                    return
                }
                self.web.callAsyncJavaScript(script, arguments: [:], in: nil, in: .page) { [weak self] result in
                    guard let self, self.done != nil, self.page == page else { return }
                    guard case .success(let value) = result, let signedIn = value as? NSNumber,
                          CFGetTypeID(signedIn) == CFBooleanGetTypeID() else {
                        // A page on its way out (a site leaving for its sign-out page) takes the script
                        // with it: ask the page it goes to.
                        if !self.loaded { return self.probing = false }
                        return self.answer = (.unknown, "the signed-in script failed or didn't return a boolean")
                    }
                    self.answer = (signedIn.boolValue ? .yes : .no, nil)
                }
            }
        }
        Landing.look(web, site) { [weak self] look in
            guard let self, self.done != nil, self.page == page, self.loaded else { return }
            guard let look else {
                self.seen = nil
                self.answer = nil
                return
            }
            let times = self.seen?.look == look ? self.seen!.times + 1 : 1
            self.seen = (look, times)
            self.answer = times >= (look == .signedIn ? 4 : 10) ? (look == .signedOut ? .no : .yes, nil) : nil
        }
    }

    private func failed(_ error: Error) {
        let code = (error as NSError).code
        guard code != NSURLErrorCancelled else { return }
        if Check.offlineCodes.contains(code) { Check.offline.insert(site.name) }
        finish(.unknown, "the page failed to load")
    }

    private func finish(_ result: Signed, _ reason: String? = nil) {
        guard let done else { return }
        self.done = nil
        timer?.invalidate()
        if result == .yes { Check.lastReason[site.name] = nil }
        else if let reason {
            if reason.contains("no answer in") { Check.lastReason[site.name] = "probe_timeout" }
            else if reason.contains("signed-in script failed") { Check.lastReason[site.name] = "probe_script_error" }
            else if reason.contains("failed to load") { Check.lastReason[site.name] = "page_load_failed" }
            else if reason.contains("isn't a link") { Check.lastReason[site.name] = "invalid_login_url" }
            else { Check.lastReason[site.name] = "probe_unknown" }
        } else if result == .no {
            let mfa = web.url.map(Landing.needsPerson) == true
            Check.lastReason[site.name] = mfa ? "interaction_required" : "signed_out_page"
        }
        web.stopLoading()
        DispatchQueue.main.async { Arrival.running.remove(self) }  // not inside a WebKit callback
        done(result, reason)
    }

    func webView(_ webView: WKWebView, didReceiveServerRedirectForProvisionalNavigation navigation: WKNavigation!) {
        if let host = webView.url?.host, !site.owns(webView.url) { Sessions.recordIdpDomain(site, host: host) }
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        failed(error)
    }

    /// Invalidate the departing page's answer before the next page starts responding.
    func webView(_ webView: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
        loaded = false
        page += 1
        probing = false
        answer = nil
        seen = nil
        quiet = 0
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        loaded = true
        if let host = webView.url?.host, !site.owns(webView.url) { Sessions.recordIdpDomain(site, host: host) }
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        failed(error)
    }
}

final class SignInWindow: NSObject, NSWindowDelegate, WKNavigationDelegate, WKUIDelegate, WKHTTPCookieStoreObserver {
    static var shown: SignInWindow?
    private static var left: Set<String> = []  // sites the person signed out of: a check never signs them in again
    static var landed: [String: URL] = [:]  // where Done left each page: --save checks it after the page closes
    /// Whether a handoff window is up; set by the daemon, which owns the tabs.
    static var handingOff: () -> Bool = { false }
    /// Whether a live agent tab on `site` is currently busy; set by the daemon.
    static var tabBusy: (Site) -> Bool = { _ in false }

    private struct Waiter {
        let id = UUID()
        let names: [String]
        let reply: Reply
    }

    private let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 640, height: 400),
                                  styleMask: [.titled, .closable, .miniaturizable, .fullSizeContentView], backing: .buffered, defer: false)
    private var sites: [Site] = []
    private var savedFiles: [String: URL] = [:]  // one-off URLs have no entry here
    private var states: [String: Signed] = [:]
    private var pending: [String] = []         // named sites still to sign in, in order
    private var waiters: [Waiter] = []
    private var pinned = false                 // opened by the person: stays until they close it
    private var page: WKWebView?
    private var browser: BrowserView?
    private var popups: [(web: WKWebView, window: NSWindow, browser: BrowserView)] = []
    private var current: Site?
    private var poll: Timer?                   // re-checks a cookie site while its login page is up
    private var file = sitesFile               // the sites file of the latest request: added accounts go there
    private var stale: String?                 // the cookie site's cookie value when its login page opened
    private var finished: Set<String> = []     // sites whose page ended with Done (or the window closing)
    private var navigated = false              // a page loaded after the baseline: a sign-in, not just the login page
    private var learning: Set<String> = []     // added accounts whose sign-in cookie isn't known yet
    private var passed: Set<String> = []       // sites whose sign-in stopped an agent that the person said Not Now to
    private var habitsMark: Date?              // the usage log as Home last read it
    private var shownWall: String?             // the site Home's sign-in banner is for
    private var arrived = 0                    // looks in a row at a page a site with no check moved on to
    private var verifying = false
    private var verifiedAt = Date.distantPast
    private var refreshed = Date.distantPast
    private var baseline: Set<String>?         // their domain's cookie names once the login page loaded
    private var rows: [String: (mark: NSTextField, label: NSTextField, detail: NSView, why: NSTextField, column: NSView, button: Pill, kept: Bool)] = [:]
    private var summary: NSTextField?
    static weak var engine: Engine?            // the daemon's, for Home, Now and Activity
    private var section = Section.home
    private var tick: Timer?
    private var activityMark = ""              // what the Activity page last showed
    private weak var activityAccounts: NSButton?
    private weak var accountControl: NSButton?
    private var nowHolder: NSStackView?
    private var sidebar: Sidebar?
    private var hero: (title: NSTextField, line: NSTextField)?
    private var column: NSStackView?
    private var seenRows: Set<String>?  // the accounts the list has shown, so a new one arrives dot by dot
    private var counted = (tabs: -1, signed: -1)  // what Home's line last said, so a change counts to the new value
    /// The welcome's field, behind every list page: one instance, so its motion carries across rebuilds.
    let field: Flow = {
        let flow = Flow()
        flow.idleRate = 12
        return flow
    }()

    /// Where each page keeps the eclipse: large beside Home's words, small in the corner of the others'
    /// headers, where their cards don't cover it. The quiet sits under each page's words. Heights are in
    /// points from the top, since the headers are, so a taller window (full screen) keeps the same picture.
    private func place(_ section: Section) -> (center: CGPoint, size: CGFloat, calm: CGPoint, hush: CGFloat) {
        let h = max(window.frame.height, 1)  // the field runs under the title bar too
        if page != nil { return (CGPoint(x: 1.08, y: -0.08), 0.06, CGPoint(x: 1.1, y: 0), 0.6) }  // a site's page: the eclipse steps off, the field frames the pane
        return section == .home ? (CGPoint(x: 0.75, y: 128 / h), 76 / h, CGPoint(x: 0.7, y: 150 / h), 0.88)
                                : (CGPoint(x: 0.9, y: (titlebar + 30) / h), 24 / h, CGPoint(x: 0.8, y: (titlebar + 40) / h), 0.88)
    }

    func windowDidResize(_ notification: Notification) {
        guard notification.object as? NSWindow === window, field.superview === window.contentView, field.superview != nil else { return }
        (field.center, field.size, field.calm, field.hush) = place(section)
        field.needsDisplay = true
    }

    // MARK: Requests

    /// With no names, shows every site for the person, who closes the window when done. With names,
    /// signs in to each one still signed out and answers once all are; the window closes then
    /// unless the person had it open. Signed-in sites are never shown, and alone open nothing.
    static func request(_ chosen: [Site], names: [String] = [], save: String? = nil, file: URL = sitesFile,
                        opensApp: Bool = false, timeout: Double, active: @escaping () -> Bool = { true },
                        onWaiter: ((UUID) -> Void)? = nil, reply: @escaping Reply) {
        var chosen = chosen
        let welcome = opensApp && names.isEmpty && save == nil && shown == nil && !handingOff() ? Welcome.kind() : nil
        let source = file.resolvingSymlinksInPath()
        var sources: [URL?] = names.isEmpty ? chosen.map { _ in source } : names.map { loginURL($0) == nil ? source : nil }
        if let save {  // a new account: remembered now, its cookie learned as the person signs in
            guard chosen.count == 1, !chosen[0].checkable else { return reply(.failure(UmbraError(64, "--save takes one login URL"))) }
            switch account(link: chosen[0].login, name: save, site: chosen[0].domain, file: file) {
            case .failure(let error): return reply(.failure(error))
            case .success(let site):
                if let error = shown?.rowConflict(site, from: source) { return reply(.failure(error)) }
                do { try saveSite(site, to: file) } catch { return reply(.failure(error as? UmbraError ?? UmbraError(1, "could not save \(file.path): \(error)"))) }
                chosen = [site]
                sources = [source]
            }
        }
        (shown ?? SignInWindow()).file = file  // the caller's: new accounts go there
        if names.isEmpty {
            let sign = shown ?? SignInWindow()
            sign.add(chosen, sources: sources)
            sign.refresh()
            sign.pinned = true
            var result = ["text": "Umbra's sign-in window is open"]
            if let welcome {
                Welcome.show(welcome, in: sign.centered()) { [weak sign] in
                    sign.map { Welcome.Handoff(window: $0.present(under: true), field: $0.field, reveal: $0.reveal) }
                }
                result["welcome"] = welcome.rawValue
            } else if !opensApp || !Welcome.isShowing {
                sign.present()
            }
            return reply(.success(result))
        }
        let requested = Array(zip(chosen, sources))
        var byName: [String: (Site, URL?)] = [:]
        for (site, source) in requested {
            if let (first, firstSource) = byName[site.name], !first.matches(site) || firstSource != source {
                return reply(.failure(UmbraError(64, "More than one requested account is named \(site.name)")))
            }
            byName[site.name] = (site, source)
        }
        let group = DispatchGroup()
        var found: [String: Signed] = [:]
        for (site, source) in requested {
            // An account being added opens its login page: its sign-in is what Umbra learns from.
            if save != nil || (shown?.matchesRow(site, from: source) == true && shown?.learning.contains(site.name) == true) {
                found[site.name] = .no
                continue
            }
            group.enter()
            Check.run(site) { found[site.name] = $0; group.leave() }
        }
        group.notify(queue: .main) {
            guard active() else { return }
            let saved = requested.compactMap { $1 == nil ? nil : $0 }
            if !saved.isEmpty {
                let listed = (try? readSites(file)) ?? []
                if let missing = saved.first(where: { site in !listed.contains(where: site.matches) }) {
                    return reply(.failure(UmbraError(3, "\(missing.name) is no longer saved in \(file.path)")))
                }
            }
            let visible = Set(requested.compactMap { site, source in shown?.matchesRow(site, from: source) == true ? site.name : nil })
            if chosen.allSatisfy({ found[$0.name] == .yes }) {
                shown?.update(found.filter { visible.contains($0.key) })
                return reply(.success(answer(chosen, found)))
            }
            // Can't tell (the site answered 503, or didn't answer): opening its page could show a site
            // that is signed in after all, so nothing opens.
            let unclear = chosen.filter { $0.checkable && found[$0.name] == .unknown }
            if !unclear.isEmpty {
                shown?.update(found.filter { visible.contains($0.key) })
                return reply(.failure(UmbraError(4, "couldn't tell whether \(unclear.map(\.name).joined(separator: ", ")) is signed in: "
                                                 + "the site didn't answer as expected, so nothing was opened. Try again shortly.")))
            }
            let sign = shown ?? SignInWindow()
            for (site, source) in requested {
                if let error = sign.rowConflict(site, from: source) { return reply(.failure(error)) }
            }
            if save != nil { sign.learning.insert(chosen[0].name) }
            sign.add(chosen, sources: sources, known: found)
            sign.update(found)
            let waiter = Waiter(names: chosen.map(\.name), reply: reply)
            sign.waiters.append(waiter)
            sign.pending += chosen.map(\.name).filter { found[$0] != .yes && !sign.pending.contains($0) }
            onWaiter?(waiter.id)
            guard sign.waiters.contains(where: { $0.id == waiter.id }) else { return }
            DispatchQueue.main.asyncAfter(deadline: .now() + timeout) { [weak sign] in sign?.expire(waiter.id, after: timeout) }
            if sign.page == nil { sign.advance() }
            sign.present()
        }
    }

    private static func answer(_ chosen: [Site], _ states: [String: Signed]) -> [String: Any] {
        let list = chosen.map { site -> [String: Any] in ["site": site.name, "signedIn": states[site.name] == .yes] }
        let text = chosen.map { site in
            "\(site.name): " + (states[site.name] == .yes ? "signed in" : site.checkable ? "not signed in" : "done (no check for a URL)")
        }
        return ["sites": list, "text": text.joined(separator: "\n")]
    }

    private override init() {
        super.init()
        SignInWindow.shown = self
        window.isReleasedWhenClosed = false
        window.delegate = self
        window.title = "Umbra"
        window.titlebarAppearsTransparent = true
        window.titleVisibility = .hidden
        window.isMovableByWindowBackground = true
        window.center()
        store.httpCookieStore.add(self)
    }

    private func add(_ chosen: [Site], sources: [URL?], known: [String: Signed] = [:]) {
        for (site, source) in zip(chosen, sources) where !sites.contains(where: { $0.name == site.name }) {
            sites.append(site)
            savedFiles[site.name] = source
            states[site.name] = known[site.name] ?? .checking
            if known[site.name] == nil { check(site) }
        }
        if page == nil { showList() }
    }

    private func matchesRow(_ site: Site, from file: URL?) -> Bool {
        savedFiles[site.name] == file && sites.contains(where: site.matches)
    }

    private func rowConflict(_ site: Site, from file: URL?) -> UmbraError? {
        guard states[site.name] != nil, !matchesRow(site, from: file) else { return nil }
        return UmbraError(1, "A different account named \(site.name) is already open. Close the Accounts window and try again.")
    }

    /// Checks every listed site again: a window left open, or opened again, shows what is true now.
    func refresh() {
        refreshed = Date()
        for site in sites where states[site.name] != .checking && site.name != current?.name { check(site) }
    }

    private func check(_ site: Site) {
        states[site.name] = .checking
        paint(site)
        let returning = !SignInWindow.left.contains(site.name) && Sessions.load()[site.name]?.lastYes != nil
        Check.run(site, returning: returning) { state in
            if self.sites.contains(where: site.matches) { self.update([site.name: state]) }
        }
    }

    func windowDidBecomeKey(_ notification: Notification) {
        if page == nil, Date().timeIntervalSince(refreshed) > 30 { refresh() }
    }

    func close() {
        Welcome.close()
        window.close()
    }

    private func update(_ found: [String: Signed]) {
        for (name, state) in found where states[name] != nil {
            states[name] = state
            if state == .yes { SignInWindow.left.remove(name) }
        }
        for site in sites { paint(site) }
    }

    // MARK: Signing in

    private func advance() {
        pending.removeAll { states[$0] == .yes }
        if let name = pending.first, let site = sites.first(where: { $0.name == name }) { return begin(site) }
        if !pinned && waiters.isEmpty { return window.close() }
        showList()
    }

    private func begin(_ site: Site) {
        closePage()
        guard let url = URL(string: site.login) else { return }
        current = site
        let web = WKWebView(frame: .zero, configuration: configuration())
        web.navigationDelegate = self
        web.uiDelegate = self
        page = web
        baseline = nil
        navigated = false
        stale = nil
        finished.remove(site.name)
        verifying = false
        verifiedAt = .distantPast
        showPage(site, web)
        // A session cookie still here may belong to a session the site ended, or the check may just
        // have failed: it stays, and only a new value counts as a sign-in.
        if site.probeScript != nil {
            web.load(URLRequest(url: url))
            poll = Timer.scheduledTimer(withTimeInterval: 0.5, repeats: true) { [weak self] _ in self?.cookiesChanged() }
            return
        }
        guard let name = site.cookie else {
            web.load(URLRequest(url: url))
            // No cookie or probe: the page says when the site has let the person in. An account being
            // added waits for Done instead, which is when its cookie is learned.
            if !site.checkable, !learning.contains(site.name) {
                arrived = 0
                poll = Timer.scheduledTimer(withTimeInterval: 0.25, repeats: true) { [weak self] _ in self?.arriving(site, web) }
            }
            return
        }
        store.httpCookieStore.getAllCookies { cookies in
            guard web === self.page else { return }
            self.stale = cookies.first { $0.name == name && $0.within(site.domain) }?.value
            web.load(URLRequest(url: url))
        }
        // The store's change notices can come late or not at all (seen on macOS 15), and a sign-in
        // by script sets its cookie with no navigation to check: so look twice a second too.
        poll = Timer.scheduledTimer(withTimeInterval: 0.5, repeats: true) { [weak self] _ in self?.cookiesChanged() }
    }

    private func signedIn(_ site: Site) {
        guard current?.name == site.name else { return }
        states[site.name] = .yes
        SignInWindow.left.remove(site.name)
        closePage()
        paint(site)
        // Keep a session-only sign-in, and write it to disk now rather than at exit, before anyone hears of it.
        keepIfSessionOnly(site) {
            persist {
                self.answer(closing: false)
                self.advance()
            }
        }
    }

    /// A site whose sign-in cookie is session-only would be signed out when the daemon next exits:
    /// it gets keepSession, in the file and here.
    private func keepIfSessionOnly(_ site: Site, then done: @escaping () -> Void) {
        guard let name = site.cookie, site.keepSession != true, site.keepSignedIn != true,
              let file = savedFiles[site.name] else { return done() }
        store.httpCookieStore.getAllCookies { cookies in
            if cookies.contains(where: { $0.name == name && $0.within(site.domain) && $0.isSessionOnly }),
               let index = self.savedIndex(of: site, in: file) {
                self.sites[index].keepSession = true
                var kept = self.sites[index]
                kept.keepSignedIn = nil
                try? saveSite(kept, to: file, onlyIfSaved: true)
            }
            done()
        }
    }

    /// Answers each waiter whose sites are all signed in, or settled without a sign-in: closing the
    /// window settles every site; Done settles a URL or an added account.
    private func answer(closing: Bool) {
        let named = Dictionary(sites.map { ($0.name, $0) }, uniquingKeysWith: { first, _ in first })
        waiters.removeAll { waiter in
            let chosen = waiter.names.compactMap { named[$0] }
            // A URL has nothing to check: Done or closing ends it. An added account needs its cookie learned.
            let missing = chosen.filter { states[$0.name] != .yes
                && ($0.checkable || learning.contains($0.name) || !(closing || finished.contains($0.name))) }
            if missing.isEmpty {
                waiter.reply(.success(SignInWindow.answer(chosen, states)))
                return true
            }
            guard closing || missing.allSatisfy({ !$0.checkable && finished.contains($0.name) }) else { return false }
            let unlearned = missing.filter { learning.contains($0.name) }.map(\.name)
            waiter.reply(.failure(UmbraError(3, unlearned.isEmpty
                ? "not signed in to \(missing.map(\.name).joined(separator: ", ")): the window was closed first"
                : "no sign-in cookie appeared for \(unlearned.joined(separator: ", ")), so Umbra can't tell it's signed in; "
                  + "it stays in your sites, and `umbra sign-in \(unlearned[0])` tries again")))
            return true
        }
    }

    static func cancel(_ id: UUID) {
        guard let sign = shown, let index = sign.waiters.firstIndex(where: { $0.id == id }) else { return }
        sign.waiters.remove(at: index)
        sign.prunePending()
    }

    private func expire(_ id: UUID, after timeout: Double) {
        guard let index = waiters.firstIndex(where: { $0.id == id }) else { return }
        let waiter = waiters.remove(at: index)
        let missing = waiter.names.filter { states[$0] != .yes }
        waiter.reply(.failure(UmbraError(2, "no sign-in within \(duration(timeout)): still signed out of \(missing.joined(separator: ", "))")))
        prunePending()
    }

    private func prunePending() {
        pending.removeAll { name in !waiters.contains { $0.names.contains(name) } }  // nobody waits for them now
        guard !pinned else { return }  // the person opened the window: what they see is theirs
        if waiters.isEmpty { return window.close() }
        if let site = current, !pending.contains(site.name) {  // its page served the expired request: move on
            closePage()
            advance()
        }
    }

    private func closePage() {
        poll?.invalidate()
        poll = nil
        for popup in popups {
            popup.web.stopLoading()
            popup.web.navigationDelegate = nil
            popup.web.uiDelegate = nil
            popup.browser.finish()
            popup.window.orderOut(nil)
            popup.window.contentView = nil
        }
        let closed = popups
        popups.removeAll()
        DispatchQueue.main.async { _ = closed }
        browser?.finish()
        browser = nil
        guard let page else { return }
        page.stopLoading()
        page.navigationDelegate = nil
        page.uiDelegate = nil
        page.removeFromSuperview()
        DispatchQueue.main.async { _ = page }  // freed after any WebKit callback under way returns
        self.page = nil
        current = nil
    }

    private func arriving(_ site: Site, _ web: WKWebView) {
        Landing.look(web, site) { look in
            guard web === self.page else { return }
            self.arrived = look == .signedIn ? self.arrived + 1 : 0
            if self.arrived == 4 { self.signedIn(site) }
        }
    }

    func cookiesDidChange(in cookieStore: WKHTTPCookieStore) {
        guard !fault("no-cookie-notices") else { return }  // the store sent none (macOS 15)
        cookiesChanged()
    }

    private func cookiesChanged() {
        guard let site = current, let web = page, web.url != nil else { return }
        if site.probeScript != nil {
            guard site.owns(web.url), !verifying, Date().timeIntervalSince(verifiedAt) >= 5 else { return }
            verifying = true
            verifiedAt = Date()
            return Check.run(site) { result in
                guard web === self.page else { return }
                self.verifying = false
                if result == .yes { self.signedIn(site) }
            }
        }
        guard site.cookie != nil else { return }
        freshSignIn(site) { if $0, web === self.page { self.signedIn(site) } }
    }

    /// For a cookie site: its cookie is set, with a value it didn't have when the login page opened.
    private func freshSignIn(_ site: Site, done: @escaping (Bool) -> Void) {
        let before = stale
        store.httpCookieStore.getAllCookies { cookies in
            let value = cookies.first { $0.name == site.cookie && $0.within(site.domain) }?.value
            done(value != nil && value != before)
        }
    }

    /// Every page the sign-in lands on is checked before it is shown: once the site counts as signed
    /// in, the page is never loaded. A probe asks the site itself, so it waits until the flow is
    /// back on the site's domain (single sign-on pages often live elsewhere).
    func webView(_ webView: WKWebView, decidePolicyFor navigationResponse: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        if navigationResponse.isForMainFrame, webView === page, let site = current,
           let host = navigationResponse.response.url?.host, !site.owns(navigationResponse.response.url) {
            Sessions.recordIdpDomain(site, host: host)
        }
        guard navigationResponse.isForMainFrame, webView === page, let site = current, site.checkable,
              site.cookie != nil || site.owns(navigationResponse.response.url) else { return decisionHandler(.allow) }
        // A script needs the app to finish initializing; a changed cookie alone is not its session.
        if site.probeScript != nil { return decisionHandler(.allow) }
        let decide = { (signed: Bool) in
            guard webView === self.page, signed else { return decisionHandler(webView === self.page ? .allow : .cancel) }
            decisionHandler(.cancel)
            self.signedIn(site)
        }
        if site.cookie != nil { return freshSignIn(site, done: decide) }
        Check.run(site) { decide($0 == .yes) }
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        guard webView === page, let site = current, learning.contains(site.name) else { return }
        if baseline != nil { return navigated = true }  // past the login page: a sign-in may have happened
        store.httpCookieStore.getAllCookies { cookies in
            if webView === self.page, self.baseline == nil { self.baseline = Set(cookies.filter { $0.within(site.domain) }.map(\.name)) }
        }
    }

    /// When an added account's sign-in ends with Done, keeps the cookie it set, so from now on Umbra
    /// can tell whether it is signed in. Closing the window instead learns nothing: a login page can
    /// set session-like cookies of its own, even across a redirect, while nobody signs in.
    private func learn(_ site: Site?, then done: @escaping () -> Void) {
        // Only a cookie that came with a page after the login page.
        guard let site, learning.contains(site.name), let file = savedFiles[site.name], let baseline, navigated else { return done() }
        store.httpCookieStore.getAllCookies { cookies in
            if let name = learnedCookie(cookies, site, since: baseline), let index = self.savedIndex(of: site, in: file) {
                self.sites[index].cookie = name
                // A session-only cookie dies with the daemon: keep it, or the sign-in is gone by tomorrow.
                if cookies.contains(where: { $0.name == name && $0.within(site.domain) && $0.isSessionOnly }) { self.sites[index].keepSession = true }
                self.learning.remove(site.name)
                self.states[site.name] = .yes
                var learned = self.sites[index]
                learned.keepSignedIn = nil  // the file's own, which the checkbox or command line may have set since
                try? saveSite(learned, to: file, onlyIfSaved: true)
                self.paint(self.sites[index])
                persist {}
            }
            done()
        }
    }

    private func savedIndex(of site: Site, in file: URL) -> Int? {
        guard savedFiles[site.name] == file, ((try? readSites(file)) ?? []).contains(where: site.matches) else { return nil }
        return sites.firstIndex(where: site.matches)
    }

    /// Keep the provided configuration and opener: OAuth popups use window.opener/postMessage.
    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        let web = WKWebView(frame: NSRect(x: 0, y: 0, width: 720, height: 640), configuration: configuration)
        let popup = NSWindow(contentRect: web.frame, styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        popup.isReleasedWhenClosed = false
        popup.title = "Sign in to \(current?.name ?? "account")"
        popup.delegate = self
        web.uiDelegate = self
        web.navigationDelegate = self
        let browser = BrowserView(web)
        popups.append((web, popup, browser))
        browser.present(in: popup)
        popup.center()
        if unseen {
            popup.alphaValue = 0
            popup.ignoresMouseEvents = true
            popup.collectionBehavior = [.canJoinAllSpaces]
            popup.orderFrontRegardless()
        } else {
            popup.makeKeyAndOrderFront(nil)
            popup.makeFirstResponder(web)
        }
        return web
    }

    func webViewDidClose(_ webView: WKWebView) {
        popups.first { $0.web === webView }?.window.close()
    }

    private func visibleBrowser(_ webView: WKWebView) -> BrowserView? {
        guard !unseen else { return nil }
        return webView === page ? browser : popups.first { $0.web === webView }?.browser
    }

    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        guard let browser = visibleBrowser(webView) else { return completionHandler() }
        browser.dialog("alert", message: message) { _, _ in completionHandler() }
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        guard let browser = visibleBrowser(webView) else { return completionHandler(false) }
        browser.dialog("confirm", message: message) { accept, _ in completionHandler(accept) }
    }

    func webView(_ webView: WKWebView, runJavaScriptTextInputPanelWithPrompt prompt: String, defaultText: String?,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (String?) -> Void) {
        guard let browser = visibleBrowser(webView) else { return completionHandler(nil) }
        browser.dialog("prompt", message: prompt, text: defaultText) { accept, text in completionHandler(accept ? text : nil) }
    }

    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        guard let browser = visibleBrowser(webView) else { return completionHandler(nil) }
        browser.chooseFiles(parameters, done: completionHandler)
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        if webView === page { browser?.failed(error) }
        else { popups.first { $0.web === webView }?.browser.failed(error) }
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        self.webView(webView, didFailProvisionalNavigation: navigation, withError: error)
    }

    // MARK: Window

    /// The window's frame once centered on the screen: where the welcome plays, so it becomes this window in place.
    func centered() -> NSRect {
        window.center()
        return window.frame
    }

    /// The welcome's last beat: the page comes in over the field it just became, a part at a time.
    func reveal() {
        let lights = [NSWindow.ButtonType.closeButton, .miniaturizeButton, .zoomButton].compactMap { window.standardWindowButton($0) }
        let page: [NSView] = column?.arrangedSubviews ?? []
        let chrome: [NSView] = (sidebar.map { [$0] } ?? []) + lights
        let groups: [[NSView]] = page.prefix(1).map { [$0] } + [chrome] + page.dropFirst().map { [$0] }
        rise(groups, step: 0.09, over: 0.6)
    }

    /// Each group fades in rising a few points, the next one `step` later; the field behind never moves,
    /// so a new page reads as the same place, not a new window.
    private func rise(_ groups: [[NSView]], step: Double, over duration: Double) {
        guard !NSWorkspace.shared.accessibilityDisplayShouldReduceMotion else { return }
        groups.joined().forEach { $0.alphaValue = 0 }
        for (i, group) in groups.enumerated() {
            DispatchQueue.main.asyncAfter(deadline: .now() + step * Double(i)) {
                for view in group {
                    view.wantsLayer = true
                    let rise = CABasicAnimation(keyPath: "transform.translation.y")
                    rise.fromValue = view.superview?.isFlipped == true ? 10 : -10
                    rise.toValue = 0
                    rise.duration = duration + 0.1
                    rise.timingFunction = CAMediaTimingFunction(controlPoints: 0.2, 0, 0, 1)
                    view.layer?.add(rise, forKey: "rise")
                }
                NSAnimationContext.runAnimationGroup { context in
                    context.duration = duration
                    context.timingFunction = CAMediaTimingFunction(controlPoints: 0.2, 0, 0, 1)
                    group.forEach { $0.animator().alphaValue = 1 }
                }
            }
        }
    }

    /// `under` the welcome: it is dissolving into this window, which comes up transparent for it.
    @discardableResult
    func present(under welcome: Bool = false) -> NSWindow {
        if !welcome { Welcome.close() }
        // Someone opening the window sees an answer at most an hour old, not the daemon's daily one.
        Updates.checkIfDue(every: 3600) { [weak self] in if let self, self.page == nil, Updates.available != nil { self.showList() } }
        if unseen {
            window.alphaValue = 0
            window.ignoresMouseEvents = true
            window.collectionBehavior = [.canJoinAllSpaces]
            window.orderFrontRegardless()
            return window
        }
        NSApp.setActivationPolicy(.regular)  // a Dock icon and a menu bar while the window is up
        installMenus()
        window.alphaValue = welcome ? 0 : 1
        window.makeKeyAndOrderFront(nil)
        window.orderFrontRegardless()
        NSApp.activate(ignoringOtherApps: true)
        return window
    }

    func windowWillClose(_ notification: Notification) {
        if let window = notification.object as? NSWindow, let index = popups.firstIndex(where: { $0.window === window }) {
            let popup = popups.remove(at: index)
            popup.web.stopLoading()
            popup.web.navigationDelegate = nil
            popup.web.uiDelegate = nil
            popup.browser.finish()
            popup.window.contentView = nil
            DispatchQueue.main.async { _ = popup }
            return
        }
        tick?.invalidate()
        closePage()
        pending = []
        finished.formUnion(sites.map(\.name))
        SignInWindow.shown = nil
        answer(closing: true)  // closing isn't Done: an account being added learns nothing, and stays without a check
        store.httpCookieStore.remove(self)
        persist {}
        NSApp.setActivationPolicy(SignInWindow.handingOff() ? .accessory : .prohibited)  // as a handoff, or as before
    }

    @objc private func back(_ sender: Any?) {
        if let site = current { SignInWindow.landed[site.name] = page?.url }  // where the person landed, before the page closes
        if let site = current, !site.checkable {  // a URL or an added account: Done ends it
            pending.removeAll { $0 == site.name }
            finished.insert(site.name)
            closePage()
            return learn(site) {
                guard let now = self.sites.first(where: site.matches) else { return }
                self.states[site.name] = .checking
                self.showList()  // now, not after the check: a site with no cookie yet takes seconds to answer
                Check.run(now) { state in
                    self.update([site.name: state])
                    self.answer(closing: false)
                    self.advance()
                }
            }
        }
        if let site = current { pending.removeAll { $0 == site.name } }  // backed out of this one; others still wait
        closePage()
        showList()
    }

    /// Asks for a site (its address, a well-known name or a login link) and a name, lists the site,
    /// and opens its login page. A site that can't be added says why in place, so the person can fix it.
    @objc private func addAccount(_ sender: Any?) {
        let link = Entry("github.com, or a login link"), name = Entry("Name (optional)")
        let preview = NSTextField(labelWithString: "")
        preview.font = .systemFont(ofSize: 11.5)
        preview.textColor = muted
        preview.lineBreakMode = .byWordWrapping
        preview.maximumNumberOfLines = 3
        preview.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        let picks = NSStackView()
        picks.spacing = 6
        picks.setClippingResistancePriority(.defaultLow, for: .horizontal)  // picks that don't fit drop off the end
        let cancel = Pill("Cancel", target: nil, action: nil), add = Pill("Add", target: nil, action: nil)
        add.solid = true
        let file = self.file.resolvingSymlinksInPath()
        // Where each text's sign-in starts, found once: a site's home page is fetched to find it.
        var found: [String: LoginPage.Found] = [:]
        var waiting: DispatchWorkItem?
        let typed = { link.text.stringValue.trimmingCharacters(in: .whitespaces) }
        let site = { (found: LoginPage.Found) in
            account(link: found.link, name: name.text.stringValue.isEmpty ? found.name : name.text.stringValue, site: found.site, file: file)
        }
        var show = {}
        // Sites agents use that aren't accounts yet, those whose sign-in stopped an agent first, then the
        // most used: offered as the person types, to pick instead of finishing the address.
        let listed = knownSites()
        let all = Habits.sites()
        let addresses = all.sorted { $0.uses > $1.uses }.map(\.address)
        let used = all.filter { seen in !listed.contains { site in URL(string: "https://\(seen.host)/").map(site.owns) == true } }
            .sorted { ($0.walls, $0.uses, $0.last) > ($1.walls, $1.uses, $1.last) }
        let offer = {
            picks.arrangedSubviews.forEach { $0.removeFromSuperview() }
            let text = typed().lowercased()
            let shown = used.filter { text.isEmpty || $0.address != text && ($0.host.hasPrefix(text) || $0.host.split(separator: ".").contains { $0.hasPrefix(text) }) }
            picks.isHidden = shown.isEmpty
            for (i, seen) in shown.enumerated() {
                let pick = Pill(seen.host, target: nil, action: nil)
                if seen.walls > 0 {
                    pick.image = NSImage(systemSymbolName: "lock", accessibilityDescription: nil)?.withSymbolConfiguration(.init(pointSize: 10, weight: .semibold))
                    pick.imagePosition = .imageLeading
                    pick.imageHugsTitle = true
                    pick.toolTip = "Its sign-in page stopped an agent \(seen.walls == 1 ? "once" : "\(seen.walls) times")"
                }
                pick.act = {
                    link.text.stringValue = seen.address
                    show()
                    link.focus()
                }
                picks.addArrangedSubview(pick)
                picks.setVisibilityPriority(NSStackView.VisibilityPriority(rawValue: Float(999 - i)), for: pick)
            }
        }
        // As the person types, says what Add will list and which page it opens, or why it can't.
        show = {
            waiting?.cancel()
            offer()
            let text = typed()
            if text.isEmpty { return preview.stringValue = "" }
            guard LoginPage.address(text, used: addresses) != nil else { return preview.stringValue = "Type the site's address, such as github.com" }
            guard LoginPage.bareName(text) || LoginPage.complete(text) else { return preview.stringValue = "" }  // still typing the address
            let say = { (result: LoginPage.Found) in
                found[text] = result
                switch site(result) {
                case .success(let site):
                    let page = URL(string: site.login).map { ($0.host ?? "") + $0.path } ?? site.login
                    preview.stringValue = "Adds \(site.name) · " + (result.missed ? "no sign-in link on its home page: it opens there" : "opens \(page)")
                case .failure(let error): preview.stringValue = error.message
                }
            }
            if let result = found[text] { return say(result) }
            preview.stringValue = "Finding its sign-in page…"
            let work = DispatchWorkItem { LoginPage.find(text, used: addresses, still: { typed() == text }) { if typed() == text { say($0) } } }
            waiting = work
            DispatchQueue.main.asyncAfter(deadline: .now() + 1.0, execute: work)  // a pause, so half-typed hosts aren't fetched
        }
        link.changed = { show() }
        name.changed = { show() }
        for entry in [link, name] {
            entry.returned = { add.performClick(nil) }
            entry.escaped = { cancel.performClick(nil) }
        }
        link.text.nextKeyView = name.text
        name.text.nextKeyView = link.text  // Tab stays in the card, never reaching the page under it

        let title = NSTextField(labelWithString: "Add an account")
        title.font = .systemFont(ofSize: 17, weight: .semibold)
        let note = NSTextField(wrappingLabelWithString: "Type the site's address or name, or pick a site your agents use. Umbra finds its sign-in page; a login link works too. You sign in once, Umbra remembers it, and agents can use it.")
        note.font = .systemFont(ofSize: 12.5)
        note.textColor = muted
        let gap = NSView()
        gap.setContentHuggingPriority(.init(1), for: .horizontal)
        let buttons = NSStackView(views: [gap, cancel, add])
        buttons.spacing = 8
        let body = NSStackView(views: [title, note, link, picks, name, preview, buttons])
        body.orientation = .vertical
        body.alignment = .leading
        body.spacing = 10
        body.setCustomSpacing(6, after: title)
        body.setCustomSpacing(16, after: note)
        body.setCustomSpacing(14, after: picks)
        body.setCustomSpacing(18, after: preview)
        body.edgeInsets = NSEdgeInsets(top: 22, left: 24, bottom: 20, right: 24)
        for view in body.arrangedSubviews { view.widthAnchor.constraint(equalTo: body.widthAnchor, constant: -48).isActive = true }
        body.widthAnchor.constraint(equalToConstant: 440).isActive = true
        let overlay = Overlay(body, label: "Add an account")
        overlay.dismiss = {
            waiting?.cancel()
            show = {}  // these hold the card's views, and the views hold them
            for entry in [link, name] { (entry.changed, entry.returned, entry.escaped) = ({}, {}, {}) }
        }
        cancel.act = { [weak overlay] in overlay?.close() }
        add.act = { [weak overlay, weak add] in
            guard let overlay, let add else { return }
            let text = typed()
            guard !text.isEmpty else { return link.focus() }
            let commit = { (result: LoginPage.Found) in
                add.isEnabled = true
                do {
                    try self.added(site(result).get(), file) { overlay.close() }
                } catch {
                    preview.stringValue = (error as? UmbraError)?.message ?? error.localizedDescription
                }
            }
            waiting?.cancel()
            if let result = found[text] { return commit(result) }
            add.isEnabled = false
            preview.stringValue = "Finding its sign-in page…"
            LoginPage.find(text, used: addresses, still: { [weak overlay] in overlay?.window != nil }) { result in
                found[text] = result
                if overlay.window != nil { commit(result) }
            }
        }
        offer()
        overlay.show(in: window, focus: link.text)
    }

    /// Lists an account the person added and opens its login page; it throws, listing nothing, if the
    /// account can't be saved. `saved` runs between the two, so the card goes before the page changes.
    private func added(_ site: Site, _ file: URL, saved: () -> Void) throws {
        if let error = rowConflict(site, from: file) { throw error }
        try saveSite(site, to: file)
        saved()
        learning.insert(site.name)
        pinned = true
        add([site], sources: [file], known: [site.name: .unknown])
        begin(site)
    }

    /// Installs the latest release, then opens the new app in place of this one.
    @objc private func installUpdate(_ sender: NSButton) {
        guard let source = releasesURL(asked: false) else { return }
        sender.isEnabled = false
        sender.title = "Updating…"
        DispatchQueue.global().async {
            let result = Updates.update(source)
            DispatchQueue.main.async {
                switch result {
                case .success(let result) where !result.installed:
                    self.showList()  // nothing newer after all
                case .success:
                    if let app = appBundle?.path {
                        _ = try? Process.run(URL(fileURLWithPath: "/bin/sh"), arguments: ["-c", "sleep 2; open \"$0\"", app])
                    }
                    kill(getpid(), SIGTERM)  // the daemon saves its cookies and goes; the new app starts a new one
                case .failure(let error):
                    sender.isEnabled = true
                    sender.title = "Update"
                    let problem = NSAlert()
                    problem.messageText = "Couldn't update Umbra"
                    problem.informativeText = error.message
                    problem.beginSheetModal(for: self.window)
                }
            }
        }
    }

    /// Asks GitHub now, whenever it last asked; the Updates card then shows what it found.
    @objc private func checkForUpdates(_ sender: NSButton) {
        guard let source = releasesURL(asked: false) else { return }
        sender.isEnabled = false
        sender.title = "Checking…"
        Updates.check(source) { result in
            DispatchQueue.main.async {
                guard self.page == nil else { return }
                self.showList()
                if case .failure(let error) = result, let note = self.updateNote {
                    crossfade(note)
                    note.stringValue = "Couldn't check: \(error.message)"
                }
            }
        }
    }

    @objc private func pickTheme(_ sender: NSSegmentedControl) {
        Theme.chosen = Theme.allCases[max(0, sender.selectedSegment)]
        if let root = window.contentView { crossfade(root) }
        window.appearance = Theme.chosen.appearance
    }

    @objc private func toggleAuto(_ sender: NSSwitch) {
        Updates.setAuto(sender.state == .on)
    }

    @objc private func signIn(_ sender: NSButton) {
        guard let site = sites.first(where: { $0.name == sender.identifier?.rawValue }) else { return }
        pinned = true  // the person is using the window now: an agent's request ending won't close it
        guard !site.checkable else { return begin(site) }
        states[site.name] = .checking
        paint(site)
        Check.run(site) { state in
            guard self.sites.contains(where: site.matches) else { return }
            self.update([site.name: state])
            if state != .yes { self.begin(site) }
        }
    }

    private func site(_ item: NSMenuItem) -> Site? {
        sites.first { $0.name == item.representedObject as? String }
    }

    @objc private func signOut(_ sender: NSMenuItem) {
        guard let site = site(sender) else { return }
        let alert = NSAlert()
        alert.messageText = "Sign out of \(site.name)?"
        alert.informativeText = "Agents and scripts that use \(site.name) will stop working until you sign in again."
        alert.addButton(withTitle: "Sign Out")
        alert.addButton(withTitle: "Cancel")
        alert.beginSheetModal(for: window) { response in
            guard response == .alertFirstButtonReturn else { return }
            removeCookies(of: site) { _ in
                SignInWindow.left.insert(site.name)
                self.states[site.name] = .no
                self.paint(site)
            }
        }
    }

    @objc private func removeAccount(_ sender: NSMenuItem) {
        guard let site = site(sender), let file = savedFiles[site.name] else { return }
        let alert = NSAlert()
        alert.messageText = "Remove \(site.name) from Umbra?"
        alert.informativeText = "This removes the saved account and stops scheduled visits for it. Your current sign-in and website data stay in Umbra."
        if file != self.file.resolvingSymlinksInPath() { alert.informativeText += "\n\nSaved in \(file.path)." }
        let remove = alert.addButton(withTitle: "Remove Account")
        remove.hasDestructiveAction = true
        remove.keyEquivalent = ""
        alert.addButton(withTitle: "Cancel").keyEquivalent = "\u{1b}"
        alert.beginSheetModal(for: window) { response in
            guard response == .alertFirstButtonReturn else { return }
            let cleanupError: Error?
            do {
                cleanupError = try withFileLock(file) { file in
                    try removeSite(site, from: file)
                    do { try removeUnusedAgent(for: file) }
                    catch { return error }
                    return nil
                }
            } catch {
                let problem = NSAlert()
                problem.messageText = "Couldn't remove \(site.name)"
                problem.informativeText = (error as? UmbraError)?.message ?? error.localizedDescription
                return problem.beginSheetModal(for: self.window)
            }

            let name = site.name
            self.pinned = true
            self.sites.removeAll(where: site.matches)
            self.savedFiles.removeValue(forKey: name)
            self.states.removeValue(forKey: name)
            self.pending.removeAll { $0 == name }
            self.finished.remove(name)
            self.learning.remove(name)
            let affected = self.waiters.filter { $0.names.contains(name) }
            self.waiters.removeAll { $0.names.contains(name) }
            self.prunePending()
            affected.forEach { $0.reply(.failure(UmbraError(3, "\(name) was removed from Umbra"))) }
            if self.current?.matches(site) == true {
                self.closePage()
                self.advance()
            } else if self.page == nil {
                self.showList()
            }

            if let error = cleanupError {
                let problem = NSAlert()
                problem.messageText = "Removed \(name), but couldn't remove the Keep Signed In schedule"
                problem.informativeText = (error as? UmbraError)?.message ?? error.localizedDescription
                problem.beginSheetModal(for: self.window)
            }
        }
    }

    /// Saves the choice to the sites file, and installs or removes the launch agent that visits.
    @objc private func keepSignedIn(_ sender: NSMenuItem) {
        guard let site = site(sender), let file = savedFiles[site.name] else { return }
        if case .failure(let error) = keep([site.name], sender.state != .on, file: file) {
            let problem = NSAlert()
            problem.messageText = "Couldn't change \(site.name)"
            problem.informativeText = error.message
            return problem.beginSheetModal(for: window)
        }
        if page == nil { showList() }
    }

    @objc private func checkAgain(_ sender: NSMenuItem) {
        if let site = site(sender) { check(site) }
    }

    // MARK: Settings

    /// The Updates card's quiet line, so a failed check can say so in place.
    private var updateNote: NSTextField?

    /// Settings, a card per subject; more cards join as Umbra grows.
    private func settingsPage() -> [NSView] {
        let updatable = releasesURL(asked: false) != nil && installable
        let checked = Updates.state()["checked"] as? Double
        let (title, note): (String, String) =
            !updatable ? ("Umbra \(thisVersion)", "Built from source: update it with git pull && make install.")
            : Updates.available.map { ("Umbra \($0) is available", "You have \(thisVersion). Sign-ins stay.") }
            ?? (checked.map { ("Umbra \(thisVersion) is up to date", Date().timeIntervalSince1970 - $0 < 60 ? "Checked just now" : "Checked \(ago(Date().timeIntervalSince1970 - $0)) ago") }
                ?? ("Umbra \(thisVersion)", "Not checked yet"))
        var controls: [NSView] = []
        if updatable {
            controls.append(Pill("Check for Updates", target: self, action: #selector(checkForUpdates(_:))))
            if Updates.available != nil {
                let update = Pill("Update", target: self, action: #selector(installUpdate(_:)))
                update.prominent = true
                controls.append(update)
            }
        }
        let line = NSTextField(labelWithString: note)
        updateNote = line
        var rows = [setting(NSTextField(labelWithString: title), line, controls)]
        if updatable {
            let auto = NSSwitch()
            auto.state = Updates.auto ? .on : .off
            auto.target = self
            auto.action = #selector(toggleAuto(_:))
            auto.setAccessibilityLabel("Install updates automatically")
            rows.append(setting(NSTextField(labelWithString: "Install updates automatically"),
                                NSTextField(labelWithString: "Umbra installs a new release by itself once agents have left it idle."), [auto]))
        }
        let theme = NSSegmentedControl(labels: Theme.allCases.map(\.title), trackingMode: .selectOne, target: self, action: #selector(pickTheme(_:)))
        theme.selectedSegment = Theme.allCases.firstIndex(of: Theme.chosen) ?? 0
        theme.setAccessibilityLabel("Appearance")
        theme.selectedSegmentBezelColor = ink
        let look = setting(NSTextField(labelWithString: "Theme"), NSTextField(labelWithString: "Umbra's stage at night, or on paper. Match System follows your Mac."), [theme])
        return [settings("Appearance", [look]), settings("Updates", rows)]
    }

    // MARK: Layout

    private let width: CGFloat = 640
    private var titlebar: CGFloat { window.frame.height - window.contentLayoutRect.height }

    private func select(_ picked: Section, focusAccounts: Bool = false) {
        guard page == nil, picked != section else { return }
        let focusReview = picked == .activity && sidebar?.hasFocus(on: .activity) == true
        section = picked
        showList()
        let to = place(picked)
        field.glide(to: to.center, size: to.size, calm: to.calm, hush: to.hush, over: 0.7)
        if focusAccounts, let control = accountControl {
            window.contentView?.layoutSubtreeIfNeeded()
            window.makeFirstResponder(control)
            control.scrollToVisible(control.bounds.insetBy(dx: 0, dy: -70))
        } else if focusReview, let review = activityAccounts, review.window === window {
            window.contentView?.layoutSubtreeIfNeeded()
            window.makeFirstResponder(review)
        } else if let column {
            rise(column.arrangedSubviews.map { [$0] }, step: 0.045, over: 0.35)
        }
    }

    private func showList() {
        let refocus = activityAccounts != nil && window.firstResponder === activityAccounts
        rows = [:]
        tick?.invalidate()
        window.toolbar = nil
        window.styleMask.insert(.fullSizeContentView)
        window.titlebarAppearsTransparent = true
        window.titleVisibility = .hidden
        window.subtitle = ""
        let engine = SignInWindow.engine

        let counts: [Section: Int] = [.activity: Activity.count]
        field.live = !working(engine).isEmpty
        let side = Sidebar(selected: section, counts: counts, status: liveStatus(engine))
        side.pick = { [weak self] in self?.select($0) }

        var page: [NSView] = []
        let heading: NSView
        switch section {
        case .home:
            let title = NSTextField(labelWithString: "")
            title.font = .systemFont(ofSize: 30, weight: .semibold)
            let line = NSTextField(labelWithString: "")
            line.font = .systemFont(ofSize: 13)
            line.textColor = muted
            hero = (title, line)
            let words = NSStackView(views: [title, line])
            words.orientation = .vertical
            words.alignment = .leading
            words.spacing = 4
            words.translatesAutoresizingMaskIntoConstraints = false
            let band = NSView()
            band.addSubview(words)
            NSLayoutConstraint.activate([band.heightAnchor.constraint(equalToConstant: 240),
                                         words.leadingAnchor.constraint(equalTo: band.leadingAnchor, constant: 28),
                                         words.bottomAnchor.constraint(equalTo: band.bottomAnchor, constant: -22)])
            heading = band
            narrate()

            let now = NSStackView()
            nowHolder = now
            now.addArrangedSubview(nowStrip(engine))
            page.append(card("Now", trailing: NSTextField(labelWithAttributedString: NSAttributedString(string: "live", attributes: [.foregroundColor: NSColor.tertiaryLabelColor, .font: NSFont.monospacedSystemFont(ofSize: 10.5, weight: .regular)])), now))
            page.append(accounts())
        case .habits, .activity, .settings:
            let title = NSTextField(labelWithString: section.rawValue)
            title.font = .systemFont(ofSize: 24, weight: .semibold)
            let note = NSTextField(labelWithString: section == .habits ? "Which sites this profile opens and when, so Umbra can have them ready."
                                                  : section == .activity ? "Every command agents sent, kept 30 days: what ran and how it ended, never what was typed."
                                                  : "How Umbra runs on this Mac.")
            note.font = .systemFont(ofSize: 12.5)
            note.textColor = .secondaryLabelColor
            note.lineBreakMode = .byWordWrapping
            note.preferredMaxLayoutWidth = 700
            let words = NSStackView(views: [title, note])
            words.orientation = .vertical
            words.alignment = .leading
            words.spacing = 4
            words.edgeInsets = NSEdgeInsets(top: titlebar + 18, left: 28, bottom: 6, right: 28)
            heading = words
            if section == .activity {
                activityMark = "\(Activity.count) \(working(engine).count)"
                let accounts = Pill("Open Accounts", target: nil, action: nil)
                accounts.setAccessibilityLabel("Open Accounts")
                accounts.setAccessibilityHelp("Review sign-in status for this profile in Home.")
                accounts.act = { [weak self] in self?.select(.home, focusAccounts: true) }
                activityAccounts = accounts
                page += activityPage(engine, accounts: accounts, hasSites: !sites.isEmpty)
            } else {
                page += section == .habits ? habitsPage() : settingsPage()
            }
        }
        if let version = Updates.available, installable, section == .home {
            let dot = Fill(amber, radius: 3)
            NSLayoutConstraint.activate([dot.widthAnchor.constraint(equalToConstant: 6), dot.heightAnchor.constraint(equalToConstant: 6)])
            let label = NSTextField(labelWithString: "Umbra \(version) is available")
            label.font = .systemFont(ofSize: 13, weight: .medium)
            let note = quiet("You have \(thisVersion). Sign-ins stay.")
            let update = Pill("Update", target: self, action: #selector(installUpdate(_:)))
            update.prominent = true
            let gap = NSView()
            gap.setContentHuggingPriority(.init(1), for: .horizontal)
            let banner = NSStackView(views: [dot, label, note, gap, update])
            banner.alignment = .centerY
            banner.spacing = 8
            banner.setCustomSpacing(10, after: dot)
            banner.edgeInsets = NSEdgeInsets(top: 10, left: 14, bottom: 10, right: 10)
            page.insert(group(banner), at: 0)
        }

        habitsMark = Habits.changed
        shownWall = nil
        if section == .home, let banner = stopped() { page.insert(banner, at: 0) }
        let column = NSStackView(views: [heading] + page)
        self.column = column
        column.orientation = .vertical
        column.alignment = .leading
        column.spacing = 14
        column.edgeInsets = NSEdgeInsets(top: 0, left: 0, bottom: 24, right: 0)
        for view in column.arrangedSubviews {
            view.widthAnchor.constraint(equalTo: column.widthAnchor, constant: view === heading ? 0 : -48).isActive = true
            if view !== heading { view.leadingAnchor.constraint(equalTo: column.leadingAnchor, constant: 24).isActive = true }
        }
        let document = Flipped()
        document.addSubview(column)
        column.translatesAutoresizingMaskIntoConstraints = false
        let fill = column.widthAnchor.constraint(equalTo: document.widthAnchor)
        fill.priority = .defaultHigh  // up to a reading width: on a full screen the rows stay a row, centered
        NSLayoutConstraint.activate([column.centerXAnchor.constraint(equalTo: document.centerXAnchor), fill,
                                     column.widthAnchor.constraint(lessThanOrEqualTo: document.widthAnchor),
                                     column.widthAnchor.constraint(lessThanOrEqualToConstant: 1180),
                                     column.topAnchor.constraint(equalTo: document.topAnchor), column.bottomAnchor.constraint(equalTo: document.bottomAnchor)])
        let scroll = NSScrollView()
        scroll.drawsBackground = false
        scroll.hasVerticalScroller = true
        scroll.autohidesScrollers = true
        scroll.automaticallyAdjustsContentInsets = false
        scroll.documentView = document
        document.translatesAutoresizingMaskIntoConstraints = false
        NSLayoutConstraint.activate([document.widthAnchor.constraint(equalTo: scroll.contentView.widthAnchor),
                                     document.topAnchor.constraint(equalTo: scroll.contentView.topAnchor)])

        let root = NSView()
        if field.superview == nil { (field.center, field.size, field.calm, field.hush) = place(section) }
        let listed = sidebar.map { $0.superview != nil && $0.superview === window.contentView } ?? false  // a rebuild keeps the person's size
        field.removeFromSuperview()
        for view in [field, side, scroll] as [NSView] {
            view.translatesAutoresizingMaskIntoConstraints = false
            root.addSubview(view)
        }
        pin(field, to: root)
        NSLayoutConstraint.activate([side.leadingAnchor.constraint(equalTo: root.leadingAnchor), side.topAnchor.constraint(equalTo: root.topAnchor),
                                     side.bottomAnchor.constraint(equalTo: root.bottomAnchor),
                                     scroll.leadingAnchor.constraint(equalTo: side.trailingAnchor), scroll.trailingAnchor.constraint(equalTo: root.trailingAnchor),
                                     scroll.topAnchor.constraint(equalTo: root.topAnchor), scroll.bottomAnchor.constraint(equalTo: root.bottomAnchor)])
        sidebar = side
        window.appearance = Theme.chosen.appearance
        window.backgroundColor = night
        window.title = "Umbra"
        window.styleMask.insert(.resizable)
        if !unseen { window.collectionBehavior.insert(.fullScreenPrimary) }
        window.contentMinSize = NSSize(width: 1000, height: 680)
        window.contentView = root
        if refocus, section == .activity, let accounts = activityAccounts, accounts.window === window {
            window.contentView?.layoutSubtreeIfNeeded()
            window.makeFirstResponder(accounts)
        }
        if !listed {
            resize(to: NSSize(width: 1000, height: 680))
            let to = place(section)  // back from a site's page: the eclipse returns to its place
            if field.center != to.center { field.glide(to: to.center, size: to.size, calm: to.calm, hush: to.hush, over: 0.7) }
        }
        for site in sites { paint(site) }
        count()
        // Now, the hero and the record follow the agents while the window is up.
        tick = Timer.scheduledTimer(withTimeInterval: 2, repeats: true) { [weak self] _ in self?.follow() }
    }

    /// The latest site, in the last week, whose sign-in page stopped an agent and isn't an account yet:
    /// Sign In adds it and opens that page, so an account is added when an agent needs it.
    private func latestWall() -> (host: String, address: String)? {
        let listed = knownSites(), week = Date().timeIntervalSince1970 - 7 * 86400
        return Habits.sites().filter { seen in
            seen.walled > week && !passed.contains(seen.host)
                && !listed.contains { site in URL(string: "https://\(seen.host)/").map(site.owns) == true }
        }.max { $0.walled < $1.walled }.map { ($0.host, $0.address) }
    }

    private func stopped() -> NSView? {
        guard let wall = latestWall() else { return nil }
        shownWall = wall.host
        let dot = Fill(ink, radius: 3)
        NSLayoutConstraint.activate([dot.widthAnchor.constraint(equalToConstant: 6), dot.heightAnchor.constraint(equalToConstant: 6)])
        let label = NSTextField(labelWithString: "An agent was stopped at \(wall.host)'s sign-in")
        label.font = .systemFont(ofSize: 13, weight: .medium)
        label.lineBreakMode = .byTruncatingMiddle
        label.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        let note = quiet("Sign in once and agents can use it.")
        note.lineBreakMode = .byTruncatingTail
        note.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        let later = Pill("Not Now", target: nil, action: nil), sign = Pill("Sign In", target: nil, action: nil)
        sign.solid = true
        later.act = { [weak self] in
            self?.passed.insert(wall.host)
            self?.showList()
        }
        sign.act = { [weak self, weak sign] in
            guard let self else { return }
            sign?.isEnabled = false
            note.stringValue = "Finding its sign-in page…"
            let file = self.file.resolvingSymlinksInPath()
            LoginPage.find(wall.address) { found in
                do {
                    try self.added(account(link: found.link, name: found.name, site: found.site, file: file).get(), file) {}
                } catch {
                    sign?.isEnabled = true
                    note.stringValue = (error as? UmbraError)?.message ?? error.localizedDescription
                }
            }
        }
        let gap = NSView()
        gap.setContentHuggingPriority(.init(1), for: .horizontal)
        let banner = NSStackView(views: [dot, label, note, gap, later, sign])
        banner.alignment = .centerY
        banner.spacing = 8
        banner.setCustomSpacing(10, after: dot)
        banner.edgeInsets = NSEdgeInsets(top: 10, left: 14, bottom: 10, right: 10)
        return group(banner)
    }

    /// Home's Accounts card: every site, what needs the person first, Add Account, and the file.
    private func accounts() -> NSView {
        let tally = NSTextField(labelWithString: "")
        tally.font = .systemFont(ofSize: 12)
        summary = tally
        let add = Pill("Add Account…", target: self, action: #selector(addAccount(_:)))
        accountControl = sites.isEmpty ? add : nil
        add.image = NSImage(systemSymbolName: "plus", accessibilityDescription: nil)?.withSymbolConfiguration(.init(pointSize: 10, weight: .semibold))
        add.imagePosition = .imageLeading
        add.imageHugsTitle = true
        let list = NSStackView()
        list.orientation = .vertical
        list.spacing = 0
        // The files say which sites are kept (the command line may have changed them).
        let listed = Dictionary(uniqueKeysWithValues: Set(savedFiles.values).map { ($0, (try? readSites($0)) ?? []) })
        for (index, site) in sites.enumerated() {
            if index > 0 { list.addArrangedSubview(hairline(inset: 54)) }
            let saved = savedFiles[site.name].flatMap { listed[$0]?.first(where: site.matches) }
            let line = row(site, kept: saved.map { $0.keepSignedIn == true })
            list.addArrangedSubview(line)
            if let seen = seenRows, !seen.contains(site.name) { Veil.reveal(line) }  // an account added just now
        }
        seenRows = Set(sites.map(\.name))
        if sites.isEmpty {
            let none = NSTextField(labelWithString: "No accounts yet")
            none.font = .systemFont(ofSize: 13, weight: .medium)
            let hint = NSTextField(wrappingLabelWithString: "Add one and sign in once. Umbra keeps you signed in for your agents.")
            hint.font = .systemFont(ofSize: 12)
            hint.textColor = .secondaryLabelColor
            let holder = NSStackView(views: [none, hint])
            holder.orientation = .vertical
            holder.spacing = 4
            holder.edgeInsets = NSEdgeInsets(top: 8, left: 14, bottom: 14, right: 14)
            list.addArrangedSubview(holder)
        }
        let path = NSTextField(labelWithString: file.path.replacingOccurrences(of: FileManager.default.homeDirectoryForCurrentUser.path, with: "~"))
        path.font = .monospacedSystemFont(ofSize: 10.5, weight: .regular)
        path.textColor = .tertiaryLabelColor
        path.lineBreakMode = .byTruncatingMiddle
        path.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)  // a long path truncates, never widens the window
        path.toolTip = "Umbra reads your sites from this file"
        let foot = NSStackView(views: [path])
        foot.edgeInsets = NSEdgeInsets(top: 8, left: 14, bottom: 6, right: 14)
        list.addArrangedSubview(foot)
        for view in list.arrangedSubviews {
            view.widthAnchor.constraint(equalTo: list.widthAnchor).isActive = true
        }
        let head = NSStackView(views: [tally, add])
        head.spacing = 12
        return card("Accounts", trailing: head, list, inset: false)
    }

    /// The hero's words: what Umbra is doing for the person right now.
    private func narrate() {
        guard let hero else { return }
        let engine = SignInWindow.engine, jobs = working(engine), tabs = engine?.tabs.count ?? 0
        let signed = sites.filter { states[$0.name] == .yes }.count
        field.live = !jobs.isEmpty
        let title = jobs.isEmpty ? "Ready when your agents are" : jobs.count == 1 ? "Working on 1 command" : "Working on \(jobs.count) commands"
        let total = sites.count
        let say = { (tabs: Int, signed: Int) in
            ["\(tabs) invisible tab\(tabs == 1 ? "" : "s") open", total == 0 ? "no accounts yet" : "\(signed) of \(total) accounts signed in"].joined(separator: "  ·  ")
        }
        if hero.title.stringValue != title { crossfade(hero.title) }
        hero.title.stringValue = title
        let from = counted.tabs < 0 || hero.line.stringValue.isEmpty ? (tabs: tabs, signed: signed) : counted
        counted = (tabs, signed)
        guard from != counted else { return hero.line.stringValue = say(tabs, signed) }
        let mix = { (a: Int, b: Int, p: Double) in a + Int((Double(b - a) * p).rounded()) }
        ease { [weak line = hero.line] p in line?.stringValue = say(mix(from.tabs, tabs, p), mix(from.signed, signed, p)) }
    }

    /// Every two seconds while the window lists: the hero's words, Now, the sidebar's status and the record.
    private func follow() {
        guard page == nil, window.isVisible else { return }
        field.live = !working(SignInWindow.engine).isEmpty
        sidebar?.show(liveStatus(SignInWindow.engine))
        switch section {
        case .home:
            if Habits.changed != habitsMark, !(window.contentView?.subviews.contains { $0 is Overlay } ?? false) {
                habitsMark = Habits.changed
                if latestWall()?.host != shownWall { return showList() }  // an agent met another sign-in page
            }
            narrate()
            if let now = nowHolder {
                now.arrangedSubviews.forEach { $0.removeFromSuperview() }
                now.addArrangedSubview(nowStrip(SignInWindow.engine))
            }
        case .activity:
            let mark = "\(Activity.count) \(working(SignInWindow.engine).count)"  // rebuilt only when it changed, so the scroll stays put
            if mark != activityMark { showList() }
        default: break
        }
    }

    private func row(_ site: Site, kept: Bool?) -> NSView {
        let tile = Fill(.systemGray, radius: 7)
        let letter = NSTextField(labelWithString: String(site.name.prefix(1)).uppercased())
        let rounded = NSFont.systemFont(ofSize: 13, weight: .semibold).fontDescriptor.withDesign(.rounded)
        letter.font = rounded.flatMap { NSFont(descriptor: $0, size: 13) } ?? .systemFont(ofSize: 13, weight: .semibold)
        letter.textColor = .white
        let logo = NSImageView()
        logo.imageScaling = .scaleProportionallyUpOrDown
        logo.isHidden = true
        for view in [letter, logo] {
            view.translatesAutoresizingMaskIntoConstraints = false
            tile.addSubview(view)
        }
        let side = logo.widthAnchor.constraint(equalToConstant: 28)
        NSLayoutConstraint.activate([tile.widthAnchor.constraint(equalToConstant: 28), tile.heightAnchor.constraint(equalToConstant: 28),
                                     letter.centerXAnchor.constraint(equalTo: tile.centerXAnchor),
                                     letter.centerYAnchor.constraint(equalTo: tile.centerYAnchor),
                                     logo.centerXAnchor.constraint(equalTo: tile.centerXAnchor),
                                     logo.centerYAnchor.constraint(equalTo: tile.centerYAnchor),
                                     side, logo.heightAnchor.constraint(equalTo: logo.widthAnchor)])
        Logo.of(site) { image in
            // A home-screen icon goes edge to edge; a glyph sits on white; a tiny one stays small rather than blur.
            let fit = Logo.fit(image)
            logo.image = fit.image
            logo.isHidden = false
            letter.isHidden = true
            side.constant = fit.small ? 14 : fit.fills ? 28 : 22
            tile.color = fit.fills && !fit.small ? .clear : .white
            tile.border = !(fit.fills && !fit.small)
        }

        let name = NSTextField(labelWithString: site.name)
        name.font = .systemFont(ofSize: 13, weight: .medium)
        let detail = NSStackView(views: [mono(site.domain)])
        detail.spacing = 4
        if kept == true {
            let loop = NSImageView(image: NSImage(systemSymbolName: "arrow.triangle.2.circlepath", accessibilityDescription: nil)!)
            loop.symbolConfiguration = .init(pointSize: 9, weight: .semibold)
            loop.contentTintColor = .secondaryLabelColor
            for view in [mono("·"), loop, mono("kept signed in")] { detail.addArrangedSubview(view) }
            detail.setCustomSpacing(3, after: loop)
        }
        let why = mono("")
        why.textColor = .systemOrange
        why.lineBreakMode = .byTruncatingTail
        why.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        why.isHidden = true
        let names = NSStackView(views: [name, detail, why])
        names.orientation = .vertical
        names.alignment = .leading
        names.spacing = 2

        // The status: its phase of the moon (● signed in, ◐ checking, ○ signed out) and a word, in a column of its own.
        let mark = NSTextField(labelWithString: "")
        mark.font = .systemFont(ofSize: 11, weight: .bold)
        mark.alignment = .center
        mark.wantsLayer = true
        mark.widthAnchor.constraint(equalToConstant: 14).isActive = true
        let label = NSTextField(labelWithString: "")
        label.font = .systemFont(ofSize: 12)
        let status = NSStackView(views: [mark, label])
        status.spacing = 5
        let column = NSView()
        status.translatesAutoresizingMaskIntoConstraints = false
        column.addSubview(status)
        NSLayoutConstraint.activate([column.widthAnchor.constraint(equalToConstant: 112), column.heightAnchor.constraint(equalToConstant: 20),
                                     status.leadingAnchor.constraint(equalTo: column.leadingAnchor),
                                     status.centerYAnchor.constraint(equalTo: column.centerYAnchor)])

        let button = Pill("Sign In", target: self, action: #selector(signIn(_:)))
        button.identifier = NSUserInterfaceItemIdentifier(site.name)
        button.widthAnchor.constraint(equalToConstant: 68).isActive = true

        let more = NSPopUpButton(frame: .zero, pullsDown: true)
        if accountControl == nil { accountControl = more }
        more.menu = menu(site, kept: kept)
        more.isBordered = false
        more.imagePosition = .imageOnly
        (more.cell as? NSPopUpButtonCell)?.arrowPosition = .noArrow
        more.toolTip = "More"
        more.setAccessibilityLabel("More for \(site.name)")
        NSLayoutConstraint.activate([more.widthAnchor.constraint(equalToConstant: 22), more.heightAnchor.constraint(equalToConstant: 22)])

        let spacer = NSView()
        spacer.setContentHuggingPriority(.init(1), for: .horizontal)
        let line = NSStackView(views: [tile, names, spacer, column, button, more])
        line.alignment = .centerY
        line.spacing = 8
        line.setCustomSpacing(12, after: tile)
        line.setCustomSpacing(10, after: button)
        line.detachesHiddenViews = false  // a hidden Sign In keeps its place, so the statuses line up
        line.edgeInsets = NSEdgeInsets(top: 0, left: 14, bottom: 0, right: 10)
        let row = Hover()
        row.addSubview(line)
        pin(line, to: row)
        row.heightAnchor.constraint(equalToConstant: 50).isActive = true
        rows[site.name] = (mark, label, detail, why, column, button, kept == true)
        return row
    }

    private func menu(_ site: Site, kept: Bool?) -> NSMenu {
        let menu = NSMenu()
        let image = NSImage(systemSymbolName: "ellipsis", accessibilityDescription: "More")?
            .withSymbolConfiguration(NSImage.SymbolConfiguration(pointSize: 13, weight: .medium).applying(.init(hierarchicalColor: .secondaryLabelColor)))
        menu.addItem(withTitle: "", action: nil, keyEquivalent: "").image = image
        let keep = menu.addItem(withTitle: "Keep Signed In", action: kept == nil ? nil : #selector(keepSignedIn(_:)), keyEquivalent: "")
        keep.state = kept == true ? .on : .off
        keep.toolTip = "Umbra visits \(site.name) every ten minutes, so it never signs you out for being idle."
        menu.addItem(withTitle: "Check Again", action: #selector(checkAgain(_:)), keyEquivalent: "")
        menu.addItem(.separator())
        menu.addItem(withTitle: "Sign Out…", action: #selector(signOut(_:)), keyEquivalent: "")
        if kept != nil {
            menu.addItem(withTitle: "Remove Account…", action: #selector(removeAccount(_:)), keyEquivalent: "")
        }
        for item in menu.items.dropFirst() {
            item.target = self
            item.representedObject = site.name
        }
        return menu
    }

    private func paint(_ site: Site) {
        defer { count() }
        guard let row = rows[site.name] else { return }
        let state = states[site.name] ?? .unknown
        var (text, mark, color, tip): (String, String, NSColor, String?) = ("", "○", .tertiaryLabelColor, nil)
        switch state {
        case .checking: (text, mark, color) = ("Checking…", "◐", amber)
        case .yes: (text, mark, color) = ("Signed in", "●", .systemGreen)
        case .no:
            text = "Signed out"
            tip = Sessions.load()[site.name]?.signedOutAt.map { "Signed out since \(Date(timeIntervalSince1970: $0).formatted(date: .abbreviated, time: .shortened)). `umbra sign-in \(site.name)` signs in again." }
        case .unknown:
            (text, mark, color) = ("Couldn't check", "!", .systemOrange)
            tip = "The site didn't answer as expected" + (Check.why[site.name].map { ": \($0)" } ?? "") + ". Check Again in the … menu tries now."
        }
        if row.label.stringValue != text, !row.label.stringValue.isEmpty, let line = row.button.superview { crossfade(line) }
        row.mark.stringValue = mark
        row.mark.textColor = color
        let pulsing = row.mark.layer?.animation(forKey: "pulse") != nil
        if state == .checking, !pulsing, !NSWorkspace.shared.accessibilityDisplayShouldReduceMotion {
            let pulse = CABasicAnimation(keyPath: "opacity")
            (pulse.fromValue, pulse.toValue, pulse.duration) = (1, 0.25, 0.7)
            pulse.autoreverses = true
            pulse.repeatCount = .infinity
            row.mark.layer?.add(pulse, forKey: "pulse")
        } else if state != .checking {
            row.mark.layer?.removeAnimation(forKey: "pulse")
        }
        row.label.stringValue = text
        row.label.textColor = state == .yes || state == .unknown ? .labelColor : .secondaryLabelColor
        row.label.toolTip = tip
        row.column.toolTip = tip
        // Couldn't check: why, where the domain was, so the person needn't hover to find out.
        row.why.stringValue = Check.why[site.name] ?? "the site didn't answer as expected"
        row.why.toolTip = tip
        row.why.isHidden = state != .unknown
        row.detail.isHidden = state == .unknown
        row.button.isHidden = state == .yes || state == .checking
        row.button.prominent = state == .no && row.kept  // Umbra was to keep it signed in: that one needs the person
    }

    /// The header's summary: how many sites are in each state, the ones that need the person first.
    private func count() {
        guard let summary else { return }
        let all = sites.map { states[$0.name] ?? .unknown }
        let parts: [(Signed, String, NSColor, String)] = [(.no, "○", .tertiaryLabelColor, "signed out"), (.unknown, "!", .systemOrange, "couldn't check"),
                                                          (.checking, "◐", amber, "checking"), (.yes, "●", .systemGreen, "signed in")]
        let text = NSMutableAttributedString()
        for (state, mark, color, word) in parts {
            let n = all.filter { $0 == state }.count
            guard n > 0 else { continue }
            if text.length > 0 { text.append(NSAttributedString(string: "    ")) }
            text.append(NSAttributedString(string: mark + " ", attributes: [.foregroundColor: color, .font: NSFont.systemFont(ofSize: 11, weight: .bold)]))
            text.append(NSAttributedString(string: "\(n) \(word)", attributes: [.foregroundColor: NSColor.secondaryLabelColor, .font: NSFont.systemFont(ofSize: 12)]))
        }
        if sites.isEmpty { text.append(NSAttributedString(string: "Agents use these sign-ins in the background.", attributes: [.foregroundColor: NSColor.secondaryLabelColor, .font: NSFont.systemFont(ofSize: 12)])) }
        summary.attributedStringValue = text
    }

    private func showPage(_ site: Site, _ web: WKWebView) {
        tick?.invalidate()
        field.live = false  // nothing follows the agents here, so the path would never stop
        window.styleMask.insert(.resizable)
        window.contentMinSize = .zero  // the list's minimum is for its layout; a site's page may be any size
        window.titlebarAppearsTransparent = true
        window.titleVisibility = .visible
        window.title = "Sign in to \(site.name)"
        window.subtitle = site.checkable ? "This page closes as soon as you're signed in."
            : learning.contains(site.name) ? "Sign in, then click Done. Umbra remembers this account."
            : "This page closes once you're signed in, or click Done."
        let leave = toolbar(NSToolbar(identifier: "page"), itemForItemIdentifier: SignInWindow.leave, willBeInsertedIntoToolbar: true)
        let browser = BrowserView(web, leading: leave)
        self.browser = browser
        window.appearance = Theme.chosen.appearance
        window.backgroundColor = night
        browser.present(in: window)
        // The site's page as a pane over the field, under the toolbar, in Umbra's frame.
        let stage = NSView()
        window.contentView = stage
        field.removeFromSuperview()
        for view in [field, browser] as [NSView] {
            view.translatesAutoresizingMaskIntoConstraints = false
            stage.addSubview(view)
        }
        pin(field, to: stage)
        browser.wantsLayer = true
        browser.layer?.cornerRadius = 10
        browser.layer?.cornerCurve = .continuous
        browser.layer?.masksToBounds = true
        browser.layer?.borderWidth = 1 / (window.backingScaleFactor)
        window.effectiveAppearance.performAsCurrentDrawingAppearance { browser.layer?.borderColor = NSColor.separatorColor.cgColor }  // the theme's, not the system's
        let top = (window.contentLayoutGuide as? NSLayoutGuide)?.topAnchor ?? stage.topAnchor
        NSLayoutConstraint.activate([browser.topAnchor.constraint(equalTo: top, constant: 2),
                                     browser.leadingAnchor.constraint(equalTo: stage.leadingAnchor, constant: 10),
                                     browser.trailingAnchor.constraint(equalTo: stage.trailingAnchor, constant: -10),
                                     browser.bottomAnchor.constraint(equalTo: stage.bottomAnchor, constant: -10)])
        window.makeFirstResponder(web)
        resize(to: NSSize(width: 1040, height: 780))
        let to = place(section)
        field.glide(to: to.center, size: to.size, calm: to.calm, hush: to.hush, over: 0.7)
        rise([[browser]], step: 0, over: 0.45)
    }

    /// One grouped card on the content layer: a plain surface with a hairline edge (glass is for controls).
    private func group(_ content: NSView) -> NSView {
        let card = Fill(surface, radius: 10)
        card.border = true
        card.addSubview(content)
        pin(content, to: card)
        return card
    }

    private func hairline(inset: CGFloat) -> NSView {
        let line = Fill(.separatorColor, radius: 0)
        let holder = NSView()
        line.translatesAutoresizingMaskIntoConstraints = false
        holder.addSubview(line)
        NSLayoutConstraint.activate([line.leadingAnchor.constraint(equalTo: holder.leadingAnchor, constant: inset),
                                     line.trailingAnchor.constraint(equalTo: holder.trailingAnchor, constant: inset > 0 ? -16 : 0),
                                     line.topAnchor.constraint(equalTo: holder.topAnchor),
                                     line.bottomAnchor.constraint(equalTo: holder.bottomAnchor),
                                     line.heightAnchor.constraint(equalToConstant: 1 / (NSScreen.main?.backingScaleFactor ?? 2))])
        return holder
    }

    private func quiet(_ text: String) -> NSTextField {
        let label = NSTextField(labelWithString: text)
        label.font = .systemFont(ofSize: 11)
        label.textColor = .secondaryLabelColor
        return label
    }

    private func mono(_ text: String) -> NSTextField {
        let label = NSTextField(labelWithString: text)
        label.font = .monospacedSystemFont(ofSize: 11, weight: .regular)
        label.textColor = .secondaryLabelColor
        return label
    }

    private func pin(_ view: NSView, to box: NSView) {
        view.translatesAutoresizingMaskIntoConstraints = false
        NSLayoutConstraint.activate([view.leadingAnchor.constraint(equalTo: box.leadingAnchor), view.trailingAnchor.constraint(equalTo: box.trailingAnchor),
                                     view.topAnchor.constraint(equalTo: box.topAnchor), view.bottomAnchor.constraint(equalTo: box.bottomAnchor)])
    }

    /// Keeps the window's center where it was, and on screen.
    private func resize(to size: NSSize) {
        guard !window.styleMask.contains(.fullScreen) else { return }  // full screen keeps the screen's size
        let old = window.frame
        var frame = window.frameRect(forContentRect: NSRect(origin: .zero, size: size))
        frame.origin = NSPoint(x: old.midX - frame.width / 2, y: old.maxY - frame.height)
        if let screen = (window.screen ?? NSScreen.main)?.visibleFrame {
            frame.origin.x = min(max(frame.origin.x, screen.minX), screen.maxX - frame.width)
            frame.origin.y = min(max(frame.origin.y, screen.minY), screen.maxY - frame.height)
        }
        window.setFrame(frame, display: true, animate: window.isVisible)
    }
}

/// A rounded fill in a color that follows the appearance, with an optional hairline edge.
final class Fill: NSView {
    var color: NSColor { didSet { needsDisplay = true } }
    var border = false { didSet { needsDisplay = true } }

    init(_ color: NSColor, radius: CGFloat) {
        self.color = color
        super.init(frame: .zero)
        wantsLayer = true
        layer?.cornerRadius = radius
        layer?.cornerCurve = .continuous
        layer?.masksToBounds = true
    }

    required init?(coder: NSCoder) { fatalError() }
    override var wantsUpdateLayer: Bool { true }
    override func updateLayer() {
        layer?.backgroundColor = color.cgColor
        layer?.borderWidth = border ? 1 / (window?.backingScaleFactor ?? 2) : 0
        layer?.borderColor = NSColor.separatorColor.cgColor
    }
}

/// Penumbra's two colors beside the system's: amber marks what is in motion; the flow is the header's dots.
func tone(_ light: UInt32, _ dark: UInt32, alpha: CGFloat = 1) -> NSColor {
    NSColor(name: nil) { appearance in
        let hex = appearance.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua ? dark : light
        return NSColor(srgbRed: CGFloat(hex >> 16 & 255) / 255, green: CGFloat(hex >> 8 & 255) / 255, blue: CGFloat(hex & 255) / 255, alpha: alpha)
    }
}
let amber = tone(0xd9700f, 0xff9f43)
/// The person's choice in Settings: follow the Mac, or always light or dark. Kept per profile, so a
/// throwaway profile's choice never changes the person's.
enum Theme: String, CaseIterable {
    case system, light, dark
    var title: String { ["Match System", "Light", "Dark"][Self.allCases.firstIndex(of: self) ?? 0] }
    var appearance: NSAppearance? { self == .system ? nil : NSAppearance(named: self == .light ? .aqua : .darkAqua) }
    static let file = supportDir.appendingPathComponent(profileFile("appearance", "txt"))
    static var chosen: Theme {
        get { (try? String(contentsOf: file, encoding: .utf8)).flatMap { Theme(rawValue: $0.trimmingCharacters(in: .whitespacesAndNewlines)) } ?? .system }
        set { try? Data(newValue.rawValue.utf8).write(to: file, options: .atomic) }
    }
}

let surface = tone(0xffffff, 0x0d0c12, alpha: 0.9)
/// The stage behind the field: the welcome's black, or paper in the light theme.
let night = tone(0xf4f3f8, 0x050507)
/// Quiet text: grey with a little of the field's violet.
let muted = tone(0x6b6977, 0x8f8c9e)
/// The field's violet as ink, for the one thing on a page that needs the person.
let ink = tone(0x5a4fc0, 0x8178dc)

/// A capsule button: ink on the page when it is the thing to do next, a quiet outline otherwise.
final class Pill: NSButton {
    var prominent = false { didSet { style() } }
    /// The page's own white (black in light), for the thing to do next where ink would be the only color.
    var solid = false { didSet { style() } }
    override var title: String { didSet { style() } }

    /// What a click does, for a pill made without a target.
    var act: (() -> Void)? {
        didSet { (target, action) = (self, #selector(click)) }
    }

    convenience init(_ title: String, target: AnyObject?, action: Selector?) {
        self.init(title: title, target: target, action: action)
        isBordered = false
        wantsLayer = true
        layer?.cornerCurve = .continuous
        style()
    }

    private func style() {
        attributedTitle = NSAttributedString(string: title, attributes: [.font: NSFont.systemFont(ofSize: 12, weight: .medium),
            .foregroundColor: prominent ? NSColor.white : solid ? night : NSColor.labelColor])
        contentTintColor = prominent ? .white : solid ? night : .labelColor
        needsDisplay = true
    }

    override var intrinsicContentSize: NSSize { NSSize(width: super.intrinsicContentSize.width + 22, height: 24) }
    override var wantsUpdateLayer: Bool { true }
    override func updateLayer() {
        layer?.cornerRadius = bounds.height / 2
        let fill = prominent ? ink : solid ? NSColor.labelColor : NSColor.labelColor.withAlphaComponent(0.06)
        layer?.backgroundColor = (isHighlighted ? fill.withAlphaComponent(prominent || solid ? 0.75 : 0.12) : fill).cgColor
        layer?.borderWidth = prominent || solid ? 0 : 1 / (window?.backingScaleFactor ?? 2)
        layer?.borderColor = NSColor.separatorColor.cgColor
    }

    // AppKit needs the outline of the custom bezel, including on buttons with an image.
    override var focusRingMaskBounds: NSRect { bounds }
    override func drawFocusRingMask() {
        NSBezierPath(roundedRect: bounds, xRadius: bounds.height / 2, yRadius: bounds.height / 2).fill()
    }

    @objc private func click() { act?() }
}

/// A card over the window's page, in its theme, where AppKit would put a sheet: the page dims and
/// takes no clicks until it goes. The list rebuilds its page as agents work, so the card follows the
/// window's content view instead of holding on to one.
final class Overlay: NSView {
    var dismiss: () -> Void = {}
    private let card: NSView
    private weak var focus: NSView?
    private var watch: NSKeyValueObservation?
    private var closing: NSObjectProtocol?

    init(_ content: NSView, label: String) {
        let box = Fill(tone(0xffffff, 0x050507), radius: 14)  // the page's own black
        box.border = true
        box.setAccessibilityElement(true)
        box.setAccessibilityRole(.group)
        box.setAccessibilityLabel(label)
        box.addSubview(content)
        content.translatesAutoresizingMaskIntoConstraints = false
        card = box
        super.init(frame: .zero)
        wantsLayer = true
        addSubview(box)
        box.translatesAutoresizingMaskIntoConstraints = false
        NSLayoutConstraint.activate([content.leadingAnchor.constraint(equalTo: box.leadingAnchor), content.trailingAnchor.constraint(equalTo: box.trailingAnchor),
                                     content.topAnchor.constraint(equalTo: box.topAnchor), content.bottomAnchor.constraint(equalTo: box.bottomAnchor),
                                     box.centerXAnchor.constraint(equalTo: centerXAnchor),
                                     box.topAnchor.constraint(equalTo: centerYAnchor, constant: -180)])  // grows down as its words change, never jumping
    }

    required init?(coder: NSCoder) { fatalError() }

    func show(in window: NSWindow, focus: NSView) {
        self.focus = focus
        attach(window)
        watch = window.observe(\.contentView) { [weak self] window, _ in self?.attach(window) }
        closing = NotificationCenter.default.addObserver(forName: NSWindow.willCloseNotification, object: window, queue: .main) { [weak self] _ in self?.close() }
        fade(to: 1)
    }

    func close() {
        guard watch != nil else { return }
        watch = nil
        closing.map(NotificationCenter.default.removeObserver)
        dismiss()
        fade(to: 0) { self.removeFromSuperview() }
    }

    private func attach(_ window: NSWindow) {
        guard let page = window.contentView, superview !== page else { return }
        translatesAutoresizingMaskIntoConstraints = false
        page.addSubview(self)
        NSLayoutConstraint.activate([leadingAnchor.constraint(equalTo: page.leadingAnchor), trailingAnchor.constraint(equalTo: page.trailingAnchor),
                                     topAnchor.constraint(equalTo: page.topAnchor), bottomAnchor.constraint(equalTo: page.bottomAnchor)])
        window.makeFirstResponder(focus)
    }

    private func fade(to alpha: CGFloat, then done: @escaping () -> Void = {}) {
        guard !NSWorkspace.shared.accessibilityDisplayShouldReduceMotion else { alphaValue = alpha; return done() }
        if alpha > 0 { alphaValue = 0 }
        NSAnimationContext.runAnimationGroup({ $0.duration = 0.18; animator().alphaValue = alpha }, completionHandler: done)
    }

    override var mouseDownCanMoveWindow: Bool { false }
    override func cancelOperation(_ sender: Any?) { close() }
    override func mouseDown(with event: NSEvent) {
        if !card.frame.contains(convert(event.locationInWindow, from: nil)) { close() }
    }
    override func scrollWheel(with event: NSEvent) {}
    override var wantsUpdateLayer: Bool { true }
    override func updateLayer() { layer?.backgroundColor = night.withAlphaComponent(0.8).cgColor }
}

/// A text field in the window's theme: a quiet well with a hairline edge that takes the accent while typing.
final class Entry: NSView, NSTextFieldDelegate {
    let text = Field(string: "")
    var changed: () -> Void = {}
    var returned: () -> Void = {}
    var escaped: () -> Void = {}
    private var editing = false { didSet { needsDisplay = true } }

    final class Field: NSTextField {
        var editing: (Bool) -> Void = { _ in }
        override func becomeFirstResponder() -> Bool {
            let ok = super.becomeFirstResponder()
            if ok { editing(true) }
            (currentEditor() as? NSTextView)?.insertionPointColor = ink  // not the system's blue
            return ok
        }
        override func textDidEndEditing(_ notification: Notification) {
            super.textDidEndEditing(notification)
            editing(false)
        }
    }

    init(_ placeholder: String) {
        super.init(frame: .zero)
        wantsLayer = true
        layer?.cornerRadius = 8
        layer?.cornerCurve = .continuous
        text.isBordered = false
        text.drawsBackground = false
        text.focusRingType = .none
        text.font = .systemFont(ofSize: 13)
        text.placeholderAttributedString = NSAttributedString(string: placeholder, attributes: [.foregroundColor: NSColor.tertiaryLabelColor, .font: NSFont.systemFont(ofSize: 13)])
        text.cell?.isScrollable = true
        text.cell?.wraps = false
        text.editing = { [weak self] in self?.editing = $0 }
        text.delegate = self
        addSubview(text)
        text.translatesAutoresizingMaskIntoConstraints = false
        NSLayoutConstraint.activate([text.leadingAnchor.constraint(equalTo: leadingAnchor, constant: 10), text.trailingAnchor.constraint(equalTo: trailingAnchor, constant: -10),
                                     text.centerYAnchor.constraint(equalTo: centerYAnchor), heightAnchor.constraint(equalToConstant: 32)])
    }

    required init?(coder: NSCoder) { fatalError() }

    func focus() {
        window?.makeFirstResponder(text)
        text.currentEditor()?.selectedRange = NSRange(location: text.stringValue.utf16.count, length: 0)
    }

    func controlTextDidChange(_ notification: Notification) { changed() }
    func control(_ control: NSControl, textView: NSTextView, doCommandBy command: Selector) -> Bool {
        switch command {
        case #selector(NSResponder.insertNewline(_:)): returned()
        case #selector(NSResponder.cancelOperation(_:)): escaped()
        default: return false
        }
        return true
    }

    override func mouseDown(with event: NSEvent) { focus() }
    override var wantsUpdateLayer: Bool { true }
    override func updateLayer() {
        layer?.backgroundColor = NSColor.labelColor.withAlphaComponent(editing ? 0.06 : 0.04).cgColor
        layer?.borderWidth = editing ? 1 : 1 / (window?.backingScaleFactor ?? 2)
        layer?.borderColor = (editing ? ink : NSColor.separatorColor).cgColor
    }
}

/// A row that lights up faintly under the pointer.
private final class Hover: NSView {
    private var inside = false { didSet { needsDisplay = true } }

    init() {
        super.init(frame: .zero)
        wantsLayer = true
    }

    required init?(coder: NSCoder) { fatalError() }
    override var wantsUpdateLayer: Bool { true }
    override func updateLayer() { layer?.backgroundColor = inside ? NSColor.labelColor.withAlphaComponent(0.04).cgColor : nil }
    override func updateTrackingAreas() {
        super.updateTrackingAreas()
        trackingAreas.forEach(removeTrackingArea)
        addTrackingArea(NSTrackingArea(rect: .zero, options: [.mouseEnteredAndExited, .activeAlways, .inVisibleRect], owner: self))
    }
    override func mouseEntered(with event: NSEvent) { inside = true }
    override func mouseExited(with event: NSEvent) { inside = false }
}

/// Removes the cookies within a site's domain from this profile's store.
func removeCookies(of site: Site, done: @escaping (Int) -> Void) {
    store.httpCookieStore.getAllCookies { cookies in
        let doomed = cookies.filter { $0.within(site.domain) }
        let group = DispatchGroup()
        for cookie in doomed {
            group.enter()
            store.httpCookieStore.delete(cookie) { group.leave() }
        }
        group.notify(queue: .main) { persist { done(doomed.count) } }
    }
}

/// The landing page a save left behind, loaded once in a hidden view with the profile's cookies —
/// never in a window, never a tab — and its host, path and password field read at the first
/// didFinish. Nil when it never answers: a timeout or a failed load is not a sign-in.
private final class SaveProbe: NSObject, WKNavigationDelegate {
    private static var running: Set<SaveProbe> = []  // the view holds its delegate weakly: kept until it answers
    private let web = WKWebView(frame: .zero, configuration: configuration())
    private let done: ([String: Any]?) -> Void
    private let asked = Race()
    private let settled = Race()

    private init(_ url: URL, _ done: @escaping ([String: Any]?) -> Void) {
        self.done = done
        super.init()
        web.navigationDelegate = self
        web.load(URLRequest(url: url))
        DispatchQueue.main.asyncAfter(deadline: .now() + 20) { [weak self] in self?.finish(nil) }
    }

    /// Loads the landing page once, in a hidden view kept until it answers.
    static func run(_ url: URL, done: @escaping ([String: Any]?) -> Void) {
        running.insert(SaveProbe(url, done))
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        guard asked.win() else { return }  // the first didFinish reads the page: a redirect's later ones would read too late
        webView.evaluateJavaScript("({host: location.hostname, path: location.pathname, passwordField: !!document.querySelector(\"input[type=password]\")})") { [weak self] value, _ in
            self?.finish(value as? [String: Any])
        }
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) { finish(nil) }
    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) { finish(nil) }

    private func finish(_ page: [String: Any]?) {
        guard settled.win() else { return }  // the first answer wins, whatever it was: timeout, failure or the page
        SaveProbe.running.remove(self)
        web.stopLoading()
        web.navigationDelegate = nil
        done(page)
    }
}

/// What --save saved, checked before answering: the entry, whether its cookie is session-only, and
/// whether the page the person landed on is still signed in — on the site, off any sign-in page,
/// with no password field. Only its host, path and booleans: never the page's text or title.
func verifySave(_ name: String, file: URL, reply: @escaping Reply) {
    guard let entry = (try? readSites(file))?.first(where: { $0.name.caseInsensitiveCompare(name) == .orderedSame }) else {
        return reply(.failure(UmbraError(1, "could not read \(name) saved in \(file.path)")))
    }
    withCookiesLoaded {
        store.httpCookieStore.getAllCookies { cookies in
            // keepSession has already given a session cookie an expiry by now; Converted remembers which.
            let converted = Converted.load()
            let sessionOnly = entry.cookie.map { cookie in
                cookies.contains { $0.name == cookie && $0.within(entry.domain) && ($0.isSessionOnly || converted[Converted.key($0)] != nil) }
            } ?? false
            guard let landing = SignInWindow.landed[name] ?? URL(string: entry.login) else {
                return settle(entry, file, nil, sessionOnly, reply: reply)
            }
            SaveProbe.run(landing) { settle(entry, file, $0, sessionOnly, reply: reply) }
        }
    }
}

/// Answers a --save: what it saved, and whether the sign-in stuck.
private func settle(_ entry: Site, _ file: URL, _ page: [String: Any]?, _ sessionOnly: Bool, reply: @escaping Reply) {
    let host = page?["host"] as? String ?? ""
    let path = page?["path"] as? String ?? ""
    let onSite = host == entry.domain || host.hasSuffix("." + entry.domain)
    let offLogin = path.firstMatch(of: #/login|log-in|signin|sign-in|sso|auth|saml/#.ignoresCase()) == nil
    let passwordField = page?["passwordField"] as? Bool ?? false
    let signedIn = onSite && offLogin && !passwordField
    var saved: [String: Any] = ["name": entry.name, "domain": entry.domain, "login": entry.login]
    if let cookie = entry.cookie { saved["cookie"] = cookie }
    if let probe = entry.probe { saved["probe"] = probe }
    let values: [String: Any] = ["saved": saved, "sessionOnly": sessionOnly, "keepSession": entry.keepSession == true,
                                 "page": ["host": host, "path": path, "onSite": onSite, "offLogin": offLogin,
                                          "passwordField": passwordField, "signedIn": signedIn]]
    var lines = signedIn ? ["\(entry.name): signed in"] : []
    lines.append("Saved \(entry.name): \(entry.domain), \(entry.login), " + (entry.cookie.map { "cookie \($0)" } ?? "no cookie learned"))
    if signedIn {
        lines.append("Signed in: \(host)\(path) stayed on the site, off any sign-in page, with no password field")
    } else {
        lines.append("The sign-in didn't stick: \(host)\(path) is a sign-in page")
        lines.append("Sign in again: umbra sign-in '\(entry.name)'")
    }
    if sessionOnly, let cookie = entry.cookie {
        lines.append("\(cookie) is session-only: keepSession is on for \(entry.name) in \(file.path), so the sign-in outlives Umbra quitting")
    }
    lines.append("For a site that signs you out when idle: umbra keep-signed-in '\(entry.name)'")
    let text = lines.joined(separator: "\n")
    guard signedIn else { return reply(.failure(UmbraError(3, text, details: values))) }
    var answer = values
    answer["text"] = text
    reply(.success(answer))
}

func signInCommands() -> [Command] {
    [
        Command(name: "sign-in", help: "Show the person Umbra's sign-in window. Activity shows which reads stopped at a sign-in check and links to Accounts. With site names or login URLs, it opens each one still signed out and answers once all are signed in (exit 3 if the window is closed first); a site already signed in answers at once and is never shown. With no sites, the window lists every site.",
                params: [Param(name: "sites", kind: .array, help: "Site names from the sites file, or login URLs", positional: true),
                         Param(name: "save", kind: .string, help: "Add the one site named (a login URL, the site's address such as github.com, or a well-known name such as GitHub) to the sites file under this name, as the window's Add Account does: Umbra finds its login page, learns its sign-in cookie, and agents can use it")],
                usesTab: false, timeout: 900, deadlineError: { args in
                    let names = args.strings("sites").map { name in
                        name.contains("://") ? URL(string: name)?.host ?? "requested site" : String(name.prefix(128))
                    }
                    return UmbraError(2, "sign-in exceeded its request deadline while waiting for \(names.isEmpty ? "the requested sites" : names.joined(separator: ", "))")
                }) { args, engine, reply in
            let names = args.strings("sites")
            let file = args.string("sitesFile").map { URL(fileURLWithPath: $0) } ?? sitesFile  // the caller's, like cwd
            requestSitesFiles.insert(file)  // its keepSession sites are kept too
            guard let operation = args.operation else { return reply(.failure(UmbraError(1, "sign-in ran outside a request"))) }
            let active = { engine.runtime.isActive(operation) }
            // --save answers with what it saved and whether the sign-in stuck: its success goes through the check.
            let answer: Reply = { result in
                if case .success = result, let save = args.string("save") { return verifySave(save, file: file, reply: reply) }
                reply(result)
            }
            let go = { (names: [String], site: String?) in
                guard active() else { return }
                switch resolveSites(names, file: file) {
                case .failure(let error): reply(.failure(error))
                case .success(var chosen):
                    if let site { chosen = chosen.map { Site(name: $0.name, domain: site, login: $0.login) } }
                    SignInWindow.request(chosen, names: names, save: args.string("save"), file: file,
                                         opensApp: args.bool("_opensApp"), timeout: args.number("timeout") ?? 900,
                                         active: active, onWaiter: { id in
                        engine.runtime.onCancel(operation) { SignInWindow.cancel(id) }
                    }, reply: answer)
                }
            }
            // An account being added may be named by its address or a well-known name: find its login page first.
            guard args.string("save") != nil, names.count == 1 else { return go(names, nil) }
            // A listed site, by its name, its address or a bare name for it ("github"), is one --save refuses:
            // never a page to look up on the web.
            let listed = (try? readSites(file)) ?? []
            if listed.contains(where: { $0.name.caseInsensitiveCompare(names[0]) == .orderedSame }) { return go(names, nil) }
            if let url = LoginPage.address(names[0], used: listed.map(\.domain)), listed.contains(where: { $0.owns(url) }) { return go([url.absoluteString], nil) }
            LoginPage.find(names[0], used: Habits.sites().sorted { $0.uses > $1.uses }.map(\.address), still: active) { go([$0.link], $0.site) }
        },
        Command(name: "sign-out", help: "Remove a site's cookies from this profile, so its next sign-in starts fresh. The person's sign-in is gone afterwards: ask them first.",
                params: [Param(name: "site", kind: .string, help: "A site name from the sites file, or a domain", required: true, positional: true)],
                usesTab: false, mcp: false) { args, _, reply in
            let name = args.string("site") ?? ""
            let file = args.string("sitesFile").map { URL(fileURLWithPath: $0) } ?? sitesFile
            let known = (try? readSites(file)) ?? []
            guard let site = known.first(where: { $0.name.caseInsensitiveCompare(name) == .orderedSame })
                ?? (name.contains(".") ? Site(name: name, domain: name, login: "https://\(name)/") : nil) else {
                return reply(.failure(UmbraError(64, "no site named \(name) in \(file.path); name one (\(known.map(\.name).joined(separator: ", "))) or a domain")))
            }
            removeCookies(of: site) { count in
                SignInWindow.forget(site)
                reply(.success(["site": site.name, "removed": count, "text": "signed out of \(site.name) (\(count) cookie\(count == 1 ? "" : "s") removed)"]))
            }
        },
    ]
}

extension SignInWindow {
    /// After a sign-out from the command line, the open window shows the site signed out.
    static func forget(_ site: Site) {
        left.insert(site.name)
        guard let shown, shown.states[site.name] != nil else { return }
        shown.update([site.name: .no])
    }
}

func printCookies(_ domain: String?) {
    store.httpCookieStore.getAllCookies { cookies in
        for cookie in cookies.sorted(by: { ($0.bareDomain, $0.name) < ($1.bareDomain, $1.name) })
        where domain.map(cookie.within) ?? true {
            let expiry = cookie.expiresDate.map { ISO8601DateFormatter().string(from: $0) } ?? "session"
            print("\(cookie.name)\t\(cookie.domain)\t\(expiry)")
        }
        exit(0)
    }
}

extension SignInWindow: NSToolbarDelegate {
    private static let leave = NSToolbarItem.Identifier("leave")

    func toolbar(_ toolbar: NSToolbar, itemForItemIdentifier identifier: NSToolbarItem.Identifier,
                 willBeInsertedIntoToolbar flag: Bool) -> NSToolbarItem? {
        let item = NSToolbarItem(itemIdentifier: identifier)
        item.target = self
        item.action = #selector(back(_:))
        item.isBordered = true
        if let site = current, !site.checkable {  // nothing to check: the person says when they're done
            item.title = "Done"
            item.label = "Done"
            if #available(macOS 26, *) { item.style = .prominent; item.backgroundTintColor = ink }
        } else {
            item.image = NSImage(systemSymbolName: "chevron.backward", accessibilityDescription: "Sites")
            item.label = "Sites"
            item.toolTip = "Back to your sites"
            item.isNavigational = true
        }
        return item
    }

    func toolbarDefaultItemIdentifiers(_ toolbar: NSToolbar) -> [NSToolbarItem.Identifier] { [SignInWindow.leave] }
    func toolbarAllowedItemIdentifiers(_ toolbar: NSToolbar) -> [NSToolbarItem.Identifier] { [SignInWindow.leave] }
}

/// A document view that lays out from the top, as a page reads.
final class Flipped: NSView { override var isFlipped: Bool { true } }
