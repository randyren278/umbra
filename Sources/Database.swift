// The web as a local database: `sync` stores a learned route's rows in SQLite, fetched with the
// browser's session; `query` reads them with SQL, `changes` says what moved between syncs and
// `tables` lists what there is to query. Rows are kept per (site, route, params, key), so one
// course's answer never removes another course's rows.
import CryptoKit
import Foundation
import SQLite3

let databaseFile = supportDir.appendingPathComponent(profileFile("records", "sqlite"))

private let transient = unsafeBitCast(-1, to: sqlite3_destructor_type.self)
private let iso8601: ISO8601DateFormatter = {
    let format = ISO8601DateFormatter()
    format.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
    return format
}()

private let schema = """
    create table if not exists records (site text not null, route text not null, params text not null, key text not null,
        row text not null, hash text not null, first_seen text not null, updated text not null, removed text,
        primary key (site, route, params, key)) without rowid;
    create table if not exists changes (time text not null, site text not null, route text not null, params text not null,
        key text not null, kind text not null, row text not null);
    create index if not exists changes_time on changes (time);
    create table if not exists synced (view text primary key, site text not null, route text not null, time text not null);
    create table if not exists meta (name text primary key, value text not null);
    insert or ignore into meta values ('id', lower(hex(randomblob(16))));
    """

private final class Database {
    let db: OpaquePointer

    /// WAL and a busy timeout let the trigger launch agent write while the daemon does.
    init(readOnly: Bool = false) throws {
        let path = databaseFile.path
        if !FileManager.default.fileExists(atPath: path) {
            // -wal and -shm take the database's mode, so it must be 0600 before the first write.
            FileManager.default.createFile(atPath: path, contents: nil, attributes: [.posixPermissions: 0o600])
            if readOnly { _ = try Database() }
        }
        var handle: OpaquePointer?
        let status = sqlite3_open_v2(path, &handle, readOnly ? SQLITE_OPEN_READONLY : SQLITE_OPEN_READWRITE | SQLITE_OPEN_CREATE, nil)
        guard status == SQLITE_OK, let handle else {
            sqlite3_close_v2(handle)
            throw UmbraError(1, "could not open \(path): \(String(cString: sqlite3_errstr(status)))")
        }
        db = handle
        sqlite3_busy_timeout(db, 5000)
        if !readOnly { try exec("pragma journal_mode = wal;" + schema) }
    }

    deinit { sqlite3_close_v2(db) }

    var message: String { String(cString: sqlite3_errmsg(db)) }

    func exec(_ sql: String) throws {
        guard sqlite3_exec(db, sql, nil, nil, nil) == SQLITE_OK else { throw UmbraError(1, "\(databaseFile.lastPathComponent): \(message)") }
    }

    func prepare(_ sql: String, _ binds: [Any] = []) throws -> OpaquePointer {
        var statement: OpaquePointer?
        guard sqlite3_prepare_v2(db, sql, -1, &statement, nil) == SQLITE_OK, let statement else {
            throw UmbraError(1, "\(databaseFile.lastPathComponent): \(message)")
        }
        for (index, value) in binds.enumerated() {
            let at = Int32(index + 1)
            switch value {
            case let number as Int: sqlite3_bind_int64(statement, at, Int64(number))
            case let text as String: sqlite3_bind_text(statement, at, text, -1, transient)
            default: sqlite3_bind_null(statement, at)
            }
        }
        return statement
    }

    /// Runs a statement; its rows as arrays of SQLite's own types.
    @discardableResult
    func rows(_ sql: String, _ binds: [Any] = []) throws -> [[Any]] {
        let statement = try prepare(sql, binds)
        defer { sqlite3_finalize(statement) }
        var found: [[Any]] = []
        while true {
            let status = sqlite3_step(statement)
            if status == SQLITE_DONE { return found }
            guard status == SQLITE_ROW else { throw UmbraError(1, "\(databaseFile.lastPathComponent): \(message)") }
            found.append(values(statement))
        }
    }
}

