// Session basics: navigation, tabs, scripts, waiting, handoff and the daemon itself.
import AppKit
import JavaScriptCore
import WebKit

/// Accepts what a person or an agent would type: "example.com", "localhost:3000", a file path.
func normalizeURL(_ text: String) -> URL? {
    let text = text.trimmingCharacters(in: .whitespaces)
    if text.hasPrefix("/") || text.hasPrefix("~") {
        return URL(fileURLWithPath: (text as NSString).expandingTildeInPath)
    }
    if text.contains("://") || ["data:", "about:", "blob:"].contains(where: text.hasPrefix) { return URL(string: text) }
    let local = ["localhost", "127.", "0.0.0.0", "[::1]"].contains(where: text.hasPrefix)
    return URL(string: (local ? "http://" : "https://") + text)
}

func pageInfo(_ tab: Tab, title: String? = nil, url: String? = nil) -> [String: Any] {
    var info = tab.summary
    if let title { info["title"] = title }
    if let url { info["url"] = url }
    if let status = tab.status { info["status"] = status }
    let shownTitle = (info["title"] as? String ?? "").isEmpty ? "(no title)" : info["title"] as! String
    info["text"] = "\(shownTitle) · \(info["url"] as? String ?? "about:blank")" + (tab.status.map { " · HTTP \($0)" } ?? "")
    return info
}

/// Replies with the page as the document itself reports it: WebKit's title and URL properties
/// can lag a just-finished load.
func report(_ tab: Tab, _ reply: @escaping Reply) {
    tab.run("return [document.title, location.href]") { result in
        guard case .success(let value) = result else { return reply(.success(pageInfo(tab))) }
        let pair = value as? [String]
        reply(.success(pageInfo(tab, title: pair?.first, url: pair?.last)))
    }
}

/// What a navigation's page looks like to someone who should be signed in: its title, URL, whether a
/// password field shows, and whether its main content has only one visible username-like field.
private let landingJS = #"""
const shown = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e); return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
const pw = [...document.querySelectorAll('input[type=password]')].some(e => e.getClientRects().length > 0);
const root = [...document.querySelectorAll('main, [role=main]')].find(shown) || document.body;
const kinds = new Set(['text', 'email', 'search', 'tel', 'url', 'number', 'password']);
const fields = root ? [...root.querySelectorAll('input, textarea, [contenteditable]')].filter(e =>
  shown(e) && !e.closest('header, nav, footer, aside, [role=banner], [role=navigation], [role=contentinfo], [role=complementary]') &&
  (e.tagName === 'INPUT' ? kinds.has(e.type) && !e.matches(':disabled') && !e.readOnly : e.tagName === 'TEXTAREA' ? !e.matches(':disabled') && !e.readOnly : e.isContentEditable)
) : [];
const f = fields.length === 1 && fields[0].tagName === 'INPUT' ? fields[0] : null;
const user = !!f && (f.type === 'email' || /(^|\s)(username|webauthn)(\s|$)/i.test(f.getAttribute('autocomplete') || '')
  || /(^|[^a-z0-9])(identifier(id)?|loginfmt|user([_-]?(name|id))?|login([_-]?(id|name))?|email)([^a-z0-9]|$)/i.test(f.name + ' ' + f.id));
