// Triggers: a page (or a learned route) that changes runs a command, or wakes Claude Code or Codex
// with the new content (a route of rows: the rows that changed). A launch agent runs `umbra trigger check` every five minutes; each check
// reads through `umbra read` or `umbra fetch` (the daemon when one runs, never starting one).
import CryptoKit
import Foundation

struct Trigger: Codable {
    var url: String?                 // a page, its text (or --select's) is watched
    var select: String?
    var site: String?                // or a learned route's JSON
    var route: String?
    var params: String?
    var contains: String?            // fire when this appears, instead of on any change
    var prompt: String?              // for --wake
    var run: String
    var cwd: String
    var path: String                 // PATH where it was added: launchd's has no claude, codex or node
    var hash: String?
    var matched: Bool?
    var checked: String?
    var fired: String?
    var error: String?
    var cursor: Int?                 // the last change to the route's stored rows this trigger has seen
    var database: String?            // the id of the database that number is in

    var source: String { url ?? "\(site ?? "") \(route ?? "")" + (params.map { " \($0)" } ?? "") }
}

let triggersFile = supportDir.appendingPathComponent(profileFile("triggers", "json"))
let triggersLog = supportDir.appendingPathComponent(profileFile("triggers", "log"))
let triggerLabel = "com.randyren.umbra.triggers" + (profile.map { "." + $0.replacingOccurrences(of: "/", with: "_") } ?? "")
let triggerAgentFile = agentFile.deletingLastPathComponent().appendingPathComponent(triggerLabel + ".plist")

func triggerFile(_ name: String) -> URL { supportDir.appendingPathComponent(profileFile("trigger", name + ".txt")) }

/// No file is no triggers; one that can't be read is never replaced.
func readTriggers() -> [String: Trigger] {
    guard FileManager.default.fileExists(atPath: triggersFile.path) else { return [:] }
    guard let data = try? Data(contentsOf: triggersFile), let triggers = try? JSONDecoder().decode([String: Trigger].self, from: data) else {
        fail(78, "could not read \(triggersFile.path): fix or delete it")
    }
    return triggers
}

func writeTriggers(_ triggers: [String: Trigger]) {
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes]
    do {
        try encoder.encode(triggers).write(to: triggersFile, options: .atomic)
        try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: triggersFile.path)
    } catch { fail(1, "could not save \(triggersFile.path): \(error.localizedDescription)") }
}

private var program: String {
    let path = Bundle.main.executableURL?.path ?? CommandLine.arguments[0]
    guard let resolved = realpath(path, nil) else { return path }
    defer { free(resolved) }
    return String(cString: resolved)
}

/// Runs this umbra and waits: its exit code, standard output and error.
private func umbraRun(_ arguments: [String], input: String = "") -> (code: Int32, out: String, err: String) {
    let process = Process(), out = Pipe(), err = Pipe(), stdin = Pipe()
    process.executableURL = URL(fileURLWithPath: program)
    process.arguments = arguments
    (process.standardOutput, process.standardError, process.standardInput) = (out, err, stdin)
    do { try process.run() } catch { return (1, "", "could not run umbra: \(error.localizedDescription)") }
    stdin.fileHandleForWriting.write(Data(input.utf8))
    try? stdin.fileHandleForWriting.close()
    var output = Data()
    let reading = Thread { output = out.fileHandleForReading.readDataToEndOfFile() }
    reading.start()
    let error = err.fileHandleForReading.readDataToEndOfFile()
    process.waitUntilExit()
    while reading.isExecuting || !reading.isFinished { pause(0.001) }
    return (process.terminationStatus, String(decoding: output, as: UTF8.self),
            String(decoding: error, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines))
}

private func literal(_ text: String) -> String {
    String(decoding: canonical(text), as: UTF8.self)
}

