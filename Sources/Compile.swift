// Compile the web: `compile start SITE` records a tab's own requests,
// `compile stop NAME` compiles what was recorded with compileProgram (CompileJS.swift) and saves the
// program, and `programs` lists or forgets saved ones. The recording lives in daemon memory only and
// dies with the tab or `compile stop`; the store holds programs, bindings without values, never a
// cookie value, token, nonce, signature or key.
import WebKit

/// A tab's recording while it is under `compile start`: the site, every event the page has posted, and
/// the commands the tab ran, in order, as the program's replay. `cookies` tells a document that set a
/// cookie from the rest: name → the process-seeded hash of its values, meaningless outside this daemon.
final class CompileRecording {
    let site: String
    var events: [[String: Any]] = []
    var commands: [[String: Any]] = []
    var cookies: [String: Int] = [:]
    init(site: String) { self.site = site }
}

/// The cookies sent to a host as name → a hash of their values; two cookies can share a name (paths,
/// domains), so their hashes combine.
func cookieFingerprint(_ cookies: [HTTPCookie], _ host: String) -> [String: Int] {
    Dictionary(cookies.filter { $0.sent(to: host) }.map { ($0.name, $0.value.hashValue) }, uniquingKeysWith: { $0 &+ $1 })  // lint:allow cookie-value hashed with the process seed to compare, never kept or shown
}

/// Files what the page posts under the recording of the tab whose web view sent it; the map holds the
/// tabs weakly, as Observer does.
final class CompileHandler: NSObject, WKScriptMessageHandler {
    static let shared = CompileHandler()
    let tabs = NSMapTable<WKWebView, Tab>.weakToWeakObjects()

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let web = message.webView, let tab = tabs.object(forKey: web),
              let recording = tab.extras["compile"] as? CompileRecording,
              let body = message.body as? [String: Any] else { return }
        guard body["kind"] as? String == "request", body["via"] as? String == "document",
              let host = URL(string: body["url"] as? String ?? "")?.host, !host.isEmpty else {
            return recording.events.append(body)
        }
        // A page's script can't see an HttpOnly cookie, so the store's cookies say whether the document
        // set one. The read is a turn away; `compile stop` sorts events by t, so filing after it is fine.
        withCookiesLoaded {
            store.httpCookieStore.getAllCookies { cookies in
                let current = cookieFingerprint(cookies, host)
                var event = body
                event["setCookies"] = current.filter { recording.cookies[$0.key] != $0.value }.keys.sorted()
                recording.cookies = current
                recording.events.append(event)
            }
        }
    }
}

let programsFile = supportDir.appendingPathComponent(profileFile("programs", "json"))

/// site → name → program; programs are free-form JSON, and hold bindings, never values.
typealias Programs = [String: [String: [String: Any]]]

func readPrograms() throws -> Programs {
    guard FileManager.default.fileExists(atPath: programsFile.path) else { return [:] }
    guard let data = try? Data(contentsOf: programsFile),
          let programs = (try? JSONSerialization.jsonObject(with: data)) as? Programs else {
        throw UmbraError(78, "could not read \(programsFile.path): fix or delete it")
    }
    return programs
}

func readFailure(_ error: Error) -> UmbraError {
    error as? UmbraError ?? UmbraError(78, "could not read \(programsFile.path): fix or delete it")
}

func writePrograms(_ programs: Programs) throws {
    let data = try JSONSerialization.data(withJSONObject: programs, options: [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes])
    try data.write(to: programsFile, options: .atomic)
    try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: programsFile.path)
}

/// The recording's commands as the program's replay: `{command, args}` per command, and every value the
/// caller typed as a param stored as that param, so the store never holds a typed value. A fill, type or
/// select whose value is not a param (a password, say) leaves no replay at all: nil.
func replayOf(_ commands: [[String: Any]], _ typed: [String: String]) -> [[String: Any]]? {
    var steps: [[String: Any]] = []
    for step in commands {
        var args: [String: Any] = [:]
        let typing = ["fill", "type", "select"].contains(step["command"] as? String ?? "")
        for (key, value) in step["args"] as? [String: Any] ?? [:] { args[key] = asParam(value, typed, templates: !typing) }
        if typing, typedLeft(args) { return nil }
        steps.append(["command": step["command"] ?? "", "args": args])
    }
    return steps
}