private func values(_ statement: OpaquePointer) -> [Any] {
    (0..<sqlite3_column_count(statement)).map { column -> Any in
        switch sqlite3_column_type(statement, column) {
        case SQLITE_INTEGER: return Int(sqlite3_column_int64(statement, column))
        case SQLITE_FLOAT: return sqlite3_column_double(statement, column)
        case SQLITE_NULL: return NSNull()
        case SQLITE_BLOB:
            let count = Int(sqlite3_column_bytes(statement, column))
            return (sqlite3_column_blob(statement, column).map { Data(bytes: $0, count: count) } ?? Data()).base64EncodedString()
        default: return String(cString: sqlite3_column_text(statement, column))
        }
    }
}

private func quoted(_ name: String) -> String { "\"" + name.replacingOccurrences(of: "\"", with: "\"\"") + "\"" }
private func literal(_ text: String) -> String { "'" + text.replacingOccurrences(of: "'", with: "''") + "'" }
private func jsonText(_ value: Any) -> String { String(decoding: canonical(value), as: UTF8.self) }
private func parsed(_ text: Any) -> Any { (text as? String).flatMap { try? JSONSerialization.jsonObject(with: Data($0.utf8), options: .fragmentsAllowed) } ?? NSNull() }

/// SQLite keeps names that start with sqlite_ for itself; a site name never starts with _.
func viewName(_ site: String, _ route: String) -> String {
    let name = site.replacingOccurrences(of: "-", with: "_") + "_" + route
    return name.lowercased().hasPrefix("sqlite_") ? "_" + name : name
}

/// Params as stored: an integer is a number whether it came from --params "123" or a query's 123,
/// so both name the same fan-out and a view's param column joins with an integer id.
private func normalized(_ params: [String: Any]) -> [String: Any] {
    params.compactMapValues { value -> Any? in
        switch value {
        case is NSNull: return nil
        case let number as NSNumber where CFGetTypeID(number) != CFBooleanGetTypeID():
            return number.doubleValue.rounded() == number.doubleValue && abs(number.doubleValue) < 1e15 ? Int(number.int64Value) : number
        case let text as String:
            return text.range(of: "^-?(0|[1-9][0-9]{0,14})\\z", options: .regularExpression) != nil ? Int(text)! : text
        default: return value
        }
    }
}

/// The route's view: _key, _updated, a column per param and per field, present rows only. Replaced
/// only when its columns change, since a schema change makes every reader prepare again.
private func refreshView(_ db: Database, _ site: String, _ route: String, _ shape: RecordShape) throws {
    let view = viewName(site, route)
    let params = try db.rows("select distinct j.key from records r, json_each(r.params) j where r.site = ? and r.route = ? order by 1", [site, route]).compactMap { $0[0] as? String }
    let seen = try db.rows("select distinct j.key from records r, json_each(r.row) j where r.site = ? and r.route = ? and r.removed is null and j.type is not null limit 256", [site, route]).compactMap { $0[0] as? String }
    var taken: Set = ["_key", "_updated"], columns = ["key as _key", "updated as _updated"]
    for name in params where !name.contains("\"") && taken.insert(name.lowercased()).inserted {
        columns.append("json_extract(params, \(literal("$.\"\(name)\""))) as \(quoted(name))")
    }
    for name in Set(seen).union(shape.fields.keys).sorted().prefix(200) where !name.contains("\"") && taken.insert(name.lowercased()).inserted {
        columns.append("json_extract(row, \(literal("$.\"\(name)\""))) as \(quoted(name))")
    }
    let create = "CREATE VIEW \(quoted(view)) as select \(columns.joined(separator: ", ")) from records where site = \(literal(site)) and route = \(literal(route)) and removed is null"
    guard try db.rows("select sql from sqlite_master where type = 'view' and name = ?", [view]).first?[0] as? String != create else { return }
    try db.exec("drop view if exists \(quoted(view)); " + create)
}

/// What the reads of one (site, route, params) learned about its list, kept in `meta`.
private struct ListState: Codable {
    var reach: Int?               // the most pages read so far; nil once the whole list was read
    var paged = false             // it had more than one page, and no whole read since fit one and missed nothing
    var read: String?             // when the last read of the whole list ended
    var missed: Set<String> = []  // stored rows that read didn't see
}

