// Umbra: the headless browser built for agents. Native WebKit on macOS, invisible, signed in.
//
// A per-profile daemon (`umbra serve`, started on demand, gone after 15 idle minutes) owns the
// tabs and the cookie store; `umbra <command>` and `umbra mcp` are thin clients of it, so a shell
// and an MCP client can drive the same live tabs. `read`, `fetch` and `download` also run
// without a daemon, in this process, for scheduled jobs.
//
// Exit codes: 0 ok, 1 Umbra itself failed, 2 no answer in time or a script threw, 3 signed out,
// 4 the page or download failed, 5 an HTTP error status, 64 usage, 78 a malformed sites file.
import AppKit

var args = Array(CommandLine.arguments.dropFirst().filter { !$0.hasPrefix("-psn_") })

// --profile must take effect before anything reads the environment: `environment`, and with it
// the profile, store and socket, are fixed on first use.
if let index = args.firstIndex(of: "--profile"), index + 1 < args.count {
    setenv("UMBRA_PROFILE", args[index + 1], 1)
    args.removeSubrange(index...index + 1)
}
refuseDefaultProfile()

// launchd starts apps with a soft limit of 256 open files; umbra mcp holds a daemon connection for
// each of up to 256 calls, and the daemon one for each of theirs. macOS refuses a soft limit above OPEN_MAX.
var files = rlimit()
if getrlimit(RLIMIT_NOFILE, &files) == 0, files.rlim_cur < 10240 {
    files.rlim_cur = min(files.rlim_max, 10240)
    setrlimit(RLIMIT_NOFILE, &files)
}

registry = coreCommands() + interactCommands() + captureCommands() + signInCommands() + keepSignedInCommands()
registry += runtimeCommands() + observeCommands() + executionCommands() + scriptCommands() + habitCommands() + resourceCommands() + inspectorCommands()
registry += recordingCommands()
registry += frameCommands()
registry += eventCommands()
registry += processCommands() + doctorCommands()
registry += apiCommands() + semanticCommands()
registry += routeCommands() + triggerCommands() + exploreCommands() + formCommands() + databaseCommands() + compileCommands()
let json = args.contains("--json")
args.removeAll { $0 == "--json" }
// Global options may come before the command too: `umbra --tab work snapshot`.
var leading: [String] = []
while args.count >= 2, globalParams.map({ "--" + $0.name }).contains(args[0]) {
    leading += args.prefix(2)
    args.removeFirst(2)
}
let opensApp = args.isEmpty && leading.isEmpty
let command = args.isEmpty ? "sign-in" : args.removeFirst()
args += leading
if command != "doctor" { _ = sites }  // a malformed sites file stops every command but doctor (exit 78), which reports it

let oneShots = """
    usage: umbra read <url> [--cookie NAME] [--wait SECONDS] [--until JS] [--timeout SECONDS]  < script.js
           umbra fetch <url> [--from PAGE] [--timeout SECONDS]
           umbra download <url> <file> [--timeout SECONDS]
           umbra sign-in [site or URL ...] [--save NAME]
           umbra cookies [domain]
           umbra keep-signed-in [site ...] [--off]
           umbra trigger add|remove|list|check [NAME] [--url URL [--select CSS] | --route SITE/ROUTE [--params JSON]] [--contains TEXT] (--run CMD | --wake claude|codex --prompt TEXT)
           umbra update [--check] [--auto on|off] [--to VERSION]
           umbra --version
           umbra <command> [args]  (session commands below; `umbra help <command>` for details)
    """

let overview = """
    \(oneShots)

    umbra: the headless browser built for agents (native WebKit, invisible, signed in)

    Session (a daemon keeps tabs alive between commands):
    \(registry.map { "  \($0.name.padding(toLength: registry.map(\.name.count).max() ?? 10, withPad: " ", startingAt: 0)) \($0.help.components(separatedBy: ". ").first!.trimmingCharacters(in: ["."]))" }.joined(separator: "\n"))

    Also:
      mcp        Serve every command as an MCP tool over stdio
      schema     Every command and its parameters, as JSON
      serve      Run the daemon in the foreground
      sites      The sites file: which sites you sign in to and how each is checked

    Options: --tab NAME, --timeout SECONDS, --agent NAME, --task NAME, --request ID,
             --deadline UNIX_SECONDS, --json, --profile NAME (a separate store).
    `umbra help <command>` shows a command's parameters.
    """

