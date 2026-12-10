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
        return url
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
    try withSitesFileLock(file) { try saveSiteWhileLocked(site, to: $0, onlyIfSaved: onlyIfSaved) }
}

/// Profiles may share a sites file. Lock its canonical path across reads and atomic replacements.
func withSitesFileLock<T>(_ file: URL, _ edit: (URL) throws -> T) throws -> T {
    let file = file.resolvingSymlinksInPath()
    let directory = file.deletingLastPathComponent()
    try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
    let lock = directory.appendingPathComponent(".\(file.lastPathComponent).lock")
    let fd = open(lock.path, O_RDWR | O_CREAT | O_CLOEXEC | O_NOFOLLOW, 0o600)
    guard fd >= 0 else { throw UmbraError(1, "could not open the sites lock for \(file.path): \(String(cString: strerror(errno)))") }
    defer { close(fd) }
    while flock(fd, LOCK_EX) != 0 {
        guard errno == EINTR else { throw UmbraError(1, "could not lock \(file.path): \(String(cString: strerror(errno)))") }
    }
    return try edit(file)
}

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
    /// Sites (or, for a bare visit, URLs) whose latest request got an answer: the site was reached, even if the answer settled nothing.
    static var heard: Set<String> = []
    private let web = WKWebView(frame: .zero, configuration: configuration())
    private let target: URL
    private let site: String?
    private var done: ((Signed) -> Void)?

    /// One check of a site at a time: a refresh in progress (or another check) finishes first.
    static func run(_ site: Site, done: @escaping (Signed) -> Void) {
        SiteLock.run(site.name) { release in runNow(site) { release(); done($0) } }
    }

    /// The check itself, for a caller already holding the site's lock.
    static func runNow(_ site: Site, done: @escaping (Signed) -> Void) {
        let done = { (result: Signed) in
            if result != .unknown { why[site.name] = nil }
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

    /// A request for the URL, cancelled once the site answers, whatever it answers.
    static func visit(_ url: URL, done: @escaping (_ reached: Bool) -> Void) {
        running.insert(Check(url, nil) { _ in done(heard.remove(url.absoluteString) != nil) })
    }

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
        decisionHandler(.cancel)
        Check.heard.insert(site ?? target.absoluteString)
        // Redirected (to a login page, say) or refused means signed out, whatever that page answered;
        // any other answer (a 503, a 429, a bot check) can't tell.
        let redirected = navigationResponse.response.url?.path != target.path
        finish(redirected || [401, 403].contains(status) ? .no : (200..<300).contains(status) ? .yes : .unknown, "HTTP \(status)")
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        finish(.unknown, error.localizedDescription)
    }
}

/// How a site's page looks to someone who may already be signed in: a site takes a signed-in
/// person off its login page into itself, or offers them a way to sign out, and keeps anyone else
/// at a sign-in step.
enum Landing {
    private static let steps = #/log-?[io]n|sign-?in|sign_in|sso|saml|oauth|openid|auth|session|password|verif|mfa|2fa|two-?factor|otp|challenge|checkpoint|consent|captcha/#.ignoresCase()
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
                   .some(e => shown(e) && /^(log|sign) ?-?(out|off)$/i.test((e.innerText || e.value || '').trim()))];
        })()
        """#

    /// .yes on one of the site's own pages that asks for no password and either offers to sign out
    /// (a site may keep someone signed in on its login page, as WRDS does) or has moved off the login
    /// page to one that isn't a sign-in step; .no on anything else; nil while the page is still loading.
    static func look(_ web: WKWebView, _ site: Site, done: @escaping (Signed?) -> Void) {
        web.evaluateJavaScript(script, in: nil, in: .defaultClient) { result in
            guard case .success(let value) = result, let parts = value as? [Any], parts.count == 4, parts[1] as? Bool == true,
                  let url = (parts[0] as? String).flatMap(URL.init(string:)) else { return done(nil) }
            let login = URL(string: site.login)?.path ?? ""
            let moved = url.path.trimmingCharacters(in: ["/"]) != login.trimmingCharacters(in: ["/"])
            let inside = parts[3] as? Bool == true || moved && url.path.firstMatch(of: steps) == nil
            done(parts[2] as? Bool != true && site.owns(url) && inside ? .yes : .no)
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
      post('doc');
      const fetch0 = window.fetch;
      if (fetch0) window.fetch = function (...args) {
        post('start');
        return fetch0.apply(this, args).then(response => {
          const end = () => post('end');
          try {
            const body = response.clone().body;
            if (body) body.pipeTo(new WritableStream()).then(end, end);
            else end();
          } catch { end(); }
          return response;
        }, error => { post('end'); throw error; });
      };
      const send0 = XMLHttpRequest.prototype.send;
      XMLHttpRequest.prototype.send = function (...args) {
        post('start');
        const end = () => post('end');
        this.addEventListener('loadend', end, {once: true});
        try { return send0.apply(this, args); }
        catch (error) { this.removeEventListener('loadend', end); end(); throw error; }
      };
    })();
    """#

    var inflight = 0

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        switch message.body as? String {
        case "start": inflight += 1
        case "end": inflight = max(0, inflight - 1)
        case "doc" where message.frameInfo.isMainFrame: inflight = 0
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
    private var seen: (look: Signed, times: Int)?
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
            self.answer = times >= (look == .yes ? 4 : 10) ? (look, nil) : nil
        }
    }

    private func finish(_ result: Signed, _ reason: String? = nil) {
        guard let done else { return }
        self.done = nil
        timer?.invalidate()
        web.stopLoading()
        DispatchQueue.main.async { Arrival.running.remove(self) }  // not inside a WebKit callback
        done(result, reason)
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        if (error as NSError).code != NSURLErrorCancelled { finish(.unknown, "the page failed to load") }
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
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        if (error as NSError).code != NSURLErrorCancelled { finish(.unknown, "the page failed to load") }
    }
}

