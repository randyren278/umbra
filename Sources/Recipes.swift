// Recipes: tasks Umbra learned by watching agents do them. Every agent's run at a task, in its own
// tab, is kept as steps that name what was acted on (role and accessible name), not where. Two
// successful runs of the same task on the same site become a recipe that replays without the caller
// deciding each step: values in the task's words that differed between the runs become its variables,
// and every one of them must be used by a step. Everything goes through the page; a password is never
// kept, and no page text is written down (a confirmation is kept as a salted hash).
import CryptoKit
import Foundation

private let recipesFile = supportDir.appendingPathComponent(profileFile("recipes", "json"))
private let learnFile = supportDir.appendingPathComponent(profileFile("learning", "json"))
private let saltFile = supportDir.appendingPathComponent(profileFile("learn-salt", "key"))
nonisolated(unsafe) private let line = #/^\s*- (\w+)(?: "((?:[^"\\]|\\.)*)")? \[ref=(e\d+)\]/#

enum Recipes {
    static let experimentFlag = "UMBRA_EXPERIMENTAL_LEARNING"
    static let enabled = profile != nil && environment[experimentFlag] == "1"

    /// One agent's run at a task in one tab, as Umbra watches it.
    final class Trace {
        let owner: String, agent: String, tab: String, label: String?, literals: [String]
        var steps: [[String: Any]] = []
        var origin: String?
        var failed = false, actions = 0
        var watching: (index: Int, typed: [String])?   // a step whose confirmation is still being looked for
        let started = Date()
        var last = Date()
        init(_ owner: String, _ agent: String, _ tab: String, _ label: String?) {
            self.owner = owner; self.agent = agent; self.tab = tab; self.label = label; literals = label.map(Recipes.literals) ?? []
        }
    }
    struct Pending { let name: String, index: Int, vars: [String: String], base: String?, tab: String?, at: Date }

    static var traces: [String: Trace] = [:]
    static var asked: [String: String] = [:]   // an agent's `do` Umbra hadn't learned: it names that agent's next run
    static var pending: [String: Pending] = [:]
    static var spoiled: Set<String> = []       // a run that went quiet mid-task: its rest isn't learned from either
    static var running: [String: (name: String, vars: [String: String], tab: String, resolving: Bool)] = [:]
    /// A run nobody added to for this long is over and not learned from (closing its tab, a new task
    /// or the agent's next `do` ends it properly).
    static let quiet = max(0.5, Double(environment["UMBRA_LEARN_QUIET"] ?? "") ?? 600)
    static let maxRecipes = 200, maxSeen = 100, keepRuns = 3, maxSteps = 80, maxValue = 1000, maxPending = 100
    static let acts = ["click", "fill", "type", "select", "check", "uncheck", "press"]
    static let watched = acts + ["open", "dialog", "wait"]
    /// Commands that read, wait or group others: they don't change what a replay must do.
    static let harmless: Set<String> = ["wait", "snapshot", "get", "screenshot", "pdf", "text", "markdown", "html", "links", "console", "network",
                                        "info", "observe", "extract", "watch", "resources", "frames", "events", "dom", "tabs", "tab", "status",
                                        "runtime", "tasks", "capabilities", "diagnose", "processes", "downloads", "batch", "workflow", "do", "recipe",
                                        "lease", "record", "inspector", "cancel"]
    static let checkable: Set<String> = ["checkbox", "radio", "switch", "menuitemcheckbox", "menuitemradio", "option", "tab"]

    static func owner(_ args: Args) -> String { "\(args.string("agent") ?? "")\u{1}\(args.string("task") ?? "")" }

    // MARK: Files, kept in memory and rewritten atomically (fsync, then rename), owner-only

    private static var cache: [URL: (stamp: String, value: Any)] = [:]

    private static func stamp(_ file: URL) -> String {
        let a = try? FileManager.default.attributesOfItem(atPath: file.path)
        return "\((a?[.modificationDate] as? Date)?.timeIntervalSince1970 ?? 0)/\((a?[.size] as? NSNumber)?.intValue ?? -1)"
    }

    private static func read(_ file: URL) -> Any? {
        let now = stamp(file)
        if let hit = cache[file], hit.stamp == now { return hit.value }
        let value = (try? Data(contentsOf: file)).flatMap { try? JSONSerialization.jsonObject(with: $0) }
        cache[file] = (now, value ?? [String: Any]())
        return value
    }

    @discardableResult
    static func write(_ object: Any, to file: URL) -> Bool {
        guard let data = try? JSONSerialization.data(withJSONObject: object, options: [.sortedKeys]) else { return false }
        let temp = file.path + ".\(getpid()).tmp"
        guard FileManager.default.createFile(atPath: temp, contents: data, attributes: [.posixPermissions: 0o600]) else { return false }
        defer { unlink(temp) }
        do {
            let handle = try FileHandle(forWritingTo: URL(fileURLWithPath: temp))
            defer { try? handle.close() }
            try handle.synchronize()
        } catch { return false }
        guard rename(temp, file.path) == 0 else { return false }
        cache[file] = (stamp(file), object)
        return true
    }

    static func all() -> [String: [String: Any]] {
        guard enabled else { return [:] }
        return read(recipesFile) as? [String: [String: Any]] ?? [:]
    }

    @discardableResult
    static func save(_ name: String, _ recipe: [String: Any]?) -> Bool {
        guard enabled else { return false }
        var recipes = all()
        recipes[name] = recipe
        if recipes.count > maxRecipes {  // the least recently used go first; a scheduled one stays
            let spare = recipes.filter { $0.key != name && $0.value["monitor"] == nil && $0.value["uncertain"] == nil && $0.value["inflight"] == nil }
                .sorted { ($0.value["last"] as? Double ?? $0.value["created"] as? Double ?? 0) < ($1.value["last"] as? Double ?? $1.value["created"] as? Double ?? 0) }
            for (old, _) in spare.prefix(recipes.count - maxRecipes) { recipes[old] = nil }
        }
        return write(recipes, to: recipesFile)
    }

    /// What Umbra has seen so far: the last few successful runs of each task, and whether learning is off.
    static func store() -> [String: Any] { read(learnFile) as? [String: Any] ?? [:] }

    static var learning: Bool { enabled && environment["UMBRA_LEARN"] != "off" && store()["off"] as? Bool != true }

    /// Removes a recipe and the runs it was learned from, so it is learned again only from two new ones.
    static func forget(_ name: String) {
        guard let key = all()[name]?["key"] as? String else { save(name, nil); return }
        save(name, nil)
        var store = store(), seen = store["seen"] as? [String: Any] ?? [:]
        seen[key] = nil
        store["seen"] = seen
        write(store, to: learnFile)
    }

    // MARK: Confirmations, kept as salted hashes of their text with the task's values set aside

    static let salt: Data = {
        if let data = try? Data(contentsOf: saltFile), data.count == 32 { return data }
        let fresh = Data((0..<32).map { _ in UInt8.random(in: 0...255) })
        FileManager.default.createFile(atPath: saltFile.path, contents: fresh, attributes: [.posixPermissions: 0o600])
        return fresh
    }()

    static func digest(_ text: String) -> String {
        SHA256.hash(data: salt + Data(text.utf8)).prefix(16).map { String(format: "%02x", $0) }.joined()
    }

    static func clean(_ text: String) -> String {
        text.split(whereSeparator: \.isWhitespace).joined(separator: " ")
    }

    /// The text with the task's values replaced by their places (⟨0⟩, ⟨1⟩…), where they stand as whole words.
    static func template(_ text: String, _ values: [String]) -> String {
        values.enumerated().filter { !$0.element.isEmpty }.sorted { $0.element.count > $1.element.count }.reduce(clean(text)) { text, v in
            guard let regex = try? NSRegularExpression(pattern: "(?<![\\p{L}\\p{N}])" + NSRegularExpression.escapedPattern(for: v.element) + "(?![\\p{L}\\p{N}])") else { return text }
            return regex.stringByReplacingMatches(in: text, range: NSRange(text.startIndex..., in: text), withTemplate: "⟨\(v.offset)⟩")
        }
    }

    /// A confirmation to keep: "line" must be a whole line of what changed; "part" (an agent's own wait) a stretch of any line.
    static func expectation(_ text: String, _ values: [String], _ kind: String) -> [String: Any]? {
        let t = template(text, values)
        guard (2...200).contains(t.count) else { return nil }
        return ["h": digest(t), "n": t.count, "kind": kind]
    }

    static func confirms(_ lines: [String], _ e: [String: Any], _ values: [String]) -> Bool {
        guard let h = e["h"] as? String, let n = e["n"] as? Int else { return false }
        for line in lines.prefix(400) {
            let t = template(String(line.prefix(400)), values)
            if e["kind"] as? String == "line" {
                if t.count == n, digest(t) == h { return true }
                continue
            }
            let chars = Array(t)
            guard chars.count >= n else { continue }
            for i in 0...(chars.count - n) where digest(String(chars[i..<(i + n)])) == h { return true }
        }
        return false
    }

    // MARK: Finding elements again

    /// The interactive elements of a snapshot: (role, name, ref). Unnamed elements have name "".
    static func elements(_ text: String) -> [(role: String, name: String, ref: String)] {
        text.split(separator: "\n").compactMap { row -> (role: String, name: String, ref: String)? in
            guard let hit = (try? line.firstMatch(in: String(row))) ?? nil else { return nil }
            let name: String = hit.output.2.map(String.init) ?? ""
            return (String(hit.output.1), name.replacingOccurrences(of: "\\\"", with: "\""), String(hit.output.3))
        }
    }

