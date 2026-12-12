// Where a new account's sign-in starts, from what a person types in Add Account or `sign-in --save`:
// a link with a path, as it is; and for a site's address (or a bare name, taken as name.com), the
// sign-in its home page links to once its scripts have run, looked at with no cookies kept.
import WebKit

enum LoginPage {
    /// Sign-in pages many sites send people to: the account is the site's, not theirs.
    static let shared = ["accounts.google.com", "login.microsoftonline.com", "login.microsoft.com", "login.live.com", "appleid.apple.com",
                         "idmsa.apple.com", ".okta.com", ".auth0.com", ".onelogin.com", ".duosecurity.com"]

    /// A leading dot covers the domain and every host under it (okta.com and acme.okta.com).
    static func isShared(_ host: String) -> Bool {
        var host = host.lowercased()
        while host.hasSuffix(".") { host.removeLast() }
        return shared.contains { $0.hasPrefix(".") ? host.hasSuffix($0) || host == String($0.dropFirst()) : host == $0 }
    }

    /// Whether typed text names a whole host yet ("example.com", not "example.co" mid-word is still
    /// possible, so callers also wait for a pause): a dot and a top-level part of 2+ letters.
    static func complete(_ text: String) -> Bool {
        guard let host = webLink(text)?.host?.lowercased() else { return false }
        let parts = host.split(separator: ".")
        return host == "localhost" || host.allSatisfy { $0.isNumber || $0 == "." } || (parts.count >= 2 && (parts.last?.count ?? 0) >= 2 && parts.last!.allSatisfy(\.isLetter))
    }

    /// What to add: the link the sign-in opens, the site it is for (when that isn't the link's own
    /// host), what the site calls itself, and whether a home page was searched in vain.
    struct Found { var link: String, site: String? = nil, name: String? = nil, missed = false }

    /// The address typed text means: a bare name is a site agents used by that name ("bbc" →
    /// bbc.co.uk), else its .com.
    static func address(_ text: String, used: [String] = []) -> URL? {
        let text = text.trimmingCharacters(in: .whitespaces)
        guard bareName(text) else { return webLink(text) }
        let name = text.lowercased()
        if let site = used.lazy.compactMap(webLink).first(where: { $0.host?.split(separator: ".").first.map(String.init) == name }) { return site }
        return URL(string: "https://\(name).com/")
    }