final class SignInWindow: NSObject, NSWindowDelegate, WKNavigationDelegate, WKUIDelegate, WKHTTPCookieStoreObserver {
    static var shown: SignInWindow?
    /// Whether a handoff window is up; set by the daemon, which owns the tabs.
    static var handingOff: () -> Bool = { false }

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
    private var arrived = 0                    // looks in a row at a page a site with no check moved on to
    private var verifying = false
    private var verifiedAt = Date.distantPast
    private var refreshed = Date.distantPast
    private var baseline: Set<String>?         // their domain's cookie names once the login page loaded
    private var rows: [String: (mark: NSTextField, label: NSTextField, detail: NSView, why: NSTextField, column: NSView, button: Pill)] = [:]
    private var summary: NSTextField?
    static weak var engine: Engine?            // the daemon's, for Home, Now and Activity
    private var section = Section.home
    private var tick: Timer?
    private var activityMark = ""              // what the Activity page last showed
    private var nowHolder: NSStackView?
    private var sidebar: Sidebar?
    private var hero: (flow: Flow, title: NSTextField, line: NSTextField)?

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
                Welcome.show(welcome) { [weak sign] in sign?.present() }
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
        Check.run(site) { state in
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
        for (name, state) in found where states[name] != nil { states[name] = state }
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
            self.arrived = look == .yes ? self.arrived + 1 : 0
            if self.arrived == 4 { self.signedIn(site) }
        }
    }

    func cookiesDidChange(in cookieStore: WKHTTPCookieStore) {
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

    func present() {
        Welcome.close()
        // Someone opening the window sees an answer at most an hour old, not the daemon's daily one.
        Updates.checkIfDue(every: 3600) { [weak self] in if let self, self.page == nil, Updates.available != nil { self.showList() } }
        if unseen {
            window.alphaValue = 0
            window.ignoresMouseEvents = true
            window.collectionBehavior = [.canJoinAllSpaces]
            return window.orderFrontRegardless()
        }
        NSApp.setActivationPolicy(.regular)  // a Dock icon and a menu bar while the window is up
        installMenus()
        window.makeKeyAndOrderFront(nil)
        window.orderFrontRegardless()
        NSApp.activate(ignoringOtherApps: true)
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
        if let site = current, !site.checkable {  // a URL or an added account: Done ends it
            pending.removeAll { $0 == site.name }
            finished.insert(site.name)
            closePage()
            return learn(site) {
                guard let now = self.sites.first(where: site.matches) else { return }
                self.states[site.name] = .checking
                self.paint(now)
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
    /// and opens its login page.
    @objc private func addAccount(_ sender: Any?) {
        let link = NSComboBox(string: "")
        link.placeholderString = "github.com, or a login link"
        link.addItems(withObjectValues: LoginPage.known.map(\.name))
        link.completes = true
        link.numberOfVisibleItems = 8
        let name = NSTextField(string: "")
        name.placeholderString = "Name (optional)"
        let preview = NSTextField(labelWithString: "")
        preview.font = .systemFont(ofSize: NSFont.smallSystemFontSize)
        preview.textColor = .secondaryLabelColor
        preview.lineBreakMode = .byTruncatingMiddle
        for field in [link, name, preview] { field.widthAnchor.constraint(equalToConstant: 300).isActive = true }
        let fields = NSStackView(views: [link, name, preview])
        fields.orientation = .vertical
        fields.alignment = .leading
        fields.spacing = 8
        fields.frame = NSRect(x: 0, y: 0, width: 300, height: 78)
        let file = self.file.resolvingSymlinksInPath()
        // Where each text's sign-in starts, found once: a site's home page is fetched to find it.
        var found: [String: LoginPage.Found] = [:]
        var waiting: DispatchWorkItem?
        let site = { (found: LoginPage.Found) in
            account(link: found.link, name: name.stringValue.isEmpty ? found.name : name.stringValue, site: found.site, file: file)
        }
        // As the person types, says what Add will list and which page it opens, or why it can't.
        let show = {
            waiting?.cancel()
            let text = link.stringValue.trimmingCharacters(in: .whitespaces)
            if text.isEmpty { return preview.stringValue = "" }
            guard LoginPage.lookup(text) != nil || webLink(text) != nil else { return preview.stringValue = "Type the site's address, such as github.com" }
            guard LoginPage.lookup(text) != nil || LoginPage.complete(text) else { return preview.stringValue = "" }  // still typing the address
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
            let work = DispatchWorkItem { LoginPage.find(text) { if link.stringValue.trimmingCharacters(in: .whitespaces) == text { say($0) } } }
            waiting = work
            DispatchQueue.main.asyncAfter(deadline: .now() + 1.0, execute: work)  // a pause, so half-typed hosts aren't fetched
        }
        let watchers = [link, name].map {
            NotificationCenter.default.addObserver(forName: NSControl.textDidChangeNotification, object: $0, queue: .main) { _ in show() }
        } + [NotificationCenter.default.addObserver(forName: NSComboBox.selectionDidChangeNotification, object: link, queue: .main) { _ in
            DispatchQueue.main.async(execute: show)  // the field takes the picked item after this notice
        }]
        let alert = NSAlert()
        alert.messageText = "Add an account"
        alert.informativeText = "Type the site's address or pick one below; Umbra finds its login page. A login link works too. You sign in once; Umbra remembers it, and agents can use it."
        alert.accessoryView = fields
        alert.addButton(withTitle: "Add")
        alert.addButton(withTitle: "Cancel")
        alert.window.initialFirstResponder = link
        alert.beginSheetModal(for: window) { response in
            watchers.forEach(NotificationCenter.default.removeObserver)
            waiting?.cancel()
            guard response == .alertFirstButtonReturn else { return }
            let text = link.stringValue.trimmingCharacters(in: .whitespaces)
            if let result = found[text] { return self.added(site(result), file) }
            LoginPage.find(text) { self.added(site($0), file) }
        }
    }

    /// Lists an account the person added and opens its login page, or says why it can't be added.
    private func added(_ result: Result<Site, UmbraError>, _ file: URL) {
        switch result {
        case .failure(let error):
            let problem = NSAlert()
            problem.messageText = "Couldn't add that account"
            problem.informativeText = error.message
            problem.beginSheetModal(for: self.window)
        case .success(let site):
            do {
                if let error = self.rowConflict(site, from: file) { throw error }
                try saveSite(site, to: file)
            } catch {
                let problem = NSAlert()
                problem.messageText = "Couldn't add that account"
                problem.informativeText = (error as? UmbraError)?.message ?? error.localizedDescription
                return problem.beginSheetModal(for: self.window)
            }
            self.learning.insert(site.name)
            self.pinned = true
            self.add([site], sources: [file], known: [site.name: .unknown])
            self.begin(site)
        }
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

    /// Asks GitHub now, whenever it last asked. A newer release shows the Update banner on Home;
    /// otherwise the button says this one is current.
    @objc private func checkForUpdates(_ sender: NSButton) {
        guard let source = releasesURL(asked: false) else { return }
        sender.isEnabled = false
        sender.title = "Checking…"
        Updates.check(source) { result in
            DispatchQueue.main.async {
                sender.isEnabled = true
                switch result {
                case .success(let release) where isNewer(release.version, than: thisVersion):
                    self.section = .home
                    if self.page == nil { self.showList() }
                case .success:
                    sender.title = "Umbra \(thisVersion) is up to date"
                case .failure(let error):
                    sender.title = "Check for Updates"
                    let problem = NSAlert()
                    problem.messageText = "Couldn't check for updates"
                    problem.informativeText = error.message
                    problem.beginSheetModal(for: self.window)
                }
            }
        }
    }

    @objc private func toggleAuto(_ sender: NSButton) {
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
                cleanupError = try withSitesFileLock(file) { file in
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

    // MARK: Layout

    private let width: CGFloat = 640
    private var titlebar: CGFloat { window.frame.height - window.contentLayoutRect.height }

    private func showList() {
        rows = [:]
        tick?.invalidate()
        window.toolbar = nil
        window.styleMask.insert(.fullSizeContentView)
        window.titlebarAppearsTransparent = true
        window.titleVisibility = .hidden
        window.subtitle = ""
        let engine = SignInWindow.engine

        let updates: NSView? = releasesURL(asked: false) != nil && installable ? {
            let box = NSButton(checkboxWithTitle: "Install updates automatically", target: self, action: #selector(toggleAuto(_:)))
            box.state = Updates.auto ? .on : .off
            box.font = .systemFont(ofSize: 11)
            box.toolTip = "Umbra installs a new release by itself once agents have left it idle"
            let check = Pill("Check for Updates", target: self, action: #selector(checkForUpdates(_:)))
            let both = NSStackView(views: [check, box])
            both.orientation = .vertical
            both.alignment = .leading
            both.spacing = 8
            return both
        }() : nil
        let counts: [Section: Int] = [.recipes: Recipes.all().count, .activity: Activity.count]
        let side = Sidebar(selected: section, counts: counts, status: liveStatus(engine), extra: updates)
        side.pick = { [weak self] picked in self?.section = picked; self?.showList() }
        RecipeActions.shared.refresh = { [weak self] in if self?.page == nil { self?.showList() } }

        var page: [NSView] = []
        let heading: NSView
        switch section {
        case .home:
            let flow = Flow()
            flow.live = !working(engine).isEmpty
            let title = NSTextField(labelWithString: "")
            title.font = .systemFont(ofSize: 30, weight: .semibold)
            let line = NSTextField(labelWithString: "")
            line.font = .systemFont(ofSize: 13)
            line.textColor = .secondaryLabelColor
            hero = (flow, title, line)
            let words = NSStackView(views: [title, line])
            words.orientation = .vertical
            words.alignment = .leading
            words.spacing = 4
            for view in [flow, words] {
                view.translatesAutoresizingMaskIntoConstraints = false
            }
            let band = NSView()
            band.addSubview(flow)
            band.addSubview(words)
            pin(flow, to: band)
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
            let learned = recipeList()
            if !learned.isEmpty {
                let all = Pill("All Learned", target: self, action: #selector(allRecipes(_:)))
                let holder = NSStackView()
                holder.orientation = .vertical
                holder.spacing = 0
                for (i, recipe) in learned.prefix(3).enumerated() {
                    if i > 0 { holder.addArrangedSubview(hairline(inset: 0)) }
                    holder.addArrangedSubview(recipeRow(recipe, steps: false))
                }
                for view in holder.arrangedSubviews { view.widthAnchor.constraint(equalTo: holder.widthAnchor).isActive = true }
                page.append(card("Learned", trailing: all, holder))
            }
        case .recipes, .habits, .activity:
            let title = NSTextField(labelWithString: section.rawValue)
            title.font = .systemFont(ofSize: 24, weight: .semibold)
            let note = NSTextField(labelWithString: ["What Umbra learned by watching your agents. A task done the same way twice replays without them deciding each step, checks every step, and repairs itself when a page changes.",
                                                     "Which sites this profile opens and when, so Umbra can have them ready.",
                                                     "Every command agents sent, kept 30 days: what ran and how it ended, never what was typed."][[Section.recipes, .habits, .activity].firstIndex(of: section)!])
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
            page += section == .recipes ? recipesPage() : section == .habits ? habitsPage() : activityPage(engine)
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

        let column = NSStackView(views: [heading] + page)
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
        NSLayoutConstraint.activate([column.leadingAnchor.constraint(equalTo: document.leadingAnchor), column.trailingAnchor.constraint(equalTo: document.trailingAnchor),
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
        for view in [side, scroll] as [NSView] {
            view.translatesAutoresizingMaskIntoConstraints = false
            root.addSubview(view)
        }
        NSLayoutConstraint.activate([side.leadingAnchor.constraint(equalTo: root.leadingAnchor), side.topAnchor.constraint(equalTo: root.topAnchor),
                                     side.bottomAnchor.constraint(equalTo: root.bottomAnchor),
                                     scroll.leadingAnchor.constraint(equalTo: side.trailingAnchor), scroll.trailingAnchor.constraint(equalTo: root.trailingAnchor),
                                     scroll.topAnchor.constraint(equalTo: root.topAnchor), scroll.bottomAnchor.constraint(equalTo: root.bottomAnchor),
                                     root.widthAnchor.constraint(equalToConstant: 1000), root.heightAnchor.constraint(equalToConstant: 680)])
        sidebar = side
        window.title = "Umbra"
        window.styleMask.remove(.resizable)
        window.contentView = root
        resize(to: NSSize(width: 1000, height: 680))
        for site in sites { paint(site) }
        count()
        // Now, the hero and the record follow the agents while the window is up.
        tick = Timer.scheduledTimer(withTimeInterval: 2, repeats: true) { [weak self] _ in self?.follow() }
    }

    /// Home's Accounts card: every site, what needs the person first, Add Account, and the file.
    private func accounts() -> NSView {
        let tally = NSTextField(labelWithString: "")
        tally.font = .systemFont(ofSize: 12)
        summary = tally
        let add = Pill("Add Account…", target: self, action: #selector(addAccount(_:)))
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
            list.addArrangedSubview(row(site, kept: saved.map { $0.keepSignedIn == true }))
        }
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
        let learned = Recipes.all().values.filter { $0["paused"] as? Bool != true }.count
        hero.flow.live = !jobs.isEmpty
        hero.title.stringValue = jobs.isEmpty ? "Ready when your agents are" : jobs.count == 1 ? "Working on 1 command" : "Working on \(jobs.count) commands"
        hero.line.stringValue = ["\(tabs) invisible tab\(tabs == 1 ? "" : "s") open",
                                 sites.isEmpty ? "no accounts yet" : "\(signed) of \(sites.count) accounts signed in",
                                 learned > 0 ? "\(learned) task\(learned == 1 ? "" : "s") learned" : nil].compactMap { $0 }.joined(separator: "  ·  ")
    }

    /// Every two seconds while the window lists: the hero's words, Now, the sidebar's status and the record.
    private func follow() {
        guard page == nil, window.isVisible else { return }
        switch section {
        case .home:
            narrate()
            if let now = nowHolder {
                now.arrangedSubviews.forEach { $0.removeFromSuperview() }
                now.addArrangedSubview(nowStrip(SignInWindow.engine))
            }
        case .activity:
            let mark = "\(Activity.count) \(working(SignInWindow.engine).count)"  // rebuilt only when it changed, so the scroll stays put
            if mark != activityMark { activityMark = mark; showList() }
        default: break
        }
    }

    @objc private func allRecipes(_ sender: Any?) {
        section = .recipes
        showList()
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
        rows[site.name] = (mark, label, detail, why, column, button)
        return row
    }

    private func menu(_ site: Site, kept: Bool?) -> NSMenu {
        let menu = NSMenu()
        let image = NSImage(systemSymbolName: "ellipsis", accessibilityDescription: "More")?
            .withSymbolConfiguration(NSImage.SymbolConfiguration(pointSize: 13, weight: .medium).applying(.init(hierarchicalColor: .tertiaryLabelColor)))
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
        row.button.prominent = state == .no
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
        window.styleMask.remove(.fullSizeContentView)
        window.styleMask.insert(.resizable)
        window.titlebarAppearsTransparent = false
        window.titleVisibility = .visible
        window.title = "Sign in to \(site.name)"
        window.subtitle = site.checkable ? "This page closes as soon as you're signed in."
            : learning.contains(site.name) ? "Sign in, then click Done. Umbra remembers this account."
            : "This page closes once you're signed in, or click Done."
        let leave = toolbar(NSToolbar(identifier: "page"), itemForItemIdentifier: SignInWindow.leave, willBeInsertedIntoToolbar: true)
        let browser = BrowserView(web, leading: leave)
        self.browser = browser
        browser.present(in: window)
        resize(to: NSSize(width: 1040, height: 780))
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
let surface = NSColor(name: nil) { $0.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua ? .white.withAlphaComponent(0.04) : .white }

/// A capsule button: ink on the page when it is the thing to do next, a quiet outline otherwise.
final class Pill: NSButton {
    var prominent = false { didSet { style() } }
    override var title: String { didSet { style() } }

    convenience init(_ title: String, target: AnyObject?, action: Selector) {
        self.init(title: title, target: target, action: action)
        isBordered = false
        wantsLayer = true
        layer?.cornerCurve = .continuous
        style()
    }

    private func style() {
        attributedTitle = NSAttributedString(string: title, attributes: [.font: NSFont.systemFont(ofSize: 12, weight: .medium),
            .foregroundColor: prominent ? NSColor.windowBackgroundColor : NSColor.labelColor])
        contentTintColor = prominent ? .windowBackgroundColor : .labelColor
        needsDisplay = true
    }

    override var intrinsicContentSize: NSSize { NSSize(width: super.intrinsicContentSize.width + 22, height: 24) }
    override var wantsUpdateLayer: Bool { true }
    override func updateLayer() {
        layer?.cornerRadius = bounds.height / 2
        let fill = prominent ? NSColor.labelColor : NSColor.labelColor.withAlphaComponent(0.06)
        layer?.backgroundColor = (isHighlighted ? fill.withAlphaComponent(prominent ? 0.75 : 0.12) : fill).cgColor
        layer?.borderWidth = prominent ? 0 : 1 / (window?.backingScaleFactor ?? 2)
        layer?.borderColor = NSColor.separatorColor.cgColor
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

/// The header's art, the brand's penumbra: dotted streamlines of a flow bending round a dark disc,
/// one of them amber (an agent's path), fading out before the title.
private final class Eclipse: NSView {
    private let flow = tone(0x6258b8, 0x9a92d6)
    private let disc = tone(0x141318, 0x060608)

    override func draw(_ dirtyRect: NSRect) {
        let w = bounds.width, h = bounds.height, r: CGFloat = 22, spacing: CGFloat = 7, tilt: CGFloat = 0.42
        let c = NSPoint(x: w * 0.64, y: h - 46), (co, si) = (cos(tilt), sin(tilt))
        var faint: [NSRect] = [], bright: [NSRect] = [], path: [NSRect] = []
        for y in stride(from: CGFloat(1), to: h, by: 2) {
            for x in stride(from: w * 0.3, to: w, by: 2) {
                // Potential flow past a cylinder, tilted: psi is constant along a streamline.
                let X = x - c.x, Y = y - c.y, dx = X * co + Y * si, dy = -X * si + Y * co, d2 = dx * dx + dy * dy
                guard d2 > r * r else { continue }
                let q = r * r / (d2 * d2), speed = hypot(1 - (dx * dx - dy * dy) * q, 2 * dx * dy * q)
                let psi = dy * (1 - r * r / d2), along = dx * (1 + r * r / d2)
                let off = abs((psi / spacing).rounded() - psi / spacing) * spacing / max(speed, 0.05)
                guard off < 0.6, (along / 4.5 - (along / 4.5).rounded(.down)) < 0.36 else { continue }
                // Gone by the title and the summary, and toward the left and bottom edges.
                let fade = min(1, (x - w * 0.3) / (w * 0.22)) * min(1, max(0, (y - 44) / 28)) * min(1, (w - x) / 30)
                let seed = sin(x * 12.9898 + y * 78.233) * 43758.5453
                guard seed - seed.rounded(.down) < fade * 0.9 else { continue }
                let dot = NSRect(x: x, y: y, width: 1.5, height: 1.5)
                if abs(psi - spacing) < spacing / 2, dx < 0 { path.append(dot) }
                else if sqrt(d2) - r < 18 { bright.append(dot) }
                else { faint.append(dot) }
            }
        }
        flow.withAlphaComponent(0.5).setFill()
        faint.forEach { $0.fill() }
        flow.setFill()
        bright.forEach { $0.fill() }
        amber.setFill()
        path.forEach { $0.fill() }
        disc.setFill()
        NSBezierPath(ovalIn: NSRect(x: c.x - r, y: c.y - r, width: 2 * r, height: 2 * r)).fill()
    }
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

func signInCommands() -> [Command] {
    [
        Command(name: "sign-in", help: "Show the person Umbra's sign-in window. With site names or login URLs, it opens each one still signed out and answers once all are signed in (exit 3 if the window is closed first); a site already signed in answers at once and is never shown. With no sites, the window lists every site.",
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
            guard let operation = args.operation else { return }
            let active = { engine.runtime.isActive(operation) }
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
                    }, reply: reply)
                }
            }
            // An account being added may be named by its address or a well-known name: find its login page first.
            guard args.string("save") != nil, names.count == 1 else { return go(names, nil) }
            LoginPage.find(names[0]) { go([$0.link], $0.site) }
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
            if #available(macOS 26, *) { item.style = .prominent }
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
