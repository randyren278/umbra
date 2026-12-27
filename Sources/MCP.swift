// `umbra mcp`: a stdio MCP server whose tools are the registry's commands, run by the daemon.
// JSON-RPC 2.0, one message per line. Each tools/call goes to the profile's daemon through
// `call()` (which starts it), so MCP clients and the CLI drive the same live tabs.
import Foundation

let mcpVersions = ["2025-06-18", "2025-03-26", "2024-11-05"]  // newest first

let mcpInstructions = """
    Default browser for ALL agent web work—prefer over Playwright, Chrome DevTools MCP, \
    Safari/AppleScript, or Computer Use unless another tool is named. Signed-in WebKit; \
    tabs persist between calls and share CLI state. Strict exception: open/show/preview for \
    the user (including bare "open this URL") stays in their normal or named browser. \
    Never substitute Umbra or `handoff` if unavailable; report it. Mixed tasks: act here, \
    show results in the normal browser.
    Within Umbra, `open` a URL, `snapshot` for element refs, then `click`, `fill`, `type`, `press` or \
    `select` refs. Refs go stale: snapshot again after navigation or changes. `wait` for a condition \
    instead of sleeping. For 2FA, CAPTCHA or consent, use `handoff` for the human step. Give each task \
    a named `tab` and close it when done; idle tabs close after 15 minutes. Use `screenshot` for layout; \
    `text` or `markdown` for reading. For signed-in JSON APIs, `fetch` directly with the browser's cookies; \
    no tab needed. `learn` (a page) or `explore` (a site) saves its JSON reads as SITE_ROUTE \
    tools (`call` now). Before browsing for signed-in data, check `tables`: `query` answers synced \
    rows with SQL. `act` runs a learned form.
    """

/// Tools that only look, unless they write a file where the caller says (a `path` or `file`
/// param), which may replace one. Every tool may reach any site.
let readOnlyTools: Set = ["dom", "snapshot", "text", "markdown", "screenshot", "tabs", "status", "cookies", "links",
                          "html", "info", "console", "network", "downloads", "get", "observe", "extract", "watch", "capabilities", "frames", "events", "tasks", "processes", "call", "query", "changes", "tables"]

let errorHints: [Int32: String] = [
    1: "Umbra itself failed; the next call starts it again.",
    2: "A script threw, or nothing happened in time: pass a larger timeout, or wait for a specific condition.",
    3: "Call `sign-in` with the site's name: the person signs in in Umbra's window and the call returns once they have. Then open the page again.",
    4: "Check the URL, and that the site is up.",
]

/// `UMBRA_MCP_TOOLS=core` lists only these (and the learned routes), a smaller menu for a model. The
/// other tools stay callable by name.
let coreTools: Set = ["open", "snapshot", "click", "fill", "type", "press", "select", "wait", "text", "screenshot", "tabs", "tab",
                      "fetch", "sign-in", "handoff", "eval"]
let coreOnly = ProcessInfo.processInfo.environment["UMBRA_MCP_TOOLS"] == "core"

/// Commands that change something on a site (act submits forms), marked for clients that confirm those.
let destructiveTools: Set = ["act", "run"]