/// Stores one answer's rows for (site, route, params), read since `began`: new rows are added,
/// different ones changed, rows no longer answered removed; each is logged in `changes`. A new row on a
/// page deeper than any read before is logged as found: it may always have been there. `pages` counts
/// the rows of each page a sync read; nil is a trigger, which reads one page. `paged` is what this
/// answer itself said: an error or a failed read says nothing about pages.
/// Only a `complete` read, begun after the last one ended, removes rows, and never one stored since it
/// began: at once from a list always seen on one page, else (a sync only) when the last one missed it too.
/// Daemon-free, so the trigger launch agent calls it too. Returns only what changed.
@discardableResult
func storeRecords(site: String, route: String, params: [String: Any], rows: [[String: Any]], shape: RecordShape,
                  began: Date, complete: Bool, paged: Bool, pages: [Int]? = nil) throws -> [(kind: String, key: String, row: [String: Any])] {
    let db = try Database()
    let now = iso8601.string(from: clock.now), given = jsonText(normalized(params)), view = viewName(site, route)
    try db.exec("begin immediate")
    do {
        // site a-b's route c and site a's route b_c would share the view a_b_c.
        if let owner = try db.rows("select site, route from synced where view = ? collate nocase", [view]).first,
           owner[0] as? String != site || owner[1] as? String != route {
            throw UmbraError(64, "the view \(view) already holds \(owner[0])/\(owner[1])'s rows; learn \(site) under another name to sync \(route)")
        }
        var stored: [String: (hash: String, present: Bool, row: String, updated: String)] = [:]
        for found in try db.rows("select key, hash, removed is null, row, updated from records where site = ? and route = ? and params = ?", [site, route, given]) {
            stored[found[0] as! String] = (found[1] as! String, found[2] as! Int == 1, found[3] as! String, "\(found[4])")
        }
        var seen: Set<String> = [], changes: [(kind: String, key: String, row: [String: Any])] = []
        let name = "list " + jsonText([site, route, given]), start = iso8601.string(from: began)
        let saved = try db.rows("select value from meta where name = ?", [name]).first?[0] as? String
        // Rows stored without a state came from one page: a trigger's, or a sync's before states were kept.
        var list = try saved.map { try JSONDecoder().decode(ListState.self, from: Data($0.utf8)) } ?? ListState(reach: stored.isEmpty ? nil : 1)
        let known = list.reach.flatMap { pages?.prefix($0).reduce(0, +) } ?? rows.count
        for (index, (row, key)) in zip(rows, recordKeys(rows, shape)).enumerated() {
            guard seen.insert(key).inserted else { continue }
            let body = jsonText(row), hash = SHA256.hash(data: Data(body.utf8)).map { String(format: "%02x", $0) }.joined()
            let old = stored[key]
            if let old, old.present, old.hash == hash { continue }
            try db.rows("""
                insert into records values (?, ?, ?, ?, ?, ?, ?, ?, null) on conflict (site, route, params, key)
                do update set row = excluded.row, hash = excluded.hash, updated = excluded.updated, removed = null
                """, [site, route, given, key, body, hash, now, now])
            changes.append((old?.present == true ? "changed" : index < known ? "added" : "found", key, row))
        }
        let unseen = Set(stored.filter { $0.value.present && !seen.contains($0.key) && $0.value.updated < start }.keys)
        var gone: Set<String> = []
        if paged { list.paged = true }
        if complete, pages != nil || !list.paged, list.read.map({ $0 < start }) != false {
            // An old store's first answer without rows may be an error: it counts as one read of two.
            let twice = list.paged || !list.missed.isEmpty || (saved == nil && rows.isEmpty)
            gone = twice ? unseen.intersection(list.missed) : unseen
            (list.read, list.missed) = (now, unseen.subtracting(gone))
            if !paged, list.missed.isEmpty { list.paged = false }
        }
        let whole = complete && (paged || (!list.paged && list.missed.isEmpty))  // one bare answer of a paged list is not all of it
        list.reach = whole || (saved != nil && list.reach == nil) ? nil : max(list.reach ?? 1, pages?.count ?? 1)
        list.missed.subtract(seen)
        try db.rows("insert into meta values (?, ?) on conflict (name) do update set value = excluded.value", [name, String(decoding: JSONEncoder().encode(list), as: UTF8.self)])
        for (key, old) in stored.sorted(by: { $0.key < $1.key }) where gone.contains(key) {
            try db.rows("update records set removed = ?, updated = ? where site = ? and route = ? and params = ? and key = ?", [now, now, site, route, given, key])
            changes.append(("removed", key, parsed(old.row) as? [String: Any] ?? [:]))
        }
        for change in changes {
            try db.rows("insert into changes values (?, ?, ?, ?, ?, ?, ?)", [now, site, route, given, change.key, change.kind, jsonText(change.row)])
        }
        try db.rows("insert into synced values (?, ?, ?, ?) on conflict (view) do update set site = excluded.site, route = excluded.route, time = excluded.time",
                    [view, site, route, now])
        try refreshView(db, site, route, shape)
        try db.exec("commit")
        return changes
    } catch {
        try? db.exec("rollback")
        throw error
    }
}

