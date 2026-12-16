// Activity: every command agents sent this profile, kept on disk so the app's Activity page shows it
// across sessions. Only what ran, in which tab, for which agent and task, when and how it ended: never
// arguments (typed values, passwords, scripts, URLs) or page content. The newest 10,000, at most 30 days.
import Foundation

private let activityFile = supportDir.appendingPathComponent(profileFile("activity", "jsonl"))

/// Commands that are the window or the daemon looking after itself, not an agent at work.
let chores: Set<String> = ["sign-in", "keep-signed-in", "status", "tasks", "info", "capabilities"]

enum Activity {
    static let keep = 10_000, days: Double = 30
    /// When this daemon started: the Activity page draws a line between sessions.
    static let session = clock.now.timeIntervalSince1970
    private static var lines: Int?  // in the file; the records themselves stay on disk

    private static func read() -> [[String: Any]] {
        let since = clock.now.timeIntervalSince1970 - days * 86400
        return ((try? String(contentsOf: activityFile, encoding: .utf8)) ?? "").split(separator: "\n")
            .compactMap { try? JSONSerialization.jsonObject(with: Data($0.utf8)) as? [String: Any] }
            .filter { ($0["t"] as? Double ?? 0) > since }
    }

    /// The newest `limit` records, newest last.
    static func recent(_ limit: Int) -> [[String: Any]] { Array(read().suffix(limit)) }

    /// How many records are kept: counted once, then kept up to date (the app asks every 2 s).
    static var count: Int {
        if lines == nil { prune() }
        return lines ?? 0
    }

    /// After a command finished: its runtime record, reduced to what is safe to keep.
    static func note(_ record: [String: Any]) {
        guard let command = record["command"] as? String, !chores.contains(command) else { return }
        var entry: [String: Any] = ["t": record["accepted"] as? Double ?? clock.now.timeIntervalSince1970, "command": command,
                                    "ms": ((record["elapsedMs"] as? Double ?? 0) * 10).rounded() / 10, "session": session]
        for key in ["tab", "agent", "task"] {
            if let value = record[key] as? String, !value.isEmpty { entry[key] = String(value.prefix(200)) }
        }
        if let code = record["errorCode"] { entry["exit"] = code }
        if record["state"] as? String == "interrupted" { entry["interrupted"] = true }
        var count = lines ?? prune()  // once a session: drop what is older than 30 days
        guard var line = try? JSONSerialization.data(withJSONObject: entry, options: [.sortedKeys]) else { return }
        line.append(10)
        if let handle = try? FileHandle(forWritingTo: activityFile) {
            handle.seekToEndOfFile(); handle.write(line); try? handle.close()
        } else {
            try? line.write(to: activityFile, options: .atomic)
            try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: activityFile.path)
        }
        count += 1
        lines = count
        if count > keep { prune(to: keep - 1000) }  // never more than `keep`; trimmed in batches, not on every command
    }

    @discardableResult
    private static func prune(to limit: Int = keep) -> Int {
        let raw = ((try? Data(contentsOf: activityFile)) ?? Data()).reduce(0) { $1 == 10 ? $0 + 1 : $0 }
        let kept = read().suffix(limit)
        lines = kept.count
        guard kept.count != raw else { return kept.count }
        var data = Data()
        for entry in kept {
            guard let line = try? JSONSerialization.data(withJSONObject: entry, options: [.sortedKeys]) else { continue }
            data.append(line); data.append(10)
        }
        try? data.write(to: activityFile, options: .atomic)
        try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: activityFile.path)
        return kept.count
    }
}
