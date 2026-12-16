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
            var candidates: [([String], [[String: Any]])] = []
            for (name, value) in object {
                if let rows = objects(value) { candidates.append(([name], rows)) }
                else if let inner = value as? [String: Any] {
                    for (other, value) in inner { if let rows = objects(value) { candidates.append(([name, other], rows)) } }
                }
            }
            func rank(_ c: ([String], [[String: Any]])) -> (Int, Int, Int, String) {
                // Every candidate path names one or two keys, so its last key is always there.
                let wrapped = c.0.last.map { wrappers.contains($0.lowercased()) } ?? false
                return (wrapped ? 1 : 0, -c.0.count, c.1.count, c.0.joined(separator: "."))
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
