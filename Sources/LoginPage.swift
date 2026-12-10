// Where a new account's sign-in starts, from what a person types in Add Account or `sign-in --save`:
// a well-known site's login page by its name or address; a link with a path, as it is; and for a
// site's bare address, the sign-in its home page links to, found as Logo finds icons (no cookies).
import Foundation

enum LoginPage {
    /// Sites whose login pages are well known (several build theirs with scripts, out of reach of a
    /// plain fetch), offered as the person types.
    static let known: [(name: String, login: String)] = [
        ("GitHub", "https://github.com/login"), ("GitLab", "https://gitlab.com/users/sign_in"),
        ("LinkedIn", "https://www.linkedin.com/login"), ("X", "https://x.com/i/flow/login"),
        ("Instagram", "https://www.instagram.com/accounts/login/"), ("Facebook", "https://www.facebook.com/login/"),
        ("Reddit", "https://www.reddit.com/login/"), ("Pinterest", "https://www.pinterest.com/login/"),
        ("Tumblr", "https://www.tumblr.com/login"), ("Twitch", "https://www.twitch.tv/login"),
        ("Discord", "https://discord.com/login"), ("Slack", "https://slack.com/signin"),
        ("Notion", "https://www.notion.so/login"), ("Figma", "https://www.figma.com/login"),
        ("Linear", "https://linear.app/login"), ("Vercel", "https://vercel.com/login"),
        ("Dropbox", "https://www.dropbox.com/login"), ("Canva", "https://www.canva.com/login"),
        ("Medium", "https://medium.com/m/signin"), ("Substack", "https://substack.com/sign-in"),
        ("Stack Overflow", "https://stackoverflow.com/users/login"), ("Hacker News", "https://news.ycombinator.com/login"),
        ("Kaggle", "https://www.kaggle.com/account/login"), ("Hugging Face", "https://huggingface.co/login"),
        ("ChatGPT", "https://chatgpt.com/auth/login"), ("Claude", "https://claude.ai/login"),
        ("Netflix", "https://www.netflix.com/login"), ("Airbnb", "https://www.airbnb.com/login"),
    ]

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
    /// host), a well-known name, and whether a home page was searched in vain.
    struct Found { var link: String, site: String? = nil, name: String? = nil, missed = false }

    /// The well-known site the text names, by name ("github") or address ("github.com").
    static func lookup(_ text: String) -> (name: String, login: String)? {
        let text = text.trimmingCharacters(in: .whitespaces)
        if let hit = known.first(where: { $0.name.caseInsensitiveCompare(text) == .orderedSame }) { return hit }
        guard let url = webLink(text), url.path.trimmingCharacters(in: ["/"]).isEmpty, let host = url.host?.lowercased() else { return nil }
        return known.first { URL(string: $0.login)?.host.map(bare) == bare(host) }
    }

    /// Calls `done` on the main thread with where the sign-in should start.
    static func find(_ text: String, done: @escaping (Found) -> Void) {
        if let hit = lookup(text) { return done(Found(link: hit.login, name: hit.name)) }
        guard let url = webLink(text), let host = url.host?.lowercased() else { return done(Found(link: text)) }
        guard !isShared(host), url.path.trimmingCharacters(in: ["/"]).isEmpty, url.query == nil else { return done(Found(link: url.absoluteString)) }
        let site = Site(name: "", domain: bare(host), login: url.absoluteString)
        Logo.get(url) { data, final in
            let html = data.map { String(decoding: $0, as: UTF8.self) } ?? ""
            // The home page sends people to another host (single sign-on, often a page its scripts
            // build): start at the home page, so sign-on begins afresh each time.
            if let final, !site.owns(final) { return done(Found(link: url.absoluteString, site: host)) }
            // The home page is the sign-in: start where it does, on the site's own host.
            if let final, html.firstMatch(of: #/<input\b[^>]*\btype\s*=\s*["']?password/#.ignoresCase()) != nil {
                return done(Found(link: site.owns(final) ? final.absoluteString : url.absoluteString, site: host))
            }
            let link = signIn(in: html, base: final ?? url, site)
            done(Found(link: (link ?? url).absoluteString, site: host, missed: link == nil))
        }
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
