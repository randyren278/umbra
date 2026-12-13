// Doctor checks the install and the sites, read-only, and names the fix for each thing it finds:
// it opens no window, signs nothing out, edits no file, stops no daemon and never prints a cookie value.
import AppKit
import WebKit

func doctorCommands() -> [Command] {
    [Command(name: "doctor", help: "Checks this install and the sites file, read-only: opens no window, signs nothing out, edits no file, stops no daemon, never prints a cookie value. Exit 0 when healthy, else the most severe finding's code: 78 sites file, 1 install, 4 page or couldn't check, 3 signed out.",
             params: [Param(name: "site", kind: .string, help: "Only this site from the sites file"),
                      Param(name: "page", kind: .string, help: "A page to load (default https://example.com)"),
                      Param(name: "offline", kind: .boolean, help: "Skip the update check"),
                      Param(name: "report", kind: .boolean, help: "Add a bug report with no cookie values, tokens or query strings")],
             usesTab: false, timeout: 90) { args, _, reply in doctor(args, daemon: true, reply: reply) }]
}

/// One line of the result's checks.
private struct CheckLine { let name: String; var state = "ok"; var detail = ""; var reason: String? = nil }

/// One hidden view's navigator: owns the view, remembers the response's status and answers the
/// first finisher, so the timeout and any late callback are dropped.
private final class ProbeNav: NSObject, WKNavigationDelegate {
    let web: WKWebView
    let finished: (Int?, NSError?) -> Void
    let done = Race()
    private var status: Int?

    init(url: URL, warm: Bool, finished: @escaping (Int?, NSError?) -> Void) {
        web = WKWebView(frame: .zero, configuration: configuration(dataStore: warm ? nil : .nonPersistent()))
        self.finished = finished
        super.init()
        web.navigationDelegate = self
        web.load(URLRequest(url: url))
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationResponse: WKNavigationResponse, decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        status = (navigationResponse.response as? HTTPURLResponse)?.statusCode
        decisionHandler(.allow)
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation) { end(nil) }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation, withError error: Error) { fail(error) }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation, withError error: Error) { fail(error) }

    /// The timer answers when the view never does.
    func timeout() { end(NSError(domain: NSURLErrorDomain, code: NSURLErrorTimedOut)) }

    private func fail(_ error: Error) {
        let failure = error as NSError
        if failure.code != NSURLErrorCancelled { end(failure) }
    }

    private func end(_ error: NSError?) {
        guard done.win() else { return }
        finished(status, error)
    }
}

/// The checks run in order, and the last two answer later: cookies from the store, the page from a
/// hidden view. They live in a class so WebKit's completions capture `self`, never a local function.
private final class Doctor {
    let args: Args
    let daemon: Bool
    let reply: Reply
    var seen = Checkup()
    var checks: [CheckLine] = []

    init(_ args: Args, daemon: Bool, reply: @escaping Reply) {
        self.args = args
        self.daemon = daemon
        self.reply = reply
    }

