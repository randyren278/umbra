// Records: the rows inside a learned route's JSON. A route usually answers a list of objects, bare
// or under a wrapper such as data or items. Its shape says where that list is, which field tells
// rows apart and each field's JSON type, so `call --records`, `sync` and `query` work on rows.
import CryptoKit
import Foundation

struct RecordShape: Codable, Equatable {
    var path: [String]              // keys from the answer's root to its rows; [] is the root
    var key: String?                // the field that tells rows apart; nil keys a row by its content
    var fields: [String: String]    // field → string, number, boolean, object, array or mixed
    var list: Bool? = nil           // false: the rows are one object; nil (saved before this was kept): a list
}

private let wrappers: Set = ["data", "items", "results", "records", "entries", "nodes", "list", "rows", "objects", "values", "content", "elements"]
private let keyNames = ["id", "uuid", "guid", "_id", "key"]

private func objects(_ value: Any) -> [[String: Any]]? {
    guard let list = value as? [Any], !list.isEmpty else { return nil }
    let rows = list.compactMap { $0 as? [String: Any] }
    return rows.count == list.count ? rows : nil
}

private func scalar(_ value: Any?) -> String? {
    switch value {
    case let number as NSNumber where CFGetTypeID(number) != CFBooleanGetTypeID(): return number.stringValue
    case let text as String where !text.isEmpty: return text
    default: return nil
    }
}

func jsonType(_ value: Any) -> String {
    switch value {
    case let number as NSNumber: return CFGetTypeID(number) == CFBooleanGetTypeID() ? "boolean" : "number"
    case is String: return "string"
    case is [Any]: return "array"
    case is [String: Any]: return "object"
    default: return "null"
    }
}

/// The rows of an answer: a root list of objects; else one object that carries an id is one row;
/// else the list one or two keys down, a wrapper name first, then the shorter path, then the longer list.
/// The key is an id field, else a *_id field named for the route's own rows (course_id in courses):
/// another one (user_id in scores) is unique only in this sample.
func inferShape(_ json: Any, route: String) -> RecordShape? {
    var found: (path: [String], rows: [[String: Any]])?, one = false
    if let rows = objects(json) {
        found = ([], rows)
    } else if let object = json as? [String: Any] {
        if keyNames.contains(where: { scalar(object[$0]) != nil }) {
            (found, one) = (([], [object]), true)
        } else {
            var candidates: [([String], [[String: Any]], String)] = []  // path, rows, the path's last key
            for (name, value) in object {
                if let rows = objects(value) { candidates.append(([name], rows, name)) }
                else if let inner = value as? [String: Any] {
                    for (other, value) in inner { if let rows = objects(value) { candidates.append(([name, other], rows, other)) } }
                }
            }
            func rank(_ c: ([String], [[String: Any]], String)) -> (Int, Int, Int, String) {
                (wrappers.contains(c.2.lowercased()) ? 1 : 0, -c.0.count, c.1.count, c.0.joined(separator: "."))
            }
            found = candidates.max { rank($0) < rank($1) }.map { ($0.0, $0.1) }
        }
    }
    guard let (path, rows) = found else { return nil }
    var fields: [String: String] = [:]
    for row in rows {
        // In name order: a dictionary lists its keys in a per-process order, and past 64 fields that
        // would keep a different set, and so infer a different key, in each daemon.
        for (name, value) in row.sorted(by: { $0.key < $1.key }) where fields.count < 64 || fields[name] != nil {
            let type = jsonType(value)
            guard type != "null" else { continue }
            fields[name] = fields[name].map { $0 == type ? $0 : "mixed" } ?? type
        }
    }
    let unique = { (name: String) -> Bool in
        let values = rows.compactMap { scalar($0[name]) }
        return values.count == rows.count && Set(values).count == rows.count
    }
    let named = keyNames.first(where: unique)
    let word = route.split(separator: "_").last { !$0.allSatisfy(\.isNumber) }.map { $0.lowercased() } ?? ""
    let own = Set([word, word.hasSuffix("s") ? String(word.dropLast()) : word].filter { !$0.isEmpty }.map { $0 + "id" })
    let suffixed = rows.count < 2 ? nil : fields.keys.sorted().first {
        ($0.hasSuffix("_id") || $0.hasSuffix("Id")) && own.contains($0.lowercased().replacingOccurrences(of: "_", with: "")) && unique($0)
    }
    return RecordShape(path: path, key: named ?? suffixed, fields: fields, list: !one)
}

/// The answer's rows under its shape; nil when the answer no longer has them there, or has one
/// object where a list was learned (a wrapper, or an error object).
func records(_ json: Any, _ shape: RecordShape) -> [[String: Any]]? {
    var value = json
    for name in shape.path {
        guard let next = (value as? [String: Any])?[name] else { return nil }
        value = next
    }
    if shape.list == false { return (value as? [String: Any]).map { [$0] } }
    return (value as? [Any]).map { $0.compactMap { $0 as? [String: Any] } }
}