/// A string equal to what a param was typed as, stored as that param. Outside typing, a string that holds
/// it as a quoted or `=` value (a selector like `input[value="b"]`) becomes a template of text and params,
/// or a replay would pick the recorded choice; a bare number elsewhere (`nth-child(2)`) is left alone.
func asParam(_ value: Any, _ typed: [String: String], templates: Bool) -> Any {
    guard let text = value as? String else { return value }
    for (name, typedValue) in typed where typedValue == text { return ["param": name] }
    let words = typed.filter { !$0.value.isEmpty }.sorted { $0.value.count > $1.value.count }
    guard templates, !words.isEmpty, let regex = try? NSRegularExpression(
        pattern: "(?<=[=\"'])(" + words.map { NSRegularExpression.escapedPattern(for: $0.value) }.joined(separator: "|") + ")(?=[\"'\\]]|$)")
    else { return value }
    let whole = text as NSString
    var parts: [Any] = [], at = 0
    for match in regex.matches(in: text, range: NSRange(location: 0, length: whole.length)) {
        guard let name = words.first(where: { $0.value == whole.substring(with: match.range) })?.key else { continue }
        if match.range.location > at { parts.append(whole.substring(with: NSRange(location: at, length: match.range.location - at))) }
        parts.append(["param": name])
        at = match.range.location + match.range.length
    }
    if parts.isEmpty { return value }
    if at < whole.length { parts.append(whole.substring(from: at)) }
    return ["template": parts]
}

/// Whether a fill, type or select still holds a value the store may not hold: a string, or a string in --values.
func typedLeft(_ args: [String: Any]) -> Bool {
    for key in ["value", "text"] where args[key] is String { return true }
    return (args["values"] as? [Any] ?? []).contains { $0 is String }
}

/// What the caller typed into each param: the last input event for the field of that name, as a string.
func typedValues(_ events: [[String: Any]], _ names: [String]) -> [String: String] {
    var typed: [String: String] = [:]
    for event in events where event["kind"] as? String == "input" {
        guard let field = event["field"] as? String, names.contains(field), let value = event["value"] else { continue }
        typed[field] = "\(value)"  // events are in order, so a field typed twice keeps its last value
    }
    return typed
}

func validName(_ name: String) -> Bool {
    name.range(of: "^[a-z0-9][a-z0-9-]{0,31}\\z", options: .regularExpression) != nil
}

/// MCP tool: one per program, named SITE_NAME under the route tools' character rules and 64-character
/// limit; a name that breaks either is not offered (collisions are filtered by the caller).
func programTools() -> [String: (site: String, name: String, program: [String: Any])] {
    var tools: [String: (String, String, [String: Any])] = [:]
    for (site, programs) in (try? readPrograms()) ?? [:] {
        for (name, program) in programs {
            let tool = "\(site)_\(name)"
            if tool.range(of: "^[a-zA-Z0-9_-]{1,64}$", options: .regularExpression) != nil {
                tools[tool] = (site, name, program)
            }
        }
    }
    return tools
}

/// A write step's path for the tool description: segments sent as they were, a binding as {}.
func programPath(_ step: [String: Any]) -> String {
    let path = (step["url"] as? [String: Any])?["path"] as? [Any] ?? []
    return "/" + path.map { $0 is String ? "\($0)" : "{}" }.joined(separator: "/")
}

/// The program's params, typed, all required, plus commit.
func programToolSchema(_ program: [String: Any]) -> [String: Any] {
    var properties: [String: Any] = [:]
    var required: [String] = []
    for param in program["params"] as? [[String: Any]] ?? [] {
        guard let name = param["name"] as? String else { continue }
        properties[name] = ["type": param["type"] as? String == "number" ? "number" : "string"]
        required.append(name)
    }
    properties["commit"] = ["type": "boolean", "description": "Send the writes; without it the run is a dry run that sends nothing"]
    var schema: [String: Any] = ["type": "object", "properties": properties, "additionalProperties": false]
    if required.isEmpty { return schema }  // draft-04 forbids []
    schema["required"] = required
    return schema
}

let createdStamp: ISO8601DateFormatter = {
    let formatter = ISO8601DateFormatter()
    formatter.formatOptions = [.withInternetDateTime]
    return formatter
}()