    func run() {
        var info = utsname()
        uname(&info)
        let machine = withUnsafeBytes(of: info.machine) { bytes in
            String(decoding: bytes.prefix(while: { $0 != 0 }), as: UTF8.self)
        }
        checks.append(CheckLine(name: "system", detail: "macOS \(ProcessInfo.processInfo.operatingSystemVersionString), \(machine)"))

        var listed = Set<String>()
        for dir in (args.string("searchPath") ?? environment["PATH"] ?? "").split(separator: ":", omittingEmptySubsequences: false) {
            let path = String(dir)
            guard listed.insert(path).inserted else { continue }
            let binary = "\(path)/umbra"
            var details = stat()
            if lstat(binary, &details) == 0 { seen.copies.append(Copy(path: binary, target: realPath(binary))) }
        }
        seen.apps = ["/Applications/Umbra.app", FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Applications/Umbra.app").path]
            .filter { FileManager.default.fileExists(atPath: $0) }
        checks.append(CheckLine(name: "path", detail: seen.copies.isEmpty ? "no umbra on PATH"
            : seen.copies.map { "\($0.path) -> \($0.target ?? "?")" }.joined(separator: ", ")))

        checks.append(CheckLine(name: "version", detail: "\(thisVersion), \(appBundle?.path ?? "?")"))

        seen.fromSource = !installable
        if args.bool("offline") {
            continueChecks(CheckLine(name: "update", state: "unknown", detail: "--offline", reason: "--offline"))
        } else if let source = releasesURL(asked: true) {
            Updates.check(source, remember: false) { result in
                DispatchQueue.main.async {
                    switch result {
                    case .failure(let error): self.continueChecks(CheckLine(name: "update", state: "unknown", detail: error.message, reason: error.message))
                    case .success(let release):
                        self.seen.latest = release.version
                        self.continueChecks(CheckLine(name: "update", state: "ok", detail: "latest \(release.version)"))
                    }
                }
            }
        } else {
            continueChecks(CheckLine(name: "update", state: "unknown", detail: "updates are off", reason: "updates are off"))
        }
    }

    func finish() {
        let found = findings(seen)
        func owner(_ problem: Problem) -> String {
            switch problem {
            case .sitesFile, .schemeDomain, .siteEntry, .noCheck: return "sites"
            case .notFound, .wrongCopy: return "path"
            case .oldVersion: return "update"
            case .idleSignOut, .sessionExpiry: return "cookies"
            case .couldntCheck: return "keep-signed-in"
            case .pageNetwork, .badLink: return "page"
            }
        }
        for finding in found {
            let name = owner(finding.problem)
            if let index = checks.firstIndex(where: { $0.name == name }) { checks[index].state = "finding" }
        }
        var text = checks.map { "\($0.state.padding(toLength: 8, withPad: " ", startingAt: 0))\($0.name.padding(toLength: 15, withPad: " ", startingAt: 0))\($0.detail)" }.joined(separator: "\n")
        text += "\n\n"
        for finding in found {
            text += "\(finding.problem.rawValue)\(finding.site.map { " \($0)" } ?? ""): \(finding.evidence)\n"
            for (step, fix) in finding.fix.enumerated() { text += "  \(step + 1). \(fix)\n" }
        }
        var value: [String: Any] = [
            "healthy": found.isEmpty,
            "exit": Int(exitCode(found)),
            "checks": checks.map { check -> [String: Any] in
                var entry: [String: Any] = ["check": check.name, "state": check.state, "detail": check.detail]
                if let reason = check.reason { entry["reason"] = reason }
                return entry
            },
            "findings": found.map { finding -> [String: Any] in
                var entry: [String: Any] = ["code": finding.problem.rawValue, "evidence": finding.evidence, "fix": finding.fix, "exit": Int(finding.problem.exit)]
                if let site = finding.site { entry["site"] = site }
                return entry
            },
            "text": text,
        ]
        if args.bool("report") {
            func state(_ name: String) -> String { checks.first { $0.name == name }?.state ?? "ok" }
            func detail(_ name: String) -> String { checks.first { $0.name == name }?.detail ?? "" }
            let sites = seen.sites.map { site -> String in
                var fields = ["\(site.name), \(site.domain), \(redact(site.login))"]
                if let cookie = site.cookie { fields.append("cookie \(cookie)") }
                if let probe = site.probe { fields.append("probe \(probe)") }
                if site.keepSession == true { fields.append("keepSession") }
                if site.keepSignedIn == true { fields.append("keepSignedIn") }
                return fields.joined(separator: ", ")
            }
            value["report"] = [
                "Umbra bug report",
                "Problem: <what you saw, in your words>",
                "Umbra: \(detail("version")); update check: \(state("update")) \(detail("update"))",
                "macOS: \(detail("system"))",
                "Sites: \(sites.joined(separator: "; "))",
                "Daemon: \(detail("daemon"))",
                "Checks: \(checks.map { "\($0.name) -> \($0.state)" }.joined(separator: "; "))",
                "Log lines: \(detail("log"))",
                "Findings: \(found.map { "\($0.problem.rawValue)\($0.site.map { " \($0)" } ?? ""): \($0.evidence)" }.joined(separator: "; "))",
            ].map(redact).joined(separator: "\n")
            value["text"] = text + "\n" + (value["report"] as? String ?? "")
        }
        reply(.success(value))
    }

    func fill(_ name: String, state: String, detail: String = "", reason: String? = nil) {
        guard let at = checks.firstIndex(where: { $0.name == name }) else { return }
        checks[at].state = state
        checks[at].detail = detail
        checks[at].reason = reason
    }

    // Cookies run first. The daemon's store is warm, but the CLI's may not have read its cookies
    // from disk until a web view exists (main.swift warms one the same way for `umbra cookies`),
    // and another umbra may hold the store, which keeps this process from reading it at all.
    func readCookies() {
        if daemon {
            return listCookies()
        }
        guard args.bool("cookiesReadable") else {
            fill("cookies", state: "unknown", reason: "another umbra holds the store")
            return loadPage()
        }
        guard let blank = URL(string: "about:blank") else { return listCookies() }
        // The nav owns the warm view and the timer holds the nav, so both live until the race ends.
        let nav = ProbeNav(url: blank, warm: true) { _, _ in self.listCookies() }
        DispatchQueue.main.asyncAfter(deadline: .now() + 2) { nav.timeout() }
    }

    func listCookies() {
        store.httpCookieStore.getAllCookies { cookies in  // lint:allow cold-cookie-read the warm view loaded about:blank first, so the store has read its cookies
            // getAllCookies answers on the main thread, so no hop is needed.
            for site in self.seen.sites {
                self.seen.cookies[site.name] = cookies.filter { $0.within(site.domain) }.map { CheckupCookie(name: $0.name, expires: $0.expiresDate) }
            }
            self.seen.checkedCookies = true
            let detail = self.seen.sites.map { site in
                let found = self.seen.cookies[site.name] ?? []
                let named = site.cookie == nil ? Array(found.prefix(5)) : found.filter { $0.name == site.cookie }
                let listed = named.map { cookie in
                    cookie.expires.map { "\(cookie.name) (\(ISO8601DateFormatter().string(from: $0)))" } ?? "\(cookie.name) (session)"
                }.joined(separator: ", ")
                return "\(site.name): \(listed)"
            }.joined(separator: "\n")
            self.fill("cookies", state: "ok", detail: detail)
            self.loadPage()
        }
    }

    // The page loads in a hidden view with a store of its own, so it reads no site's cookies and
    // opens no window or tab; 20 seconds is long enough for a slow site and short for doctor's deadline.
    func loadPage() {
        let text = args.string("page") ?? "https://example.com"
        guard let url = URL(string: text), url.scheme != nil, url.host != nil else {
            let error = NSError(domain: NSURLErrorDomain, code: NSURLErrorBadURL)
            seen.page = CheckupPage(url: text, error: error)
            fill("page", state: "ok", detail: "\(text): \(error.localizedDescription)")
            return finish()
        }
        let shown = redact(url.absoluteString)
        let nav = ProbeNav(url: url, warm: false) { status, error in
            self.seen.page = CheckupPage(url: shown, error: error, status: error == nil ? status : nil)
            if let error {
                self.fill("page", state: "ok", detail: "\(shown): \(error.localizedDescription)")
            } else {
                self.fill("page", state: "ok", detail: "loaded \(shown) (\(status.map { String($0) } ?? "?"))")
            }
            self.finish()
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 20) { nav.timeout() }
    }

    // The update check sits fourth in the list, but runs last, because it asks the network.
    func continueChecks(_ update: CheckLine) {
        checks.append(update)
        let file = args.string("sitesFile").map { URL(fileURLWithPath: $0) } ?? sitesFile
        seen.sitesPath = file.path
        do { seen.sites = try readSites(file) } catch { seen.sitesError = "\(error)" }
        if let only = args.string("site") {
            let names = seen.sites.map(\.name)
            seen.sites = seen.sites.filter { $0.name.lowercased() == only.lowercased() }
            guard !seen.sites.isEmpty else {
                reply(.failure(UmbraError(64, "no site named \(only); the sites are \(names.joined(separator: ", "))")))
                return
            }
        }
        checks.append(CheckLine(name: "sites", detail: "\(seen.sites.count) sites in \(file.path)"))
        checks.append(CheckLine(name: "daemon", detail: daemon ? "running (pid \(getpid()))" : "no daemon running"))
        seen.checkedCookies = false
        checks.append(CheckLine(name: "cookies", state: "unknown", reason: "not checked yet"))
        let lines = ((try? String(contentsOf: privateFile("daemon", "log"), encoding: .utf8)) ?? "")
            .split(separator: "\n", omittingEmptySubsequences: true).suffix(20)
            .filter { !$0.contains("sandbox_extension_issue_file") }.map { redact(String($0)) }
        checks.append(CheckLine(name: "log", detail: lines.isEmpty ? "no log" : lines.joined(separator: "\n")))
        let visits = ((try? String(contentsOf: privateFile("keep-signed-in", "log"), encoding: .utf8)) ?? "")
            .split(separator: "\n", omittingEmptySubsequences: true)
        var kept: [String] = []
        for site in seen.sites {
            if let line = visits.last(where: { $0.contains(" \(site.name): ") }) {
                let keptLine = redact(String(line))
                seen.keepLog[site.name] = keptLine
                kept.append(keptLine)
            }
        }
        let agent = Process()
        agent.executableURL = URL(fileURLWithPath: "/bin/launchctl")
        agent.arguments = ["print", "gui/\(getuid())/\(agentLabel)"]
        agent.standardOutput = FileHandle.nullDevice
        agent.standardError = FileHandle.nullDevice
        var loaded = false
        if (try? agent.run()) != nil {
            agent.waitUntilExit()
            loaded = agent.terminationStatus == 0
        }
        checks.append(CheckLine(name: "keep-signed-in", detail: (kept.isEmpty ? "" : kept.joined(separator: "\n") + "\n") + (loaded ? "launch agent loaded" : "no launch agent")))
        checks.append(CheckLine(name: "page", state: "unknown", reason: "not checked yet"))
        readCookies()
    }
}

func doctor(_ args: Args, daemon: Bool, reply: @escaping Reply) {
    Doctor(args, daemon: daemon, reply: reply).run()
}
