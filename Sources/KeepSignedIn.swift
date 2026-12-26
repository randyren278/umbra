// Keep signed in: a launch agent runs `umbra keep-signed-in` every ten minutes, and each run visits
// the sites marked keepSignedIn, so a site that signs you out when idle never sees you idle.
import AppKit
import IOKit.pwr_mgt
import WebKit

let agentLabel = "com.randyren.umbra.keep-signed-in" + (profile.map { "." + $0.replacingOccurrences(of: "/", with: "_") } ?? "")
let agentFile = (environment["UMBRA_AGENTS"].map { URL(fileURLWithPath: $0) }
                 ?? FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/LaunchAgents"))
    .appendingPathComponent(agentLabel + ".plist")

/// Runs launchctl and waits for it without turning the run loop, so no other request runs meanwhile.
@discardableResult
func launchctl(_ arguments: String...) -> Bool {
    var files: posix_spawn_file_actions_t?
    posix_spawn_file_actions_init(&files)
    posix_spawn_file_actions_addopen(&files, 1, "/dev/null", O_WRONLY, 0)
    posix_spawn_file_actions_addopen(&files, 2, "/dev/null", O_WRONLY, 0)
    let argv: [UnsafeMutablePointer<CChar>?] = (["launchctl"] + arguments).map { strdup($0) } + [nil]
    defer {
        argv.forEach { free($0) }
        posix_spawn_file_actions_destroy(&files)
    }
    var pid: pid_t = 0
    guard posix_spawn(&pid, "/bin/launchctl", &files, nil, argv, environ) == 0 else { return false }
    var status: Int32 = 0
    while waitpid(pid, &status, 0) < 0 {
        if errno != EINTR { return false }
    }
    return status == 0
}

/// The log exists before launchd opens it, readable by its owner only.
func ensurePrivate(_ path: String) {
    let fd = open(path, O_WRONLY | O_CREAT | O_APPEND, 0o600)
    guard fd >= 0 else { return }
    fchmod(fd, 0o600)
    close(fd)
}

/// Installs the launch agent while any site in the file is kept signed in, and removes it once none
/// is. It is rewritten each time, so it always runs this copy of Umbra with this sites file.
func syncAgent(_ file: URL) throws {
    let kept = try readSites(file).contains { $0.keepSignedIn == true }
    // A job whose run is starting is taken down after bootout returns: wait until launchd lets it go.
    let job = "gui/\(getuid())/\(agentLabel)"
    launchctl("bootout", job)
    for _ in 0..<50 where launchctl("print", job) { pause(0.1) }
    guard kept else {
        try? FileManager.default.removeItem(at: agentFile)
        return
    }
    var variables = ["UMBRA_SITES": file.path]
    variables["UMBRA_PROFILE"] = profile
    let log = privateFile("keep-signed-in", "log").path
    ensurePrivate(log)  // launchd would create it readable by everyone
    var program = Bundle.main.executableURL?.path ?? CommandLine.arguments[0]
    if let resolved = realpath(program, nil) {
        program = String(cString: resolved)
        free(resolved)
    }
    let agent: [String: Any] = [
        "Label": agentLabel,
        "ProgramArguments": [program, "keep-signed-in"],
        "EnvironmentVariables": variables,
        // Every ten minutes by the clock: unlike StartInterval, a visit missed while the Mac slept runs on wake.
        "StartCalendarInterval": stride(from: 0, to: 60, by: 10).map { ["Minute": $0] },
        "RunAtLoad": true,
        "StandardOutPath": log,
        "StandardErrorPath": log,
    ]
    do {
        try FileManager.default.createDirectory(at: agentFile.deletingLastPathComponent(), withIntermediateDirectories: true)
        try PropertyListSerialization.data(fromPropertyList: agent, format: .xml, options: 0).write(to: agentFile, options: .atomic)
    } catch {
        throw UmbraError(1, "could not write \(agentFile.path): \(error.localizedDescription)")
    }
    guard launchctl("bootstrap", "gui/\(getuid())", agentFile.path) else {
        try? FileManager.default.removeItem(at: agentFile)  // or it would load at the next login anyway
        throw UmbraError(1, "launchctl could not load \(agentFile.path)")
    }
}

/// A running job rereads its sites file each visit. Only remove it if it used this file and
/// the last kept account is gone. A different sites file can own this profile's schedule.
func removeUnusedAgent(for file: URL) throws {
    guard let data = try? Data(contentsOf: agentFile),
          let job = try PropertyListSerialization.propertyList(from: data, options: [], format: nil) as? [String: Any],
          let path = (job["EnvironmentVariables"] as? [String: String])?["UMBRA_SITES"],
          URL(fileURLWithPath: path).resolvingSymlinksInPath() == file.resolvingSymlinksInPath(),
          try !readSites(file).contains(where: { $0.keepSignedIn == true }) else { return }
    try syncAgent(file)
    if FileManager.default.fileExists(atPath: agentFile.path) || launchctl("print", "gui/\(getuid())/\(agentLabel)") {
        throw UmbraError(1, "Could not remove \(agentLabel). The saved account was removed from \(file.path).")
    }
}

/// Marks sites from the file as kept signed in, or not, and brings the launch agent in line.
func keep(_ names: [String], _ on: Bool, file: URL) -> Result<[Site], UmbraError> {
    if let link = names.first(where: { ["http", "https"].contains(URL(string: $0)?.scheme ?? "") }) {
        return .failure(UmbraError(64, "\(link) is a URL: keep-signed-in takes site names from \(file.path) "
                                   + "(`umbra sign-in <login URL> --save NAME` adds one)"))
    }
    do {
        return try withFileLock(file) { file in
            let named = try resolveSites(names, file: file).get()
            let before = try readSites(file).filter { site in named.contains(where: site.matches) }  // in file order, once each
            var chosen = before
            do {
                for index in chosen.indices {
                    chosen[index].keepSignedIn = on
                    try saveSiteWhileLocked(chosen[index], to: file, onlyIfSaved: true)
                }
                try syncAgent(file)
            } catch {
                // The file goes back as it was, so it never claims sites are kept that nothing visits.
                for var site in before {
                    site.keepSignedIn = site.keepSignedIn ?? false
                    try? saveSiteWhileLocked(site, to: file, onlyIfSaved: true)
                }
                try? syncAgent(file)
                throw error
            }
            return .success(chosen)
        }
    } catch {
        return .failure(error as? UmbraError ?? UmbraError(1, "could not save \(file.path): \(error)"))
    }
}

/// Now, for what keep-signed-in remembers: the clock's, which a test moves with UMBRA_CLOCK.
func keepNow() -> Double { clock.now.timeIntervalSince1970 }

/// Wait through a keep-signed-in page's final check and any recovery, then give up the
/// turn before the visit can run its own sign-in checks.
private var renewing: [String: (site: Site, turn: Gate.Turn)] = [:]

func afterRenewal(_ url: URL, _ visit: @escaping () -> Void) {
    guard let renewal = renewing.values.first(where: { $0.turn.held && $0.site.owns(url) }) else { return visit() }
    siteTurns.run(renewal.site.name, timeout: 150) { turn in
        turn.release()
        afterRenewal(url, visit)
    }
}

/// A request to the site, so it counts you as active, that also says whether you're still signed
/// in: the probe, or the login page loaded for a site with neither probe nor cookie. A site with only
/// a cookie is visited at its root: it is signed in while the cookie is there and the site, once
/// reached, doesn't send the visit to a sign-in page. `reached` says the site answered at all.
func probe(_ site: Site, done: @escaping (_ result: Signed, _ reached: Bool) -> Void) {
    Check.heard.remove(site.name)
    Check.offline.remove(site.name)
    guard site.probeScript == nil, site.probeURL == nil, site.cookie != nil, let root = site.base.flatMap({ URL(string: "/", relativeTo: $0)?.absoluteURL }) else {
        let viaPage = site.probeScript != nil || site.probeURL == nil && site.cookie == nil  // answered by what a page showed
        return Check.runNow(site) { done($0, viaPage ? $0 != .unknown : Check.heard.remove(site.name) != nil) }
    }
    Check.visit(site, root) { visit in
        Check.runNow(site) { result in
            let reached = visit == .answered || visit == .sentToSignIn
            guard result == .yes, visit != .answered else { return done(result, reached) }
            if visit == .sentToSignIn {
                Check.lastReason[site.name] = "redirected_to_login"
                return done(.no, true)
            }
            if visit == .offline { Check.offline.insert(site.name) }
            Check.lastReason[site.name] = "unreachable"
            Check.why[site.name] = visit == .offline ? "the site couldn't be reached" : "the site didn't answer as expected"
            done(.unknown, false)
        }
    }
}

/// A probe that waits for the network: a run launchd starts as the Mac wakes comes before Wi-Fi does.
func probeOnline(_ site: Site, waits: ArraySlice<Double> = [2, 4, 8], done: @escaping (_ result: Signed, _ reached: Bool) -> Void) {
    probe(site) { result, reached in
        guard result == .unknown, Check.offline.contains(site.name), let wait = waits.first else { return done(result, reached) }
        wallClock.after(wait, on: .main) { probeOnline(site, waits: waits.dropFirst(), done: done) }
    }
}

/// Keeps the Mac awake until released: a visit cut off by sleep may have spent a single-use token
/// whose replacement never arrives. macOS honors the second kind, which also holds off a closed lid's
/// sleep, only on power.
final class Awake {
    private var ids: [IOPMAssertionID] = []

    init() {
        for kind in [kIOPMAssertPreventUserIdleSystemSleep, kIOPMAssertionTypePreventSystemSleep] {
            var id = IOPMAssertionID(0)
            let name = "Umbra keep-signed-in \(profile ?? "default")"
            if IOPMAssertionCreateWithName(kind as CFString, IOPMAssertionLevel(kIOPMAssertionLevelOn), name as CFString, &id) == kIOReturnSuccess { ids.append(id) }
        }
    }

    func release() {
        ids.forEach { IOPMAssertionRelease($0) }
        ids = []
    }
}

/// One site's turn: its strategy's action, the check, and, when a session has just ended, a try at
/// getting it back with no credentials (the site's page refreshing it, then its login URL following
/// an identity provider). What happened is remembered, and a lapse is told to the person once.
func tend(_ site: Site, done: @escaping (Memory, Signed) -> Void) {
    siteTurns.run(site.name, timeout: 150) { turn in
        var memory = Sessions.load()[site.name] ?? Memory()
        let strategy = site.keepAlive?.rawValue ?? memory.strategy ?? "ping"
        let began = wallClock.now
        var rendered = false  // this turn's own render loaded the page
        var seen = keepNow()  // when the site answered, not after a recovery's page loads
        let end = { (result: Signed) in
            // A turn that timed out is another run's now, and so is the site's memory.
            if turn.held {
                renewing[site.name] = nil
                memory = Sessions.save(site.name, memory)
            }
            turn.release()
            done(memory, result)
        }
        let finish = { (result: Signed, reached: Bool, by: String?, reason: String?) in
            let event = Sessions.record(&memory, result, contact: reached, strategy: strategy, recoveredBy: by,
                                        override: site.keepAlive, at: seen, reason: reason)
            let say = { (kind: String, title: String, body: String) in
                Notify.post(kind, site: site.name, title: title, body: body) { end(result) }
            }
            switch event {
            case .lapse where !memory.notified:
                memory.notified = true
                let detail: String
                if memory.reason == "interaction_required" {
                    detail = "; it requires MFA or interactive verification"
                } else if memory.strategy == "remind" {
                    detail = "; it ends sessions at a fixed age, so Umbra will tell you before the next one ends"
                } else {
                    detail = ""
                }
                say("signed-out", "\(site.name) signed out",
                    "Run `umbra sign-in \(site.name)` to sign in again" + detail)
            case .recovered: say("recovered", "\(site.name) signed in", "\(site.name) is signed in again")
            case .remind:
                say("remind", "\(site.name) will sign out soon", "Its sessions last about \(Int((memory.lifetime ?? 0).rounded())) seconds; run `umbra sign-in \(site.name)` to start a new one")
            default: end(result)
            }
        }
        let recover = { (result: Signed, reached: Bool) in
            seen = keepNow()
            let reason = Check.lastReason[site.name]
            if let met = Sessions.load()[site.name]?.idpDomains { memory.idpDomains = met }  // this turn's pages may have met one
            guard result == .no, reason != "interaction_required",
                  memory.state == "signedIn" || !memory.idpDomains.isEmpty else {
                return finish(result, reached, nil, reason)
            }
            var steps: [(URL, String)] = []
            if let app = site.appPage, site.checkedByRequest, !rendered { steps.append((app, "render")) }
            if let loginURL = URL(string: site.login), site.checkedByRequest || site.probeScript != nil {
                steps.append((loginURL, "sso"))
            }
            func attempt(_ steps: ArraySlice<(URL, String)>) {
                // The run answers at 110 seconds; a page begun after 40 might not be done by then.
                guard let (url, how) = steps.first, wallClock.now.timeIntervalSince(began) < 40 else { return finish(.no, reached, nil, Check.lastReason[site.name] ?? reason) }
                guard turn.held else { return }
                renewing[site.name] = (site, turn)
                Refresh.run(url, site: site) {
                    probe(site) { again, heard in
                        if again == .yes { return finish(.yes, heard, how, nil) }
                        if Check.lastReason[site.name] == "interaction_required" {
                            return finish(.no, heard, nil, "interaction_required")
                        }
                        attempt(steps.dropFirst())
                    }
                }
            }
            attempt(steps[...])
        }
        let check = {
            guard turn.held else { return }
            if site.probeScript != nil || !site.checkedByRequest { renewing[site.name] = (site, turn) }
            probeOnline(site, done: recover)
        }
        guard strategy == "render", let page = site.appPage else { return check() }
        // Avoid spawning a competing Refresh WKWebView if a live agent tab on this site is actively busy:
        // wait briefly for the tab to finish refreshing, then check the resulting session.
        func waitIdle(_ waited: Double = 0) {
            guard SignInWindow.tabBusy(site), waited < 10 else { return check() }
            wallClock.after(0.25, on: .main) { waitIdle(waited + 0.25) }
        }
        if SignInWindow.tabBusy(site) { return waitIdle() }
        sessionMark(site) { before in
            // A tab may have started navigating while we read the session state.
            if SignInWindow.tabBusy(site) { return waitIdle() }
            guard turn.held else { return }
            renewing[site.name] = (site, turn)
            Refresh.runMeasuring(page, site: site) { storageHash, loaded in
                rendered = loaded
                sessionMark(site) { after in
                    if after.maxExpiry > before.maxExpiry + 1 || after.cookieHash != before.cookieHash {
                        memory.moved = true
                    }
                    if let storageHash {
                        if let previous = memory.storageHash, previous != storageHash { memory.moved = true }
                        memory.storageHash = storageHash
                    }
                    check()
                }
            }
        }
    }
}

/// Visits each site at once, keeps the cookies they set, and answers with a line per site. A
/// scheduled run leaves alone a site it visited recently and checks a signed-out one hourly.
func visitAll(_ chosen: [Site], scheduled: Bool = false, reply: @escaping Reply) {
    let at = ISO8601DateFormatter().string(from: clock.now)
    var memories = Sessions.load()
    var found: [String: Signed] = [:]
    var skipped: Set<String> = []
    let group = DispatchGroup()
    let awake = Awake()
    for site in chosen {
        let memory = memories[site.name] ?? Memory()
        if scheduled, !Sessions.due(memory, at: keepNow()) {
            skipped.insert(site.name)
            found[site.name] = memory.state == "signedIn" ? .yes : memory.state == "signedOut" ? .no : .unknown
            continue
        }
        group.enter()
        let race = Race()
        let end = { (result: Signed) in
            guard race.win() else { return }
            found[site.name] = result
            group.leave()
        }
        tend(site) { memories[site.name] = $0; end($1) }
        // The run is answered whatever a site does: a site never goes unreported.
        clock.after(110, on: .main) { Check.why[site.name] = "no answer in 110 seconds"; end(.unknown) }
    }
    group.notify(queue: .main) {
        persist {
            awake.release()
            let states = chosen.map { site -> (Site, String) in
                (site, found[site.name] == .yes ? "signedIn" : found[site.name] == .no ? "signedOut" : "unknown")
            }
            let text = states.map { site, state in
                "\(at) \(site.name): " + ["signedIn": "signed in",
                                          "signedOut": "signed out; `umbra sign-in \(site.name)` signs in again"][state, default: "couldn't check (\(Check.why[site.name] ?? "the site didn't answer as expected"))"]
                    + (skipped.contains(site.name) ? " (not due; last checked \(memories[site.name]?.checkedAt.map { ISO8601DateFormatter().string(from: Date(timeIntervalSince1970: $0)) } ?? "never"))" : "")
            }.joined(separator: "\n")
            let rows = states.map { site, state in
                ["site": site.name, "state": state].merging(Sessions.describe(memories[site.name] ?? Memory(), override: site.keepAlive)) { mine, _ in mine }
            }
            if states.contains(where: { $0.1 == "signedOut" }) { return reply(.failure(UmbraError(3, text, details: ["sites": rows]))) }
            if states.contains(where: { $0.1 == "unknown" }) { return reply(.failure(UmbraError(4, text, details: ["sites": rows]))) }
            reply(.success(["at": at, "sites": rows, "text": text]))
        }
    }
}

/// What a client prints when the daemon never ran its keep-signed-in request in time: a line for
/// every kept site, so none goes unreported.
func unreached(_ result: Result<[String: Any], UmbraError>, file: URL) -> Result<[String: Any], UmbraError> {
    guard case .failure(let error) = result, error.code == 2, let kept = try? readSites(file).filter({ $0.keepSignedIn == true }), !kept.isEmpty else { return result }
    let at = ISO8601DateFormatter().string(from: clock.now)
    return .failure(UmbraError(4, kept.map { "\(at) \($0.name): couldn't check (\(error.message))" }.joined(separator: "\n")))
}

/// The command, in the daemon or in a one-shot run: `site` names mark (or with --off unmark) those
/// sites; with none, every marked site is visited.
func keepSignedIn(_ args: Args, reply: @escaping Reply) {
    let names = args.strings("sites")
    let file = args.string("sitesFile").map { URL(fileURLWithPath: $0) } ?? sitesFile
    requestSitesFiles.insert(file)  // its kept sites' cookies are kept too
    ensurePrivate(privateFile("keep-signed-in", "log").path)
    if args.bool("off") {
        if names.isEmpty { return reply(.failure(UmbraError(64, "--off needs the sites to stop keeping signed in"))) }
        return reply(keep(names, false, file: file).map { chosen in
            ["sites": chosen.map(\.name), "text": chosen.map { "\($0.name): no longer kept signed in" }.joined(separator: "\n")]
        })
    }
    if !names.isEmpty {
        switch keep(names, true, file: file) {
        case .failure(let error): return reply(.failure(error))
        case .success(let chosen): return visitAll(chosen, reply: reply)
        }
    }
    let kept: [Site]
    do { kept = try readSites(file).filter { $0.keepSignedIn == true } } catch {
        return reply(.failure(UmbraError(78, "could not read \(file.path): \(error)")))
    }
    if kept.isEmpty { return reply(.success(["sites": [], "text": "no site is kept signed in; `umbra keep-signed-in <site>` turns it on"])) }
    visitAll(kept, scheduled: args.bool("scheduled"), reply: reply)
}

func keepSignedInCommands() -> [Command] {
    [
        Command(name: "keep-signed-in", help: "Keep sites from signing you out for being idle: Umbra visits each site marked keepSignedIn in the sites file every ten minutes, from a launch agent that runs this command. With site names, marks them (installing the agent) and visits them now; with --off, unmarks them (the agent goes with the last one). With no names, visits every marked site now. When a hidden page is refreshing a session, open waits for it on that site. The request timeout still applies. Each site gets what keeps its session alive (a request, its page loaded so its JavaScript refreshes the session, a login-URL retry, or a reminder before a fixed-age session ends), learned from its history and overridable with keepAlive in the sites file; a sign-out is notified once. Prints a line per site (with --json, also each site's strategy, state and learned limits); exits 3 if one is signed out, 4 if one couldn't be checked.",
                params: [Param(name: "sites", kind: .array, help: "Site names from the sites file", positional: true),
                         Param(name: "off", kind: .boolean, help: "Stop keeping these sites signed in")],
                usesTab: false, mcp: false, timeout: 180) { args, _, reply in
            keepSignedIn(args, reply: reply)
        },
    ]
}