/// Runs in umbraWorld next to compileJS, with `result`: the compiler's answer. A step's summary keeps
/// the binding kinds and field paths only, never a value: `compile stop` replies with this, not the capture.
let summaryJS = #"""
const BIND = new Set(['param', 'const', 'cookie', 'storage', 'from', 'now', 'uuid', 'sign']);
function summarize(result) {
  if (!result.ok) return null;
  const isBinding = b => b !== null && typeof b === 'object' && !Array.isArray(b)
    && (Object.keys(b).length === 1 ? BIND.has(Object.keys(b)[0])
        : Object.keys(b).length === 2 && Object.keys(b)[0] === 'param' && 'option' in b
          && typeof b.option === 'object' && b.option !== null && 'from' in b.option && 'select' in b.option
        || ['cookie,prefix', 'storage,prefix'].includes(Object.keys(b).join(','))
        || Object.keys(b)[0] === 'from' && ['json', 'html', 'around', 'header'].includes(Object.keys(b)[1])
        && (Object.keys(b).length === 2 || (Object.keys(b).length === 3 && Object.keys(b)[2] === 'prefix')));
  const kindOf = b => Object.keys(b)[0];
  const walk = (node, prefix, fields) => {
    if (Array.isArray(node)) { for (let i = 0; i < node.length; i++) walk(node[i], prefix + '.' + i, fields); return; }
    if (isBinding(node)) { fields[prefix] = kindOf(node); return; }
    if (node !== null && typeof node === 'object') for (const k of Object.keys(node)) walk(node[k], prefix + '.' + k, fields);
  };
  return { params: result.program.params, steps: result.program.steps.map(s => {
    const fields = {};
    for (const [name, b] of s.url.query) fields['query.' + name] = kindOf(b);
    for (const [name, b] of s.headers) fields['header.' + name] = kindOf(b);
    s.url.path.forEach((part, i) => { if (typeof part !== 'string') fields['path.' + i] = kindOf(part); });
    if (s.body) {
      if (s.body.type === 'form') { for (const [name, b] of s.body.pairs) fields['body.' + name] = kindOf(b); }
      else walk(s.body.value, 'body', fields);
    }
    return { id: s.id, kind: s.kind, method: s.method,
             path: '/' + s.url.path.map(p => typeof p === 'string' ? p : '{}').join('/'),
             ...(s.follow ? { follow: true } : {}), fields };
  }) };
}
"""#

/// The scheme, host and port of the page the first write was sent from (else the first page's, else the
/// first http request's): the site a program runs against, whose own API may sit on a sibling host. A
/// recording may start on another site's page before the errand opens its own; a blank tab posts
/// about:blank before its first page, which is no site.
func originOf(_ events: [[String: Any]]) -> String? {
    let posted = { (event: [String: Any]) in
        event["kind"] as? String == "request" && (event["url"] as? String ?? "").hasPrefix("http")
    }
    let page = { (event: [String: Any]) in posted(event) && event["via"] as? String == "document" }
    let write = events.firstIndex { posted($0) && ($0["method"] as? String ?? "GET") != "GET" } ?? events.count
    guard let url = (events[..<write].last(where: page) ?? events.first(where: page) ?? events.first(where: posted))?["url"] as? String,
          let parts = URLComponents(string: url) else { return nil }
    var origin = "\(parts.scheme ?? "http")://\(parts.host ?? "")"
    if let port = parts.port { origin += ":\(port)" }
    return origin
}

func startRecording(_ tab: Tab, _ site: String, _ reply: Reply) {
    let controller = tab.web.configuration.userContentController
    if !controller.userScripts.contains(where: { $0.source == captureJS }) {
        controller.addUserScript(WKUserScript(source: captureJS, injectionTime: .atDocumentStart, forMainFrameOnly: true))
    }
    CompileHandler.shared.tabs.setObject(tab, forKey: tab.web)
    controller.removeScriptMessageHandler(forName: "umbraCompile", contentWorld: .page)  // lint:allow page-world capture instruments the page's own requests
    controller.add(CompileHandler.shared, contentWorld: .page, name: "umbraCompile")  // lint:allow page-world capture instruments the page's own requests
    let recording = CompileRecording(site: site)
    tab.extras["compile"] = recording  // starting again replaces the recording
    let host = tab.web.url?.host ?? ""
    withCookiesLoaded {
        store.httpCookieStore.getAllCookies { cookies in recording.cookies = cookieFingerprint(cookies, host) }
    }
    tab.web.evaluateJavaScript(captureJS) { _, _ in }  // the open page is recorded too; the script keeps its guards
    reply(.success(["recording": true, "site": site,
                    "text": "recording \(site) in tab \(tab.name); run compile stop NAME when the errand is done"]))
}

/// Writes the page sent that have no answer yet: stopping now would compile the errand without them.
func unanswered(_ events: [[String: Any]]) -> Int {
    let answered = Set(events.compactMap { $0["kind"] as? String == "request" ? $0["id"] as? String : nil })
    return events.filter { $0["kind"] as? String == "sent" && !answered.contains($0["id"] as? String ?? "") }.count
}

func stopRecording(_ tab: Tab, _ name: String, operation: String, waitUntil: Date = Date().addingTimeInterval(15), _ reply: @escaping Reply) {
    // The final replay step releases its tab while the recording waits for writes.
    // Only the original request can still authorize a save.
    guard tab.engine.runtime.isActive(operation) else { return }
    guard let recording = tab.extras["compile"] as? CompileRecording else {
        return reply(.failure(UmbraError(64, "tab \(tab.name) is not recording; run `compile start SITE` first")))
    }
    let pending = unanswered(recording.events)
    if pending > 0 && Date() < waitUntil {
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.1) {
            stopRecording(tab, name, operation: operation, waitUntil: waitUntil, reply)
        }
        return
    }
    tab.extras["compile"] = nil
    tab.web.configuration.userContentController.removeScriptMessageHandler(forName: "umbraCompile", contentWorld: .page)  // lint:allow page-world capture instruments the page's own requests
    let events = recording.events.filter { $0["kind"] as? String != "sent" }.sorted { ($0["t"] as? NSNumber)?.doubleValue ?? 0 < ($1["t"] as? NSNumber)?.doubleValue ?? 0 }
    guard events.contains(where: { $0["kind"] as? String == "request" && ($0["method"] as? String ?? "GET") != "GET" }) else {
        return reply(.failure(UmbraError(4, "no write was recorded: \(events.count) events were seen and none is a request that is not a GET")))
    }
    guard let origin = originOf(events) else {
        return reply(.failure(UmbraError(4, "the recording's requests have no URL to take the site's origin from")))
    }
    tab.run(compileJS + summaryJS + "\nconst result = compileProgram(capture);\nreturn JSON.stringify({result, summary: summarize(result)});",
            ["capture": ["site": recording.site, "origin": origin, "events": events]], in: umbraWorld) { result in
        guard tab.engine.runtime.isActive(operation) else { return }
        guard case .success(let value) = result else {
            if case .failure(let error) = result { reply(.failure(error)) }
            return
        }
        let text = value as? String ?? ""
        guard let parsed = (try? JSONSerialization.jsonObject(with: Data(text.utf8))) as? [String: Any],
              let outcome = parsed["result"] as? [String: Any] else {
            return reply(.failure(UmbraError(2, "the compiler answered nothing")))
        }
        guard outcome["ok"] as? Bool == true else {
            let errors = outcome["errors"] as? [[String: Any]] ?? []
            let listed = errors.map { "\($0["step"] ?? "") \($0["field"] ?? ""): \($0["reason"] ?? "")" }.joined(separator: "\n")
            return reply(.failure(UmbraError(4, "compile failed:\n" + listed, details: ["errors": errors])))
        }
        var program = outcome["program"] as? [String: Any] ?? [:]
        program["name"] = name
        program["created"] = createdStamp.string(from: Date())
        let declared = (program["params"] as? [[String: Any]] ?? []).compactMap { $0["name"] as? String }
        let replay = replayOf(recording.commands, typedValues(events, declared))
        if let replay { program["replay"] = replay }
        var all: Programs
        do { all = try readPrograms() } catch { return reply(.failure(readFailure(error))) }
        var saved = all[recording.site] ?? [:]
        saved[name] = program
        all[recording.site] = saved
        do { try writePrograms(all) } catch {
            return reply(.failure(UmbraError(1, "could not save \(programsFile.path): \(error.localizedDescription)")))
        }
        let summary = parsed["summary"] as? [String: Any] ?? [:]
        let params = summary["params"] as? [[String: Any]] ?? []
        let steps = summary["steps"] as? [[String: Any]] ?? []
        let writes = steps.filter { $0["kind"] as? String == "write" }.count
        let unsent = pending == 0 ? "" : "; \(pending) write\(pending == 1 ? " was" : "s were") never answered and \(pending == 1 ? "is" : "are") not in it"
        let kept = (replay == nil ? "; no replay is kept: a value was typed that is not a param" : "") + unsent
        let names = params.map { $0["name"] as? String ?? "" }.joined(separator: ", ")
        reply(.success(["ok": true, "site": recording.site, "name": name, "params": params, "steps": steps,
                        "text": "compiled \(name): \(steps.count) steps (\(writes) writes); params: \(names)\(kept)"]))
    }
}

/// Runs a compiled program in a scratch tab on the site's origin (CompileRunJS.swift), replies with
/// its fields, and turns them into the CLI's text: a dry run lists the writes it would send, a commit
/// counts the requests and shows the last write's answer.
func runReply(_ outcome: [String: Any], commit: Bool) -> [String: Any] {
    let steps = outcome["steps"] as? [[String: Any]] ?? []
    var lines: [String] = []
    if commit {
        lines.append("sent \(steps.count) requests; last answered \(steps.last?["status"] ?? "?")")
        if let result = outcome["result"], JSONSerialization.isValidJSONObject(result),
           let data = try? JSONSerialization.data(withJSONObject: result, options: [.sortedKeys]),
           let text = String(data: data, encoding: .utf8) { lines.append(text) }
        else if let result = outcome["result"] { lines.append("\(result)") }
    } else {
        lines.append("dry run; would send")
        for step in steps where step["kind"] as? String == "write" {
            lines.append("\(step["method"] ?? "?") \(step["path"] ?? "")")
            let fields = step["fields"] as? [String: Any] ?? [:]
            lines += fields.keys.sorted().map { "  \($0) = \(fields[$0] ?? "")" }
        }
    }
    var reply = outcome
    reply["text"] = lines.joined(separator: "\n")
    return reply
}

/// A recorded argument stored as `{"param": NAME}` takes the caller's value for that param.
func withParams(_ value: Any, _ params: [String: Any]) -> Any {
    if let dict = value as? [String: Any], let name = dict["param"] as? String { return params[name] ?? NSNull() }
    if let dict = value as? [String: Any], let parts = dict["template"] as? [Any] {
        return parts.map { part in withParams(part, params) }.map { "\($0)" }.joined()
    }
    if let list = value as? [Any] { return list.map { withParams($0, params) } }
    return value
}

/// Runs the replay's commands one by one through the runtime on `tab`, so the browser does the errand the
/// way it was recorded; `done` gets the first command that failed.
func replaySteps(_ parent: Runtime.Job, _ tab: Tab, _ steps: [[String: Any]], _ params: [String: Any],
                 _ done: @escaping (UmbraError?) -> Void) {
    guard let step = steps.first else { return done(nil) }
    guard tab.engine.tabs.contains(where: { $0 === tab }) else { return done(UmbraError(4, "the replay tab closed")) }
    guard let name = step["command"] as? String, let command = lookup(name) else { return done(UmbraError(64, "unknown replay command")) }
    var values: [String: Any] = ["_wait": 10 * timeScale]
    for (key, value) in step["args"] as? [String: Any] ?? [:] { values[key] = withParams(value, params) }
    values["tab"] = tab.name
    values["_parent"] = parent.id
    values["_parentOperation"] = parent.operation
    for key in ["agent", "task"] { values[key] = parent.args.values[key] }
    // The run waits for this step. Counting both would deadlock a one-slot daemon.
    parent.waitingForReplay = true
    tab.engine.runtime.submit(command, Args(values: values), replayTab: tab) { result in
        parent.waitingForReplay = false
        guard !parent.finished else { return }
        if case .failure(let error) = result { return done(error) }
        replaySteps(parent, tab, Array(steps.dropFirst()), params, done)
    }
}

/// Heal: the compiled run failed before it sent a write, so the browser still knows
/// the errand. Its recording is replayed in a tab of its own, recorded again, and compiled under the same
/// name; `finish` gets the new program's summary, or the replay's own failure.
func heal(_ engine: Engine, _ site: String, _ name: String, _ replay: [[String: Any]], _ params: [String: Any],
          _ reason: String, _ args: Args, _ reply: @escaping Reply) {
    guard let parent = engine.runtime.jobs.first(where: { $0.operation == args.operation && !$0.finished }),
          let (tab, finish) = scratch(engine, "heal", args, reply) else { return }
    // The recording may select its original tab by name. Every step already targets this one.
    let steps = replay.filter { step in
        step["command"] as? String != "tab" || (step["args"] as? [String: Any])?["action"] as? String != "select"
    }
    startRecording(tab, site) { _ in
        replaySteps(parent, tab, steps, params) { stopped in
            if let stopped {
                return finish(.failure(UmbraError(4, "the run failed: \(reason)\nthe replay stopped: \(stopped.message)")))
            }
            stopRecording(tab, name, operation: parent.operation) { compiled in
                guard case .success(let value) = compiled else {
                    if case .failure(let error) = compiled { return finish(.failure(error)) }
                    return
                }
                finish(.success(["ok": true, "sent": true, "healed": true, "reason": reason, "steps": value["steps"] ?? [],
                                 "text": "healed \(name): the run failed (\(reason)); its recording was replayed and compiled again; \(value["text"] ?? "")"]))
            }
        }
    }
}

func compileCommands() -> [Command] {
    [
        Command(name: "compile",
                help: "Record what a tab does and compile it into a program of the site's own requests. `compile start SITE` starts recording the tab: its own requests (fetch, XHR and form submits, the documents and scripts it loads), the values typed into it and its crypto calls are captured while the errand runs with ordinary commands. `compile stop NAME` compiles the recording into a program named NAME and saves it (`programs` lists them); the program binds every value to its source (a param, a cookie, a constant, an earlier response, the time, a signature) and holds no token, nonce, signature or cookie value. Starting again replaces the recording; stop exits 4 when the recording saw no write.",
                params: [Param(name: "action", kind: .string, help: "start or stop", required: true, positional: true),
                         Param(name: "name", kind: .string, help: "Site name for start; program name for stop", positional: true)],
                timeout: 60) { args, engine, reply in
            let action = args.string("action") ?? ""
            guard action == "start" || action == "stop" else {
                return reply(.failure(UmbraError(64, "compile takes start or stop")))
            }
            let name = args.string("name") ?? ""
            guard validName(name) else {
                let want = action == "start" ? "site" : "program"
                return reply(.failure(UmbraError(64, "compile \(action) needs a \(want) name: lowercase letters, digits and -, at most 32")))
            }
            guard let tab = pick(args, engine, reply) else { return }
            if action == "start" { return startRecording(tab, name, reply) }
            guard let operation = args.operation else { return reply(.failure(UmbraError(2, "request is no longer active"))) }
            stopRecording(tab, name, operation: operation, reply)
        },
        Command(name: "programs",
                help: "The programs `compile stop` saved, for one site or all, as `site name (params: a, b) N steps`. --forget deletes the site's programs.",
                params: [Param(name: "site", kind: .string, help: "Only this site", positional: true),
                         Param(name: "forget", kind: .boolean, help: "Delete the site's programs")],
                usesTab: false) { args, _, reply in
            var all: Programs
            do { all = try readPrograms() } catch { return reply(.failure(readFailure(error))) }
            let site = args.string("site")
            if let site, all[site]?.isEmpty != false { return reply(.failure(UmbraError(64, "no programs saved for \(site)"))) }
            if args.bool("forget") {
                guard let site else { return reply(.failure(UmbraError(64, "--forget needs a site"))) }
                all[site] = nil
                do { try writePrograms(all) } catch {
                    return reply(.failure(UmbraError(1, "could not save \(programsFile.path): \(error.localizedDescription)")))
                }
                return reply(.success(["site": site, "text": "forgot \(site)'s programs"]))
            }
            let chosen = all.filter { site == nil || $0.key == site }.sorted { $0.key < $1.key }
            var lines: [String] = []
            let listed: [[String: Any]] = chosen.flatMap { site, programs in
                programs.sorted { $0.key < $1.key }.map { name, program in
                    let names = (program["params"] as? [[String: Any]])?.map { $0["name"] as? String ?? "" } ?? []
                    let count = (program["steps"] as? [Any])?.count ?? 0
                    lines.append("\(site) \(name) (params: \(names.joined(separator: ", "))) \(count) steps")
                    return ["site": site, "name": name, "params": program["params"] ?? [], "steps": program["steps"] ?? []]
                }
            }
            reply(.success(["programs": listed,
                            "text": lines.isEmpty ? "no programs saved; run `compile start SITE`, do the errand, then `compile stop NAME`"
                                : lines.joined(separator: "\n")]))
        },
        Command(name: "run",
                help: "Run a program `compile stop` saved: `run SITE NAME --params JSON [--commit]`. Resolves every binding in a scratch tab on the site's origin (the site's own fetch and cookies, never a page of the app), and without --commit sends no write: the sources are fetched and each write is listed with every field bound to its source, its cookie, from, now, uuid or sign value shown only as the binding. With --commit the steps are sent in order; a step whose response breaks its guard stops the run there (exit 4) and no later step is sent. Cookie, from and sign values never leave the page.",
                params: [Param(name: "site", kind: .string, help: "The site's name", required: true, positional: true),
                         Param(name: "name", kind: .string, help: "Program name", required: true, positional: true),
                         Param(name: "params", kind: .string, help: "JSON object of parameter values"),
                         Param(name: "commit", kind: .boolean, help: "Send the writes")],
                usesTab: false, timeout: 90) { args, engine, reply in
            guard let site = args.string("site"), let name = args.string("name") else {
                return reply(.failure(UmbraError(64, "run needs a site and a program name")))
            }
            var all: Programs
            do { all = try readPrograms() } catch { return reply(.failure(readFailure(error))) }
            guard let program = all[site]?[name], let origin = program["origin"] as? String,
                  let base = URL(string: origin), base.host != nil else {
                return reply(.failure(UmbraError(64, "no program \(name) for \(site)")))
            }
            var params: [String: Any] = [:]
            if let text = args.string("params") {
                guard let data = text.data(using: .utf8),
                      let parsed = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] else {
                    return reply(.failure(UmbraError(64, "--params must be a JSON object")))
                }
                params = parsed
            }
            let declared = program["params"] as? [[String: Any]] ?? []
            let names = declared.compactMap { $0["name"] as? String }
            let missing = names.filter { params[$0] == nil }
            if !missing.isEmpty {
                return reply(.failure(UmbraError(64, "\(name) needs params: \(missing.joined(separator: ", "))")))
            }
            // A value the recording held constant cannot be changed by naming it: refused, not ignored.
            let unknown = params.keys.filter { !names.contains($0) }.sorted()
            if !unknown.isEmpty {
                let takes = names.isEmpty ? "no params" : "only \(names.joined(separator: ", "))"
                return reply(.failure(UmbraError(64, "\(name) takes \(takes), not \(unknown.joined(separator: ", ")): a value it does not take was a constant when it was recorded; record the errand again with it changed")))
            }
            for param in declared where param["type"] as? String == "number" {
                let key = param["name"] as? String ?? ""
                if let text = params[key] as? String,
                   text.range(of: "^[0-9]+(\\.[0-9]+)?\\z", options: .regularExpression) != nil {
                    params[key] = Double(text)
                }
            }
            guard let (tab, finish) = scratch(engine, "run", args, reply) else { return }
            tab.load(base.appendingPathComponent("robots.txt")) { loaded in
                if case .failure(let error) = loaded { return finish(.failure(error)) }
                let commit = args.bool("commit")
                tab.run(runJS + "\nreturn JSON.stringify(await runProgram(program, params, commit));",
                        ["program": program, "params": params, "commit": commit], in: umbraWorld) { result in
                    guard case .success(let value) = result, let text = value as? String,
                          let data = text.data(using: .utf8),
                          let outcome = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] else {
                        if case .failure(let error) = result { return finish(.failure(UmbraError(4, "the run failed: \(error.message)"))) }
                        return finish(.failure(UmbraError(4, "the run answered nothing")))
                    }
                    guard outcome["ok"] as? Bool == true else {
                        let why = outcome["error"] as? String ?? "the run failed"
                        if outcome["signedOut"] as? Bool == true { return finish(.failure(UmbraError(3, why))) }
                        let replay = program["replay"] as? [[String: Any]]
                        // A run that sent no write has not submitted twice, so its recording can be replayed.
                        guard commit, outcome["wrote"] as? Bool != true, let steps = replay, !steps.isEmpty else {
                            let hint = commit || replay == nil
                                ? "" : "; a --commit run would replay the recording and compile it again"
                            return finish(.failure(UmbraError(4, why + hint)))
                        }
                        heal(engine, site, name, steps, params, why, args, finish)
                        return
                    }
                    finish(.success(runReply(outcome, commit: commit)))
                }
            }
        },
    ]
}
