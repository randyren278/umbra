// Habits: a small local log of which pages this profile uses, and when (never page content), so Umbra
// can be ready before it is asked. Also the launch agents that keep the daemon running from login and
// warm the usual sites ahead of time.
import Foundation

private let usageFile = supportDir.appendingPathComponent(profileFile("usage", "jsonl"))
private let agentsDir = environment["UMBRA_AGENTS"].map { URL(fileURLWithPath: $0) }
    ?? FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/LaunchAgents")
let agentSuffix = profile.map { "." + $0.replacingOccurrences(of: "/", with: "_") } ?? ""

enum Habits {
    /// After a command succeeded: the page it opened (origin and path), with the time; or a sign-in page
    /// any other command landed on (back, reload…), marked with the command, as no page was opened.
    static func note(_ command: String, _ args: Args, _ result: [String: Any]) {
        let wall = result["signInWall"] as? Bool == true
        guard command == "open" || wall, args.string("_parent") == nil,
              let url = URL(string: result["url"] as? String ?? ""), let host = url.host, let scheme = url.scheme else { return }
        var entry: [String: Any] = ["t": Int(clock.now.timeIntervalSince1970),  // no query, fragment or content
                                    "site": "\(scheme)://\(host)" + (url.port.map { ":\($0)" } ?? ""),
                                    "path": url.path.isEmpty ? "/" : "/" + url.path.split(separator: "/").map { token($0) ? "*" : String($0) }.joined(separator: "/")]
        if wall { entry["wall"] = true }  // a sign-in stood in the agent's way
        if command != "open" { entry["by"] = command }
        guard var data = try? JSONSerialization.data(withJSONObject: entry, options: [.withoutEscapingSlashes]) else { return }
        data.append(10)
        if let size = (try? FileManager.default.attributesOfItem(atPath: usageFile.path)[.size] as? NSNumber)?.intValue, size > 1_048_576,
           let old = try? Data(contentsOf: usageFile) {  // keep the newer half
            try? old.suffix(size / 2).drop { $0 != 10 }.dropFirst().write(to: usageFile, options: .atomic)
            try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: usageFile.path)
        }
        if let handle = try? FileHandle(forWritingTo: usageFile) {
            handle.seekToEndOfFile(); handle.write(data); try? handle.close()
        } else {
            try? data.write(to: usageFile, options: .atomic)
            try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: usageFile.path)
        }
    }

    /// When the log last changed, so a page that shows it reads it again only then.
    static var changed: Date? { (try? FileManager.default.attributesOfItem(atPath: usageFile.path))?[.modificationDate] as? Date }

    /// The pages opened, for warming and the Habits page.
    static func entries() -> [[String: Any]] { log().filter { $0["by"] == nil } }

    private static func log() -> [[String: Any]] {
        ((try? String(contentsOf: usageFile, encoding: .utf8)) ?? "").split(separator: "\n").compactMap {
            (try? JSONSerialization.jsonObject(with: Data($0.utf8))) as? [String: Any]
        }
    }

    /// Every site agents opened, by host (no "www."): its address as last opened (an https site's is
    /// its host), how often, how often a sign-in page stood in the way and when last, and when last
    /// opened. Add Account suggests the ones that aren't accounts yet.
    static func sites() -> [(host: String, address: String, uses: Int, walls: Int, walled: Double, last: Double)] {
        var by: [String: (address: String, uses: Int, walls: Int, walled: Double, last: Double)] = [:]
        for e in log() {
            guard let site = e["site"] as? String, var host = URL(string: site)?.host?.lowercased(), let t = e["t"] as? Double else { continue }
            if host.hasPrefix("www.") { host.removeFirst(4) }
            var seen = by[host] ?? ("", 0, 0, 0, 0)
            seen.uses += 1
            if e["wall"] as? Bool == true { seen.walls += 1; seen.walled = max(seen.walled, t) }
            if t >= seen.last { seen.address = site.hasPrefix("https://") && !site.dropFirst(8).contains(":") ? host : site }
            seen.last = max(seen.last, t)
            by[host] = seen
        }
        return by.map { ($0.key, $0.value.address, $0.value.uses, $0.value.walls, $0.value.walled, $0.value.last) }
    }

    /// Sites used at least `least` times within an hour either side of `hour`, most used first.
    static func usual(at hour: Int, least: Int = 3) -> [(site: String, uses: Int)] {
        var counts: [String: Int] = [:]
        for e in entries() {
            guard let site = e["site"] as? String, let t = e["t"] as? Double else { continue }
            let h = Calendar.current.component(.hour, from: Date(timeIntervalSince1970: t))
            if min((h - hour + 24) % 24, (hour - h + 24) % 24) <= 1 { counts[site, default: 0] += 1 }
        }
        return counts.filter { $0.value >= least }.sorted { $0.value > $1.value }.map { ($0.key, $0.value) }
    }

    /// A path segment that looks like a one-time token or key (16+ characters mixing letters and
    /// digits or all hex, or any 32+): never logged.
    static func token(_ segment: Substring) -> Bool {
        let s = String(segment)
        guard s.count >= 16 else { return false }
        let digits = s.contains(where: \.isNumber), letters = s.contains(where: \.isLetter)
        return (digits && letters) || s.allSatisfy(\.isHexDigit) || s.count >= 32
    }

    /// Paths a warm-up must never open: a GET that signs out, deletes, unsubscribes, or confirms,
    /// verifies or accepts something (magic links, invitations, sign-in callbacks), or held a token.
    static func unsafe(_ path: String) -> Bool {
        path.contains("*") || path.lowercased().firstMatch(of: #/(log|sign)[-_]?(out|off)|logoff|delete|remove|destroy|revoke|unsubscribe|cancel|disconnect|reset|verif|confirm|approv|magic|token|activat|invit|accept|callback|oauth|authoriz|redeem|claim/#) != nil
    }

    /// The site's plain page used most often (never one that looks like it changes something).
    static func page(_ site: String) -> String {
        let paths = entries().filter { $0["site"] as? String == site }.compactMap { $0["path"] as? String }.filter { !unsafe($0) }
        return Dictionary(grouping: paths, by: { $0 }).max { $0.value.count < $1.value.count }?.key ?? "/"
    }
}