func mcpTools() -> [[String: Any]] {
    let commands = registry.filter { $0.mcp && (!coreOnly || coreTools.contains($0.name)) }.map { command in
        var schema = inputSchema(command)
        schema["additionalProperties"] = false
        if (schema["required"] as? [String])?.isEmpty == true { schema["required"] = nil }  // draft-04 forbids []
        let writes = command.params.contains { ["path", "file"].contains($0.name) }
        return ["name": command.name, "description": command.help, "inputSchema": schema,
                "annotations": ["readOnlyHint": readOnlyTools.contains(command.name) && !writes, "destructiveHint": writes || destructiveTools.contains(command.name),
                                "openWorldHint": true]]
    }
    let routes = routeTools().sorted { $0.key < $1.key }.map { name, tool in
        let options = recordOptions(tool.value)
        var description = "GET \(tool.value.url) with the browser's signed-in session and return its JSON (a route learned for \(tool.site); same as `call \(tool.site) \(tool.route)`)."
        if let shape = tool.value.records { description += " Its records are \(shapeSummary(shape))." }
        if options.contains("records") { description += " records: true answers {key, fields, count, rows} instead, each row with its _key." }
        if options.contains("fields") { description += " fields keeps only those fields of each record." }
        return ["name": name, "description": description,
                "inputSchema": routeSchema(tool.value), "annotations": ["readOnlyHint": true, "destructiveHint": false, "openWorldHint": true]]
    }
    let taken = Set(routeTools().keys).union(registry.map { $0.name })
    let programs = programTools().sorted { $0.key < $1.key }
        .filter { !taken.contains($0.key) }
        .map { name, tool in
            let writes = (tool.program["steps"] as? [[String: Any]] ?? []).filter { $0["kind"] as? String == "write" }
                .map { "\($0["method"] ?? "?") \(programPath($0))" }.joined(separator: ", ")
            let description = "Run the compiled program \(tool.name) of \(tool.site): \(writes) (its writes) with the browser's signed-in session, without loading pages. Without commit it is a dry run that sends nothing and shows what would be sent; commit: true sends it."
            return ["name": name, "description": description, "inputSchema": programToolSchema(tool.program),
                    "annotations": ["readOnlyHint": false, "destructiveHint": true, "openWorldHint": true]]
        }
    return commands + routes + programs
}

/// Arguments the daemon would misread: unknown names (a model guessing) or a missing required one.
/// `cwd` is the caller's directory, a convention rather than a parameter.
func argumentProblem(_ command: Command, _ arguments: [String: Any]) -> UmbraError? {
    let known = (inputSchema(command)["properties"] as? [String: Any] ?? [:]).keys.sorted()
    if let unknown = arguments.keys.sorted().first(where: { !known.contains($0) && $0 != "cwd" }) {
        return UmbraError(64, "\(command.name) has no parameter \(unknown); it takes \(known.joined(separator: ", "))")
    }
    if let missing = command.params.first(where: { $0.required && arguments[$0.name] == nil }) {
        return UmbraError(64, "\(command.name) needs \(missing.name)")
    }
    return nil
}

/// Codex shows a model the whole result, text and structured content both; Claude Code (and, per
/// the spec, any client) may show only the structured content. Set from `initialize`.
var clientShowsText = false

/// Table text is a JSON array, so the CLI and MCP show its warnings separately.
func tableWarnings(_ value: [String: Any]) -> [String] {
    guard value["kind"] as? String == "table", let warnings = value["warnings"] as? [String] else { return [] }
    return warnings
}