    /// Candidates by exact name, then containment, then word overlap: the first rung that names any.
    /// Several alike are told apart only by the row or card that names the step's value (`scope`).
    /// Last, for a checked step that acted on the only element with its role, the only one now.
    static func candidates(_ els: [(role: String, name: String, ref: String)], role: String, names: [String], sole: Bool, checked: Bool) -> (refs: [String], how: String)? {
        let same = els.filter { $0.role == role }
        for n in names { let hit = same.filter { $0.name == n }; if !hit.isEmpty { return (hit.map(\.ref), "exact") } }
        for n in names where !n.isEmpty {
            let hit = same.filter { !$0.name.isEmpty && ($0.name.lowercased().contains(n.lowercased()) || n.lowercased().contains($0.name.lowercased())) }
            if !hit.isEmpty { return (hit.map(\.ref), "contains") }
        }
        for n in names {
            let a = words(n)
            let hit = same.filter { let b = words($0.name); return !a.isEmpty && Double(a.intersection(b).count) / Double(a.union(b).count) >= 0.5 }
            if !hit.isEmpty { return (hit.map(\.ref), "words") }
        }
        if checked, sole, same.count == 1 { return ([same[0].ref], "only") }
        return nil
    }

    static func path(_ url: String) -> String {
        guard let u = URLComponents(string: url) else { return url }
        let path = u.percentEncodedPath.isEmpty ? "/" : u.percentEncodedPath
        return path + (u.percentEncodedQuery.map { "?" + $0 } ?? "") + (u.percentEncodedFragment.map { "#" + $0 } ?? "")
    }

    /// Sign-in links may put credentials in the URL itself. Drop the run rather than saving or
    /// replaying a partial URL.
    static func privateURL(_ url: URL) -> Bool {
        guard url.user == nil, url.password == nil else { return true }
        if url.path.split(separator: "/").contains(where: Habits.token) { return true }
        let parts = URLComponents(url: url, resolvingAgainstBaseURL: false)
        if parts?.fragment?.split(separator: "/").contains(where: Habits.token) == true { return true }
        let query = (parts?.queryItems ?? []) + (parts?.fragment.flatMap { URLComponents(string: "?" + $0)?.queryItems } ?? [])
        return query.contains { item in
            let key = item.name.lowercased().filter(\.isLetter)
            return key.firstMatch(of: #/token|password|passcode|credential|apikey|secret|session|authorization|otp|^code$/#) != nil
                || item.value.map { Habits.token($0[...]) } == true
        }
    }

    static func origin(_ url: URL?) -> String? {
        guard let url, let host = url.host, let scheme = url.scheme else { return nil }
        return "\(scheme)://\(host)" + (url.port.map { ":\($0)" } ?? "")
    }

    static func bind(_ text: String, _ vars: [String: String]) -> String {
        var result = "", start = text.startIndex
        for slot in text.matches(of: #/\$\{(\w+)\}/#) {
            result += text[start..<slot.range.lowerBound]
            result += vars[String(slot.output.1)] ?? String(slot.output.0)
            start = slot.range.upperBound
        }
        return result + text[start...]
    }

    private static let urlValueCharacters = CharacterSet(charactersIn: "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")

    static func urlValue(_ value: String) -> String {
        value.addingPercentEncoding(withAllowedCharacters: urlValueCharacters) ?? ""
    }

    static func bindPath(_ path: String, _ vars: [String: String]) -> String {
        bind(path, vars.mapValues(urlValue))
    }

    /// A value turned into its variable where it stands as a whole: never inside a longer word or
    /// number ("1" in /v1/ or 1017 stays put).
    static func parameterize(_ text: String, _ vars: [String: String]) -> String {
        vars.filter { !$0.value.isEmpty }.sorted { $0.value.count > $1.value.count }.reduce(text) { text, v in
            let escaped = NSRegularExpression.escapedPattern(for: v.value)
            guard let regex = try? NSRegularExpression(pattern: "(?<![\\p{L}\\p{N}])" + escaped + "(?![\\p{L}\\p{N}])") else { return text }
            return regex.stringByReplacingMatches(in: text, range: NSRange(text.startIndex..., in: text), withTemplate: NSRegularExpression.escapedTemplate(for: "${\(v.key)}"))
        }
    }

    /// Whether a step may change something on the site. When in doubt, yes: an uncertain one is held,
    /// never repeated.
    static func effect(_ command: String, role: String, keys: [String]) -> Bool {
        switch command {
        case "fill", "type": return false
        case "press": return keys.contains { $0.lowercased().contains("enter") || $0.lowercased().contains("return") || $0 == " " || $0.lowercased() == "space" }
        case "click": return !["textbox", "searchbox", "spinbutton", "slider", "combobox", "img", "heading", "paragraph", "text"].contains(role)
        default: return true  // select, check, uncheck
        }
    }

    /// Whether replaying the step can tell it worked: it reaches another page, a confirmation appears,
    /// the title changes, or the element's own state or value shows it.
    static func verifiable(_ s: [String: Any]) -> Bool {
        let command = s["command"] as? String ?? ""
        if ["open", "dialog", "signin", "fill", "type", "select", "check", "uncheck"].contains(command) { return true }
        if s["effect"] as? Bool != true { return true }
        return s["expect"] != nil || s["title"] != nil || s["checked"] != nil || (s["after"] as? String) != (s["from"] as? String)
    }

    // MARK: Watching agents

    /// The run a command belongs to: its agent and task, in its tab. Replays and Umbra's own work are not watched.
    static func trace(_ args: Args, _ tab: Tab?, create: Bool) -> Trace? {
        guard learning, args.string("_recipe") == nil, let tab else { return nil }
        let who = owner(args), key = who + "\u{2}" + tab.name, agent = args.string("agent") ?? ""
        if let t = traces[key] { return t }
        guard create else { return nil }
        for other in traces.filter({ $0.value.agent == agent && $0.value.tab == tab.name }).keys { end(other) }  // the same agent, a new task in this tab
        let label = args.string("task").flatMap { $0.isEmpty ? nil : $0 } ?? asked.removeValue(forKey: who)
        let t = Trace(who, agent, tab.name, label)
        if spoiled.remove(key) != nil { t.failed = true }  // the rest of a run that went quiet
        traces[key] = t
        func watch() {  // over once the agent stops adding to it
            DispatchQueue.main.asyncAfter(deadline: .now() + min(30, quiet / 2)) {
                guard traces[key] === t else { return }
                if Date().timeIntervalSince(t.last) >= quiet { end(key, quiet: true) } else { watch() }
            }
        }
        watch()
        return t
    }

    /// Before a command runs. An action's target is looked at inside the action's own lookup (no
    /// second lookup), which also starts watching what it changes; a command Umbra can't replay
    /// means this run isn't learned from.
    static func before(_ command: String, _ args: Args, _ tab: Tab?, _ go: @escaping () -> Void) {
        guard learning, args.string("_recipe") == nil else { return go() }
        if command == "tab", args.string("action") == "close", let name = args.string("name") ?? tab?.name,
           let t = traces.values.first(where: { $0.tab == name && $0.watching != nil }), let closing = SignInWindow.engine?.tabs.first(where: { $0.name == name }) {
            return closing.umbra("learnStop") { result in  // what the last action showed, before its page goes
                note(t, (try? result.get()) ?? [:])
                go()
            }
        }
        guard let tab, watched.contains(command) || !harmless.contains(command) else { return go() }
        guard let t = trace(args, tab, create: command != "wait" && command != "dialog") else { return go() }
        t.last = Date()
        guard watched.contains(command) else { t.failed = true; return go() }  // upload, drag, eval, back, reload…: not something a replay does
        guard acts.contains(command) else { return go() }
        tab.extras["learnFrom"] = tab.web.url?.absoluteString ?? ""
        var learn: [String: Any] = ["scope": t.literals]
        if ["click", "press", "check", "uncheck", "select"].contains(command) { learn["watch"] = UUID().uuidString }
        guard args.string("target") == nil else { tab.extras["learn"] = learn; return go() }
        tab.umbra("learnFocus", learn) { result in  // typing or keys into whatever has focus
            tab.extras["learned"] = (try? result.get()) ?? ["status": "unknown"]
            go()
        }
    }

    /// What an action changed on its page, seen a moment later: its confirmation at replay.
    static func note(_ t: Trace, _ seen: [String: Any]) {
        guard let (index, typed) = t.watching, index < t.steps.count else { return }
        t.watching = nil
        guard t.steps[index]["expect"] == nil else { return }
        let lines = seen["lines"] as? [String] ?? []
        if let shown = lines.first(where: { (2...120).contains($0.count) && !typed.contains($0) }), let e = expectation(shown, t.literals, "line") {
            t.steps[index]["expect"] = e
        } else if let title = seen["title"] as? String, let was = seen["from"] as? String, title != was, !title.isEmpty, let e = expectation(title, t.literals, "line") {
            t.steps[index]["title"] = e
        }
    }

    /// A watched command failed: that run doesn't count. A `do` that failed spoils every run of its agent.
    static func failed(_ command: String, _ args: Args, _ tab: Tab?) {
        guard enabled else { return }
        tab?.extras["learn"] = nil; tab?.extras["learned"] = nil; tab?.extras["learnFrom"] = nil
        guard args.string("_recipe") == nil else { return }
        if command == "do" { return traces.values.filter { $0.owner == owner(args) }.forEach { $0.failed = true } }
        guard watched.contains(command) || !harmless.contains(command) else { return }
        trace(args, tab, create: true)?.failed = true
    }

    /// After a command succeeded. Calls `done` once the step is written.
    static func after(_ command: String, _ args: Args, _ tab: Tab?, _ result: [String: Any], _ done: @escaping () -> Void) {
        guard enabled else { return done() }
        let learned = tab?.extras.removeValue(forKey: "learned") as? [String: Any]
        let from = tab?.extras.removeValue(forKey: "learnFrom") as? String ?? ""
        tab?.extras["learn"] = nil
        if command == "tab", args.string("action") == "close", let closed = result["closed"] as? String {  // the run in it is over
            for key in traces.filter({ $0.value.tab == closed && $0.value.agent == (args.string("agent") ?? "") }).keys { end(key) }
            return done()
        }
        guard watched.contains(command), let t = trace(args, tab, create: command != "wait" && command != "dialog") else { return done() }
        t.last = Date()
        if let prior = learned?["prior"] as? [String: Any] { note(t, prior) }  // the step before this one, seen until now
        switch command {
        case "open":  // the page asked for, not where the site sent it (a sign-in redirect replays as sign-in steps)
            guard let url = normalizeURL(args.string("url") ?? "") ?? tab?.web.url, let site = origin(url) else { t.failed = true; return done() }
            guard !privateURL(url), tab?.web.url.map(privateURL) != true else { t.failed = true; return done() }
            t.origin = t.origin ?? site
            add(t, ["command": "open", "path": path(url.absoluteString), "origin": site])
        case "dialog":
            add(t, ["command": "dialog", "action": args.string("action") ?? "accept"])
        case "wait":  // the agent's own check after its action: the confirmation the replay looks for
            if let text = args.string("text"), let i = t.steps.indices.last, t.steps[i]["role"] != nil || t.steps[i]["focused"] != nil,
               let e = expectation(text, t.literals, "part") {
                t.steps[i]["expect"] = e
                if t.watching?.index == i { t.watching = nil }
            }
        default:
            guard let info = learned, info["status"] as? String ?? "ok" == "ok", let role = info["role"] as? String else {
                t.failed = true; return done()  // what it acted on is unknown: this run isn't learned from
            }
            if info["secret"] as? Bool == true {  // a password is never kept: replay stops here and the agent signs in
                guard info["password"] as? Bool == true else { t.failed = true; return done() }
                if t.steps.last?["command"] as? String != "signin" { add(t, ["command": "signin"]) }
                return done()
            }
            let focused = args.string("target") == nil
            let destination = result["url"] as? String ?? tab?.web.url?.absoluteString ?? from
            guard ![from, destination].compactMap(URL.init(string:)).contains(where: privateURL) else { t.failed = true; return done() }
            var step: [String: Any] = ["command": command, "role": role, "names": [info["name"] as? String ?? ""], "sole": info["sole"] as? Bool == true,
                                       "from": path(from), "origin": origin(URL(string: from)) ?? t.origin ?? "",
                                       "after": path(destination), "afterOrigin": origin(URL(string: destination)) ?? t.origin ?? "",
                                       "effect": effect(command, role: role, keys: args.strings("keys"))]
            if focused { step["focused"] = true }
            if let scope = info["scope"] as? String { step["scope"] = scope }
            var typed: [String] = []
            if let value = args.string("value") { step["value"] = value; typed.append(value) }
            if let text = args.string("text") { step["text"] = text; typed.append(text) }
            if command == "select" { step["values"] = args.strings("values"); typed += args.strings("values") }
            if command == "press" { step["keys"] = args.strings("keys") }
            if typed.contains(where: { $0.count > maxValue }) { t.failed = true; return done() }
            let index = t.steps.count
            add(t, step)
            if command == "click", info["checkable"] as? Bool == true, let tab, let ref = info["ref"] as? String {
                return tab.umbra("get", ["target": ref]) { got in  // its state afterwards is what the replay checks
                    if let on = (try? got.get())?["checked"] as? Bool, index < t.steps.count { t.steps[index]["checked"] = on }
                    done()
                }
            }
            // A same-page action: what it changed is looked at a moment later, without holding up the reply.
            guard let tab, step["after"] as? String == step["from"] as? String, ["click", "press", "check", "uncheck", "select"].contains(command) else { break }
            t.watching = (index, typed)
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.4) {
                guard t.watching?.index == index else { return }
                tab.umbra("learnTake") { seen in if t.watching?.index == index { note(t, (try? seen.get()) ?? [:]) } }
            }
        }
        done()
    }