/// What the trigger watches, now: the page's text, or the route's JSON with its keys sorted, and
/// whether its list has another page (nil: a daemon of an older version can't say).
private func content(_ trigger: Trigger) -> Result<(text: String, next: Bool?), UmbraError> {
    if let url = trigger.url {
        let element = trigger.select.map { "document.querySelector(\(literal($0)))" } ?? "document.body"
        var arguments = ["read", url]
        // A site from the sites file with a cookie: a login page in its place is signed out (exit 3), not a change.
        if let host = URL(string: url)?.host, let cookie = sites.first(where: { site in
            let domain = site.domain.trimmingCharacters(in: ["."])
            return site.cookie != nil && (host == domain || host.hasSuffix("." + domain))
        })?.cookie { arguments += ["--cookie", cookie] }
        if let select = trigger.select { arguments += ["--until", "document.querySelector(\(literal(select)))"] }
        let read = umbraRun(arguments, input: "const e = \(element); return e ? e.innerText : ''")
        guard read.code == 0 else { return .failure(UmbraError(read.code, read.err)) }
        return .success((read.out.hasSuffix("\n") ? String(read.out.dropLast()) : read.out, false))  // read prints a newline after it
    }
    guard let site = trigger.site, let name = trigger.route, let route = (try? readRoutes())?[site]?[name] else {
        return .failure(UmbraError(64, "no route \(trigger.route ?? "") for \(trigger.site ?? "") any more; `umbra routes` lists them"))
    }
    let given = trigger.params.flatMap { try? JSONSerialization.jsonObject(with: Data($0.utf8)) as? [String: Any] } ?? [:]
    let url: URL
    switch resolve(route, given) {
    case .failure(let error): return .failure(error)
    case .success(let resolved): url = resolved
    }
    let fetched = umbraRun(["fetch", url.absoluteString])
    if fetched.code == 5, fetched.err.contains("401") || fetched.err.contains("403") {
        return .failure(UmbraError(3, "signed out of \(url.host ?? site) (\(fetched.err))"))
    }
    guard fetched.code == 0 else { return .failure(UmbraError(fetched.code, fetched.err)) }
    guard let json = routeJSON(fetched.out),
          let data = try? JSONSerialization.data(withJSONObject: json, options: [.fragmentsAllowed, .sortedKeys, .withoutEscapingSlashes, .prettyPrinted]) else {
        return .failure(UmbraError(4, "\(url.host ?? site) answered with something other than JSON"))
    }
    return .success((String(decoding: data, as: UTF8.self), fetched.err.contains(oldDaemonNote) ? nil : fetched.err.contains(nextPageNote)))
}

private func digest(_ text: String) -> String { SHA256.hash(data: Data(text.utf8)).map { String(format: "%02x", $0) }.joined() }

/// Starts the trigger's command without waiting for it; it outlives this run (AbandonProcessGroup).
private func fire(_ name: String, _ trigger: Trigger, _ text: String, _ why: String) -> String? {
    let file = triggerFile(name)
    FileManager.default.createFile(atPath: file.path, contents: Data(text.utf8), attributes: [.posixPermissions: 0o600])
    let shown = text.count > 16000 ? String(text.prefix(16000)) + "\n…(the rest is in the file)" : text
    var environment = ProcessInfo.processInfo.environment
    environment["PATH"] = trigger.path
    environment["UMBRA_TRIGGER"] = name
    environment["UMBRA_TRIGGER_SOURCE"] = trigger.source
    environment["UMBRA_TRIGGER_FILE"] = file.path
    environment["UMBRA_TRIGGER_PROMPT"] = (trigger.prompt.map { $0 + "\n\n" } ?? "") + "Umbra trigger \(name) fired: \(trigger.source) \(why). "
        + "The new content is below, and in \(file.path).\n\n\(shown)"
    let fd = open(triggersLog.path, O_WRONLY | O_APPEND | O_CREAT, 0o600)  // appends, so several writers never overwrite each other
    guard fd >= 0 else { return "could not open \(triggersLog.path)" }
    let log = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
    let process = Process()
    process.executableURL = URL(fileURLWithPath: "/bin/sh")
    process.arguments = ["-c", trigger.run]
    process.currentDirectoryURL = URL(fileURLWithPath: trigger.cwd)
    process.environment = environment
    (process.standardInput, process.standardOutput, process.standardError) = (FileHandle.nullDevice, log, log)
    do { try process.run() } catch { return "could not run \(trigger.run): \(error.localizedDescription)" }
    return nil
}