/// Writes and loads a launch agent, or with `program` nil removes it. launchctl runs off the main
/// thread (waiting for a job to let go can take seconds); `done` is called on the main thread.
func setAgent(_ label: String, _ program: [String]?, _ schedule: [String: Any] = [:], done: @escaping (UmbraError?) -> Void) {
    var path = Bundle.main.executableURL?.path ?? CommandLine.arguments[0]
    if let resolved = realpath(path, nil) { path = String(cString: resolved); free(resolved) }
    let log = supportDir.appendingPathComponent(profileFile(label.split(separator: ".").dropFirst(3).first.map(String.init) ?? "agent", "log")).path
    DispatchQueue.global(qos: .userInitiated).async {
        let error = loadAgent(label, program, schedule, path: path, log: log)
        DispatchQueue.main.async { done(error) }
    }
}

private func loadAgent(_ label: String, _ program: [String]?, _ schedule: [String: Any], path: String, log: String) -> UmbraError? {
    let file = agentsDir.appendingPathComponent(label + ".plist"), job = "gui/\(getuid())/\(label)"
    launchctl("bootout", job)
    for _ in 0..<50 where launchctl("print", job) { pause(0.1) }
    guard let program else { try? FileManager.default.removeItem(at: file); return nil }
    var agent: [String: Any] = ["Label": label, "ProgramArguments": [path] + program, "StandardOutPath": log, "StandardErrorPath": log]
    agent["EnvironmentVariables"] = profile.map { ["UMBRA_PROFILE": $0] }
    agent.merge(schedule) { _, new in new }
    do {
        try FileManager.default.createDirectory(at: agentsDir, withIntermediateDirectories: true)
        try PropertyListSerialization.data(fromPropertyList: agent, format: .xml, options: 0).write(to: file, options: .atomic)
    } catch { return UmbraError(1, "could not write \(file.path): \(error.localizedDescription)") }
    guard launchctl("bootstrap", "gui/\(getuid())", file.path) else {
        try? FileManager.default.removeItem(at: file)
        return UmbraError(1, "launchctl could not load \(file.path) (a launch agent needs a logged-in session)")
    }
    return nil
}