    static func add(_ t: Trace, _ step: [String: Any]) {
        t.steps.append(step)
        if step["command"] as? String != "open", step["command"] as? String != "dialog", step["command"] as? String != "signin" { t.actions += 1 }
        if t.steps.count > maxSteps { t.failed = true }
    }

    /// A run is over: if it succeeded, Umbra keeps it, and a second one like it becomes a recipe.
    /// A run that went quiet mid-task is dropped, and so is the rest of it.
    static func end(_ key: String, quiet: Bool = false) {
        guard let t = traces.removeValue(forKey: key) else { return }
        if quiet { spoiled.insert(key); return }
        guard learning, !t.failed, !t.steps.isEmpty, t.label != nil || t.actions > 0, let site = t.origin,
              t.steps.allSatisfy(verifiable) else { return }
        let run: [String: Any] = ["label": t.label ?? "", "origin": site, "steps": t.steps, "tab": t.tab, "at": Date().timeIntervalSince1970,
                                  "seconds": t.last.timeIntervalSince(t.started)]
        let id = t.label.map { "task\u{1}" + site + "\u{1}" + norm($0) } ?? "shape\u{1}" + site + "\u{1}" + signature(t.steps)
        var all = store(), seen = all["seen"] as? [String: [[String: Any]]] ?? [:]
        let runs = Array(((seen[id] ?? []) + [run]).suffix(keepRuns))
        seen[id] = runs
        if seen.count > maxSeen {  // the tasks seen least recently go first
            let order = seen.sorted { ($0.value.last?["at"] as? Double ?? 0) < ($1.value.last?["at"] as? Double ?? 0) }
            for (old, _) in order.prefix(seen.count - maxSeen) where old != id { seen[old] = nil }
        }
        all["seen"] = seen
        write(all, to: learnFile)
        let shape = signature(t.steps)
        guard let other = runs.dropLast().reversed().first(where: { signature($0["steps"] as? [[String: Any]] ?? []) == shape }) else { return }
        learn(id, from: other, run)
    }