return [document.title, location.href, pw, user];
"""#

/// Replies with the page, or exit 3 when it is the sign-in wall of a site in the sites file (the person
/// is signed out of it). With `again`, `--sign-in` shows the person the site's sign-in window, then
/// navigates again and answers for that. A password form on any other page is flagged, not failed.
/// A page that is no wall then waits for `until`, if given, and is looked at again: the wait may end on
/// a redirect to one. The wait comes second because a wall never meets the condition, and the request's
/// deadline would end the command before the wait did.
func landed(_ tab: Tab, _ engine: Engine, _ args: Args, _ reply: @escaping Reply,
            again: ((@escaping (Result<Void, UmbraError>) -> Void) -> Void)? = nil, until: String? = nil, requested: URL? = nil) {
    tab.run(landingJS, in: umbraWorld) { result in
        var parts: [Any]?
        if case .success(let value) = result { parts = value as? [Any] }
        var info = pageInfo(tab, title: parts?[0] as? String, url: parts?[1] as? String)
        let wall = parts?[2] as? Bool == true
        let file = args.string("sitesFile").map { URL(fileURLWithPath: $0) } ?? sitesFile
        let found = (parts?[1] as? String).flatMap(URL.init(string:)).flatMap { url in (try? readSites(file))?.first { LoginPage.lists($0, url) }.map { (url, $0) } }
        // One field for an email is weak evidence, so it is only flagged: never a failure, a check or a wait.
        let asksForUser = parts?.last as? Bool == true && Landing.asksForUser(tab.web.url, title: parts?.first as? String, from: requested)
        let ok = {
            if let until {
                return tab.wait(until: until, timeout: args.number("timeout") ?? 30) { waited in
                    if case .failure(let error) = waited { return reply(.failure(error)) }
                    landed(tab, engine, args, reply, again: again, requested: requested)
                }
            }
            if wall || asksForUser { info["signInWall"] = true }
            if wall, let site = found?.1 { info["site"] = site.name; info["loginURL"] = site.login }
            reply(.success(info))
        }
        // Asking for a site's login page, or staying on the one the tab is on, is how an agent signs in: no failure.
        if let (url, site) = found, LoginPage.isLoginPage(site, url), requested.map({ LoginPage.isLoginPage(site, $0) }) ?? true { return ok() }
        guard let (url, site) = found,LoginPage.looksSignedOut(site, url, passwordShown: wall, redirected: requested.map { $0.host != url.host || $0.path != url.path } ?? false) else { return ok() }
        let out = { (state: Signed) in
            guard state == .no || state == .unknown && wall else { return ok() }
            let error = UmbraError(3, "signed out of \(site.name): run `umbra sign-in \(site.name)`", details: ["site": site.name, "loginURL": site.login])
            guard args.bool("sign-in"), let again, let operation = args.operation else { return reply(.failure(error)) }
            SignInWindow.request([site], names: [site.name], file: file, timeout: args.number("timeout") ?? 60,
                                 active: { engine.runtime.isActive(operation) },
                                 onWaiter: { id in engine.runtime.onCancel(operation) { SignInWindow.cancel(id) } }) { signed in
                if case .failure(let failure) = signed { return reply(.failure(failure)) }
                again(settle(tab, engine, args, reply, requested: requested))
            }
        }
        site.checkable ? Check.run(site, done: out) : out(.no)
    }
}

/// Finishes a navigation-style command: checks the page for a sign-in wall, optionally waits for `until`, then reports it.
func settle(_ tab: Tab, _ engine: Engine, _ args: Args, _ reply: @escaping Reply,
            again: ((@escaping (Result<Void, UmbraError>) -> Void) -> Void)? = nil, requested: URL? = nil) -> (Result<Void, UmbraError>) -> Void {
    { result in
        if case .failure(let error) = result { return reply(.failure(error)) }
        landed(tab, engine, args, reply, again: again, until: args.string("until"), requested: requested)
    }
}

let visibleJS = "(el => { if (!el) return false; const r = el.getBoundingClientRect(), s = getComputedStyle(el); return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none' })"

// Idle: the document is complete and no new resource has started for 500 ms, checked until the
// deadline, so a page that polls forever fails at --timeout instead of hanging.
let idleJS = """
const waits = globalThis.__umbraIdleWaits ||= new Map(), doc = document;
if (waits.size >= 16) throw new Error('idle wait budget exhausted');
return await new Promise(resolve => {
  const end = Date.now() + seconds * 1000;
  let last = -1, since = Date.now(), timer;
  const finish = value => {
    clearTimeout(timer);
    waits.delete(token);
    resolve(value);
  };
  waits.set(token, () => finish(false));
  const check = () => {
    if (Date.now() >= end) return finish(false);
    const count = performance.getEntriesByType('resource').length;
    if (count !== last || doc.readyState !== 'complete') { last = count; since = Date.now(); }
    else if (Date.now() - since >= 500) return finish(true);
    timer = setTimeout(check, 100);
  };
  check();
});
"""

/// The runtime owns this scratch tab's lifetime and deadline.
func scratch(_ engine: Engine, _ kind: String, _ args: Args, _ reply: @escaping Reply) -> (Tab, Reply)? {
    if let error = engine.runtime.admissionError(newTab: true) { reply(.failure(error)); return nil }
    let tab = engine.open(name: "\(kind)-\(UUID().uuidString.prefix(6))", select: false)
    guard engine.runtime.trackScratch(tab, operation: args.operation) else {
        engine.close(tab); reply(.failure(UmbraError(2, "request is no longer active"))); return nil
    }
    let hold = tab.hold(nil)  // closed here, never for being idle
    let race = Race()
    let finish: Reply = { result in
        guard race.win() else { return }  // before close: closing the tab can drain its waiters and call finish again
        hold.release()
        engine.close(tab)
        reply(result)
    }
    return (tab, finish)
}

/// GETs url from `page` in a scratch tab: status, body, and the link and total headers, which are for
/// following pages and never for a reply.
func sessionFetch(_ url: URL, from page: URL, _ args: Args, _ engine: Engine, _ done: @escaping Reply) {
    guard let (tab, finish) = scratch(engine, "fetch", args, done) else { return }
    tab.load(page) { loaded in
        if case .failure(let error) = loaded { return finish(.failure(error)) }
        tab.run(fetchScript, ["url": url.absoluteString]) { result in
            guard case .success(let value) = result, let answer = value as? [Any], answer.count == 4,
                  let status = answer[0] as? Int, let body = answer[3] as? String else {
                if case .failure(let error) = result { return finish(.failure(UmbraError(4, "request failed: \(error.message)"))) }
                return finish(.failure(UmbraError(4, "request failed")))
            }
            finish(.success(["status": status, "link": answer[1], "total": answer[2], "body": body]))
        }
    }
}

private func requestAfter(_ seconds: Double, _ engine: Engine, _ args: Args, _ body: @escaping () -> Void) {
    guard let request = args.operation, engine.runtime.isActive(request) else { return }
    let timer = DispatchSource.makeTimerSource(queue: .main)
    timer.schedule(deadline: .now() + max(0, seconds))
    timer.setEventHandler {
        timer.setEventHandler {}; timer.cancel()
        guard engine.runtime.isActive(request) else { return }
        body()
    }
    timer.resume()
    engine.runtime.onFinish(request) { timer.setEventHandler {}; timer.cancel() }
}

/// A script that is one expression, returned: as a function body it would run and answer nothing. Only parsed here, never run.
private func returning(_ script: String) -> String {
    // JSCheckScriptSyntax parses and never runs, so no script executes in the daemon. A script that closes
    // the bracket it is put in can fit round ones or square ones, not both.
    guard let context = JSGlobalContextCreate(nil) else { return script }
    defer { JSGlobalContextRelease(context) }
    for (open, close) in [("(", ")"), ("[", "]")] {
        let source = JSStringCreateWithUTF8CString("(async function () { return \(open)\n\(script)\n\(close) })")
        defer { JSStringRelease(source) }
        guard JSCheckScriptSyntax(context, source, nil, 1, nil) else { return script }
    }
    // A window, an element or a function can't leave the page: it answers nothing, as it always did, rather than fail after running.
    return """
    const __umbraValue = await (
    \(script)
    );
    if (['string', 'number', 'boolean'].includes(typeof __umbraValue)) return __umbraValue;
    if (!/ (Object|Array)]$/.test(Object.prototype.toString.call(__umbraValue)) && typeof __umbraValue?.toJSON !== 'function') return undefined;
    try { return JSON.parse(JSON.stringify(__umbraValue)); } catch { return undefined; }
    """
}

func coreCommands() -> [Command] {
    [
        Command(name: "open", help: "Load a URL in a tab (the current one, or --tab NAME, created if new) and wait for it to load.",
                params: [Param(name: "url", kind: .string, help: "URL, host name or file path", required: true, positional: true),
                         Param(name: "new", kind: .boolean, help: "Open in a new tab"),
                         Param(name: "nonvisual", kind: .boolean, help: "Create a windowless tab. Timers/animation frames may pause; native input and capture promote it, or use render explicitly. Chosen only when creating a tab."),
                         Param(name: "until", kind: .string, help: "JavaScript condition to wait for after load, across redirects"),
                         Param(name: "sign-in", kind: .boolean, help: "If the page is the sign-in wall of a site in the sites file, show the person its sign-in window (waiting up to --timeout seconds, default 60), then open the URL again, instead of failing with exit 3"),
                         lookParam],
                aliases: ["goto", "navigate"], timeout: 60) { args, engine, reply in
            guard let url = normalizeURL(args.string("url") ?? "") else { return reply(.failure(UmbraError(64, "not a URL: \(args.string("url") ?? "")"))) }
            let tab: Tab
            if args.bool("new") { tab = engine.open(name: args.string("tab"), nonvisual: args.bool("nonvisual")) } else {
                switch engine.tab(args, create: true) { case .success(let found): tab = found; case .failure(let error): return reply(.failure(error)) }
            }
            guard !args.bool("nonvisual") || tab.nonvisual else { return reply(.failure(UmbraError(64, "nonvisual is chosen when a tab is created; use a new tab"))) }
            if engine.runtime.scratchOwner(tab) == nil { engine.current = tab }
            tab.status = nil
            let reply = offering(looking(tab, engine, args, reply))
            let again = { (done: @escaping (Result<Void, UmbraError>) -> Void) in tab.load(url, done: done) }
            if url.isFileURL {
                tab.loading.append(settle(tab, engine, args, reply, again: again, requested: url))
                tab.web.loadFileURL(url, allowingReadAccessTo: url.deletingLastPathComponent())
            } else {
                tab.load(url, done: settle(tab, engine, args, reply, again: again, requested: url))
            }
        },
        Command(name: "render", help: "Promote a windowless tab to normal offscreen rendering without reloading it. Resumes visibility-dependent work and animation frames; the view remains invisible to the person.") { args, engine, reply in
            guard let tab = pick(args, engine, reply) else { return }
            tab.wake(render: true) { report(tab, reply) }
        },
        Command(name: "back", help: "Go back in the tab's history.", timeout: 60) { args, engine, reply in
            guard let tab = pick(args, engine, reply) else { return }
            tab.go({ $0.goBack() }, done: settle(tab, engine, args, reply))
        },
        Command(name: "forward", help: "Go forward in the tab's history.", timeout: 60) { args, engine, reply in
            guard let tab = pick(args, engine, reply) else { return }
            tab.go({ $0.goForward() }, done: settle(tab, engine, args, reply))
        },
        Command(name: "reload", help: "Reload the page.", timeout: 60) { args, engine, reply in
            guard let tab = pick(args, engine, reply) else { return }
            tab.go({ $0.reload() }, done: settle(tab, engine, args, reply))
        },
        Command(name: "tabs", help: "List open tabs. An asterisk marks the current tab. Temporary tabs are reserved for active requests. Start a separate task with open URL --new --tab NAME.", usesTab: false) { _, engine, reply in
            let list = engine.tabs.map { tab -> [String: Any] in tab.summary.merging(["current": tab === engine.current]) { $1 } }
            let text = engine.tabs.map { ($0 === engine.current ? "* " : "  ") + "\($0.name)\t\($0.web.title ?? "")\t\($0.web.url?.absoluteString ?? "about:blank")" }
            reply(.success(["tabs": list, "text": text.isEmpty ? "no tabs" : text.joined(separator: "\n")]))
        },
        Command(name: "tab", help: "Make a tab current, open a new one, or close one.",
                params: [Param(name: "action", kind: .string, help: "select, new or close", required: true, positional: true),
                         Param(name: "name", kind: .string, help: "Tab name", positional: true)],
                usesTab: false) { args, engine, reply in
            let name = args.string("name")
            switch args.string("action") {
            case "new":
                if let error = engine.runtime.admissionError(newTab: true) { return reply(.failure(error)) }
                if let name, engine.tabs.contains(where: { $0.name == name }) { return reply(.failure(UmbraError(64, "a tab named \(name) is open"))) }
                reply(.success(pageInfo(engine.open(name: name))))
            case "select":
                guard let name else { return reply(.failure(UmbraError(64, "tab select needs a tab name"))) }
                guard let tab = engine.tabs.first(where: { $0.name == name }) else { return reply(.failure(engine.missingTab(name))) }
                engine.current = tab
                tab.lastUsed = Date()
                reply(.success(pageInfo(tab)))
            case "close":
                if let name, !engine.tabs.contains(where: { $0.name == name }) { return reply(.failure(UmbraError(64, "no tab named \(name)"))) }
                guard let tab = name.flatMap({ name in engine.tabs.first { $0.name == name } }) ?? engine.current else {
                    return reply(.failure(UmbraError(64, "no tab to close")))
                }
                engine.close(tab)
                reply(.success(["closed": tab.name, "text": "closed \(tab.name)"]))
            default:
                reply(.failure(UmbraError(64, "tab takes select, new or close")))
            }
        },
        Command(name: "eval", help: "Run JavaScript in the page as the body of an async function; prints what it returns, or the value of a single expression. Sees the page's own globals.",
                params: [Param(name: "script", kind: .string, help: "JavaScript (use `return`); `-` or omitted reads stdin on the CLI", positional: true)],
                timeout: 60) { args, engine, reply in
            guard let tab = pick(args, engine, reply) else { return }
            tab.run(returning(args.string("script") ?? "return document.title")) { result in
                switch result {
                case .success(let value): reply(.success(["value": rendered(value) == nil ? NSNull() : value.map(jsonSafe) ?? NSNull(), "text": rendered(value) ?? ""]))  // lint:allow silent-default nothing returned prints nothing
                case .failure(let error): reply(.failure(error))
                }
            }
        },
        Command(name: "wait", help: "Wait until a selector is visible, text appears, the URL matches, a JavaScript condition holds, an element is gone, or the network is idle.",
                params: [Param(name: "selector", kind: .string, help: "CSS selector that must be visible"),
                         Param(name: "text", kind: .string, help: "Text that must appear on the page"),
                         Param(name: "url", kind: .string, help: "Substring of the URL, or /regex/"),
                         Param(name: "js", kind: .string, help: "JavaScript condition"),
                         Param(name: "gone", kind: .string, help: "CSS selector that must disappear"),
                         Param(name: "idle", kind: .boolean, help: "No new network requests for 500 ms"),
                         Param(name: "ms", kind: .number, help: "Just wait this many milliseconds")],
                timeout: 120) { args, engine, reply in
            guard let tab = pick(args, engine, reply) else { return }
            let timeout = args.number("timeout") ?? 30
            let done: (Result<Void, UmbraError>) -> Void = { result in
                switch result { case .success: report(tab, reply); case .failure(let error): reply(.failure(error)) }
            }
            if let ms = args.number("ms") {
                guard ms.isFinite, ms >= 0 else { return reply(.failure(UmbraError(64, "ms must be finite and nonnegative"))) }
                return requestAfter(ms / 1000, engine, args) { done(.success(())) }
            }
            if args.bool("idle") {
                let token = UUID().uuidString
                var completed = false
                if let request = args.operation {
                    engine.runtime.onFinish(request) {
                        guard !completed else { return }
                        tab.web.callAsyncJavaScript("globalThis.__umbraIdleWaits?.get(token)?.()", arguments: ["token": token], in: nil, in: umbraWorld) { _ in }
                    }
                }
                return tab.run(idleJS, ["seconds": timeout, "token": token], in: umbraWorld) { result in
                    completed = true
                    if case .failure(let error) = result { return done(.failure(error)) }
                    if case .success(let value) = result, (value as? Bool) == true { return done(.success(())) }
                    done(.failure(UmbraError(2, "the network didn't go idle within \(duration(timeout)); the page may keep polling, so wait for --text or --selector instead")))
                }
            }
            var conditions: [String] = []
            var values: [String: Any] = [:]
            if let selector = args.string("selector") { conditions.append("\(visibleJS)(document.querySelector(selector))"); values["selector"] = selector }
            if let text = args.string("text") { conditions.append("(document.body && document.body.innerText.includes(text))"); values["text"] = text }
            if let url = args.string("url") {
                if url.count > 2, url.hasPrefix("/"), url.hasSuffix("/") {
                    conditions.append("new RegExp(urlPattern).test(location.href)"); values["urlPattern"] = String(url.dropFirst().dropLast())
                } else { conditions.append("location.href.includes(urlPart)"); values["urlPart"] = url }
            }
            if let gone = args.string("gone") { conditions.append("!\(visibleJS)(document.querySelector(gone))"); values["gone"] = gone }
            if let js = args.string("js") { conditions.append("(\(js))") }
            guard !conditions.isEmpty else { return reply(.failure(UmbraError(64, "wait needs --selector, --text, --url, --js, --gone, --idle or --ms"))) }
            tab.wait(until: conditions.joined(separator: " && "), values, timeout: timeout, done: done)
        },
        Command(name: "downloads", help: "Files the page downloaded in this tab, with where they were saved.") { args, engine, reply in
            guard let tab = pick(args, engine, reply) else { return }
            let text = tab.downloads.map { "\($0["state"] ?? "")\t\($0["path"] ?? $0["error"] ?? "")" }
            reply(.success(["downloads": tab.downloads, "text": text.isEmpty ? "no downloads" : text.joined(separator: "\n")]))
        },
        Command(name: "handoff", help: "Show this tab for 2FA, CAPTCHA or consent. Taking over stops frame recording on this tab. Umbra refuses agent actions on it during handoff. The tab hides when the person closes it or --until holds.",
                params: [Param(name: "message", kind: .string, help: "What the person should do", positional: true),
                         Param(name: "until", kind: .string, help: "JavaScript condition that ends the handoff by itself")],
                timeout: 900) { args, engine, reply in
            guard let tab = pick(args, engine, reply) else { return }
            let timeout = args.number("timeout") ?? 900
            let begin = {
                tab.handoff = { report(tab, reply) }
                engine.runtime.handoffStarted(tab, parent: args.string("_parentOperation"))
                guard tab.handoff != nil else { return }
                tab.reveal(args.string("message") ?? "Finish this step, then close the window")
                // The runtime closes the handoff at the request deadline.
                guard let until = args.string("until") else { return }
                tab.wait(until: until, timeout: timeout) { result in
                    guard tab.handoff != nil, case .success = result else { return }
                    tab.endHandoff()
                }
            }
            // Nothing to hand off when the condition already holds: no window flashes up.
            guard let until = args.string("until") else { return begin() }
            tab.run("return Boolean(\(until))") { result in
                guard let operation = args.operation, engine.runtime.isActive(operation) else { return }
                guard tab.operation == operation else { return reply(.failure(UmbraError(4, "tab closed before handoff"))) }
                if case .success(let value) = result, (value as? Bool) == true { return report(tab, reply) }
                begin()
            }
        },
        Command(name: "cookies", help: "Cookie names, domains and expiry in this profile's store. Never values.",
                params: [Param(name: "domain", kind: .string, help: "Only cookies within this domain", positional: true)],
                usesTab: false) { args, _, reply in
            store.httpCookieStore.getAllCookies { cookies in
                let domain = args.string("domain")
                let list = cookies.filter { domain.map($0.within) ?? true }.sorted { ($0.bareDomain, $0.name) < ($1.bareDomain, $1.name) }
                    .map { ["name": $0.name, "domain": $0.domain, "expires": $0.expiresDate.map { ISO8601DateFormatter().string(from: $0) } ?? "session"] }
                reply(.success(["cookies": list, "text": list.map { "\($0["name"]!)\t\($0["domain"]!)\t\($0["expires"]!)" }.joined(separator: "\n")]))
            }
        },
        Command(name: "status", help: "The daemon's profile, uptime and tabs.", usesTab: false) { _, engine, reply in
            let uptime = Int(Date().timeIntervalSince(startedAt))
            reply(.success(["pid": Int(getpid()), "profile": profile ?? "default", "uptime": uptime, "idleLimit": Int(idleLimit),
                            "tabs": engine.tabs.map(\.summary), "profileStoreUsed": profileStoreUsed,
                            "invariantViolations": invariantViolations,
                            "text": "umbra daemon \(getpid()) · profile \(profile ?? "default") · up \(uptime) s · \(engine.tabs.count) tab(s)"]))
        },
        Command(name: "stop", help: "Close every tab and stop this profile's daemon.", usesTab: false, mcp: false) { _, _, reply in
            unlink(socketPath)  // from here on, a new command starts a fresh daemon instead of reaching this one
            reply(.success(["text": "stopped"]))
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.05) { persist { exit(0) } }
            DispatchQueue.main.asyncAfter(deadline: .now() + exitCap) { exit(0) }
        },
        // The one-shot commands, served by a running daemon so scripts never wait on its lock.
        Command(name: "read", help: "Load a page in a scratch tab, run a script (or return its HTML), and close it.",
                params: [Param(name: "url", kind: .string, help: "Page URL", required: true, positional: true),
                         Param(name: "script", kind: .string, help: "JavaScript (async function body)"),
                         Param(name: "cookie", kind: .string, help: "Require this cookie on the final host after redirects. If missing, exit 3 before running the script."),
                         Param(name: "wait", kind: .number, help: "Seconds to let the page settle"),
                         Param(name: "until", kind: .string, help: "JavaScript condition checked across redirects before the cookie check. It can run repeatedly. Keep it read-only.")],
                usesTab: false, timeout: 90) { args, engine, reply in
            guard let url = normalizeURL(args.string("url") ?? "") else { return reply(.failure(UmbraError(64, "not a URL"))) }
            guard let (tab, finish) = scratch(engine, "read", args, reply) else { return }
            tab.load(url) { loaded in
                if case .failure(let error) = loaded { return finish(.failure(error)) }
                requestAfter(args.number("wait") ?? 0, engine, args) {
                    let proceed = {
                        store.httpCookieStore.getAllCookies { cookies in
                            guard let request = args.operation, engine.runtime.isActive(request), tab.operation == request else { return }
                            let host = tab.web.url?.host ?? ""
                            if let cookie = args.string("cookie"), !cookies.contains(where: { $0.name == cookie && $0.sent(to: host) }) {
                                let reason = readSessionProblem(url, on: host)
                                let hint = "Call `sign-in` with no sites to open Accounts. Wait for the person to check the requested site, then retry this read with the same guard."
                                return finish(.failure(UmbraError(3, reason, details: ["hint": hint])))
                            }
                            let script = args.string("script") ?? ""
                            tab.run(script.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? "return document.documentElement.outerHTML" : script) { result in
                                switch result {
                                case .success(let value): finish(.success(["output": rendered(value) as Any? ?? NSNull()]))
                                case .failure(let error): finish(.failure(UmbraError(2, error.message.replacingOccurrences(of: "script failed", with: "the script failed"))))
                                }
                            }
                        }
                    }
                    guard let until = args.string("until") else { return proceed() }
                    tab.wait(until: until, timeout: args.number("timeout") ?? 90) { waited in
                        if case .failure(let error) = waited { return finish(.failure(error)) }
                        proceed()
                    }
                }
            }
        },
        Command(name: "fetch", help: "GET a URL with the browser's session, from a page on the same site; returns status and body.",
                params: [Param(name: "url", kind: .string, help: "URL to fetch", required: true, positional: true),
                         Param(name: "from", kind: .string, help: "Same-site page to fetch from (default: /robots.txt)")],
                usesTab: false, timeout: 90) { args, engine, reply in
            guard let url = URL(string: args.string("url") ?? ""), url.host != nil,
                  let page = URL(string: args.string("from") ?? "/robots.txt", relativeTo: url)?.absoluteURL else {
                return reply(.failure(UmbraError(64, "fetch needs an absolute URL")))
            }
            sessionFetch(url, from: page, args, engine) { result in
                reply(result.map { answer in
                    let body = answer["body"] as? String ?? "", next = hasNextPage(body, link: answer["link"] as? String ?? "", total: answer["total"] as? String ?? "")  // lint:allow silent-default sessionFetch always sets them
                    return ["status": answer["status"] as Any, "body": body, "text": body].merging(next || args.bool("_next") ? ["next": next] : [:]) { $1 }
                })
            }
        },
        Command(name: "download", help: "Download a URL with the browser's session to a file, replacing it once complete.",
                params: [Param(name: "url", kind: .string, help: "URL to download", required: true, positional: true),
                         Param(name: "file", kind: .string, help: "Where to save it", required: true, positional: true)],
                usesTab: false, timeout: 300) { args, engine, reply in
            if let error = engine.runtime.admissionError(newTab: true) { return reply(.failure(error)) }
            guard let url = URL(string: args.string("url") ?? "") else { return reply(.failure(UmbraError(64, "not a URL"))) }
            let file = args.path("file")!
            var job: Download?
            job = Download(url, to: file) { code, message in
                _ = job
                job = nil
                code == 0 ? reply(.success(["path": file.path, "text": file.path])) : reply(.failure(UmbraError(code, message)))
            }
            if let request = args.operation { engine.runtime.onCancel(request) { [weak job] in job?.cancel("download cancelled") } }
        },
    ]
}