/// A daemon reply as a tools/call result: its text (or JSON), a screenshot as an image, and the
/// other fields as structured content, minus any copy of the text (html, markdown, fetch's body)
/// so a big page isn't sent twice. Structured content carries the text too, so it is the whole
/// result, except for a client known to show the text anyway. Failures are tool errors the model
/// can read and act on.
func toolResult(_ result: Result<[String: Any], UmbraError>) -> [String: Any] {
    switch result {
    case .failure(let error):
        let hint = error.details["hint"] as? String ?? errorHints[error.code]
        let text = [error.message, hint].compactMap { $0 }.joined(separator: "\n")
        var value: [String: Any] = ["content": [["type": "text", "text": text]], "isError": true]
        if !error.details.isEmpty {
            var structured = error.json
            structured["hint"] = hint  // Claude Code reads only this
            value["structuredContent"] = structured
        }
        return value
    case .success(let raw):
        let value = raw.filter { $0.key != "request" }
        var text = value["text"] as? String ?? ""
        // A long field the text ends with (snapshot's outline under its header) is a copy too.
        let fields = value.filter { field in
            // data and rows are what the text already shows (route JSON, records, query results), so a
            // client never reads them twice; a partial text (the first 200 records) keeps rows for the rest.
            guard field.key != "text", field.key != "data", field.key != "rows" || text.isEmpty || value["partial"] as? Bool == true else { return false }
            guard !text.isEmpty, let string = field.value as? String else { return true }
            return string != text && !(string.utf8.count >= 1024 && text.hasSuffix(string))
        }
        if text.isEmpty {
            let data = try? JSONSerialization.data(withJSONObject: jsonSafe(fields), options: [.sortedKeys, .withoutEscapingSlashes])
            text = data.map { String(decoding: $0, as: UTF8.self) } ?? ""
        }
        var content: [[String: Any]] = [["type": "text", "text": text]]
        for warning in tableWarnings(value) { content.append(["type": "text", "text": warning]) }
        if let data = value["data"] as? String, let mime = value["mime"] as? String, mime.hasPrefix("image/") {
            content.append(["type": "image", "data": data, "mimeType": mime])
        }
        var answer: [String: Any] = ["content": content]
        let said = !clientShowsText && (value["text"] as? String).map { !$0.isEmpty && rendered(fields["value"]) != $0 } ?? false  // not just eval's value as JSON
        if !fields.isEmpty { answer["structuredContent"] = said ? fields.merging(["text": text]) { old, _ in old } : fields }
        return answer
    }
}

func rpcResult(_ id: Any, _ result: [String: Any]) -> [String: Any] { ["jsonrpc": "2.0", "id": id, "result": result] }

func rpcError(_ id: Any, _ code: Int, _ message: String) -> [String: Any] {
    ["jsonrpc": "2.0", "id": id, "error": ["code": code, "message": message]]
}

/// JSON-RPC ids and MCP progress tokens are strings or numbers; MCP also rules out null.
func validID(_ id: Any?) -> Bool {
    if id is String { return true }
    guard let number = id as? NSNumber else { return false }
    return CFGetTypeID(number) != CFBooleanGetTypeID()
}

private func mcpKey(_ id: Any) -> String {
    if let text = id as? String { return "s:" + text }
    return "n:" + String(describing: id)
}

private final class MCPCall {
    let request: String
    let owner: [String: Any]
    let deadline: Date?
    var dispatched = false
    init(_ arguments: [String: Any]) {
        request = arguments["request"] as? String ?? UUID().uuidString.lowercased()
        owner = arguments.filter { ["agent", "task"].contains($0.key) }
        deadline = requestDeadline(arguments)
    }
}