    static func bareName(_ text: String) -> Bool { text.firstMatch(of: #/^[A-Za-z0-9][A-Za-z0-9-]*$/#) != nil }

    /// Calls `done` on the main thread with where the sign-in should start. `still` says whether the
    /// answer is still wanted: once it isn't, nothing more is loaded. `used` are addresses agents use,
    /// most used first, for a bare name.
    static func find(_ text: String, used: [String] = [], still: @escaping () -> Bool = { true }, done: @escaping (Found) -> Void) {
        guard let url = address(text, used: used), let host = url.host?.lowercased() else { return done(Found(link: text)) }
        guard !isShared(host), url.path.trimmingCharacters(in: ["/"]).isEmpty, url.query == nil else { return done(Found(link: url.absoluteString)) }
        let site = Site(name: "", domain: bare(host), login: url.absoluteString)
        Look.at(url) { seen in
            guard let seen else { return done(Found(link: url.absoluteString, site: host, missed: true)) }
            let name = name(bare(host), [seen.siteName, seen.title])
            // The home page sends people to another host (single sign-on, often a page its scripts
            // build): start at the home page, so sign-on begins afresh each time.
            if !site.owns(seen.url) { return done(Found(link: url.absoluteString, site: host, name: name)) }
            // The home page is the sign-in: start where it does, on the site's own host.
            if seen.password { return done(Found(link: seen.url.absoluteString, site: host, name: name)) }
            guard let link = signIn(in: seen.links, base: seen.url, site) else { return done(Found(link: url.absoluteString, site: host, name: name, missed: true)) }
            guard still() else { return done(Found(link: link.absoluteString, site: host, name: name)) }
            // A link to a page that is gone would open an error: start at the home page instead.
            Look.opens(link) { opens in
                done(Found(link: (opens ? link : url).absoluteString, site: host, name: name, missed: !opens))
            }
        }
    }

    /// What a site calls itself, in its own spelling ("GitHub", "LinkedIn"): the part of its site name
    /// or title that spells its domain's main label, else a short site name; nil leaves the host's.
    static func name(_ domain: String, _ texts: [String]) -> String? {
        let labels = domain.lowercased().split(separator: ".").map(String.init)
        guard let first = labels.first else { return nil }
        let main = labels.count > 2 ? labels.dropLast().last { $0.count > 3 } ?? first : first
        let letters = { (s: String) in s.lowercased().filter { $0.isLetter || $0.isNumber } }
        for text in texts {
            let parts = text.split(whereSeparator: { "|·•–—:-".contains($0) }).map { $0.trimmingCharacters(in: .whitespaces) }
            if let part = parts.first(where: { letters($0) == main }) { return part }
            if let word = text.split(whereSeparator: \.isWhitespace).first(where: { letters(String($0)) == main }) {
                return String(word).trimmingCharacters(in: .punctuationCharacters)
            }
        }
        let site = texts.first?.trimmingCharacters(in: .whitespaces) ?? ""
        return site.isEmpty || site.count > 24 ? nil : site
    }

    /// The page's likeliest sign-in link: named "Sign in" or "Log in", or pointing at such a path,
    /// on the site before elsewhere; never sign-up, sign-out, help or password reset.
    static func signIn(in html: String, base: URL, _ site: Site) -> URL? {
        let away = #/sign ?up|register|join|create|log ?out|sign ?out|forgot|reset|help/#.ignoresCase()
        var best: (url: URL, score: Int)?
        for match in html.matches(of: #/<a\b([^>]*)>(.*?)</a>/#.ignoresCase().dotMatchesNewlines()) {
            let tag = String(match.output.1)
            guard let href = attribute("href", tag)?.replacingOccurrences(of: "&amp;", with: "&"),
                  let url = URL(string: href, relativeTo: base)?.absoluteURL, url.scheme?.hasPrefix("http") == true,
                  !isShared(url.host?.lowercased() ?? "") else { continue }  // a shared provider's link starts a stale sign-in: start at the home page
            let words = [String(match.output.2).replacing(#/<[^>]*>/#, with: " "), attribute("aria-label", tag) ?? "", attribute("title", tag) ?? ""]
                .joined(separator: " ").replacing(#/\s+/#, with: " ").trimmingCharacters(in: .whitespaces).lowercased()
            if words.firstMatch(of: away) != nil || url.path.firstMatch(of: away) != nil { continue }
            var score = words.firstMatch(of: #/^(log ?in|sign ?in|log ?on|sign ?on)\b/#) != nil ? 4
                : words.firstMatch(of: #/\b(log ?in|sign ?in)\b/#) != nil ? 2 : 0
            if url.path.firstMatch(of: #/log-?in|sign-?in|sign_in/#.ignoresCase()) != nil { score += 2 }
            guard score > 0 else { continue }
            if site.owns(url) { score += 1 }
            if score > best?.score ?? 0 { best = (url, score) }
        }
        return best?.url
    }

    private static func attribute(_ name: String, _ tag: String) -> String? {
        guard let match = try? Regex("\\b\(name)\\s*=\\s*(?:\"([^\"]*)\"|'([^']*)'|([^\\s>]+))").ignoresCase().firstMatch(in: tag) else { return nil }
        return (1...3).lazy.compactMap { match.output[$0].substring.map(String.init) }.first
    }

    /// Whether the page belongs to the site: on its domain, or on its login page's host and path (a
    /// single sign-on page that is not the site's own).
    static func lists(_ site: Site, _ url: URL) -> Bool {
        site.owns(url) || URL(string: site.login).map { $0.host == url.host && $0.path == url.path } == true
    }

    /// The site's login page: its origin and path, whatever the query or fragment.
    static func isLoginPage(_ site: Site, _ url: URL) -> Bool {
        guard let login = URL(string: site.login) else { return false }
        return login.scheme == url.scheme && login.host == url.host && login.port == url.port && login.path == url.path
    }

    /// Whether a landed page of a listed site is a sign-in wall, as far as the page itself shows: a
    /// password field on a sign-in page (or anywhere, when the site has a cookie or probe to confirm
    /// it), or the site's login page when the site can say whether anyone is signed in and the load was
    /// sent there. Landing on the login page one asked for proves nothing: a single-page app has its
    /// login and its app at one address.
    static func looksSignedOut(_ site: Site, _ url: URL, passwordShown: Bool, redirected: Bool) -> Bool {
        let atLogin = URL(string: site.login).map { $0.host == url.host && $0.path == url.path } == true
        if site.checkable { return passwordShown || atLogin && redirected }
        return passwordShown && (atLogin || url.path.firstMatch(of: #/log-?in|sign-?in|sign_in|sso|saml|oauth|auth|session|password/#.ignoresCase()) != nil)
    }

    private static func bare(_ host: String) -> String { host.hasPrefix("www.") ? String(host.dropFirst(4)) : host }
}

/// A home page as a browser sees it once its scripts have drawn it: where it landed, its links,
/// whether it asks for a password, and what it calls itself. Its own store keeps no cookies, so a
/// look never leaves a site's trackers in the profile.
private final class Look: NSObject, WKNavigationDelegate {
    struct Seen { var url: URL, links: String, password: Bool, title: String, siteName: String }
    private static var open: Set<Look> = []
    private let web = WKWebView(frame: NSRect(x: 0, y: 0, width: 1280, height: 900), configuration: configuration(dataStore: .nonPersistent()))
    private var done: ((Seen?) -> Void)?
    private var loaded = Date()
    private var reading = true
    private var status = 0

    /// Whether a page opens: it answers without an error status and loads.
    static func opens(_ url: URL, done: @escaping (Bool) -> Void) {
        at(url, reading: false) { done($0 != nil) }
    }

    static func at(_ url: URL, reading: Bool = true, done: @escaping (Seen?) -> Void) {
        let look = Look()
        open.insert(look)
        look.reading = reading
        look.done = done
        look.web.navigationDelegate = look
        look.web.load(URLRequest(url: url, timeoutInterval: 10))
        DispatchQueue.main.asyncAfter(deadline: .now() + 12) { look.finish(nil) }
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationResponse: WKNavigationResponse, decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        if navigationResponse.isForMainFrame { status = (navigationResponse.response as? HTTPURLResponse)?.statusCode ?? 0 }
        decisionHandler(.allow)
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        loaded = Date()
        guard status < 400, let url = web.url else { return finish(nil) }
        reading ? read() : finish(Seen(url: url, links: "", password: false, title: "", siteName: ""))
    }
    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) { finish(nil) }
    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) { finish(nil) }

    // Scripts often draw the header, and its sign-in link, a moment after the page loads: look again
    // for up to 3 s until a sign-in link or a password field shows.
    private func read() {
        let script = """
            const meta = n => document.querySelector(`meta[property="${n}"], meta[name="${n}"]`)?.content || ''
            const links = [...document.querySelectorAll('a[href]')].map(a => a.outerHTML.slice(0, 2000))
            return {links: links.join('\\n'), password: !!document.querySelector('input[type=password]'),
                    title: document.title || '', siteName: meta('og:site_name') || meta('application-name'),
                    signIn: links.some(l => /log ?in|sign ?in|log ?on|sign ?on/i.test(l))}
            """
        web.callAsyncJavaScript(script, in: nil, in: .defaultClient) { [weak self] result in
            guard let self, done != nil else { return }
            guard case .success(let value) = result, let page = value as? [String: Any], let url = web.url else { return finish(nil) }
            let seen = Seen(url: url, links: page["links"] as? String ?? "", password: page["password"] as? Bool ?? false,
                            title: page["title"] as? String ?? "", siteName: page["siteName"] as? String ?? "")
            if seen.password || page["signIn"] as? Bool == true || Date().timeIntervalSince(loaded) > 3 { return finish(seen) }
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.25) { self.read() }
        }
    }

    private func finish(_ seen: Seen?) {
        guard let done else { return }
        self.done = nil
        web.stopLoading()
        web.navigationDelegate = nil
        Look.open.remove(self)
        done(seen)
    }
}
