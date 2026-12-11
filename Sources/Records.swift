// Records: the rows inside a learned route's JSON. A route usually answers a list of objects, bare
// or under a wrapper such as data or items. Its shape says where that list is, which field tells
// rows apart and each field's JSON type, so `call --records`, `sync` and `query` work on rows.
import CryptoKit
import Foundation

struct RecordShape: Codable, Equatable {
    var path: [String]              // keys from the answer's root to its rows; [] is the root
    var key: String?                // the field that tells rows apart; nil keys a row by its content
    var fields: [String: String]    // field → string, number, boolean, object, array or mixed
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
func inferShape(_ json: Any) -> RecordShape? {
    var found: (path: [String], rows: [[String: Any]])?
    if let rows = objects(json) {
        found = ([], rows)
    } else if let object = json as? [String: Any] {
        if keyNames.contains(where: { scalar(object[$0]) != nil }) {
            found = ([], [object])
        } else {
            var candidates: [([String], [[String: Any]])] = []
            for (name, value) in object {
                if let rows = objects(value) { candidates.append(([name], rows)) }
                else if let inner = value as? [String: Any] {
                    for (other, value) in inner { if let rows = objects(value) { candidates.append(([name, other], rows)) } }
                }
            }
            func rank(_ c: ([String], [[String: Any]])) -> (Int, Int, Int, String) {
                (wrappers.contains(c.0.last!.lowercased()) ? 1 : 0, -c.0.count, c.1.count, c.0.joined(separator: "."))
            }
            found = candidates.max { rank($0) < rank($1) }.map { ($0.0, $0.1) }
        }
    }
    guard let (path, rows) = found else { return nil }
    var fields: [String: String] = [:]
    for row in rows {
        for (name, value) in row where fields.count < 64 || fields[name] != nil {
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
    let suffixed = rows.count < 2 ? nil : fields.keys.sorted().first { ($0.hasSuffix("_id") || $0.hasSuffix("Id")) && unique($0) }
    return RecordShape(path: path, key: named ?? suffixed, fields: fields)
}

/// The answer's rows under its shape; nil when the answer no longer has them there.
func records(_ json: Any, _ shape: RecordShape) -> [[String: Any]]? {
    var value = json
    for name in shape.path {
        guard let next = (value as? [String: Any])?[name] else { return nil }
        value = next
    }
    if let list = value as? [Any] { return list.compactMap { $0 as? [String: Any] } }
    return (value as? [String: Any]).map { [$0] }
}

func canonical(_ value: Any) -> Data {
    (try? JSONSerialization.data(withJSONObject: value, options: [.sortedKeys, .fragmentsAllowed, .withoutEscapingSlashes])) ?? Data()
}

/// What tells a row apart: its key field's value, else a digest of its content.
func recordKey(_ row: [String: Any], _ shape: RecordShape) -> String {
    if let key = shape.key, let value = scalar(row[key]) { return value }
    return "sha256:" + SHA256.hash(data: canonical(row)).prefix(12).map { String(format: "%02x", $0) }.joined()
}