/// A route that answers rows fires on the rows added, changed or removed since this trigger last
/// looked, and passes only those, so a reordered list or a timestamp beside the rows never fires
/// it. The rows go into the same store `sync` and `query` use. nil when the route has no rows (its
/// text is watched instead); `fresh` when the trigger had no cursor in this database (saved before
/// row changes, or the database is new), so the changes are only this check's own.
private func rowChanges(_ trigger: inout Trigger, _ text: String, next: Bool?, since began: Date) throws -> (changes: [[String: Any]], fresh: Bool)? {
    guard let site = trigger.site, let name = trigger.route, let json = routeJSON(text),
          let route = (try? readRoutes())?[site]?[name] else { return nil }
    guard let (shape, rows) = routeRows(site, name, route, json) else {
        if route.records == nil { return nil }
        throw UmbraError(4, "the answer has no rows; skipped")  // storing it would mark every row removed
    }
    let said = paging(json, shape)
    if said.failed, rows.isEmpty { throw UmbraError(4, "the answer has no rows; skipped") }
    let paged = next == true || said.earlier || said.goesOn(after: rows.count)
    let params = trigger.params.flatMap { try? JSONSerialization.jsonObject(with: Data($0.utf8)) as? [String: Any] } ?? [:]
    let (database, now) = try changeCursor()
    let seen = trigger.database == database ? trigger.cursor : nil
    let fresh = seen == nil
    try storeRecords(site: site, route: name, params: params, rows: rows, shape: shape, began: began,
                     complete: next == false && !paged && !said.failed, paged: paged)
    let (changes, last) = try changesAfter(seen ?? now, site: site, route: name, params: params)
    (trigger.cursor, trigger.database) = (last, database)
    return (changes, fresh)
}

/// Checks one trigger and fires it on a change (or on --contains appearing). A first check only
/// records what is there.
func check(_ name: String, _ trigger: inout Trigger, at now: String = ISO8601DateFormatter().string(from: clock.now)) -> (state: String, code: Int32) {
    trigger.checked = now
    let began = clock.now
    switch content(trigger) {
    case .failure(let error):
        trigger.error = error.message
        return ("couldn't check (\(error.message))", error.code == 3 ? 3 : 4)
    case .success(let (text, next)):
        trigger.error = nil
        if trigger.contains == nil {
            let first = trigger.cursor == nil && trigger.hash == nil
            do {
                if let (changes, fresh) = try rowChanges(&trigger, text, next: next, since: began) {
                    let hash = digest(text), before = trigger.hash
                    trigger.hash = hash
                    // Without a cursor of its own, only an answer that differs from the last one fires.
                    guard !first, !changes.isEmpty, !fresh || hash != before else { return (first ? "watching" : "unchanged", 0) }
                    let why = "rows " + ["added", "changed", "removed"].compactMap { kind in
                        let count = changes.filter { $0["kind"] as? String == kind }.count
                        return count == 0 ? nil : "\(count) \(kind)"
                    }.joined(separator: ", ")
                    let lines = changes.map { String(decoding: canonical($0), as: UTF8.self) }.joined(separator: "\n")
                    if let problem = fire(name, trigger, lines, why) { trigger.error = problem; return ("couldn't fire (\(problem))", 1) }
                    trigger.fired = now
                    return ("fired: \(why)", 0)
                }
            } catch let error as UmbraError where error.code == 4 {
                trigger.error = error.message
                return (error.message, 4)
            } catch {
                trigger.error = "could not store rows: \(error)"
                return ("couldn't store rows (\(error))", 1)
            }
        }
        let contains = trigger.contains
        let hash = digest(text), matched = contains.map { text.contains($0) }
        let first = trigger.hash == nil
        defer { trigger.hash = hash; trigger.matched = matched }
        let why: String?
        if let contains, let matched { why = matched && trigger.matched != true ? "now contains \(literal(contains))" : nil }
        else { why = hash != trigger.hash ? "changed" : nil }
        guard !first, let why else { return (first ? "watching" : "unchanged", 0) }
        if let problem = fire(name, trigger, text, why) { trigger.error = problem; return ("couldn't fire (\(problem))", 1) }
        trigger.fired = now
        return ("fired: \(why)", 0)
    }
}