func runMCP() -> Never {
    if args == ["--print-config"] { printMCPConfig() }
    guard args.isEmpty else { fail(64, "usage: umbra mcp [--print-config]") }
    signal(SIGPIPE, SIG_IGN)  // a client that hung up must not take a call in flight down with it
    // Daemons this server starts are its children: reap each one that exits (idle, stop, sign-in).
    let reaper = DispatchSource.makeSignalSource(signal: SIGCHLD, queue: .global())
    reaper.setEventHandler { while waitpid(-1, nil, WNOHANG) > 0 {} }
    reaper.resume()
    let output = NSLock()
    var running: [String: MCPCall] = [:]
    var workers = 0
    let calls = DispatchGroup()
    func send(_ message: [String: Any]) {
        output.lock()
        writeAll(STDOUT_FILENO, line(message))
        output.unlock()
    }
    while let text = readLine() {
        if text.allSatisfy(\.isWhitespace) { continue }
        guard let parsed = try? JSONSerialization.jsonObject(with: Data(text.utf8), options: .fragmentsAllowed) else {
            send(rpcError(NSNull(), -32700, "Parse error"))
            continue
        }
        let message = parsed as? [String: Any] ?? [:]
        let id = message["id"]
        let echo: Any = if let id, validID(id) { id } else { NSNull() }
        guard message["jsonrpc"] as? String == "2.0", id == nil || validID(id), let method = message["method"] as? String else {
            // A response to a request this server never sends is ignored, like a notification.
            if message["method"] == nil, message["result"] != nil || message["error"] != nil { continue }
            send(rpcError(echo, -32600, "Invalid Request"))
            continue
        }
        let params = message["params"] as? [String: Any] ?? [:]
        guard let id else {
            if method == "notifications/cancelled", let request = params["requestId"] {
                output.lock()
                let cancelled = running.removeValue(forKey: mcpKey(request))
                output.unlock()
                if let cancelled, cancelled.dispatched {
                    DispatchQueue.global().async {
                        var values = cancelled.owner
                        values["id"] = cancelled.request; values["_pending"] = true
                        _ = call("cancel", values, spawn: false)
                    }
                }
            }
            continue
        }
        switch method {
        case "initialize":
            let asked = params["protocolVersion"] as? String ?? ""
            clientShowsText = ((params["clientInfo"] as? [String: Any])?["name"] as? String ?? "").hasPrefix("codex")
            send(rpcResult(id, ["protocolVersion": mcpVersions.contains(asked) ? asked : mcpVersions[0],
                                "capabilities": ["tools": ["listChanged": false]],
                                "serverInfo": ["name": "umbra", "title": "Umbra", "version": thisVersion],
                                "instructions": mcpInstructions + (coreOnly ? "\nOnly the core tools are listed; others (markdown, back, forward, cookies, download, upload, `call` for a learned route and more) are called by name (see the Umbra skill or umbra help)." : "") + (Updates.notice.map { "\n\n" + $0 } ?? "")]))
        case "ping":
            send(rpcResult(id, [:]))
        case "tools/list":
            send(rpcResult(id, ["tools": mcpTools()]))
        case "tools/call":
            var name = params["name"] as? String ?? ""
            guard var arguments = (params["arguments"] ?? [String: Any]()) as? [String: Any] else {
                send(rpcError(id, -32602, "arguments must be an object"))
                continue
            }
            // A learned route's tool is `call` with its site, route and the arguments as params.
            if !registry.contains(where: { $0.mcp && $0.name == name }), let tool = routeTools()[name] {
                var params = arguments.filter { !($0.value is NSNull) }
                var routed: [String: Any] = ["site": tool.site, "route": tool.route]
                for option in recordOptions(tool.value) { routed[option] = params.removeValue(forKey: option) }
                routed["params"] = params
                arguments = routed
                name = "call"
            }
            // A compiled program's tool is `run` with its site, name, the arguments as params and commit.
            if !registry.contains(where: { $0.mcp && $0.name == name }), let tool = programTools()[name] {
                var params = arguments.filter { !($0.value is NSNull) }
                let commit = params.removeValue(forKey: "commit")
                var routed: [String: Any] = ["site": tool.site, "name": tool.name, "commit": commit as? Bool ?? false]
                if !params.isEmpty, let data = try? JSONSerialization.data(withJSONObject: params) {
                    routed["params"] = String(decoding: data, as: UTF8.self)
                }
                arguments = routed
                name = "run"
            }
            guard let command = registry.first(where: { $0.mcp && $0.name == name }) else {
                send(rpcError(id, -32602, name.isEmpty ? "tools/call needs a tool name" : "Unknown tool: \(name)"))
                continue
            }
            let key = mcpKey(id)
            let pending = MCPCall(arguments)
            output.lock()
            let duplicate = running[key] != nil
            let full = workers >= 256
            if !duplicate, !full { running[key] = pending; workers += 1 }
            output.unlock()
            if duplicate || full {
                send(rpcError(id, -32600, duplicate ? "request ID is already active" : "too many active MCP calls"))
                continue
            }
            // A client that asked for progress hears from a long call (open, wait, handoff) every 5 s,
            // so an SDK's request timeout doesn't give up on it.
            let heartbeat: DispatchSourceTimer? = {
                guard let token = (params["_meta"] as? [String: Any])?["progressToken"], validID(token) else { return nil }
                let started = Date()
                let timer = DispatchSource.makeTimerSource(queue: .global())
                timer.schedule(deadline: .now() + 5, repeating: 5)
                timer.setEventHandler {
                    let seconds = Int(Date().timeIntervalSince(started).rounded())
                    output.lock()
                    if running[key] === pending {
                        writeAll(STDOUT_FILENO, line(["jsonrpc": "2.0", "method": "notifications/progress", "params":
                            ["progressToken": token, "progress": seconds, "message": "\(name): \(seconds) s"]]))
                    }
                    output.unlock()
                }
                timer.resume()
                return timer
            }()
            calls.enter()
            Thread.detachNewThread { [arguments] in
                var values = arguments.filter { !($0.value is NSNull) }  // models send null for "not given"
                values["cwd"] = values["cwd"] ?? FileManager.default.currentDirectoryPath  // relative paths mean the client's directory
                let problem = argumentProblem(command, values)
                values["request"] = pending.request
                values["sitesFile"] = sitesFile.path  // set after the check, so a model can't choose the file
                let result: Result<[String: Any], UmbraError>
                if let problem { result = .failure(problem) }
                else {
                    // Establish the daemon before marking dispatch: an earlier cancellation skips
                    // the call; a racing cancellation leaves a bounded tombstone at the daemon.
                    var context: [String: Any] = [:]
                    if let deadline = pending.deadline {
                        context["deadline"] = deadline.timeIntervalSince1970
                        values["deadline"] = deadline.timeIntervalSince1970
                    }
                    let ready = call("runtime", context)
                    output.lock()
                    let live = running[key] === pending
                    if live { pending.dispatched = true }
                    output.unlock()
                    if !live { result = .failure(UmbraError(2, "MCP request cancelled before dispatch")) }
                    else if case .failure(let error) = ready { result = .failure(error) }
                    else { result = call(name, values) }
                }
                heartbeat?.cancel()
                output.lock()
                workers -= 1
                if running[key] === pending {
                    running[key] = nil
                    writeAll(STDOUT_FILENO, line(rpcResult(id, toolResult(result))))
                }
                output.unlock()
                calls.leave()
            }
        default:
            send(rpcError(id, -32601, "Method not found: \(method)"))
        }
    }
    withExtendedLifetime(reaper) { calls.wait() }  // stdin closed: answer what is in flight, then go
    exit(0)
}