/// The database's own id, made with it, and its newest change number. A trigger keeps both: a
/// number from another database (this one deleted and made again) says nothing about this one.
func changeCursor() throws -> (database: String, last: Int) {
    let db = try Database()
    let id = try db.rows("select value from meta where name = 'id'").first?[0] as? String ?? ""
    return (id, try db.rows("select coalesce(max(rowid), 0) from changes").first?[0] as? Int ?? 0)
}

/// Changes logged for (site, route, params) after the change numbered `after`, and the newest
/// number, without the rows a sync only found on a deeper page. A trigger keeps its own number, so a
/// `sync` between its checks never hides a change.
func changesAfter(_ after: Int, site: String, route: String, params: [String: Any]) throws -> (changes: [[String: Any]], last: Int) {
    let db = try Database()
    // The newest number first, and nothing past it: a sync committing between the two reads would
    // otherwise move the cursor past changes this read never returned.
    let last = try db.rows("select coalesce(max(rowid), 0) from changes").first?[0] as? Int ?? after
    let found = try db.rows("select rowid, kind, key, row from changes where site = ? and route = ? and params = ? and rowid > ? and rowid <= ? and kind != 'found' order by rowid",
                            [site, route, jsonText(normalized(params)), after, last])
    return (found.map { ["kind": $0[1], "key": $0[2], "row": parsed($0[3])] }, last)
}

/// The most a query answers, all cells together: past it the daemon's reply would not fit in memory.
private let answerCap = 16 << 20

private let readPragmas: Set = ["table_info", "table_xinfo", "table_list", "index_list", "index_info"]  // schema reads, whatever their argument

/// One read-only statement on its own read-only connection, with an authorizer that allows only
/// reading, so neither a CTE nor a pragma can write; stopped after `seconds`.
func selectRows(_ sql: String, limit: Int, seconds: Double) throws -> (columns: [String], rows: [[Any]], truncated: Bool) {
    let db = try Database(readOnly: true)
    sqlite3_set_authorizer(db.db, { _, action, name, _, _, _ in
        switch action {
        case SQLITE_SELECT, SQLITE_READ, SQLITE_FUNCTION, SQLITE_RECURSIVE: return SQLITE_OK
        case SQLITE_PRAGMA: return name.map({ readPragmas.contains(String(cString: $0).lowercased()) }) == true ? SQLITE_OK : SQLITE_DENY
        default: return SQLITE_DENY
        }
    }, nil)
    let until = UnsafeMutablePointer<Double>.allocate(capacity: 1)
    defer { sqlite3_progress_handler(db.db, 0, nil, nil); until.deallocate() }
    until.pointee = Date().timeIntervalSince1970 + seconds
    sqlite3_limit(db.db, SQLITE_LIMIT_LENGTH, Int32(answerCap))
    let tooBig = UmbraError(64, "query answers at most 16 MB; select fewer rows or columns, or use substr()")
    sqlite3_progress_handler(db.db, 1000, { Date().timeIntervalSince1970 > $0!.assumingMemoryBound(to: Double.self).pointee ? 1 : 0 }, until)
    var statement: OpaquePointer?, tail: UnsafePointer<CChar>?
    let refused = { sqlite3_errcode(db.db) == SQLITE_TOOBIG ? tooBig : UmbraError(64, sqlite3_errcode(db.db) == SQLITE_AUTH ? "query only reads: \(db.message)" : db.message) }
    let chars = Array(sql.utf8CString)
    try chars.withUnsafeBufferPointer { buffer in
        guard sqlite3_prepare_v2(db.db, buffer.baseAddress, -1, &statement, &tail) == SQLITE_OK else { throw refused() }
        var rest: OpaquePointer?
        if let tail, sqlite3_prepare_v2(db.db, tail, -1, &rest, nil) != SQLITE_OK || rest != nil {
            sqlite3_finalize(rest)
            sqlite3_finalize(statement)
            throw UmbraError(64, "query takes one statement")
        }
    }
    guard let statement else { throw UmbraError(64, "query needs a SELECT statement") }
    defer { sqlite3_finalize(statement) }
    guard sqlite3_stmt_readonly(statement) != 0 else { throw UmbraError(64, "query only reads") }
    let columns = (0..<sqlite3_column_count(statement)).map { String(cString: sqlite3_column_name(statement, $0)) }
    var rows: [[Any]] = [], bytes = 0
    while true {
        let status = sqlite3_step(statement)
        if status == SQLITE_DONE { return (columns, rows, false) }
        if status == SQLITE_INTERRUPT { throw UmbraError(2, "query took longer than \(Int(seconds)) s") }
        guard status == SQLITE_ROW else { throw refused() }
        if rows.count == limit { return (columns, rows, true) }
        bytes += (0..<Int32(columns.count)).reduce(0) { total, column in
            // column_bytes turns a number into text, so only text and blobs are measured.
            let type = sqlite3_column_type(statement, column)
            return total + 8 + (type == SQLITE_TEXT || type == SQLITE_BLOB ? Int(sqlite3_column_bytes(statement, column)) : 0)
        }
        guard bytes <= answerCap else { throw tooBig }
        rows.append(values(statement))
    }
}