/// The launch agent that checks every five minutes, there while any trigger is. One already loaded
/// is left alone, so a check it is running is never cut short.
func syncTriggerAgent(_ any: Bool) -> String? {
    let job = "gui/\(getuid())/\(triggerLabel)"
    if any, FileManager.default.fileExists(atPath: triggerAgentFile.path), launchctl("print", job) { return nil }
    launchctl("bootout", job)
    for _ in 0..<50 where launchctl("print", job) { pause(0.1) }
    guard any else { try? FileManager.default.removeItem(at: triggerAgentFile); return nil }
    close(open(triggersLog.path, O_WRONLY | O_APPEND | O_CREAT, 0o600))  // before launchd makes it, readable by all
    var variables = ["UMBRA_SITES": sitesFile.path]  // its cookies tell a signed-out page from a change
    variables["UMBRA_PROFILE"] = profile
    let agent: [String: Any] = [
        "Label": triggerLabel,
        "ProgramArguments": [program, "trigger", "check"],
        "EnvironmentVariables": variables,
        "StartCalendarInterval": stride(from: 0, to: 60, by: 5).map { ["Minute": $0] },
        "AbandonProcessGroup": true,  // an agent a trigger woke keeps working after the check ends
        "StandardOutPath": triggersLog.path,
        "StandardErrorPath": triggersLog.path,
    ]
    do {
        try FileManager.default.createDirectory(at: triggerAgentFile.deletingLastPathComponent(), withIntermediateDirectories: true)
        try PropertyListSerialization.data(fromPropertyList: agent, format: .xml, options: 0).write(to: triggerAgentFile, options: .atomic)
    } catch { return "could not write \(triggerAgentFile.path): \(error.localizedDescription)" }
    guard launchctl("bootstrap", "gui/\(getuid())", triggerAgentFile.path) else {
        try? FileManager.default.removeItem(at: triggerAgentFile)
        return "launchctl could not load \(triggerAgentFile.path)"
    }
    return nil
}

private let codexLocked = ["apps", "plugins", "remote_plugin", "browser_use", "browser_use_external", "computer_use", "multi_agent", "image_generation"]
    .map { "--disable \($0)" }.joined(separator: " ") + " -c 'web_search=\"disabled\"'"

/// An agent CLI on this PATH, as a command that runs it once with the trigger's prompt. The prompt
/// holds page text, which anyone who can write on the page controls, so each runs locked down
/// whatever the user's own settings allow: no user settings and no MCP servers (Umbra's included).
/// Claude gets only Read, Grep and Glob (not even messages to other sessions); Codex runs its shell
/// in a read-only sandbox without its account's connectors (Gmail, Slack…), plugins, browser, web
/// search or computer use, and is told it may run outside a git repository. The answer goes to the
/// triggers log.
private func agentCommand(_ agent: String, _ path: String) -> String? {
    guard let found = path.split(separator: ":").map({ "\($0)/\(agent)" }).first(where: { FileManager.default.isExecutableFile(atPath: $0) }) else { return nil }
    let quoted = "'" + found.replacingOccurrences(of: "'", with: "'\\''") + "'"
    return agent == "claude" ? "\(quoted) -p --restricted --strict-mcp-config --tools Read,Grep,Glob -- \"$UMBRA_TRIGGER_PROMPT\""
        : "\(quoted) exec --ignore-user-config --sandbox read-only --skip-git-repo-check " + codexLocked + " -- \"$UMBRA_TRIGGER_PROMPT\""
}