func option(_ name: String) -> String? {
    guard let index = args.firstIndex(of: name), index + 1 < args.count else { return nil }
    defer { args.removeSubrange(index...index + 1) }
    return args[index + 1]
}

func seconds(_ name: String, default value: Double) -> Double {
    guard let text = option(name) else { return value }
    guard let number = Double(text), number >= 0 else { fail(64, "\(name) takes a number of seconds\n\n\(oneShots)") }
    return number
}

func requestContext() -> [String: Any] {
    var values: [String: Any] = [:]
    for name in ["agent", "task", "request"] { values[name] = option("--" + name) }
    if let text = option("--deadline") {
        guard let deadline = Double(text), deadline.isFinite else { fail(64, "deadline must be finite UNIX seconds") }
        values["deadline"] = deadline
    }
    return values
}

func stdinText() -> String {
    isatty(STDIN_FILENO) != 0 ? "" : String(decoding: FileHandle.standardInput.readDataToEndOfFile(), as: UTF8.self)
}

func oneShotTime(_ deadline: Date, _ timeout: Double) -> Double {
    let remaining = deadline.timeIntervalSinceNow
    guard remaining > 0 else { fail(2, "no answer in \(duration(timeout))") }
    return remaining
}

func oneShotDaemon(_ deadline: Date, _ timeout: Double) -> Bool {
    while true {
        _ = oneShotTime(deadline, timeout)
        let connection = daemonConnection(until: deadline)
        if let fd = connection.fd { close(fd); return true }
        if !connection.retryable {
            let error = connection.failure
            fail(error.code, error.message)
        }
        _ = oneShotTime(deadline, timeout)
        if takeLock(wait: false) != nil { return false }
        usleep(useconds_t(min(0.02, oneShotTime(deadline, timeout)) * 1_000_000))
    }
}

func daemonIsAbsent() -> Bool {
    let connection = daemonConnection()
    if let fd = connection.fd { close(fd); return false }
    if connection.absent { return true }
    show(.failure(connection.failure))
}

/// Prints a daemon reply the way the CLI shows it: its text, or JSON with --json.
func show(_ result: Result<[String: Any], UmbraError>) -> Never {
    switch result {
    case .success(let value):
        for warning in tableWarnings(value) { say(warning) }
        if json || value["text"] == nil {
            var copy = value
            copy["text"] = nil
            let data = try! JSONSerialization.data(withJSONObject: jsonSafe(copy), options: [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes])
            print(String(decoding: data, as: UTF8.self))
        } else if let text = value["text"] as? String, !text.isEmpty {
            print(text)
        }
        exit(0)
    case .failure(let error):
        if json {
            let data = try! JSONSerialization.data(withJSONObject: jsonSafe(["error": error.json]), options: [.sortedKeys, .withoutEscapingSlashes])
            say(String(decoding: data, as: UTF8.self))
            exit(error.code)
        }
        fail(error.code, [error.message, error.details["hint"] as? String].compactMap { $0 }.joined(separator: " "))
    }
}

if !["update", "mcp", "serve", "help", "-h", "--help", "version", "--version", "schema"].contains(command) { Updates.tellOnce() }