/// A --since value: an ISO time or date, or a duration back from now (90s, 30m, 1h, 2d, 1w).
private func since(_ value: String) -> Date? {
    let units: [Character: Double] = ["s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800]
    if let unit = value.last.flatMap({ units[$0] }), let count = Double(value.dropLast()), count >= 0 { return Date().addingTimeInterval(-count * unit) }
    for options: ISO8601DateFormatter.Options in [[.withInternetDateTime, .withFractionalSeconds], [.withInternetDateTime], [.withFullDate]] {
        let format = ISO8601DateFormatter()
        format.formatOptions = options
        if let date = format.date(from: value) { return date }
    }
    return nil
}

private func paramsObject(_ args: Args) -> Result<[String: Any], UmbraError> {
    if let object = args.values["params"] as? [String: Any] { return .success(object) }
    guard let text = args.string("params") else { return .success([:]) }
    guard let object = (try? JSONSerialization.jsonObject(with: Data(text.utf8))) as? [String: Any] else {
        return .failure(UmbraError(64, "--params must be a JSON object"))
    }
    return .success(object)
}

/// A value for one cell of the text table, escaped as PostgreSQL's text format does so tabs and
/// newlines never break its columns and NULL (\N) is never the empty text.
private func cell(_ value: Any) -> String {
    guard !(value is NSNull) else { return "\\N" }
    return (value as? String ?? jsonText(value)).replacingOccurrences(of: "\\", with: "\\\\")
        .replacingOccurrences(of: "\t", with: "\\t").replacingOccurrences(of: "\n", with: "\\n").replacingOccurrences(of: "\r", with: "\\r")
}

private func age(_ time: Any?) -> String {
    guard let text = time as? String, let date = iso8601.date(from: text) else { return "" }
    let minutes = Int(-date.timeIntervalSinceNow / 60)
    return minutes < 1 ? "just now" : minutes < 120 ? "\(minutes) min ago" : minutes < 2880 ? "\(minutes / 60) h ago" : "\(minutes / 1440) days ago"
}

/// The address a view's rows came from: the site is only the name given to learn, and a request names an address.
private func host(_ site: Any, _ route: Any, _ routes: Routes) -> String {
    guard let url = (routes[site as? String ?? ""]?[route as? String ?? ""]?.url).flatMap(URL.init(string:)) else { return "" }
    return (url.host ?? "") + (url.port.map { ":\($0)" } ?? "")
}

/// Where the views a query names came from and how fresh they are, so an answer can be trusted
/// without loading the pages again, or synced first when it is old.
private func provenance(_ sql: String) -> [String] {
    guard let db = try? Database(readOnly: true),
          let views = try? db.rows("select view, site, route, time from synced order by view") else { return [] }
    let lower = sql.lowercased(), routes = (try? readRoutes()) ?? [:]
    return views.filter { lower.range(of: "\\b\((($0[0] as? String) ?? "").lowercased())\\b", options: .regularExpression) != nil }
        .map { "\($0[0]): \(host($0[1], $0[2], routes)), synced \(age($0[3]))" }
}

func databaseCommands() -> [Command] {
    [
        Command(name: "sync", help: "Store a learned route's rows (see `routes`) in Umbra's local database, fetched with the browser's signed-in session, so `query` answers from them without a tab. Without ROUTE, syncs every route of SITE that needs no params (the others are listed as skipped). --params gives path params and query values as for `call`; --each runs a read-only SQL query and syncs ROUTE once per result row with its columns as params (at most 200), e.g. --each \"select id as course_id from canvas_courses\". Each route becomes a view SITE_ROUTE (- becomes _). Reads every page of a paged list; a route it could not read to the end is incomplete, and keeps the rows it did not see. A row gone from a list of several pages is removed once two syncs in a row miss it. Replies added/changed/removed/unchanged per route; `changes` lists them. Exits 3 when signed out (rows already stored are kept).",
                params: [Param(name: "site", kind: .string, help: "Site name given to learn", required: true, positional: true),
                         Param(name: "route", kind: .string, help: "Route name from routes (default: every route that needs no params)", positional: true),
                         Param(name: "params", kind: .string, help: "JSON object of path parameters and query values"),
                         Param(name: "each", kind: .string, help: "Read-only SQL whose rows' columns are the params of one call each")],
                usesTab: false, timeout: 300) { args, engine, reply in
            let site = args.string("site") ?? ""
            let routes: [String: Route]
            do { routes = try readRoutes()[site] ?? [:] } catch { return reply(.failure(error as! UmbraError)) }
            guard !routes.isEmpty else { return reply(.failure(UmbraError(64, "no routes learned for \(site); use the site in a tab, then `umbra learn \(site)`"))) }
            let given: [String: Any]
            switch paramsObject(args) { case .failure(let error): return reply(.failure(error)); case .success(let object): given = object }
            var calls: [(route: String, params: [String: Any])] = [], skipped: [[String: Any]] = []
            if let name = args.string("route") {
                guard routes[name] != nil else { return reply(.failure(UmbraError(64, "no route \(name) for \(site); `routes \(site)` lists what was learned"))) }
                if let each = args.string("each") {
                    do {
                        let found = try selectRows(each, limit: 200, seconds: 10)
                        guard !found.truncated else { return reply(.failure(UmbraError(64, "--each gave more than 200 rows; narrow the query"))) }
                        calls = found.rows.map { row in (name, given.merging(zip(found.columns, row).map { ($0, $1) }) { $1 }) }
                    } catch { return reply(.failure(error as! UmbraError)) }
                } else {
                    calls = [(name, given)]
                }
            } else {
                guard args.string("each") == nil else { return reply(.failure(UmbraError(64, "--each needs a ROUTE"))) }
                for (name, route) in routes.sorted(by: { $0.key < $1.key }) {
                    let missing = route.examples.keys.sorted().filter { given[$0] == nil }
                    // Only the values this route takes: others would be sent to it and store its rows again under them.
                    let takes = Set(route.examples.keys).union(route.query.flatMap { [alias($0[0]), $0[0].removingPercentEncoding ?? $0[0]] })
                    if missing.isEmpty { calls.append((name, given.filter { takes.contains($0.key) })) } else { skipped.append(["route": name, "needs": missing]) }
                }
                guard !calls.isEmpty else { return reply(.failure(UmbraError(64, "every route of \(site) needs params: give --params, or a ROUTE with --each"))) }
            }
            var order: [String] = [], counts: [String: [String: Int]] = [:], errors: [[String: Any]] = []
            var gaps: [String: (reason: String, calls: Int)] = [:]
            func summary() -> [String: Any] {
                let synced = order.map { name -> [String: Any] in
                    ["route": name, "view": viewName(site, name)].merging(counts[name]!.mapValues { $0 as Any }) { $1 }
                        .merging(gaps[name].map { ["incomplete": $0.reason] } ?? [:]) { $1 }  // lint:allow silent-default a whole list has no reason
                }
                var lines = synced.map { "\($0["view"]!): \($0["added"]!) added, \($0["changed"]!) changed, \($0["removed"]!) removed, \($0["unchanged"]!) unchanged"
                    + (($0["calls"] as! Int) > 1 ? " (\($0["calls"]!) calls)" : "") }
                lines += order.compactMap { name in
                    gaps[name].map { "incomplete \(viewName(site, name)): \($0.reason)" + ($0.calls > 1 ? " (and \($0.calls - 1) more calls)" : "") + "; rows not seen were kept" }
                }
                lines += skipped.map { "skipped \($0["route"]!): needs \(($0["needs"] as! [String]).joined(separator: ", "))" }
                lines += errors.map { "failed \($0["route"]!) \(jsonText($0["params"]!)): \($0["message"]!)" }
                return ["site": site, "routes": synced, "skipped": skipped, "errors": errors, "text": lines.joined(separator: "\n")]
            }
            func store(_ name: String, _ params: [String: Any], _ list: RouteList, _ began: Date) throws -> [String: Int] {
                let changes = try storeRecords(site: site, route: name, params: params, rows: list.rows, shape: list.shape,
                                               began: began, complete: list.gap == nil, paged: list.paged, pages: list.pages)
                let added = changes.filter { ["added", "found"].contains($0.kind) }.count, changed = changes.filter { $0.kind == "changed" }.count
                return ["added": added, "changed": changed, "removed": changes.count - added - changed,
                        "unchanged": Set(recordKeys(list.rows, list.shape)).count - added - changed]
            }
            func step(_ index: Int) {
                guard args.operation.map(engine.runtime.isActive) ?? true else { return }
                guard index < calls.count else {
                    if !errors.isEmpty, errors.count == calls.count, let first = errors.first {
                        return reply(.failure(UmbraError(Int32(first["code"] as! Int), first["message"] as! String, details: summary())))
                    }
                    return reply(.success(summary()))
                }
                let (name, params) = calls[index]
                // The route as saved now: an earlier call may have found its rows somewhere new.
                let route = (try? readRoutes())?[site]?[name] ?? routes[name]!
                let began = clock.now
                routeList(site, name, route, params, args, engine) { result in
                    do {
                        let list = try result.get(), found = try store(name, params, list, began)
                        if counts[name] == nil { order.append(name) }
                        counts[name, default: ["added": 0, "changed": 0, "removed": 0, "unchanged": 0, "calls": 0]].merge(found.merging(["calls": 1]) { $1 }) { $0 + $1 }
                        if let gap = list.gap { gaps[name] = (gaps[name]?.reason ?? gap, (gaps[name]?.calls ?? 0) + 1) }  // lint:allow silent-default the first gap counts from none
                        if let error = list.signedOut { throw error }
                    } catch let error as UmbraError where error.code == 3 {
                        return reply(.failure(UmbraError(3, error.message + "; sync stopped, stored rows are kept", details: summary())))
                    } catch {
                        let error = error as? UmbraError ?? UmbraError(1, "\(error)")
                        errors.append(["route": name, "params": params, "code": Int(error.code), "message": error.message])
                    }
                    DispatchQueue.main.asyncAfter(deadline: .now() + (index + 1 < calls.count ? 0.2 : 0)) { step(index + 1) }  // human pace
                }
            }
            step(0)
        },
        Command(name: "query", help: "Read Umbra's local database (rows stored by `sync`) with one SQL SELECT; `tables` lists the views SITE_ROUTE and their columns. Each view has _key, _updated, a column per param and per JSON field; the raw tables are records (row JSON, removed time) and changes. JSON fields work with json_extract(). Read-only: writes, ATTACH, PRAGMA writes and several statements are refused (exit 64).",
                params: [Param(name: "sql", kind: .string, help: "One SELECT (or WITH … SELECT) statement", required: true, positional: true),
                         Param(name: "limit", kind: .number, help: "Most rows to return (default 200)")],
                usesTab: false) { args, _, reply in
            let sql = args.string("sql") ?? "", limit = max(1, min(10000, Int(args.number("limit") ?? 200)))
            let seconds = args.number("timeout") ?? 30
            DispatchQueue.global().async {
                let result = Result { try selectRows(sql, limit: limit, seconds: seconds) }
                let sources = provenance(sql)
                DispatchQueue.main.async {
                    switch result {
                    case .failure(let error): reply(.failure(error as? UmbraError ?? UmbraError(1, "\(error)")))
                    case .success(let found):
                        let lines = [found.columns.joined(separator: "\t")] + found.rows.map { $0.map(cell).joined(separator: "\t") }
                        reply(.success(["columns": found.columns, "count": found.rows.count, "truncated": found.truncated,
                                        "rows": found.rows.map { Dictionary(zip(found.columns, $0), uniquingKeysWith: { first, _ in first }) },
                                        "sources": sources,
                                        "text": lines.joined(separator: "\n") + (found.truncated ? "\n(first \(limit) rows; pass a larger --limit)" : "")
                                            + (sources.isEmpty ? "" : "\nfrom " + sources.joined(separator: "; "))]))
                    }
                }
            }
        },
        Command(name: "changes", help: "What `sync` found added, changed or removed in Umbra's local database, newest first: for every site, one SITE, or SITE/ROUTE. found is a row first seen because a sync read more pages than before. Each change carries the row (the removed row for removed).",
                params: [Param(name: "source", kind: .string, help: "SITE or SITE/ROUTE (default: all)", positional: true),
                         Param(name: "since", kind: .string, help: "An ISO time, or how far back: 30m, 1h, 2d (default 1d)"),
                         Param(name: "limit", kind: .number, help: "Most changes to return (default 200)")],
                usesTab: false) { args, _, reply in
            guard let from = since(args.string("since") ?? "1d") else { return reply(.failure(UmbraError(64, "--since takes an ISO time or a duration such as 30m, 1h, 2d"))) }
            let parts = (args.string("source") ?? "").split(separator: "/", maxSplits: 1).map(String.init)
            let limit = max(1, min(10000, Int(args.number("limit") ?? 200)))
            var sql = "select time, site, route, params, key, kind, row from changes where time >= ?", binds: [Any] = [iso8601.string(from: from)]
            if parts.count > 0 { sql += " and site = ?"; binds.append(parts[0]) }
            if parts.count > 1 { sql += " and route = ?"; binds.append(parts[1]) }
            let found: [[Any]]
            do { found = try Database(readOnly: true).rows(sql + " order by time desc, rowid desc limit ?", binds + [limit]) } catch { return reply(.failure(error as! UmbraError)) }
            let changes = found.map { row -> [String: Any] in
                ["time": row[0], "site": row[1], "route": row[2], "params": parsed(row[3]), "key": row[4], "kind": row[5], "row": parsed(row[6])]
            }
            let lines = found.map { row -> String in
                let params = (row[3] as? String).flatMap { $0 == "{}" ? nil : $0 + " " } ?? ""
                return "\(row[0])  \(row[5])  \(row[1])/\(row[2])  \(params)\(row[4])  \(row[6])"
            }
            reply(.success(["changes": changes, "count": changes.count,
                            "text": lines.isEmpty ? "no changes since \(iso8601.string(from: from))" : lines.joined(separator: "\n")]))
        },
        Command(name: "tables", help: "The views `query` can read in Umbra's local database, one per synced route (SITE_ROUTE): columns, row count and last sync time.",
                usesTab: false) { _, _, reply in
            do {
                let db = try Database(readOnly: true)
                let views = try db.rows("select s.view, s.site, s.route, s.time from synced s join sqlite_master m on m.type = 'view' and m.name = s.view order by s.view")
                let routes = (try? readRoutes()) ?? [:]
                let tables = try views.map { view -> [String: Any] in
                    let name = view[0] as! String
                    let columns = try db.rows("pragma table_info(\(quoted(name)))").map { $0[1] }
                    let count = try db.rows("select count(*) from \(quoted(name))").first?[0] ?? 0
                    return ["view": name, "site": view[1], "route": view[2], "host": host(view[1], view[2], routes), "synced": view[3], "rows": count, "columns": columns]
                }
                let lines = tables.map { "\($0["view"]!)  \($0["host"]!)  \($0["rows"]!) rows  synced \(age($0["synced"]))\n  \(($0["columns"] as! [Any]).map { "\($0)" }.joined(separator: ", "))" }
                    + (tables.isEmpty ? [] : ["`query` reads these with SQL; `sync SITE` refreshes a site."])
                reply(.success(["tables": tables, "text": lines.isEmpty ? "nothing synced yet: `umbra sync SITE` after `umbra learn SITE`" : lines.joined(separator: "\n")]))
            } catch {
                reply(.failure(error as? UmbraError ?? UmbraError(1, "\(error)")))
            }
        },
    ]
}