let triggerHelp = "Run a command, or wake Claude Code or Codex, when a signed-in page or a learned route changes. add NAME --url URL [--select CSS] | --route SITE/ROUTE [--params JSON], then --run 'shell command' or --wake claude|codex --prompt TEXT (the agent runs locked down: no shell, no MCP servers, no user settings; its answer goes to the triggers log); A route whose answer has rows fires on rows added, changed or removed (stored as `sync` stores them), not on its text; it reads the first page, so on a list of several pages only `sync` finds removed rows; --contains TEXT fires when TEXT appears in the page or JSON instead. Adding reads it once (what is there now never fires) and installs a launch agent that checks every five minutes; remove NAME (the agent goes with the last one); list; check [NAME] checks now. A fired command gets UMBRA_TRIGGER, UMBRA_TRIGGER_SOURCE, UMBRA_TRIGGER_FILE (the new content; for a route of rows, the rows added, changed or removed as JSON lines) and UMBRA_TRIGGER_PROMPT (the prompt, why it fired and that content), runs in the folder it was added from with that PATH, and logs to the triggers log."

func triggerCommands() -> [Command] {
    [Command(name: "trigger", help: triggerHelp,
             params: [Param(name: "action", kind: .string, help: "add, remove, list or check", required: true, positional: true),
                      Param(name: "name", kind: .string, help: "Trigger name: lowercase letters, digits and -", positional: true),
                      Param(name: "url", kind: .string, help: "Page to watch"),
                      Param(name: "select", kind: .string, help: "CSS selector: watch only that element's text"),
                      Param(name: "route", kind: .string, help: "Learned route to watch, as SITE/ROUTE"),
                      Param(name: "params", kind: .string, help: "JSON object of the route's parameters"),
                      Param(name: "contains", kind: .string, help: "Fire when this text appears, not on a change"),
                      Param(name: "run", kind: .string, help: "Shell command to run when it fires"),
                      Param(name: "wake", kind: .string, help: "claude or codex: run it once, locked down, with --prompt"),
                      Param(name: "prompt", kind: .string, help: "What the agent should do with the new content")],
             usesTab: false, mcp: false) { _, _, reply in
        reply(.failure(UmbraError(64, "trigger runs in the umbra CLI, not the daemon")))
    }]
}