/// A saved shape still finds the rows when they are where it says and share a field with it.
private func fits(_ json: Any, _ shape: RecordShape) -> Bool {
    guard let rows = records(json, shape) else { return false }
    return rows.isEmpty || rows.contains { row in shape.fields.keys.contains { row[$0] != nil } }
}

/// The answer's rows under the learned shape while it fits, else under a shape inferred again (the
/// site moved its list into {"data": […]}). nil when there are none: an inferred shape must hold the
/// learned kind (a list or one object) and share a field with it, so an error answer such as
/// {"errors": [{"message": …}]} is never taken for the rows, nor stored over them.
func answerRows(_ json: Any, _ learned: RecordShape?, route: String) -> (shape: RecordShape, rows: [[String: Any]])? {
    if let learned, fits(json, learned), let rows = records(json, learned) { return (learned, rows) }
    guard let found = inferShape(json, route: route), let rows = records(json, found) else { return nil }
    if let learned {
        let shared = Set(learned.fields.keys).intersection(found.fields.keys)
        // A shape saved before kinds were kept is a list, unless the answer is one object with all its fields.
        let list = learned.list ?? (found.list == true || shared.count < learned.fields.count)
        guard list == found.list, learned.fields.isEmpty || !shared.isEmpty else { return nil }
    }
    return (found, rows)
}

func canonical(_ value: Any) -> Data {
    (try? JSONSerialization.data(withJSONObject: value, options: [.sortedKeys, .fragmentsAllowed, .withoutEscapingSlashes])) ?? Data()
}

/// What tells each row apart: its key field's value, else a digest of its content. Rows sharing a
/// key value (two enrollments of one user) are each keyed by value and content, so none is lost.
func recordKeys(_ rows: [[String: Any]], _ shape: RecordShape) -> [String] {
    let digest = { (row: [String: Any]) in SHA256.hash(data: canonical(row)).prefix(12).map { String(format: "%02x", $0) }.joined() }
    let keys = rows.map { row in shape.key.flatMap { scalar(row[$0]) } }
    var count: [String: Int] = [:]
    for key in keys.compactMap({ $0 }) { count[key, default: 0] += 1 }
    return zip(rows, keys).map { row, key in
        guard let key else { return "sha256:" + digest(row) }
        // count was filled from these same keys, so every non-nil key is in it.
        return count[key, default: 0] > 1 ? key + "#" + digest(row) : key
    }
}

/// What tells a row apart from the rows of the list's other pages: its key's value, else its content.
func rowIdentity(_ row: [String: Any], _ shape: RecordShape) -> String {
    shape.key.flatMap { scalar(row[$0]) } ?? String(decoding: canonical(row), as: UTF8.self)
}

/// What one answer says about the rest of its list.
struct Paging {
    var next: Set<String> = []  // the next page's URL, as the site wrote it
    var more = false            // more rows, without a URL for them
    var earlier = false         // pages before this one
    var ended = false           // says there is no next page
    var failed = false          // an error, or a list holding something other than rows
    var total: Int?             // rows in the whole list
    var pages: Int?             // pages in the whole list

    /// Whether the list has rows after the first `rows`, which one page gave.
    func goesOn(after rows: Int) -> Bool { !next.isEmpty || more || total.map { $0 > rows } == true || pages.map { $0 > 1 } == true }

    /// Why the pages read are not the whole list, when the last of them gives no next URL.
    func missing(rows: Int, pages read: Int) -> String? {
        if failed { return "the site answered with an error or something other than rows" }
        if let total, total > rows { return "the site counts \(total) rows and gave \(rows)" }
        if let pages, pages > read { return "the site counts \(pages) pages and gave \(read)" }
        return more ? "the site has more rows but gives no URL for them" : nil
    }
}

private let nextNames: Set = ["next", "nexturl", "nexthref", "nextlink", "nextpage", "nextpageurl", "odatanextlink", "nextcursor", "nexttoken", "nextpagetoken",
                              "nextoffset", "nextmarker", "nextpagestart", "continuationtoken"]
private let earlierNames: Set = ["prev", "previous", "prevpageurl", "haspreviouspage"]
private let moreNames: Set = ["more", "hasmore", "hasnext", "hasnextpage", "hasmoreitems", "istruncated", "truncated", "incompleteresults"]
private let totalNames: Set = ["total", "count", "totalcount", "totalresults", "totalitems", "totalelements", "numfound"]
private let pageCountNames: Set = ["totalpages", "lastpage"]
private let pagingNames = ["link", "pag", "meta", "cursor"]  // in the name of an object beside the rows: response_metadata, pageInfo
private let sizeNames: Set = ["limit", "perpage", "pagesize", "size", "top", "maxresults"]
private let offsetNames: Set = ["offset", "skip", "startat"]
private let cursorNames: Set = ["cursor", "pagetoken", "nexttoken", "continuationtoken", "startingafter"]

private func plain(_ name: String) -> String { name.lowercased().filter { $0.isLetter || $0.isNumber } }

/// Whether a query value only says which page to answer: a next URL may leave it out for another.
func choosesPage(_ name: String) -> Bool { offsetNames.union(cursorNames).union(["page"]).contains(plain(name)) }