    /// Two successful runs of a task: what stayed the same is kept as is, values in the task's words
    /// that differed (order 1017, order 1018) become its variables, and anything else that differed
    /// becomes a variable the caller gives. A value of the task's words that no step uses means the
    /// steps can't follow it: nothing is learned.
    static func learn(_ id: String, from a: [String: Any], _ b: [String: Any]) {
        let la = a["label"] as? String ?? "", lb = b["label"] as? String ?? ""
        let xs = literals(la), ys = literals(lb)
        guard xs.count == ys.count else { return }
        var pairs: [String: (String, String)] = [:], slots: [[String: String]] = []
        for (i, (x, y)) in zip(xs, ys).enumerated() {
            if x == y { slots.append(["value": y]); continue }
            let name = unique(varName(lb, y, i), pairs.keys)
            pairs[name] = (x, y)
            slots.append(["var": name])
        }
        var given: [String] = []
        let va = pairs.mapValues(\.0), vb = pairs.mapValues(\.1)
        func merge(_ x: String, _ y: String, _ hint: String) -> String {
            if x == y { return x }
            let tx = parameterize(x, va), ty = parameterize(y, vb)
            if tx == ty { return tx }
            let name = unique(hint, Set(pairs.keys).union(given)); given.append(name)
            return "${\(name)}"
        }
        let sa = a["steps"] as? [[String: Any]] ?? [], sb = b["steps"] as? [[String: Any]] ?? []
        var steps: [[String: Any]] = []
        for (x, y) in zip(sa, sb) {
            guard (x["origin"] as? String) == (y["origin"] as? String),
                  (x["afterOrigin"] as? String) == (y["afterOrigin"] as? String) else { return }
            var step = y
            let hint = ((y["names"] as? [String])?.first).map { words($0).sorted().joined(separator: "_") }.flatMap { $0.isEmpty ? nil : $0 } ?? "value"
            for key in ["path", "after", "from"] {
                guard let p = x[key] as? String, let q = y[key] as? String, p != q else { continue }
                let a = parameterize(p, va.mapValues(urlValue)), b = parameterize(q, vb.mapValues(urlValue))
                guard a == b else { return }
                step[key] = a
            }
            for key in ["value", "text"] { if let p = x[key] as? String, let q = y[key] as? String { step[key] = merge(p, q, hint) } }
            if let p = x["values"] as? [String], let q = y["values"] as? [String], p.count == q.count { step["values"] = zip(p, q).map { merge($0, $1, hint) } }
            for key in ["scope"] {  // the row a value picked out: the same value, or the task's variable
                guard let p = x[key] as? String, let q = y[key] as? String else { step[key] = nil; continue }
                let tp = parameterize(p, va), tq = parameterize(q, vb)
                guard p == q || tp == tq else { return }
                step[key] = p == q ? p : tp
            }
            for key in ["expect", "title", "checked"] {  // kept only when both runs saw the same
                guard let p = x[key], let q = y[key], NSDictionary(dictionary: ["v": p]).isEqual(to: ["v": q]) else { step[key] = nil; continue }
            }
            if let p = (x["names"] as? [String])?.first, let q = (y["names"] as? [String])?.first, p != q {
                let tp = parameterize(p, va), tq = parameterize(q, vb)
                step["names"] = tp == tq ? [tp] : [q, p]
            }
            step["sole"] = x["sole"] as? Bool == true && y["sole"] as? Bool == true
            step["effect"] = (x["effect"] as? Bool == true) || (y["effect"] as? Bool == true) ? true : y["effect"]
            guard verifiable(step) else { return }
            steps.append(step)
        }
        let used = Set(steps.flatMap { s in s.values.flatMap { v -> [String] in
            let texts = (v as? [String]) ?? [(v as? String) ?? ""]
            return texts.flatMap { $0.matches(of: #/\$\{(\w+)\}/#).map { String($0.output.1) } }
        } })
        guard pairs.keys.allSatisfy(used.contains) else { return }  // the steps don't follow a value the task names
        let manual = ((a["seconds"] as? Double ?? 0) + (b["seconds"] as? Double ?? 0)) / 2  // how long the agent took by hand
        let vars = Array(pairs.keys).sorted() + given
        if let (name, old) = all().first(where: { $0.value["key"] as? String == id }) {  // already learned: a new variable makes it more general
            guard vars.count > (old["vars"] as? [String] ?? []).count, old["uncertain"] == nil, old["inflight"] == nil,
                  !running.values.contains(where: { $0.name == name }) else { return }
            var recipe = old
            recipe["steps"] = steps; recipe["vars"] = vars; recipe["slots"] = slots; recipe["defaults"] = nil
            recipe["intent"] = lb.isEmpty ? old["intent"] : lb
            recipe["manual"] = manual
            save(name, recipe)
            return
        }
        let base = lb.isEmpty ? (b["tab"] as? String ?? "task") + " " + (URL(string: b["origin"] as? String ?? "")?.host ?? "") : lb
        var name = base.lowercased().split { !$0.isLetter && !$0.isNumber }.map(String.init).filter { !$0.contains(where: \.isNumber) }.joined(separator: "-").prefix(48).description
        if name.isEmpty { name = "task" }
        var n = 2; let taken = Set(all().keys), stem = name
        while taken.contains(name) { name = "\(stem)-\(n)"; n += 1 }
        save(name, ["name": name, "intent": lb.isEmpty ? base : lb, "origin": b["origin"] ?? "", "steps": steps, "vars": vars, "slots": slots,
                    "runs": 0, "clean": 0, "created": Date().timeIntervalSince1970, "key": id, "learned": 2, "manual": manual])
    }

    /// A step's identity across runs: the command, the element's role and name, and the page, with numbers set aside.
    static func signature(_ steps: [[String: Any]]) -> String {
        steps.map { s in
            [s["command"] as? String ?? "", s["role"] as? String ?? "", norm((s["names"] as? [String])?.first ?? ""), norm(s["path"] as? String ?? ""),
             s["focused"] as? Bool == true ? "focused" : "", (s["keys"] as? [String] ?? []).joined(separator: "+")].joined(separator: "|")
        }.joined(separator: "\n")
    }

    /// Lowercase, without punctuation, with numbers and quoted values replaced: "Refund order 1017."
    /// and "refund order 1018" read the same; "undo refund order 1017" doesn't.
    static func norm(_ text: String) -> String {
        var out = text.lowercased()
        for v in literals(out).sorted(by: { $0.count > $1.count }) { out = out.replacingOccurrences(of: v, with: " # ") }
        out = out.replacing(#/\d+/#, with: "#")
        return out.split { !$0.isLetter && !$0.isNumber && $0 != "#" }.joined(separator: " ")
    }

    /// The variable a value in the task's words stands for: the word before it ("order 1018" → order).
    static func varName(_ label: String, _ value: String, _ i: Int) -> String {
        let tokens = label.split(whereSeparator: \.isWhitespace).map { $0.trimmingCharacters(in: .punctuationCharacters) }
        if let at = tokens.firstIndex(where: { $0 == value || $0.contains(value) }), at > 0 {
            let word = tokens[at - 1].lowercased().filter { $0.isLetter }
            if !word.isEmpty { return word }
        }
        return "v\(i + 1)"
    }

    static func unique(_ name: String, _ taken: some Collection<String>) -> String {
        var candidate = name, n = 2
        while taken.contains(candidate) { candidate = "\(name)\(n)"; n += 1 }
        return candidate
    }

    /// The values a recipe's steps were learned with, in the order of its task's words: the given
    /// variable's value, or the value both runs had.
    static func slotValues(_ recipe: [String: Any], _ vars: [String: String]) -> [String] {
        (recipe["slots"] as? [[String: String]] ?? []).map { $0["var"].flatMap { vars[$0] } ?? $0["value"] ?? "" }
    }

    /// Replays a recipe from step `index`; a step it can't place hands back to the caller.
    final class Replay {
        let engine: Engine, args: Args, name: String, vars: [String: String], base: String?, tab: String?, id: String, reply: Reply
        let resolving: Bool
        let ownsTab: Bool
        var recipe: [String: Any], steps: [[String: Any]], index: Int, answer: String?
        var how: [String] = [], changed = false
        var acting: Int?        // a side-effect step whose command is under way
        var uncertain: Int?     // the step whose effect is unknown: the recipe is held from it
        var finished = false, handedBack = false
        private var checkpointBeforeAction: [String: Any]?
        let began = Date()

        init(_ engine: Engine, _ args: Args, _ recipe: [String: Any], id: String, from index: Int, vars: [String: String], base: String?, tab: String,
             answer: String?, resolving: Bool, ownsTab: Bool, reply: @escaping Reply) {
            self.engine = engine; self.args = args; self.recipe = recipe; self.name = recipe["name"] as? String ?? ""
            self.steps = recipe["steps"] as? [[String: Any]] ?? []; self.index = index; self.id = id
            self.vars = vars; self.base = base; self.tab = tab; self.answer = answer; self.reply = reply
            self.resolving = resolving
            self.ownsTab = ownsTab
            // Cut off mid-action (deadline, cancel): the request may have gone out, so the recipe is held.
            if let parent = args.operation {
                engine.runtime.onFinish(parent) { [weak self] in
                    guard let self, !self.finished else { return }
                    self.finished = true
                    Recipes.running[self.id] = nil
                    self.uncertain = self.acting
                    self.hold()
                }
            }
        }

        var values: [String] { Recipes.slotValues(recipe, vars) }

        /// The origin a step works on: the learned one, or --base in place of the recipe's own.
        func site(_ step: [String: Any]) -> String {
            let learned = step["origin"] as? String ?? recipe["origin"] as? String ?? ""
            return site(learned)
        }

        func site(_ learned: String) -> String {
            guard let base, learned == recipe["origin"] as? String ?? "" else { return learned }
            return base.hasSuffix("/") ? String(base.dropLast()) : base
        }

        var page: Tab? { engine.tabs.first { $0.name == tab } }

        func run(_ command: String, _ input: [String: Any], _ done: @escaping (Result<[String: Any], UmbraError>) -> Void) {
            var values = input
            for key in ["agent", "task"] { if let value = args.values[key] { values[key] = value } }
            values["_parent"] = args.string("request"); values["_parentOperation"] = args.operation; values["_recipe"] = name
            if let tab { values["tab"] = tab }
            engine.runtime.run(command: command, args: values, reply: done)
        }

        /// Written before a side effect runs, and synced to disk: if Umbra stops or is killed before
        /// the step is confirmed, the next replay finds it and holds the recipe.
        func mark(_ step: Int?) -> Bool {
            guard var saved = Recipes.all()[name] else { return false }
            var flight = saved["inflight"] as? [String: Any] ?? [:]
            flight[id] = step.map { ["step": $0 + 1, "vars": vars, "base": base ?? "", "pid": Int(getpid()), "at": Date().timeIntervalSince1970,
                                     "tab": tab ?? ""] }
            saved["inflight"] = flight.isEmpty ? nil : flight
            if resolving {
                // Advance the original hold together with the journal. A failed continuation must
                // never rewind behind a later effect that was already dispatched or confirmed.
                if step != nil { checkpointBeforeAction = saved["uncertain"] as? [String: Any] }
                saved["uncertain"] = step == nil ? ["step": index + 1, "at": Date().timeIntervalSince1970, "vars": vars,
                                                     "base": base ?? "", "tab": tab ?? "", "confirmed": true] : nil
            }
            return Recipes.save(name, saved)
        }

        func hold() {
            guard var saved = Recipes.all()[name] else { return }
            updateJournal(&saved, clearHold: false)
            Recipes.save(name, saved)
        }

        private func updateJournal(_ saved: inout [String: Any], clearHold: Bool) {
            var flight = saved["inflight"] as? [String: Any] ?? [:]
            if let step = uncertain {
                saved["clean"] = 0
                // An earlier unresolved replay keeps its place. This record waits in the journal.
                guard saved["uncertain"] == nil || resolving else { return }
                saved["uncertain"] = ["step": step + 1, "at": Date().timeIntervalSince1970, "vars": vars, "base": base ?? "", "tab": tab ?? ""]
            } else if resolving {
                if clearHold { saved["uncertain"] = nil }
                else if saved["uncertain"] == nil { saved["uncertain"] = checkpointBeforeAction }
            }
            flight[id] = nil
            saved["inflight"] = flight.isEmpty ? nil : flight
        }

        func finish(_ result: Result<[String: Any], UmbraError>) {
            guard !finished else { return }
            finished = true
            Recipes.running[id] = nil
            guard var recipe = Recipes.all()[name] else { return reply(result) }
            if changed { recipe["steps"] = steps }
            recipe["runs"] = (recipe["runs"] as? Int ?? 0) + 1
            let clearHold: Bool
            if case .success = result {
                clearHold = true
                recipe["clean"] = changed || (recipe["uncertain"] != nil && !resolving) ? 0 : (recipe["clean"] as? Int ?? 0) + 1
                let manual = recipe["manual"] as? Double ?? 0  // the time the agent took by hand, less this replay's
                recipe["saved"] = (recipe["saved"] as? Double ?? 0) + max(0, manual - Date().timeIntervalSince(began))
            } else { clearHold = false; recipe["clean"] = 0 }
            recipe["last"] = Date().timeIntervalSince1970
            updateJournal(&recipe, clearHold: clearHold)
            if !Recipes.save(name, recipe), clearHold && resolving {
                return reply(.failure(UmbraError(4, "could not clear the effect journal; the recipe is still held")))
            }
            reply(result.map { $0.merging(["tab": tab ?? ""]) { old, _ in old } })
        }

        func fail(_ code: Int32, _ why: String, _ extra: [String: Any] = [:]) {
            var details = extra.merging(["step": index + 1, "recipe": name, "tab": tab ?? ""]) { a, _ in a }
            if uncertain != nil { details["uncertain"] = true }
            finish(.failure(UmbraError(code, "\(name) step \(index + 1)/\(steps.count): \(why)", details: details)))
        }

        /// A step that may have acted failed: hold the recipe from it.
        func failActing(_ error: UmbraError, _ step: [String: Any]) {
            acting = nil
            let acted = step["effect"] as? Bool == true && error.details["missing"] == nil
            if acted { uncertain = index }
            fail(error.code, error.message + (acted ? "; its effect is uncertain and it will not be retried" : ""))
        }

        private func beforeAction(_ step: [String: Any], _ tab: Tab) -> Bool {
            guard !finished, let parent = args.operation, engine.runtime.isActive(parent) else { return false }
            guard Recipes.origin(tab.web.url) == site(step) else {
                fail(4, "the page changed sites before this step could act")
                return false
            }
            guard step["effect"] as? Bool == true else { return true }
            if let from = step["from"] as? String, !from.isEmpty, Recipes.path(tab.web.url?.absoluteString ?? "") != Recipes.bindPath(from, vars) {
                fail(4, "the page changed before this step could act")
                return false
            }
            guard mark(index) else {
                fail(4, "could not write the effect journal; this step did not run")
                return false
            }
            acting = index
            return true
        }

        func handback(_ why: String, _ extra: [String: Any]) {
            let token = UUID().uuidString.lowercased().prefix(12).description
            Recipes.keep(token, Pending(name: name, index: index, vars: vars, base: base, tab: tab, at: Date()))
            handedBack = true
            fail(4, why.replacingOccurrences(of: "TOKEN", with: token), extra.merging(["handback": token]) { a, _ in a })
        }

        func next() {
            guard let parent = args.operation, engine.runtime.isActive(parent) else { return }
            guard index < steps.count else {
                return run("snapshot", ["interactive": true, "max": 1]) { page in
                    let value = (try? page.get()) ?? [:]
                    let title = value["title"] as? String ?? "", url = value["url"] as? String ?? ""
                    self.finish(.success(["replayed": self.name, "steps": self.steps.count, "resolved": self.how, "url": url, "title": title,
                                          "text": "replayed \(self.name): \(self.steps.count) steps · \(title) · \(url)"]))
                }
            }
            let step = steps[index], command = step["command"] as? String ?? ""
            switch command {
            case "open":  // and it lands on the site it should (a sign-in redirect may change the path, never the site)
                let want = site(step)
                return run("open", ["url": want + Recipes.bindPath(step["path"] as? String ?? "/", vars)]) { result in
                    guard case .success(let opened) = result else { if case .failure(let e) = result { self.fail(e.code, e.message) }; return }
                    if self.ownsTab { self.page?.extras["recipeOwner"] = self.name }
                    let landed = Recipes.origin(URL(string: opened["url"] as? String ?? ""))
                    guard landed == want else { return self.fail(4, "opened \(landed ?? "nothing"), not \(want)") }
                    self.index += 1; self.next()
                }
            case "dialog":
                return run("dialog", ["action": step["action"] ?? "accept"]) { result in
                    if case .failure(let error) = result { return self.fail(error.code, error.message) }
                    self.index += 1; self.next()
                }
            case "signin":  // the run signed in here; a password is never kept, so the agent signs in and continues
                return run("snapshot", ["interactive": true]) { snap in
                    let page = (try? snap.get()) ?? [:]
                    let shown = Recipes.elements(page["text"] as? String ?? "")
                    guard shown.contains(where: { $0.role == "textbox" && $0.name.lowercased().contains("password") }) || (page["text"] as? String ?? "").contains("type=password") else {
                        self.index += 1; return self.next()  // still signed in: nothing to do
                    }
                    self.handback("this task signs in here and Umbra never keeps passwords: sign in (umbra sign-in SITE, or handoff for the person), then continue with do --resume TOKEN",
                                  ["signin": true, "snapshot": page["text"] ?? "", "url": page["url"] ?? ""])
                }
            default: break
            }
            // Every action works on the site its step learned, never another.
            let want = site(step)
            guard let tab = page, Recipes.origin(tab.web.url) == want else {
                return fail(4, "the page isn't on \(want) (it is on \(Recipes.origin(page?.web.url) ?? "nothing")): this step won't act on another site")
            }
            if step["focused"] as? Bool == true { return focused(step, command, tab) }
            run("snapshot", ["interactive": true]) { snap in
                guard case .success(let page) = snap else { return self.fail(2, "can't read the page") }
                let els = Recipes.elements(page["text"] as? String ?? "")
                let role = step["role"] as? String ?? "", names = (step["names"] as? [String] ?? []).map { Recipes.bind($0, self.vars) }
                let checked = step["expect"] != nil || step["title"] != nil || step["checked"] != nil || (step["after"] as? String) != (step["from"] as? String)
                    || ["fill", "type", "select", "check", "uncheck"].contains(command)
                let lost = { (why: String) in
                    let shown = names.first.map { $0.isEmpty ? "unnamed \(role)" : "\(role) named \"\($0)\"" } ?? role
                    self.handback("\(why.isEmpty ? "no \(shown) here" : why); answer with the ref to use (do --resume TOKEN --answer eN)",
                                  ["failedStep": ["step": self.index + 1, "command": command, "role": role, "name": names.first ?? ""],
                                   "snapshot": page["text"] ?? "", "url": page["url"] ?? ""])
                }
                if let answer = self.answer {
                    self.answer = nil
                    guard let el = els.first(where: { $0.ref == answer }) else { return self.fail(64, "\(answer) is not on this page") }
                    if !el.name.isEmpty, !names.contains(el.name) {  // learned: the same change never needs the caller again
                        self.steps[self.index]["names"] = (step["names"] as? [String] ?? []) + [el.name]; self.changed = true
                    }
                    self.how.append("answer")
                    return self.act(step, command, el.ref, tab)
                }
                guard let found = Recipes.candidates(els, role: role, names: names, sole: step["sole"] as? Bool == true, checked: checked) else { return lost("") }
                let pick = { (ref: String) in
                    self.how.append(found.how)
                    if !["exact", "only"].contains(found.how), let el = els.first(where: { $0.ref == ref }), !el.name.isEmpty, !names.contains(el.name) {
                        self.steps[self.index]["names"] = (step["names"] as? [String] ?? []) + [el.name]; self.changed = true  // found by a looser rung: next time it's exact
                    }
                    self.act(step, command, ref, tab)
                }
                if let scope = step["scope"] as? String {  // the row or card that names this step's value
                    let value = Recipes.bind(scope, self.vars)
                    return tab.umbra("learnPick", ["refs": found.refs, "value": value]) { got in
                        guard let ref = (try? got.get())?["ref"] as? String else {
                            return lost("no single \(role) \"\(names.first ?? "")\" in a row naming \(value)")
                        }
                        pick(ref)
                    }
                }
                guard found.refs.count == 1 else { return lost("\(found.refs.count) elements match \(role) \"\(names.first ?? "")\"") }
                pick(found.refs[0])
            }
        }

        /// Typing or keys into whatever had focus: only into the same field it was, and checked afterwards.
        func focused(_ step: [String: Any], _ command: String, _ tab: Tab) {
            tab.umbra("learnFocus", ["watch": step["expect"] != nil ? id : false]) { got in
                let now = (try? got.get()) ?? [:]
                let role = step["role"] as? String ?? "", name = (step["names"] as? [String])?.first.map { Recipes.bind($0, self.vars) } ?? ""
                guard now["status"] as? String == "ok", now["role"] as? String == role, now["name"] as? String == name, now["secret"] as? Bool != true else {
                    return self.handback("the focused element isn't the \(role) \"\(name)\" this step typed into; focus it, then do --resume TOKEN", ["url": tab.web.url?.absoluteString ?? ""])
                }
                var input: [String: Any] = [:]
                if let text = step["text"] as? String { input["text"] = Recipes.bind(text, self.vars) }
                if let keys = step["keys"] { input["keys"] = keys }
                guard self.beforeAction(step, tab) else { return }
                self.run(command, input) { result in
                    guard case .success(let acted) = result else { if case .failure(let error) = result { self.failActing(error, step) }; return }
                    let ref = acted["ref"] as? String ?? now["ref"] as? String ?? ""
                    self.check(step, ref, input, acted, tab) { ok, why in self.after(step, ok, why) }
                }
            }
        }

        func act(_ step: [String: Any], _ command: String, _ target: String, _ tab: Tab) {
            var input: [String: Any] = ["target": target, "_absent": 1.0]
            if let value = step["value"] as? String { input["value"] = Recipes.bind(value, vars) }
            if let text = step["text"] as? String { input["text"] = Recipes.bind(text, vars) }
            if let values = step["values"] as? [String] { input["values"] = values.map { Recipes.bind($0, vars) } }
            if let keys = step["keys"] { input["keys"] = keys }
            let go = {
                guard self.beforeAction(step, tab) else { return }
                self.run(command, input) { result in
                    guard case .success(let acted) = result else { if case .failure(let error) = result { self.failActing(error, step) }; return }
                    self.check(step, target, input, acted, tab) { ok, why in self.after(step, ok, why) }
                }
            }
            guard (step["expect"] as? [String: Any])?["kind"] as? String == "line" else { return go() }
            tab.umbra("learnWatch", ["token": id]) { _ in go() }  // what this action changes is its confirmation
        }

        func after(_ step: [String: Any], _ ok: Bool, _ why: String) {
            guard !finished else { return }
            acting = nil
            guard ok else {
                // An unconfirmed side effect is never repeated: the caller checks the site.
                let effect = step["effect"] as? Bool == true
                if effect { uncertain = index }
                return fail(4, why + (effect ? "; its effect is uncertain and it will not be retried" : ""))
            }
            if step["effect"] as? Bool == true, !mark(nil) {
                uncertain = index
                return fail(4, "could not clear the effect journal after confirmation; check the site before continuing")
            }
            index += 1; next()
        }

        /// After a step: the field holds what was entered, the element is in the state it was, the
        /// confirmation the recording saw appears, and it reaches the page it led to.
        func check(_ step: [String: Any], _ target: String, _ input: [String: Any], _ acted: [String: Any], _ tab: Tab, _ done: @escaping (Bool, String) -> Void) {
            let command = step["command"] as? String ?? ""
            let after = Recipes.bindPath(step["after"] as? String ?? "", vars)
            let destination = (step["afterOrigin"] as? String).map(site) ?? site(step)
            let samePage = destination == site(step) && (step["after"] as? String) == (step["from"] as? String)
            let path = { (done: @escaping (Bool, String) -> Void) in
                let url = tab.web.url?.absoluteString ?? acted["url"] as? String ?? ""
                if Recipes.origin(URL(string: url)) == destination, after.isEmpty || Recipes.path(url) == after { return done(true, "") }
                let urlLiteral = String(data: try! JSONSerialization.data(withJSONObject: [destination + after]), encoding: .utf8)!
                    .dropFirst().dropLast()
                let js = "location.origin + location.pathname + location.search + location.hash === \(urlLiteral)"
                self.run("wait", ["js": js, "timeout": 3]) { done((try? $0.get()) != nil, "expected to reach \(destination + after)") }
            }
            let shown = { (done: @escaping (Bool, String) -> Void) in
                guard let expect = step["expect"] as? [String: Any] ?? step["title"] as? [String: Any] else { return path(done) }
                let title = step["expect"] == nil
                self.confirm(expect, title: title, changed: samePage && !title && expect["kind"] as? String == "line", tab, until: Date().addingTimeInterval(5)) { ok in
                    ok ? path(done) : done(false, title ? "the page title didn't change as when it was learned" : "the confirmation it showed when learned didn't appear")
                }
            }
            if let want = step["checked"] as? Bool {
                return run("get", ["target": target]) { got in
                    guard let on = (try? got.get())?["checked"] as? Bool, on == want else { return done(false, "\(target) isn't \(want ? "on" : "off") after \(command)") }
                    shown(done)
                }
            }
            guard samePage, ["fill", "type", "select", "check", "uncheck"].contains(command) else { return shown(done) }
            run("get", ["target": target]) { got in
                guard case .success(let info) = got else { return done(false, "\(target) left the page after \(command)") }
                let value = info["value"] as? String ?? ""
                switch command {
                case "fill":
                    let want = input["value"] as? String ?? ""
                    if value != want { return done(false, "the field holds \"\(value)\", not \"\(want)\"") }
                case "type":
                    let want = input["text"] as? String ?? ""
                    if !value.contains(want) { return done(false, "the field holds \"\(value)\", not \"\(want)\"") }
                case "select":
                    let want = (input["values"] as? [String] ?? []).map { $0.lowercased() }
                    if !want.isEmpty, !want.contains(value.lowercased()) { return done(false, "\"\(value)\" is selected, not \(want.joined(separator: ", "))") }
                default:
                    if let on = info["checked"] as? Bool, on != (command == "check") { return done(false, "it is \(on ? "checked" : "unchecked") after \(command)") }
                }
                shown(done)
            }
        }

        /// Looks for a kept confirmation until `until`: among the lines the action added (same page),
        /// in the page's text (after it led elsewhere), or in the title, checking again each time the
        /// page changes. The text is only hashed here.
        func confirm(_ e: [String: Any], title: Bool, changed: Bool, _ tab: Tab, until: Date, since: [String: Any] = [:], _ done: @escaping (Bool) -> Void) {
            let values = self.values
            tab.umbra("learnWait", since.merging(["changed": changed, "timeout": 250]) { a, _ in a }) { got in
                let seen = (try? got.get()) ?? [:]
                let found = Recipes.confirms(title ? [seen["title"] as? String ?? tab.web.title ?? ""] : seen["lines"] as? [String] ?? [], e, values)
                if found || Date() >= until {
                    tab.umbra("learnQuiet") { _ in }
                    return done(found)
                }
                // A page that just navigated has no script yet: a moment, then look again.
                if case .failure = got { return DispatchQueue.main.asyncAfter(deadline: .now() + 0.02) { self.confirm(e, title: title, changed: changed, tab, until: until, done) } }
                self.confirm(e, title: title, changed: changed, tab, until: until, since: ["count": seen["count"] ?? -1, "doc": seen["doc"] ?? ""], done)
            }
        }
    }

    static func vars(_ args: Args) -> Result<[String: String], UmbraError> {
        guard let text = args.string("vars") else { return .success([:]) }
        guard let data = text.data(using: .utf8), let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              object.values.allSatisfy({ $0 is String || $0 is NSNumber }) else { return .failure(UmbraError(64, "vars must be a JSON object of strings or numbers")) }
        return .success(object.mapValues { "\($0)" })
    }

    /// A hand-back to continue later; old and abandoned ones expire.
    static func keep(_ token: String, _ state: Pending) {
        let cutoff = Date().addingTimeInterval(-3600)
        pending = pending.filter { $0.value.at > cutoff }
        while pending.count >= maxPending, let oldest = pending.min(by: { $0.value.at < $1.value.at }) { pending[oldest.key] = nil }
        pending[token] = state
    }

    /// A side effect left mid-way by an Umbra that stopped or was killed: the recipe is held from it.
    @discardableResult
    static func settle(_ name: String) -> Bool {
        guard !running.values.contains(where: { $0.name == name && $0.resolving }), var recipe = all()[name], recipe["uncertain"] == nil,
              var flight = recipe["inflight"] as? [String: [String: Any]], !flight.isEmpty else { return true }
        let stale = flight.filter { ($0.value["pid"] as? Int) != Int(getpid()) || running[$0.key] == nil }
        guard let (id, oldest) = stale.min(by: { ($0.value["at"] as? Double ?? 0) < ($1.value["at"] as? Double ?? 0) }) else { return true }
        var held = oldest
        if oldest["pid"] as? Int != Int(getpid()) { held["tab"] = nil }
        held["pid"] = nil
        recipe["uncertain"] = held
        flight[id] = nil
        recipe["inflight"] = flight.isEmpty ? nil : flight
        recipe["clean"] = 0
        return save(name, recipe)
    }

    static func replay(_ name: String, _ args: Args, _ engine: Engine, own: String, given: [String: String] = [:], _ reply: @escaping Reply) {
        var vars: [String: String]
        switch Recipes.vars(args) { case .success(let v): vars = v.merging(given) { _, new in new }; case .failure(let e): return reply(.failure(e)) }
        var index = 0, base = args.string("base"), tab = args.string("tab")
        let token = args.string("resume")
        pending = pending.filter { Date().timeIntervalSince($0.value.at) < 3600 }
        if let token {
            guard let state = pending[token], state.name == name else { return reply(.failure(UmbraError(64, "no hand-back \(token) for \(name)"))) }
            guard vars.allSatisfy({ state.vars[$0.key] == $0.value }), base == nil || base == state.base, tab == nil || tab == state.tab else {
                return reply(.failure(UmbraError(64, "continue a hand-back with its original values, site and tab")))
            }
            index = state.index; vars = state.vars; base = state.base; tab = state.tab
        }
        guard settle(name) else { return reply(.failure(UmbraError(4, "could not read the interrupted effect into the journal; nothing was replayed"))) }
        guard let recipe = all()[name] else { return reply(.failure(UmbraError(64, "no recipe named \(name); recipe list shows them"))) }
        guard !running.values.contains(where: { $0.name == name && $0.resolving }) else {
            return reply(.failure(UmbraError(4, "wait for the active \(name) resolution")))
        }
        var resolving = false
        var confirmedHold: [String: Any]?
        if let held = recipe["uncertain"] as? [String: Any] {
            let step = held["step"] as? Int ?? 1
            let confirmed = held["confirmed"] as? Bool == true
            let resolved = args.string("resolved") ?? (args.bool("resolved") ? "done" : nil)
            switch resolved {
            case nil:
                if confirmed {
                    return reply(.failure(UmbraError(4, "\(name) is confirmed through step \(step); use --resolved done to continue after it",
                                                     details: ["recipe": name, "held": true, "step": step])))
                }
                return reply(.failure(UmbraError(4, "\(name)'s last run left step \(step) with an uncertain effect; check the site, then run do again with --resolved done (it happened: continue after it) or --resolved again (it didn't: run it again)",
                                                 details: ["recipe": name, "uncertain": true, "held": true, "step": step])))
            case "done", "again":
                if confirmed && resolved == "again" {
                    return reply(.failure(UmbraError(4, "step \(step) is already confirmed; use --resolved done to continue")))
                }
                guard !running.values.contains(where: { $0.name == name }) else {
                    return reply(.failure(UmbraError(4, "wait for the active \(name) replay before resolving this hold")))
                }
                index = resolved == "done" ? step : step - 1
                let heldVars = held["vars"] as? [String: String] ?? [:]
                if let clash = vars.first(where: { heldVars[$0.key] != nil && heldVars[$0.key] != $0.value }) {
                    return reply(.failure(UmbraError(64, "the held run was for \(clash.key)=\(heldVars[clash.key]!), not \(clash.value): resolve it with those values")))
                }
                vars = heldVars.merging(vars) { _, new in new }
                let heldBase = (held["base"] as? String).flatMap { $0.isEmpty ? nil : $0 }
                guard base == nil || base == heldBase else { return reply(.failure(UmbraError(64, "resolve the hold on the original site"))) }
                base = heldBase
                tab = tab ?? (held["tab"] as? String).flatMap { $0.isEmpty ? nil : $0 }
                resolving = true
                if resolved == "done" { confirmedHold = held.merging(["confirmed": true]) { _, new in new } }
            default: return reply(.failure(UmbraError(64, "--resolved takes done or again")))
            }
        }
        // Every variable is given: a recorded value is never filled in on its own.
        let declared = recipe["vars"] as? [String] ?? []
        let unknown = vars.keys.filter { !declared.contains($0) }.sorted()
        guard unknown.isEmpty else { return reply(.failure(UmbraError(64, "\(name) has no variables named \(unknown.joined(separator: ", "))"))) }
        let missing = declared.filter { vars[$0] == nil }
        guard missing.isEmpty else { return reply(.failure(UmbraError(64, "\(name) needs --vars with \(missing.joined(separator: ", ")) (or ask in words, as do \"\(recipe["intent"] ?? name)\" with your values)"))) }
        guard !running.values.contains(where: { $0.name == name && $0.vars == vars }) else {
            return reply(.failure(UmbraError(4, "\(name) is already replaying with the same values; wait for it to finish")))
        }
        // Its own tab: the recipe's (kept for the next replay), or while that one is busy, one just
        // for this replay, closed afterwards.
        let id = UUID().uuidString.lowercased().prefix(8).description
        let reserved = Set(running.values.map(\.tab) + pending.filter { $0.key != token }.values.compactMap(\.tab))
        if let tab, reserved.contains(tab) { return reply(.failure(UmbraError(4, "tab \(tab) is reserved by another replay"))) }
        let occupied = engine.tabs.contains { $0.name == own && $0.extras["recipeOwner"] as? String != name }
        let into = tab ?? (reserved.contains(own) || occupied ? "\(own)-\(id)" : own)
        let steps = recipe["steps"] as? [[String: Any]] ?? []
        if (resolving || token != nil), steps.indices.contains(index), steps[index]["command"] as? String != "open" {
            let step = steps[index]
            let learned = step["origin"] as? String ?? recipe["origin"] as? String ?? ""
            let url = engine.tabs.first { $0.name == into }?.web.url
            let expected = learned == recipe["origin"] as? String ? base ?? learned : learned
            let from = bindPath(step["from"] as? String ?? "", vars)
            guard origin(url) == expected.trimmingCharacters(in: CharacterSet(charactersIn: "/")),
                  from.isEmpty || path(url?.absoluteString ?? "") == from else {
                return reply(.failure(UmbraError(4, "open \(expected + from) for step \(index + 1) and continue in that tab")))
            }
        }
        if var confirmedHold {
            if !into.isEmpty { confirmedHold["tab"] = into }
            var saved = recipe
            saved["uncertain"] = confirmedHold
            guard save(name, saved) else { return reply(.failure(UmbraError(4, "could not record the confirmed effect in the journal"))) }
        }
        if let token { pending[token] = nil }
        running[id] = (name, vars, into, resolving)
        Replay(engine, args, recipe, id: id, from: index, vars: vars, base: base, tab: into,
               answer: args.string("answer"), resolving: resolving, ownsTab: tab == nil, reply: reply).next()
    }

    /// Closes a replay's own tab (never a tab the caller named, and never one handed back to continue).
    static func close(_ tab: String, _ engine: Engine) {
        engine.runtime.run(command: "tab", args: ["action": "close", "name": tab, "_recipe": "close"]) { _ in }
    }
}

extension Recipes {
    static func words(_ text: String) -> Set<String> {
        Set(text.lowercased().split { !$0.isLetter && !$0.isNumber }.map(String.init))
    }

    /// The values a request names, in order: quoted text and anything with a digit (1017, 2026-12-09).
    static func literals(_ text: String) -> [String] {
        func numbers(_ segment: Substring) -> [String] {
            segment.split(whereSeparator: \.isWhitespace).map { $0.trimmingCharacters(in: .punctuationCharacters) }.filter { $0.contains(where: \.isNumber) }
        }
        var found: [String] = [], start = text.startIndex
        for quoted in text.matches(of: #/"([^"]+)"|'([^']+)'/#) {
            found += numbers(text[start..<quoted.range.lowerBound])
            found.append(String(quoted.output.1 ?? quoted.output.2 ?? ""))
            start = quoted.range.upperBound
        }
        return found + numbers(text[start...])
    }

    /// The recipe a request names and the variables its values set. The request's words must be the
    /// task's own (case, punctuation and the values aside); each value either is the one the task was
    /// learned with or sets one of its variables. Anything else is not a match: it never runs with
    /// a recorded value in place of the one asked for, and never on looser wording.
    static func match(_ intent: String, given: [String: String]) -> Result<(recipe: [String: Any], vars: [String: String])?, UmbraError> {
        let asked = norm(intent), values = literals(intent)
        var hits: [(recipe: [String: Any], vars: [String: String])] = []
        for r in all().values where r["paused"] as? Bool != true {
            if r["name"] as? String == intent { hits = [(r, [:])]; break }  // by name: its values come from --vars
            guard norm(r["intent"] as? String ?? "") == asked else { continue }
            let slots = r["slots"] as? [[String: String]] ?? literals(r["intent"] as? String ?? "").map { ["value": $0] }
            guard slots.count == values.count else { continue }
            var vars: [String: String] = [:], fits = true
            for (slot, value) in zip(slots, values) {
                if let v = slot["var"] { vars[v] = value } else if slot["value"] != value { fits = false; break }
            }
            if fits { hits.append((r, vars)) }
        }
        guard hits.count == 1, let pick = hits.first else { return .success(nil) }
        if let clash = pick.vars.first(where: { given[$0.key] != nil && given[$0.key] != $0.value }) {
            return .failure(UmbraError(64, "the request says \(clash.key) is \(clash.value) but --vars says \(given[clash.key]!)"))
        }
        return .success(pick)
    }

    static func todo(_ args: Args, _ engine: Engine, _ reply: @escaping Reply) {
        if let token = args.string("resume") {
            guard let name = pending[token]?.name else { return reply(.failure(UmbraError(64, "no hand-back \(token)"))) }
            return replay(name, args, engine, own: "do-" + name, reply)
        }
        let intent = args.string("intent")?.trimmingCharacters(in: .whitespaces) ?? ""
        guard !intent.isEmpty else { return reply(.failure(UmbraError(64, "do needs what to do, in words"))) }
        let given: [String: String]
        switch Recipes.vars(args) { case .success(let v): given = v; case .failure(let error): return reply(.failure(error)) }
        let found: (recipe: [String: Any], vars: [String: String])?
        switch match(intent, given: given) { case .success(let f): found = f; case .failure(let error): return reply(.failure(error)) }
        guard let (recipe, derived) = found else {
            // Not learned yet: the agent does it as usual, and Umbra names its next run after this request.
            let who = owner(args)
            for key in traces.filter({ $0.value.owner == who }).keys { end(key) }
            guard learning else {
                return reply(.success(["learned": false, "text": "Umbra hasn't learned \"\(intent)\" (learning is off): do it step by step"]))
            }
            if args.string("task") == nil { asked[who] = intent }
            let id = norm(args.string("task") ?? intent)
            let seen = (store()["seen"] as? [String: [[String: Any]]] ?? [:]).filter { $0.key.hasPrefix("task\u{1}") && $0.key.hasSuffix("\u{1}" + id) }.values.map(\.count).max() ?? 0
            return reply(.success(["learned": false, "seen": seen,
                                   "text": "Umbra hasn't learned \"\(intent)\" yet: do it step by step as usual. Umbra is watching: after 2 successful runs (\(min(seen, 2)) so far), do replays it."]))
        }
        let name = recipe["name"] as? String ?? ""
        let trusted = (recipe["clean"] as? Int ?? 0) >= 1
        replay(name, args, engine, own: "do-" + name, given: derived) { result in
            let tab = (try? result.get())?["tab"] as? String
            let own = args.string("tab") == nil  // a temporary tab (another replay had the recipe's own) is closed
            guard case .success(var done) = result else {
                // A hand-back or a held step continues in this tab (--resume, --resolved): it stays open.
                if own, case .failure(let error) = result, error.details["handback"] == nil, error.details["uncertain"] == nil,
                   let t = error.details["tab"] as? String ?? tab, t != "do-" + name { close(t, engine) }
                return reply(result)
            }
            done["recipe"] = name; done["trusted"] = trusted
            if !derived.isEmpty { done["vars"] = derived }
            let with = derived.isEmpty ? "" : " with " + derived.sorted { $0.key < $1.key }.map { "\($0.key)=\($0.value)" }.joined(separator: ", ")
            if !derived.isEmpty { done["text"] = "matched \(name) (\"\(recipe["intent"] ?? "")\")\(with)\n\(done["text"] ?? "")" }
            let finish = { (done: [String: Any]) in
                if own, let tab, tab != "do-" + name { close(tab, engine) }
                reply(.success(done))
            }
            guard !trusted else { return finish(done) }
            // Not yet trusted (no clean replay yet): show the caller where it ended, to check.
            var look: [String: Any] = ["interactive": true, "max": 4000, "_parent": args.string("request") ?? "", "_parentOperation": args.operation ?? "", "_recipe": name]
            for key in ["agent", "task"] { if let value = args.values[key] { look[key] = value } }
            look["tab"] = tab
            engine.runtime.run(command: "snapshot", args: look) { page in
                if let text = (try? page.get())?["text"] as? String {
                    done["page"] = text
                    done["text"] = "\(done["text"] ?? "") (learning: check the result)\n\(text)"
                }
                finish(done)
            }
        }
    }

    static func monitorLabel(_ name: String) -> String {
        "com.randyren.umbra.monitor." + name.map { $0.isLetter || $0.isNumber ? String($0) : "-" }.joined() + agentSuffix
    }
}

func recipeCommands() -> [Command] {
    guard Recipes.enabled else { return [] }
    return [
        Command(name: "do", help: "Do a task Umbra has learned, by its intent in words. Umbra watches what agents do: once the same task on the same site has gone through successfully twice (same --task, or the same request to do, or the same steps), it becomes a recipe that replays here without you deciding each step, in a tab of its own (closed afterwards) unless you give --tab. The request must use the task's own words; its values (numbers, quoted text) must be the ones it was learned with or set its variables: \"refund order 1018\" replays a recipe learned from orders 1016 and 1017 with order 1018, never with an old one, and \"undo refund order 1018\" is not a match. By the recipe's name, give every variable with --vars. A request Umbra hasn't learned yet answers learned: false: do the task step by step as usual, and Umbra learns it. A replay that can't place a step hands back the page; answer with --resume TOKEN --answer REF. A step where the task signed in hands back too: Umbra never keeps passwords, so sign in and continue with --resume TOKEN. Until a recipe has a clean replay, the reply also shows where it ended so you can check it.",
                params: [Param(name: "intent", kind: .string, help: "What to do, in words, such as \"refund order 1017\"", positional: true),
                         Param(name: "vars", kind: .string, help: "JSON object of the recipe's variables"),
                         Param(name: "base", kind: .string, help: "The site's origin, when it isn't the recorded one"),
                         Param(name: "resume", kind: .string, help: "Continue a hand-back"),
                         Param(name: "answer", kind: .string, help: "The ref to use for the step handed back"),
                         Param(name: "resolved", kind: .string, help: "After an uncertain step, once you checked the site: done (it happened: continue after it) or again (it didn't: run it again)"),
                         Param(name: "tab", kind: .string, help: "The tab to work in (default: its own, closed afterwards)")],
                usesTab: false, timeout: 120) { args, engine, reply in
            Recipes.todo(args, engine, reply)
        },
        Command(name: "recipe", help: "The tasks Umbra learned from agents (see do). list shows them, with whether each is still learning or trusted (a clean replay through do); show NAME its steps; forget NAME removes it (and its monitor); pause NAME and resume NAME keep do from replaying it. check NAME replays it in its own tab and says whether the final page changed; monitor NAME --every MINUTES runs check from a launch agent. A recipe with variables needs them all with --vars: a recorded value is never filled in. Every step is checked afterwards (the page it reaches, the field's value, the element's state, or the confirmation it showed when learned), and a step that may have changed something and wasn't confirmed holds the recipe until someone checks the site and runs do with --resolved done or --resolved again: nothing repeats it on its own, even after Umbra stops or is killed mid-step. learning off stops Umbra watching agents (on starts it again; UMBRA_LEARN=off does the same for one process).",
                params: [Param(name: "action", kind: .string, help: "list, show, forget, pause, resume, check, monitor or learning", required: true, positional: true),
                         Param(name: "name", kind: .string, help: "The recipe's name, or for learning: on or off", positional: true),
                         Param(name: "vars", kind: .string, help: "check, monitor: JSON object of the recipe's variables"),
                         Param(name: "base", kind: .string, help: "check: the site's origin, when it isn't the learned one"),
                         Param(name: "every", kind: .number, help: "monitor: minutes between checks, 5–1440 (default 60); 0 stops")],
                usesTab: false, timeout: 120) { args, engine, reply in
            let name = args.string("name") ?? ""
            switch args.string("action") ?? "" {
            case "learning":
                guard ["on", "off"].contains(name) else {
                    return reply(.success(["learning": Recipes.learning, "text": "learning is \(Recipes.learning ? "on" : "off")"]))
                }
                var store = Recipes.store()
                store["off"] = name == "off" ? true : nil
                Recipes.write(store, to: learnFile)
                if name == "off" { Recipes.traces = [:]; Recipes.asked = [:]; Recipes.spoiled = [] }
                reply(.success(["learning": name == "on", "text": "learning is \(name)"]))
            case "pause", "resume":
                guard var recipe = Recipes.all()[name] else { return reply(.failure(UmbraError(64, "no recipe named \(name)"))) }
                recipe["paused"] = args.string("action") == "pause" ? true : nil
                Recipes.save(name, recipe)
                reply(.success(["paused": recipe["paused"] != nil, "text": "\(name) is \(recipe["paused"] != nil ? "paused: do won't replay it" : "active")"]))
            case "check":  // a monitor's run: replay in its own tab, then compare where it ends with last time
                if Recipes.all()[name]?["paused"] as? Bool == true { return reply(.success(["paused": true, "text": "\(name) is paused"])) }
                Recipes.replay(name, args, engine, own: "check-" + name) { result in
                    let own = args.string("tab") == nil
                    guard case .success(var done) = result else {
                        if own, case .failure(let error) = result, error.details["handback"] == nil, error.details["uncertain"] == nil,
                           let t = error.details["tab"] as? String, t != "check-" + name { Recipes.close(t, engine) }
                        return reply(result)
                    }
                    var look: [String: Any] = ["interactive": true, "_parent": args.string("request") ?? "", "_parentOperation": args.operation ?? "", "_recipe": name]
                    look["tab"] = done["tab"]
                    engine.runtime.run(command: "snapshot", args: look) { page in
                        let text = ((try? page.get())?["text"] as? String) ?? ""
                        let seen = Recipes.digest(text)
                        if own, let tab = done["tab"] as? String, tab != "check-" + name { Recipes.close(tab, engine) }
                        guard var recipe = Recipes.all()[name] else { return reply(.success(done)) }
                        let changed = (recipe["seen"] as? String).map { $0 != seen } ?? false
                        recipe["seen"] = seen
                        if changed { recipe["changedAt"] = Date().timeIntervalSince1970 }
                        Recipes.save(name, recipe)
                        done["changed"] = changed
                        done["text"] = "\(done["text"] ?? "")" + (changed ? " · changed since last check" : " · same as last check")
                        reply(.success(done))
                    }
                }
            case "monitor":
                guard let recipe = Recipes.all()[name] else { return reply(.failure(UmbraError(64, "no recipe named \(name)"))) }
                let every = args.number("every") ?? 60
                guard every == 0 || (every >= 5 && every <= 1440) else { return reply(.failure(UmbraError(64, "--every takes 5 to 1440 minutes, or 0 to stop"))) }
                let given = (try? Recipes.vars(args).get()) ?? [:]
                let missing = (recipe["vars"] as? [String] ?? []).filter { given[$0] == nil }
                guard every == 0 || missing.isEmpty else { return reply(.failure(UmbraError(64, "\(name) needs --vars with \(missing.joined(separator: ", ")) to be checked on a schedule"))) }
                let label = Recipes.monitorLabel(name)
                setAgent(label, every > 0 ? ["recipe", "check", name] + (args.string("vars").map { ["--vars", $0] } ?? []) : nil, ["StartInterval": Int(every * 60)]) { error in
                    if let error { return reply(.failure(error)) }
                    var saved = Recipes.all()[name] ?? recipe
                    saved["monitor"] = every > 0 ? every : nil
                    Recipes.save(name, saved)
                    reply(.success(["monitor": name, "every": every, "label": label, "text": every > 0 ? "checking \(name) every \(Int(every)) minutes" : "stopped checking \(name)"]))
                }
            case "list":
                for name in Recipes.all().keys { Recipes.settle(name) }
                let rows = Recipes.all().values.sorted { ($0["name"] as? String ?? "") < ($1["name"] as? String ?? "") }.map { r -> [String: Any] in
                    let state = r["paused"] as? Bool == true ? "paused" : r["uncertain"] != nil ? "held" : (r["clean"] as? Int ?? 0) >= 1 ? "trusted" : "learning"
                    return ["name": r["name"] ?? "", "intent": r["intent"] ?? "", "steps": (r["steps"] as? [Any])?.count ?? 0, "runs": r["runs"] ?? 0,
                            "clean": r["clean"] ?? 0, "state": state, "vars": r["vars"] ?? []]
                }
                reply(.success(["recipes": rows, "learning": Recipes.learning,
                                "text": rows.isEmpty ? "nothing learned yet" : rows.map { "\($0["name"]!) · \($0["intent"]!) · \($0["steps"]!) steps · \($0["state"]!)" }.joined(separator: "\n")]))
            case "show":
                Recipes.settle(name)
                guard let recipe = Recipes.all()[name] else { return reply(.failure(UmbraError(64, "no recipe named \(name)"))) }
                let steps = (recipe["steps"] as? [[String: Any]] ?? []).enumerated().map { i, s in
                    let elsewhere = (s["origin"] as? String).flatMap { $0 == recipe["origin"] as? String ? nil : $0 } ?? ""
                    let what = (s["path"] as? String).map { elsewhere + $0 } ?? (s["focused"] as? Bool == true ? "(focused \(s["role"] ?? "field") \"\((s["names"] as? [String])?.first ?? "")\")"
                        : s["command"] as? String == "signin" ? "(sign in)" : "\(s["role"] ?? "") \"\((s["names"] as? [String])?.joined(separator: "\" or \"") ?? "")\"")
                    let value = (s["value"] as? String) ?? (s["text"] as? String) ?? (s["values"] as? [String])?.joined(separator: ", ") ?? (s["keys"] as? [String])?.joined(separator: " ")
                    return "\(i + 1). \(s["command"] ?? "") " + what + (value.map { " = \($0)" } ?? "") + ((s["scope"] as? String).map { " · in the row naming \($0)" } ?? "")
                        + (s["expect"] != nil ? " · then its confirmation" : "") + (s["title"] != nil ? " · then its page title" : "")
                }
                var shown = recipe
                for key in ["inflight", "key", "seen"] { shown[key] = nil }
                reply(.success(shown.merging(["text": "\(name): \(recipe["intent"] ?? "")\n" + steps.joined(separator: "\n")]) { _, new in new }))
            case "forget":
                guard let recipe = Recipes.all()[name] else { return reply(.failure(UmbraError(64, "no recipe named \(name)"))) }
                guard !Recipes.running.values.contains(where: { $0.name == name }) else {
                    return reply(.failure(UmbraError(4, "wait for the active \(name) replay before forgetting it")))
                }
                Recipes.forget(name)
                // Its monitor goes with it: no launch agent keeps checking a recipe that is gone.
                let label = Recipes.monitorLabel(name)
                setAgent(label, nil) { error in
                    if let error, recipe["monitor"] != nil { return reply(.failure(error)) }
                    reply(.success(["forgot": name, "text": "forgot \(name)" + (recipe["monitor"] != nil ? " and stopped its monitor" : "")]))
                }
            default: reply(.failure(UmbraError(64, "recipe action must be list, show, forget, pause, resume, check, monitor or learning")))
            }
        },
    ]
}