/// `umbra trigger …`, in the CLI: it starts other umbra runs and agents, which the daemon must not wait on.
func triggerMain(_ argv: [String]) -> Never {
    let args: Args
    guard let command = lookup("trigger") else { fail(1, "this umbra has no trigger command") }
    switch parseArguments(command, argv) {
    case .failure(let error): fail(error.code, error.message)
    case .success(let values): args = Args(values: values)
    }
    // One at a time: a check and an add, remove or another check never act on stale state, so
    // nothing fires twice and nothing removed fires.
    if args.string("action") != "list" { takeLock("triggers") }
    var triggers = readTriggers()
    let name = args.string("name")
    if let name, triggers[name] == nil, args.string("action") != "add" { fail(64, "no trigger \(name); `umbra trigger list` lists them") }
    switch args.string("action") {
    case "add":
        guard let name, name.range(of: "^[a-z0-9][a-z0-9-]{0,31}\\z", options: .regularExpression) != nil else {
            fail(64, "add needs a NAME of lowercase letters, digits and -, at most 32")
        }
        guard triggers[name] == nil else { fail(64, "there is already a trigger \(name); remove it first") }
        guard (args.string("url") == nil) != (args.string("route") == nil) else { fail(64, "add needs --url or --route (one of them)") }
        let path = ProcessInfo.processInfo.environment["PATH"] ?? "/usr/bin:/bin"
        var run = args.string("run")
        if let agent = args.string("wake") {
            guard run == nil else { fail(64, "add takes --run or --wake, not both") }
            guard ["claude", "codex"].contains(agent) else { fail(64, "--wake takes claude or codex") }
            guard args.string("prompt") != nil else { fail(64, "--wake needs --prompt: what to do with the new content") }
            guard let command = agentCommand(agent, path) else { fail(64, "\(agent) is not on PATH") }
            run = command
        }
        guard let run else { fail(64, "add needs --run COMMAND or --wake claude|codex --prompt TEXT") }
        if let params = args.string("params"), (try? JSONSerialization.jsonObject(with: Data(params.utf8))) as? [String: Any] == nil {
            fail(64, "--params must be a JSON object")
        }
        var trigger = Trigger(url: args.string("url"), select: args.string("select"), site: nil, route: nil, params: args.string("params"),
                              contains: args.string("contains"), prompt: args.string("prompt"), run: run, cwd: args.string("cwd") ?? FileManager.default.currentDirectoryPath, path: path)
        if let url = trigger.url { guard let parsed = URL(string: url), ["http", "https"].contains(parsed.scheme ?? "") else { fail(64, "--url must be an http or https URL") } }
        if let route = args.string("route") {
            let parts = route.split(separator: "/", maxSplits: 1).map(String.init)
            guard parts.count == 2, (try? readRoutes())?[parts[0]]?[parts[1]] != nil else { fail(64, "no route \(route); `umbra routes` lists SITE ROUTE pairs, given here as SITE/ROUTE") }
            (trigger.site, trigger.route) = (parts[0], parts[1])
        }
        let (state, code) = check(name, &trigger)
        guard code == 0 else { fail(code, "could not read \(trigger.source) to start watching it: \(trigger.error ?? state)") }
        triggers[name] = trigger
        writeTriggers(triggers)
        if let problem = syncTriggerAgent(true) {  // never listed as watched while nothing checks it
            triggers[name] = nil
            writeTriggers(triggers)
            fail(1, problem)
        }
        print("\(name): watching \(trigger.source)" + (trigger.contains.map { " for \(literal($0))" } ?? "") + "; checked every five minutes, runs: \(run)")
    case "remove":
        guard let name else { fail(64, "remove needs a NAME") }
        triggers[name] = nil
        writeTriggers(triggers)
        try? FileManager.default.removeItem(at: triggerFile(name))
        if triggers.isEmpty, let problem = syncTriggerAgent(false) { fail(1, problem) }
        print("\(name): removed")
    case "list":
        if triggers.isEmpty { print("no triggers; `umbra trigger add NAME --url URL --run COMMAND` adds one"); exit(0) }
        for (name, trigger) in triggers.sorted(by: { $0.key < $1.key }) {
            print("\(name): \(trigger.source)" + (trigger.select.map { " \($0)" } ?? "") + (trigger.contains.map { " contains \(literal($0))" } ?? "")
                  + " → \(trigger.run)\n  checked \(trigger.checked ?? "never"), fired \(trigger.fired ?? "never")" + (trigger.error.map { ", last error: \($0)" } ?? ""))
        }
    case "check":
        // The launch agent's run: every trigger (or one), a line each, saved after each so a slow
        // page never loses the others' state. Exits 3 if one is signed out, else 4 if one couldn't be
        // read, else 1 if one couldn't fire.
        var codes: Set<Int32> = []
        for (key, stored) in triggers.sorted(by: { $0.key < $1.key }) where name == nil || key == name {
            var trigger = stored
            let now = ISO8601DateFormatter().string(from: clock.now)
            let (state, code) = check(key, &trigger, at: now)
            triggers[key] = trigger
            writeTriggers(triggers)
            print("\(now) \(key): \(state)")
            codes.insert(code)
        }
        exit([3, 4, 1].first(where: codes.contains) ?? 0)
    default:
        fail(64, usageLine(command))
    }
    exit(0)
}