/// Why a first page answered without a word about others may not be the whole list: it was asked for
/// as a later page, or as one page that these rows fill.
func onePage(_ query: [String: [String]], rows: Int, ended: Bool) -> String? {
    func values(_ names: Set<String>) -> [String] { query.filter { names.contains(plain($0.key)) }.flatMap(\.value) }
    if values(["page"]).contains(where: { Int($0) ?? 0 > 1 }) || values(offsetNames).contains(where: { Int($0) ?? 0 > 0 })  // lint:allow silent-default no number is no later page
        || values(cursorNames).contains(where: { !$0.isEmpty }) { return "it starts after the list's first page" }
    let full = values(sizeNames).compactMap { Int($0) }.first.map { rows >= $0 } ?? query.keys.contains(where: choosesPage)
    return full && rows > 0 && !ended ? "the site was asked for one page and does not say it is the last" : nil
}

/// The JSON in a body, past the prefixes sites put in front of it against JSON hijacking.
func routeJSON(_ body: String) -> Any? {
    var text = Substring(body.trimmingCharacters(in: .whitespacesAndNewlines))
    for prefix in ["while(1);", "for(;;);", ")]}'"] where text.hasPrefix(prefix) { text = text.dropFirst(prefix.count) }
    return try? JSONSerialization.jsonObject(with: Data(text.utf8), options: [.fragmentsAllowed])
}

let nextPageNote = "the site has more of this list on another page"
let oldDaemonNote = "umbra: the running daemon is an older version that can't say whether this list has more pages; `umbra stop` lets a new one start"

/// Whether an answer says its list has another page. Its address can hold a token, so only this is passed on.
func hasNextPage(_ body: String, link: String, total: String) -> Bool {
    let json = routeJSON(body) ?? NSNull()
    let shape = inferShape(json, route: "") ?? RecordShape(path: [], key: nil, fields: [:])
    return paging(json, shape, link: link, total: total).goesOn(after: records(json, shape)?.count ?? 0)  // lint:allow silent-default no list has no rows
}

/// Reads an answer's paging: a Link header, an X-Total-Count header, and the usual names beside its
/// rows (on the way down to them, or under meta, links or paging). One object is never a page.
func paging(_ json: Any, _ shape: RecordShape, link: String = "", total: String = "") -> Paging {
    var found = Paging()
    guard shape.list != false else { return found }
    func whole(_ value: Any) -> Int? { scalar(value).flatMap { Int($0) } }
    func given(_ value: Any) -> Bool { !["null", "false", "0", "\"\"", "{}", "[]"].contains(String(decoding: canonical(value), as: UTF8.self)) }
    func next(_ value: Any) {
        let object = value as? [String: Any]
        let target = object.map { $0["href"] ?? $0["url"] ?? $0["link"] ?? $0 } ?? value
        if let text = target as? String, text.contains("://") || text.contains("?") || text.hasPrefix("/") { found.next.insert(text) }
        else if given(target) { found.more = true }
    }
    func scan(_ object: [String: Any]) {
        for (key, value) in object {
            let name = plain(key)
            if nextNames.contains(name) { given(value) ? next(value) : (found.ended = true) }
            if ["error", "errors"].contains(name), given(value) { found.failed = true }
            if ["ok", "success"].contains(name), value as? Bool == false { found.failed = true }
            if earlierNames.contains(name), given(value) { found.earlier = true }
            if moreNames.contains(name), let more = value as? Bool {
                if more { found.more = true } else if name != "incompleteresults" { found.ended = true }  // false there: the search ran to its end
            }
            if totalNames.contains(name), let count = whole(value) { found.total = max(found.total ?? count, count) }
            if pageCountNames.contains(name), let count = whole(value) { found.pages = max(found.pages ?? count, count) }
            guard pagingNames.contains(where: name.contains) else { continue }
            if let inner = value as? [String: Any] { scan(inner) }
            if let items = value as? [[String: Any]] { for item in items where (item["rel"] as? String)?.lowercased() == "next" { next(item) } }
        }
    }
    var value = json
    for name in shape.path {
        guard let object = value as? [String: Any] else { break }
        scan(object)
        value = object[name] ?? NSNull()
    }
    if let list = value as? [Any], list.contains(where: { !($0 is [String: Any]) }) { found.failed = true }
    // <url>; rel="next", <url>; rel="last": a URL may hold commas, so it is read up to its bracket.
    for part in link.components(separatedBy: "<").dropFirst() {
        guard let end = part.firstIndex(of: ">") else { continue }
        let rest = String(part[end...])
        guard let rel = rest.range(of: "(?<=[;\\s]rel=)(\"[^\"]*\"|[^\\s;,\"]+)", options: [.regularExpression, .caseInsensitive]) else { continue }
        let kinds = rest[rel].lowercased().split { $0 == " " || $0 == "\"" }
        if kinds.contains("next") { found.next.insert(String(part[..<end])) }
        if kinds.contains("prev") || kinds.contains("previous") { found.earlier = true }
        if kinds.contains("first") || kinds.contains("last") { found.ended = true }
    }
    if let count = Int(total) { found.total = max(found.total ?? count, count) }
    return found
}