switch command {
case "help", "-h", "--help":
    let special = [
        "sign-in": "usage: umbra sign-in [site or URL ...] [--save NAME] [--timeout SECONDS]\n\nShows the person Umbra's sign-in window; opening Umbra.app does the same. Activity shows which reads stopped at a sign-in check and links to Accounts. With no sites it lists every site in ~/.config/umbra/sites.json (or $UMBRA_SITES; umbra help sites) and whether each is signed in, and returns at once. With site names or login URLs, it opens the login page of each one still signed out and returns once all are signed in (exit 0), or exits 3 if the window is closed first, 2 after --timeout (default 900). A signed-in site is never loaded: its page closes the moment the sign-in lands, so the window can't be used to browse. A URL has no check: the person clicks Done. An unknown site name exits 64. With --save NAME (refused, exit 64, if the name or domain is already listed), the one site named becomes a site in the sites file (as the window's Add Account does): a login URL as it is, or the site's address (github.com) or a well-known name (GitHub), whose login page Umbra finds: a known one, else the sign-in its home page links to, else the home page. A sign-in page many sites share (accounts.google.com, login.microsoftonline.com) is refused: name the site itself. Umbra learns the cookie its sign-in sets, so from then on it is checked like the others and agents can use it. The daemon shows the window, so other commands keep working meanwhile.",
        "mcp": "usage: umbra mcp [--print-config]\n\nServes every command as an MCP tool over stdio (JSON-RPC), sharing live tabs with the CLI through this profile's daemon. --print-config prints setup snippets for Claude Code, Codex, Claude Desktop and Cursor.",
        "schema": "usage: umbra schema\n\nEvery daemon command with its description, usage line and JSON Schema for its parameters, as JSON.",
        "update": "usage: umbra update [--check] [--auto on|off] [--to VERSION]\n\nInstalls the latest Umbra from GitHub Releases in place of this one (its daemons stop first; sign-ins and keep-signed-in jobs stay), after checking the download's sha256, signature and version. --check only says whether a newer release exists. --auto on lets an idle daemon install a new release by itself (the Accounts window's checkbox), --auto off stops that. --to VERSION installs that release instead, older ones included, to go back to it (a plain update installs only a newer one). A release build checks once a day and says so here, to agents over MCP and in the Accounts window; UMBRA_UPDATES=off turns all of it off. A build from source updates with git pull && make install.",
        "serve": "usage: umbra serve\n\nRuns this profile's daemon in the foreground. Normally it starts by itself on the first session command and exits after UMBRA_IDLE seconds (default 900) without commands.",
        "sites": "usage: ~/.config/umbra/sites.json (or $UMBRA_SITES)\n\nThe sites you sign in to, as a JSON array of objects. Add Account and sign-in --save write it. A file that doesn't parse stops every command (exit 78); no file means no sites. name, domain and login are required, with cookie, probe or neither as the signed-in check.\n\n" + siteFields.map { "  " + $0.name.padding(toLength: 14, withPad: " ", startingAt: 0) + $0.help }.joined(separator: "\n"),
    ]
    if let name = args.first, let text = special[name] {
        print(text)
    } else if let name = args.first, let found = lookup(name) {
        print(usageLine(found) + "\n\n" + found.help + "\n")
        for param in parameters(found) {
            print("  " + (param.positional ? param.name : "--\(param.name)").padding(toLength: 14, withPad: " ", startingAt: 0) + param.help)
        }
    } else {
        print(overview)
    }
case "version", "--version":
    print("umbra " + thisVersion)
case "update":
    if let mode = option("--auto") {
        guard ["on", "off"].contains(mode) else { fail(64, "usage: umbra update [--check] [--auto on|off] [--to VERSION]") }
        Updates.setAuto(mode == "on")
        print(mode == "on" ? "Umbra installs new releases by itself when idle" : "Umbra installs new releases only when asked (umbra update)")
        exit(0)
    }
    let check = args.contains("--check")
    args.removeAll { $0 == "--check" }
    let wanted = option("--to")
    guard args.isEmpty, !(check && wanted != nil) else { fail(64, "usage: umbra update [--check] [--auto on|off] [--to VERSION]") }
    if let wanted, wanted.range(of: #"^[0-9]+\.[0-9]+\.[0-9]+$"#, options: .regularExpression) == nil {
        fail(64, "umbra update --to needs a release version such as 0.7.0, not \(wanted)")
    }
    guard let latest = releasesURL(asked: true) else { fail(1, "updates are off (UMBRA_UPDATES=off)") }
    // A release's own answer sits beside the latest one's: GitHub's releases/tags/vVERSION next to releases/latest.
    let source = wanted.map { latest.deletingLastPathComponent().appendingPathComponent("tags/v\($0)") } ?? latest
    if check {
        var answer: Result<Updates.Release, UmbraError>!
        let done = DispatchSemaphore(value: 0)
        Updates.check(source) { answer = $0; done.signal() }
        done.wait()
        switch answer! {
        case .failure(let error): fail(error.code, error.message)
        case .success(let release):
            print(isNewer(release.version, than: thisVersion) ? "Umbra \(release.version) is available (this is \(thisVersion)): run umbra update"
                  : "Umbra \(thisVersion) is up to date")
        }
        exit(0)
    }
    guard installable else { fail(1, "This Umbra was built from source: update it with git pull && make install, or switch to releases with install.sh") }
    switch Updates.update(source, to: wanted) {
    case .success(let result): print(result.text)
    case .failure(let error): fail(error.code, error.message)
    }
case "schema":
    let data = try! JSONSerialization.data(withJSONObject: schemaJSON(), options: [.prettyPrinted, .sortedKeys])
    print(String(decoding: data, as: UTF8.self))
case "serve":
    Daemon().run()
case "mcp":
    runMCP()

// One-shots keep their original contract (raw output, exit codes) whether or not a daemon runs.
case "read":
    let context = requestContext()
    let cookie = option("--cookie")
    let wait = seconds("--wait", default: 0)
    let until = option("--until")
    let timeout = seconds("--timeout", default: 90)
    guard args.count == 1, let url = URL(string: args[0]) else { fail(64, usageLine(lookup("read")!)) }
    let script = stdinText()
    var values: [String: Any] = ["url": args[0], "script": script, "wait": wait, "timeout": timeout + wait]
    values.merge(context) { _, new in new }
    values["cookie"] = cookie
    values["until"] = until
    let budget = requestDeadline(values), deadline = budget ?? Date().addingTimeInterval(timeout + wait)
    if !context.isEmpty || oneShotDaemon(deadline, timeout + wait) {
        if budget != nil { values["deadline"] = deadline.timeIntervalSince1970 }
        switch call("read", values, spawn: !context.isEmpty) {
        case .success(let value): emit(value["output"]); exit(0)
        case .failure(let error) where error.code == 3: fail(3, error.message + " " + readSignInAdvice)
        case .failure(let error): fail(error.code, error.message)
        }
    }
    headless(timeout: oneShotTime(deadline, timeout + wait)) { read(url, script: script, cookie: cookie, wait: wait, until: until) }
case "fetch":
    let context = requestContext()
    let from = option("--from")
    let timeout = seconds("--timeout", default: 90)
    guard args.count == 1, let url = URL(string: args[0]), url.host != nil,
          let page = URL(string: from ?? "/robots.txt", relativeTo: url)?.absoluteURL else { fail(64, usageLine(lookup("fetch")!)) }
    var values: [String: Any] = ["url": args[0], "timeout": timeout, "_next": true]  // answer `next` even when false
    values.merge(context) { _, new in new }
    values["from"] = from
    let budget = requestDeadline(values), deadline = budget ?? Date().addingTimeInterval(timeout)
    if !context.isEmpty || oneShotDaemon(deadline, timeout) {
        if budget != nil { values["deadline"] = deadline.timeIntervalSince1970 }
        switch call("fetch", values, spawn: !context.isEmpty) {
        case .success(let value):
            FileHandle.standardOutput.write(Data((value["body"] as? String ?? "").utf8))
            // An app update can leave a daemon of the version before it running, which doesn't answer this.
            if let next = value["next"] as? Bool { if next { say(nextPageNote) } } else { say(oldDaemonNote) }
            let status = value["status"] as? Int ?? 0
            (200..<300).contains(status) ? exit(0) : fail(5, "HTTP \(status)")
        case .failure(let error): fail(error.code, error.message)
        }
    }
    headless(timeout: oneShotTime(deadline, timeout)) { fetch(url, from: page) }
case "download":
    let context = requestContext()
    let timeout = seconds("--timeout", default: 300)
    guard args.count == 2, let url = URL(string: args[0]) else { fail(64, usageLine(lookup("download")!)) }
    let file = URL(fileURLWithPath: args[1]).standardizedFileURL
    var values = ["url": args[0], "file": file.path, "timeout": timeout].merging(context) { _, new in new }
    let budget = requestDeadline(values), deadline = budget ?? Date().addingTimeInterval(timeout)
    if !context.isEmpty || oneShotDaemon(deadline, timeout) {
        if budget != nil { values["deadline"] = deadline.timeIntervalSince1970 }
        switch call("download", values, spawn: !context.isEmpty) {
        case .success: exit(0)
        case .failure(let error): fail(error.code, error.message)
        }
    }
    headless(timeout: oneShotTime(deadline, timeout)) { Download(url, to: file) }

case "sign-in":
    // The daemon shows the window: it owns the store, so agents keep working while a person signs
    // in. Opening Umbra.app runs this with no arguments.
    let context = requestContext()
    let timeout = seconds("--timeout", default: 900)
    let save = option("--save")
    // An account being added may be named by its address: the daemon finds its login page.
    if save == nil || args.count != 1, case .failure(let error) = resolveSites(args) { fail(error.code, error.message) }
    var values: [String: Any] = ["sites": args, "timeout": timeout, "sitesFile": sitesFile.path]
    values.merge(context) { _, new in new }
    values["save"] = save
    if opensApp { values["_opensApp"] = true }
    show(call("sign-in", values))

case "keep-signed-in":
    // Through the daemon when one runs, else here: the launch agent never starts one.
    var values: [String: Any] = [:]
    switch parseArguments(lookup(command)!, args) {
    case .failure(let error): fail(error.code, error.message)
    case .success(let parsed): values = parsed
    }
    values["sitesFile"] = sitesFile.path
    values["scheduled"] = environment["XPC_SERVICE_NAME"] == agentLabel  // launchd names its job this way
    // The store, or a daemon to ask, whichever comes first: a daemon starting meanwhile takes the store
    // for its whole life, and the agent's runs would wait behind it.
    while takeLock(wait: false) == nil {
        let connection = daemonConnection()
        if let fd = connection.fd { close(fd); show(unreached(call(command, values, spawn: false), file: sitesFile)) }
        if !connection.retryable { show(.failure(connection.failure)) }
        usleep(100_000)
    }
    headless(timeout: values["timeout"] as? Double ?? 180) {
        keepSignedIn(Args(values: values)) { show($0) }
        return NSNull()
    }

case "trigger":
    triggerMain(args)

case "status" where daemonIsAbsent(), "stop" where daemonIsAbsent():
    print("no daemon running for profile \(profile ?? "default")")
case "cookies" where daemonIsAbsent():
    NSApplication.shared.setActivationPolicy(.prohibited)
    takeLock()
    silenceWebKit()
    // A store with no web view yet may not have read its cookies from disk (seen on a fresh CI
    // runner): load a blank page first, then list.
    let warm = Page(URL(string: "about:blank")!) { _ in printCookies(args.first) }
    withExtendedLifetime(warm) { NSApplication.shared.run() }

case "doctor":
    var values: [String: Any] = [:]
    guard let doctorCommand = lookup("doctor") else { fail(1, "this umbra has no doctor") }
    switch parseArguments(doctorCommand, args) {
    case .failure(let error): fail(error.code, error.message)
    case .success(let parsed): values = parsed
    }
    values["sitesFile"] = sitesFile.path
    values["searchPath"] = environment["PATH"] ?? ""
    let print = { (result: Result<[String: Any], UmbraError>) -> Never in
        guard case .success(let value) = result else { show(result) }
        if json {
            var copy = value
            copy["text"] = nil
            let data = (try? JSONSerialization.data(withJSONObject: jsonSafe(copy), options: [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes])) ?? Data()
            Swift.print(String(decoding: data, as: UTF8.self))
        } else {
            Swift.print(value["text"] as? String ?? "")
        }
        exit(Int32(value["exit"] as? Int ?? 1))
    }
    let connection = daemonConnection()
    if let fd = connection.fd { close(fd); print(call("doctor", values, spawn: false)) }
    NSApplication.shared.setActivationPolicy(.prohibited)
    silenceWebKit()
    values["cookiesReadable"] = takeLock(wait: false) != nil
    doctor(Args(values: values), daemon: false) { print($0) }
    NSApplication.shared.run()

default:
    guard let found = lookup(command) else { fail(64, "\(oneShots)\n\nunknown command: \(command)") }
    switch parseArguments(found, args) {
    case .failure(let error): fail(error.code, error.message)
    case .success(var values):
        if let key = ["eval": "script", "script": "body"][found.name], values[key] == nil || values[key] as? String == "-" { values[key] = stdinText() }
        values["cwd"] = FileManager.default.currentDirectoryPath  // relative paths mean the caller's directory
        values["sitesFile"] = sitesFile.path  // and the caller's sites file, which may not be the daemon's
        let spawn = !["status", "stop", "cookies"].contains(found.name)
        show(call(found.name, values, spawn: spawn))
    }
}