func habitCommands() -> [Command] {
    [
        Command(name: "at-login", help: "Keep this profile's daemon running from login, so the first command after a while answers in milliseconds instead of starting a browser. on installs a launch agent that runs umbra status at login and every 5 minutes; off removes it. Idle tabs still close after 15 minutes.",
                params: [Param(name: "state", kind: .string, help: "on or off", required: true, positional: true)],
                usesTab: false) { args, _, reply in
            let on = args.string("state") == "on", label = "com.randyren.umbra.at-login" + agentSuffix
            guard on || args.string("state") == "off" else { return reply(.failure(UmbraError(64, "at-login takes on or off"))) }
            setAgent(label, on ? ["status"] : nil, ["RunAtLoad": true, "StartInterval": 300]) { error in
                if let error { return reply(.failure(error)) }
                reply(.success(["atLogin": on, "label": label, "text": on ? "the daemon now runs from login" : "the daemon starts on demand again"]))
            }
        },
        Command(name: "habits", help: "What this profile uses and when, from a local log of the pages it opens (origin and path; never queries or content). --warm opens each site usually used around this hour at its most used page, in windowless tabs, so pages, connections and sign-ins are ready; --schedule on runs that at 55 past every hour; --forget clears the log.",
                params: [Param(name: "warm", kind: .boolean, help: "Open the sites usually used around now"),
                         Param(name: "schedule", kind: .string, help: "on or off: warm at 55 past every hour"),
                         Param(name: "forget", kind: .boolean, help: "Delete the log")],
                usesTab: false, timeout: 60) { args, engine, reply in
            if args.bool("forget") {
                try? FileManager.default.removeItem(at: usageFile)
                return reply(.success(["text": "forgot this profile's habits"]))
            }
            if let state = args.string("schedule") {
                guard ["on", "off"].contains(state) else { return reply(.failure(UmbraError(64, "--schedule takes on or off"))) }
                return setAgent("com.randyren.umbra.habits" + agentSuffix, state == "on" ? ["habits", "--warm"] : nil, ["StartCalendarInterval": ["Minute": 55]]) { error in
                    if let error { return reply(.failure(error)) }
                    reply(.success(["schedule": state, "text": state == "on" ? "warming the usual sites at 55 past every hour" : "no longer warming"]))
                }
            }
            let now = Calendar.current.component(.hour, from: clock.now)
            let next = Calendar.current.component(.hour, from: clock.now.addingTimeInterval(300))
            let usual = Habits.usual(at: next)
            guard args.bool("warm") else {
                let sites = usual.prefix(5).map { "\($0.site) (\($0.uses))" }.joined(separator: ", ")
                return reply(.success(["hour": now, "sites": usual.map { ["site": $0.site, "uses": $0.uses] },
                                       "text": "around \(next):00: " + (sites.isEmpty ? "nothing yet" : sites)]))
            }
            let picks = Array(usual.prefix(2))
            guard !picks.isEmpty else { return reply(.success(["warmed": [String](), "text": "nothing is usually used around now"])) }
            var warmed: [String] = []
            func go(_ i: Int) {
                guard i < picks.count else { return reply(.success(["warmed": warmed, "text": "warmed " + warmed.joined(separator: ", ")])) }
                engine.runtime.run(command: "open", args: ["url": picks[i].site + Habits.page(picks[i].site), "tab": "warm-" + (URL(string: picks[i].site)?.host ?? "site"), "nonvisual": true,
                                                          "_parent": args.string("request") ?? "", "_parentOperation": args.operation ?? ""]) { result in
                    if case .success = result { warmed.append(picks[i].site + Habits.page(picks[i].site)) }
                    go(i + 1)
                }
            }
            go(0)
        },
    ]
}