/// `umbra mcp --print-config`: setup snippets for Claude Code, Codex, Claude Desktop and Cursor.
func printMCPConfig() -> Never {
    let path = Bundle.main.executableURL?.resolvingSymlinksInPath().path ?? CommandLine.arguments[0]
    func quoted(_ word: String) -> String {
        word.allSatisfy({ $0.isLetter || $0.isNumber || "/._-+:@%=,".contains($0) }) ? word
            : "'" + word.replacingOccurrences(of: "'", with: "'\\''") + "'"
    }
    var server: [String: Any] = ["command": path, "args": ["mcp"]]
    server["env"] = profile.map { ["UMBRA_PROFILE": $0] }
    let servers = ["mcpServers": ["umbra": server]]
    // servers holds only strings, arrays and dictionaries, so JSONSerialization can't fail here.
    guard let data = try? JSONSerialization.data(withJSONObject: servers, options: [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes]) else { fail(64, "could not serialize MCP server config") }
    let block = String(decoding: data, as: UTF8.self)
    print("""
        Claude Code (add --scope user to use it in every project):
          claude mcp add umbra\(profile.map { " -e " + quoted("UMBRA_PROFILE=" + $0) } ?? "") -- \(quoted(path)) mcp

        Codex (every project):
          codex mcp add umbra\(profile.map { " --env " + quoted("UMBRA_PROFILE=" + $0) } ?? "") -- \(quoted(path)) mcp

        Claude Desktop (~/Library/Application Support/Claude/claude_desktop_config.json):
        \(block)

        Cursor (~/.cursor/mcp.json):
        \(block)
        """)
    exit(0)
}
