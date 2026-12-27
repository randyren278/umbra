// Learned routes: the JSON GETs a site's own pages made while an agent used it in a tab, saved by
// `learn` as named routes that `call` (and an MCP tool per route) replays with the browser's
// session, without loading the page again. Reads only: writes are never learned or replayed.
import Foundation

struct Route: Codable {
    var url: String                  // https://host/api/v1/courses/{course_id}/assignments
    var query: [[String]]            // [name, value] pairs as the page sent them (percent-encoded, repeats kept)
    var examples: [String: String]   // a short value seen for each {param}; "" when it was a long token
    var records: RecordShape? = nil  // where its rows are, once an answer has been seen
}

typealias Routes = [String: [String: Route]]  // site → route name → route

let routesFile = supportDir.appendingPathComponent(profileFile("routes", "json"))

/// No file is no routes; a file that can't be read stops `learn` from replacing it.
func readRoutes() throws -> Routes {
    guard FileManager.default.fileExists(atPath: routesFile.path) else { return [:] }
    guard let data = try? Data(contentsOf: routesFile), let routes = try? JSONDecoder().decode(Routes.self, from: data) else {
        throw UmbraError(78, "could not read \(routesFile.path): fix or delete it")
    }
    return routes
}

func writeRoutes(_ routes: Routes) throws {
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes]
    try encoder.encode(routes).write(to: routesFile, options: .atomic)
    try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: routesFile.path)
}

/// Query names that would replay someone's credentials or a one-time value: names containing a
/// telltale stem (access_token, X-Amz-Credential, PHPSESSID), or that are a short ambiguous word.
let secretStems = ["token", "secret", "passw", "csrf", "xsrf", "sessid", "sessionid", "apikey", "credential", "signature", "nonce", "jwt", "verifier", "passcode"]
private let secretWords: Set = ["code", "state", "key", "auth", "sig", "sid", "ticket", "session", "pass", "otp"]

func secret(_ name: String) -> Bool {
    let lower = (name.removingPercentEncoding ?? name).lowercased()
    let plain = lower.filter { $0.isASCII && ($0.isLetter || $0.isNumber) }
    let words = Set(lower.split { !($0.isASCII && ($0.isLetter || $0.isNumber)) }.map(String.init))
    return plain.isEmpty || secretStems.contains { plain.contains($0) } || secretWords.contains(plain)
        || !words.isDisjoint(with: ["sig", "sid", "auth", "ticket", "session"])
}

/// A query name as a parameter name both Claude and Codex accept: include[] → include.
func alias(_ name: String) -> String {
    var plain = name.removingPercentEncoding ?? name
    if plain.hasSuffix("[]") { plain.removeLast(2) }
    return String(String(plain.map { $0.isASCII && ($0.isLetter || $0.isNumber || "_.-".contains($0)) ? $0 : "_" }).prefix(64))
}

private func isID(_ segment: String) -> Bool {
    if segment.allSatisfy(\.isNumber) { return true }
    let word = segment.allSatisfy { $0.isLetter || $0.isNumber || $0 == "-" || $0 == "_" }
    return word && (segment.count >= 16 && segment.allSatisfy { $0.isHexDigit || $0 == "-" }
                    || segment.count >= 20 && segment.contains(where: \.isNumber))
}

private func clean(_ text: String) -> String {
    text.lowercased().split { !($0.isASCII && ($0.isLetter || $0.isNumber)) }.joined(separator: "_")
}

/// What RFC 3986 allows in a URL, % included: a browser URL may also hold [ ] | ^ and the like, and
/// given those, URL(string:) re-encodes the whole string, %2B into %252B.
private let uriCharacters = CharacterSet(charactersIn: "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-._~:/?#@!$&'()*+,;=%")

/// A request as a route: IDs in the path become {params}, the rest names it.
func learned(_ url: URL) -> (name: String, route: Route)? {
    guard let parts = URLComponents(url: url, resolvingAgainstBaseURL: false), let scheme = parts.scheme, let host = parts.host else { return nil }
    var path: [String] = [], names: [String] = [], examples: [String: String] = [:]
    for raw in parts.percentEncodedPath.split(separator: "/") {
        let segment = String(raw.prefix { $0 != ";" })  // ;jsessionid=… and other matrix parameters stay behind
        guard !segment.isEmpty else { continue }
        guard isID(segment) else {
            path.append(segment)
            if segment != "api", segment.range(of: "^v[0-9]+$", options: .regularExpression) == nil { names.append(clean(segment.removingPercentEncoding ?? segment)) }
            continue
        }
        let before = path.last.map { clean($0) } ?? ""
        var param = (before.hasSuffix("s") ? String(before.dropLast()) : before.isEmpty ? "id" : before) + (before.isEmpty ? "" : "_id")
        while examples[param] != nil { param += "_2" }
        let value = segment.removingPercentEncoding ?? segment
        examples[param] = value.count <= 12 ? value : ""  // a long one may be a token: never shown to a model
        path.append("{\(param)}")
    }
    let port = parts.port.map { ":\($0)" } ?? ""
    let trailing = parts.percentEncodedPath.hasSuffix("/") && !path.isEmpty ? "/" : ""
    let query = (parts.percentEncodedQueryItems ?? []).filter { !secret($0.name) }.map { [$0.name, $0.value ?? ""] }
    let name = String(names.filter { !$0.isEmpty }.joined(separator: "_").prefix(31))
    return (name.isEmpty ? "root" : name, Route(url: "\(scheme)://\(host)\(port)/" + path.joined(separator: "/") + trailing, query: query, examples: examples))
}

/// The same site: the same host, or the same registrable part (www.example.com and api.example.com;
/// three labels under a two-letter country code, as in a.example.co.uk).
private func sameSite(_ one: String, _ other: String) -> Bool {
    if one == other { return true }
    let a = one.split(separator: "."), b = other.split(separator: ".")
    let keep = a.count >= 3 && a.last!.count == 2 && a[a.count - 2].count <= 3 ? 3 : 2
    return a.count >= keep && b.count >= keep && !one.allSatisfy({ $0.isNumber || $0 == "." }) && a.suffix(keep) == b.suffix(keep)
}

/// The route's URL with the caller's values: every {param} is required; other values replace the
/// learned query values of that name (include or include[]), an array giving one each.
func resolve(_ route: Route, _ given: [String: Any]) -> Result<URL, UmbraError> {
    var url = route.url, query = route.query
    let given = given.filter { !($0.value is NSNull) }
    var path = CharacterSet.urlPathAllowed, value = CharacterSet.urlQueryAllowed
    path.remove("/")
    value.remove(charactersIn: "&=+#")
    for (param, example) in route.examples.sorted(by: { $0.key < $1.key }) {
        guard let text = given[param].map({ "\($0)" }), !text.isEmpty else {
            return .failure(UmbraError(64, "needs \(param)" + (example.isEmpty ? "" : " (for example \(example))")))
        }
        guard text != ".", text != ".." else { return .failure(UmbraError(64, "\(param) can't be \(text)")) }
        url = url.replacingOccurrences(of: "{\(param)}", with: text.addingPercentEncoding(withAllowedCharacters: path) ?? text)
    }
    let params = queryParams(route)
    for (key, given) in given.sorted(by: { $0.key < $1.key }) where route.examples[key] == nil {
        let learned = params[key] ?? query.first { ($0[0].removingPercentEncoding ?? $0[0]) == key }?[0]
        query.removeAll { $0[0] == learned }
        let name = learned ?? key.addingPercentEncoding(withAllowedCharacters: value) ?? key
        for item in given as? [Any] ?? [given] { query.append([name, "\(item)".addingPercentEncoding(withAllowedCharacters: value) ?? "\(item)"]) }
    }
    guard var parts = URLComponents(string: url) else { return .failure(UmbraError(1, "the saved route is not a URL: \(url)")) }
    if !query.isEmpty { parts.percentEncodedQueryItems = query.map { URLQueryItem(name: $0[0], value: $0[1]) } }
    return parts.url.map { .success($0) } ?? .failure(UmbraError(64, "could not make a URL from \(url)"))
}

/// The JSON in a body, past the prefixes sites put in front of it against JSON hijacking.
func routeJSON(_ body: String) -> Any? {
    var text = Substring(body.trimmingCharacters(in: .whitespacesAndNewlines))
    for prefix in ["while(1);", "for(;;);", ")]}'"] where text.hasPrefix(prefix) { text = text.dropFirst(prefix.count) }
    return try? JSONSerialization.jsonObject(with: Data(text.utf8), options: [.fragmentsAllowed])
}

/// MCP tool name → (site, route): a site has no underscore, so two names never collide.
func routeTools() -> [String: (site: String, route: String, value: Route)] {
    var tools: [String: (String, String, Route)] = [:]
    for (site, routes) in (try? readRoutes()) ?? [:] { for (name, route) in routes { tools["\(site)_\(name)"] = (site, name, route) } }
    return tools
}

/// Each learned query name's parameter (parameter → name), under a name both clients accept. Names
/// that alias alike (a b, a_b, a+b) can't share one: a name already spelled that way keeps it, else
/// the first in the route's order. The others, and a name that can't be a parameter, get none: they
/// are still sent with their learned values, and `call` replaces them only when given by exact name.
func queryParams(_ route: Route) -> [String: String] {
    var names: [String] = [], params: [String: String] = [:]
    for pair in route.query where !names.contains(pair[0]) { names.append(pair[0]) }
    for name in names.filter({ alias($0) == $0 }) + names.filter({ alias($0) != $0 }) {
        let key = alias(name)
        guard params[key] == nil, route.examples[key] == nil, key.range(of: "^[a-zA-Z0-9_.-]{1,64}$", options: .regularExpression) != nil else { continue }
        params[key] = name
    }
    return params
}

/// Its {params} (required) and learned query values (optional, see queryParams).
func routeSchema(_ route: Route) -> [String: Any] {
    var properties: [String: Any] = [:]
    for (param, example) in route.examples { properties[param] = ["type": "string", "description": example.isEmpty ? "Required" : "For example \(example)"] }
    for (key, name) in queryParams(route) {
        let values = route.query.filter { $0[0] == name }.map { $0[1].removingPercentEncoding ?? $0[1] }
        properties[key] = values.count > 1 ? ["type": "array", "items": ["type": "string"], "description": "Default \(values.joined(separator: ", "))"]
            : ["type": "string", "description": "Default \(values[0])"]
    }
    let options = recordOptions(route)
    if options.contains("records") {
        properties["records"] = ["type": "boolean", "description": "Answer {key, fields, count, rows} instead of the raw JSON: its records, each with its _key"]
    }
    if options.contains("fields") {
        properties["fields"] = ["type": "array", "items": ["type": "string"], "description": "Keep only these fields of each record (implies records)"]
    }
    var schema: [String: Any] = ["type": "object", "properties": properties, "additionalProperties": false]
    if !route.examples.isEmpty { schema["required"] = route.examples.keys.sorted() }
    return schema
}

/// `records` and `fields` shape a route tool's answer, unless the route takes a value of that name.
func recordOptions(_ route: Route) -> [String] {
    let own = Set(route.examples.keys).union(route.query.map { alias($0[0]) })
    return ["records", "fields"].filter { !own.contains($0) }
}

/// Its record key and first `limit` fields with their types: "keyed by id: id number, name string".
func shapeSummary(_ shape: RecordShape, limit: Int = 20) -> String {
    let names = shape.fields.keys.sorted()
    return "keyed by \(shape.key ?? "content")" + (shape.path.isEmpty ? "" : " at \(shape.path.joined(separator: "."))") + ": "
        + names.prefix(limit).map { "\($0) \(shape.fields[$0]!)" }.joined(separator: ", ") + (names.count > limit ? " and \(names.count - limit) more" : "")
}

/// The answer's rows (see answerRows), saving the shape when the site moved them.
func routeRows(_ site: String, _ name: String, _ route: Route, _ json: Any) -> (shape: RecordShape, rows: [[String: Any]])? {
    guard let found = answerRows(json, route.records, route: name) else { return nil }
    if found.shape != route.records, var all = try? readRoutes(), all[site]?[name]?.url == route.url {
        all[site]![name]!.records = found.shape
        try? writeRoutes(all)
    }
    return found
}

/// GETs a route with the browser's session and parses its JSON, with its rows when it has any.
/// Not finding any never fails the GET.
private func get(_ site: String, _ name: String, _ route: Route, _ url: URL, _ args: Args, _ engine: Engine,
                 _ done: @escaping (Result<(status: Int, json: Any, rows: (shape: RecordShape, rows: [[String: Any]])?, link: String, total: String), UmbraError>) -> Void) {
    guard let page = URL(string: "/robots.txt", relativeTo: url)?.absoluteURL else { return done(.failure(UmbraError(64, "fetch needs an absolute URL"))) }
    sessionFetch(url, from: page, args, engine) { result in
        let answer: [String: Any]
        switch result {
        case .failure(let error): return done(.failure(error))
        case .success(let value): answer = value
        }
        let status = answer["status"] as? Int ?? 0, body = answer["body"] as? String ?? ""
        let host = url.host ?? site
        if [401, 403].contains(status) { return done(.failure(UmbraError(3, "signed out of \(host) (HTTP \(status))", details: ["status": status]))) }
        guard (200..<300).contains(status) else {
            return done(.failure(UmbraError(5, "HTTP \(status) from \(url.absoluteString)" + (status == 404 ? "; the site may have changed: use it in a tab and `learn \(site)` again" : ""), details: ["status": status])))
        }
        guard let json = routeJSON(body) else {
            return done(.failure(UmbraError(4, "\(host) answered with something other than JSON: signed out, or the site changed (use it in a tab and `learn \(site)` again)", details: ["status": status])))
        }
        done(.success((status, json, routeRows(site, name, route, json), answer["link"] as? String ?? "", answer["total"] as? String ?? "")))  // lint:allow silent-default sessionFetch always sets them
    }
}

/// A route's rows from every page of its list. `gap` says why some may be missing; no row may be
/// taken for removed then.
struct RouteList {
    var shape: RecordShape
    var rows: [[String: Any]]
    var pages: [Int]  // the rows of each page read
    var gap: String?
    var signedOut: UmbraError?  // a later page answered 401 or 403
}

private let pageCap = 100, rowCap = 10_000
private let storeTime = 2.0  // seconds kept before the deadline to store the pages read

private func queryValues(_ parts: URLComponents?) -> [String: [String]] {
    let plain = { (text: String) in text.replacingOccurrences(of: "+", with: " ").removingPercentEncoding ?? text }
    return Dictionary(grouping: parts?.percentEncodedQueryItems ?? []) { plain($0.name) }.mapValues { $0.map { plain($0.value ?? "") } }  // lint:allow silent-default no query has no values, and ?a is a without one
}

/// The page after `url`, or why it can't be followed: it must be the only one named, at the same
/// origin and path, keep every value that isn't a page's own (adding a dropped filter back would be
/// a guess at what the site meant), and not move one the caller chose (a --params page is that page alone).
private func nextPage(_ found: Paging, after url: URL, _ params: [String: Any]) -> Result<URL, UmbraError> {
    let urls = Set(found.next.map { text -> URL? in
        guard let next = URL(string: text.addingPercentEncoding(withAllowedCharacters: uriCharacters) ?? text, relativeTo: url),
              var parts = URLComponents(url: next, resolvingAgainstBaseURL: true) else { return nil }
        parts.fragment = nil
        return parts.url
    })
    guard urls.count == 1, let first = urls.first else { return .failure(UmbraError(4, "the site names more than one next page")) }
    guard let next = first, let to = URLComponents(url: next, resolvingAgainstBaseURL: false), let from = URLComponents(url: url, resolvingAgainstBaseURL: false),
          to.scheme?.lowercased() == from.scheme?.lowercased(), to.host?.lowercased() == from.host?.lowercased(), next.port == url.port,
          to.user == nil, to.password == nil, to.percentEncodedPath == from.percentEncodedPath else {
        return .failure(UmbraError(4, "its next page is at another address"))
    }
    let before = queryValues(from), after = queryValues(to)
    guard !before.keys.contains(where: { after[$0] == nil && !choosesPage($0) }) else {
        return .failure(UmbraError(4, "its next page drops a value this one was asked with"))
    }
    let moved = Set(before.keys).union(after.keys).filter { before[$0] != after[$0] }
    guard !moved.contains(where: { params[$0] != nil || params[alias($0)] != nil }) else {
        return .failure(UmbraError(4, "the params given choose the page"))
    }
    return .success(next)
}

/// GETs a route and the pages after it, one at a time, until the list ends, can't be followed, or
/// reaches a cap or the caller's deadline. Only a first page that fails is a failure.
func routeList(_ site: String, _ name: String, _ saved: Route, _ params: [String: Any], _ args: Args, _ engine: Engine,
               _ done: @escaping (Result<RouteList, UmbraError>) -> Void) {
    var route = saved
    let first: URL
    switch resolve(route, params) {
    case .failure(let error): return done(.failure(error))
    case .success(let url): first = url
    }
    let operation = args.operation ?? "", race = Race()  // lint:allow silent-default the runtime gives every command one
    var list: RouteList?, asked: Set = [first.absoluteString], seen: Set<String> = [], total: Int?, doubt: String?, alarm: Alarm?
    func finish(_ gap: String?, signedOut: UmbraError? = nil) {
        guard var list, engine.runtime.isActive(operation), race.win() else { return }
        alarm?.cancel()
        (list.gap, list.signedOut) = (gap ?? doubt, signedOut)
        done(.success(list))
    }
    func fail(_ error: UmbraError) {
        guard race.win() else { return }
        alarm?.cancel()
        done(.failure(error))
    }
    func read(_ url: URL) {
        get(site, name, route, url, args, engine) { result in
            guard !race.won else { return }
            let number = (list?.pages.count ?? 0) + 1  // lint:allow silent-default none is read before the first
            let json: Any, rows: (shape: RecordShape, rows: [[String: Any]])?, link: String, count: String
            switch result {
            case .success(let got): (json, rows, link, count) = (got.json, got.rows, got.link, got.total)
            case .failure(let error):
                guard list != nil else { return fail(error) }
                // Never the error's own message: it can hold the page's URL.
                let status = error.code == 4 ? nil : error.details["status"]
                return finish("page \(number) " + (status.map { "answered HTTP \($0)" } ?? "could not be read"), signedOut: error.code == 3 ? error : nil)
            }
            var found = rows
            if found == nil, route.records == nil, (json as? [Any])?.isEmpty == true { found = (RecordShape(path: [], key: nil, fields: [:], list: true), []) }
            // Storing an answer without the rows would mark every stored row removed.
            guard let (shape, page) = found, list == nil || list?.shape == shape else {
                return list == nil ? fail(UmbraError(4, "the answer has no rows; skipped")) : finish("page \(number) has no rows like the first page's")
            }
            let ids = page.map { rowIdentity($0, shape) }
            if list == nil {
                route.records = shape
                list = RouteList(shape: shape, rows: page, pages: [page.count])
            } else {
                guard !page.isEmpty else { return finish("page \(number) is empty") }
                let fresh = zip(page, ids).filter { !seen.contains($0.1) }.map(\.0)
                if fresh.isEmpty { return finish("page \(number) repeats earlier rows") }
                if fresh.count < page.count { doubt = "rows moved between pages while they were read" }
                list?.rows += fresh
                list?.pages.append(fresh.count)
            }
            seen.formUnion(ids)
            let stored = list?.rows.count ?? 0, said = paging(json, shape, link: link, total: count)  // lint:allow silent-default list is set above
            total = said.total ?? total
            if number == 1, said.earlier { doubt = "it starts after the list's first page" }
            guard !said.next.isEmpty, !said.failed else {
                var last = said
                last.total = total
                let query = queryValues(URLComponents(url: url, resolvingAgainstBaseURL: false)).flatMap { name, values in values.map { (name, $0) } }
                return finish(last.missing(rows: stored, pages: number) ?? (number == 1 ? onePage(query, rows: page.count, ended: said.ended) : nil))
            }
            switch nextPage(said, after: url, params) {
            case .failure(let error): finish(error.message)
            case .success(let next):
                guard asked.insert(next.absoluteString).inserted else { return finish("its next page loops back") }
                guard number < pageCap, stored < rowCap else { return finish("stopped at \(number) pages, \(stored) rows") }
                clock.after(0.2, on: .main) {  // human pace
                    guard !race.won, engine.runtime.isActive(operation) else { return }
                    guard engine.runtime.timeLeft(operation) > storeTime else { return finish("out of time after page \(number)") }
                    read(next)
                }
            }
        }
    }
    // A page that never answers must not lose the ones before it.
    alarm = clock.after(engine.runtime.timeLeft(operation) - storeTime, on: .main) { finish("out of time after page \(list?.pages.count ?? 0)") }  // lint:allow silent-default finish drops it when no page was read
    read(first)
}

private func line(_ site: String, _ name: String, _ route: Route) -> String {
    let query = route.query.map { "\($0[0])=\($0[1])" }.joined(separator: "&")
    return "\(site) \(name)  GET \(route.url)" + (query.isEmpty ? "" : "?" + query) + (route.records.map { "\n    records " + shapeSummary($0) } ?? "")
}

private func entry(_ site: String, _ name: String, _ route: Route) -> [String: Any] {
    var entry: [String: Any] = ["name": name, "tool": "\(site)_\(name)", "url": route.url, "params": route.examples.keys.sorted(), "query": route.query]
    if let shape = route.records { entry["key"] = shape.key ?? NSNull(); entry["fields"] = shape.fields }
    return entry
}

private func validSite(_ site: String) -> Bool {
    site.range(of: "^[a-z0-9][a-z0-9-]{0,31}\\z", options: .regularExpression) != nil
}

func routeCommands() -> [Command] {
    [
        Command(name: "learn", help: "Save the JSON reads this tab's page made (fetch and XMLHttpRequest GETs answered 2xx with JSON, on the page's own site) as named routes of SITE, so `call SITE ROUTE` (and an MCP tool SITE_ROUTE in new MCP sessions) gets the same data with the browser's session in one request, without the page. Use the site in the tab first, then learn. IDs in a path become parameters; query values whose names look like credentials are dropped. Only the current page's requests are seen: learn on each page whose data you want, before moving on. Reads only: nothing that writes is learned. Learning again adds to the site's routes and updates the same ones. Each new route is read once with the values the page sent, to show its records' key and fields.",
                params: [Param(name: "site", kind: .string, help: "Name for the site: lowercase letters, digits and -", required: true, positional: true),
                         Param(name: "filter", kind: .string, help: "Only requests whose URL contains this")],
                timeout: 90) { args, engine, reply in
            let site = args.string("site") ?? ""
            guard validSite(site) else { return reply(.failure(UmbraError(64, "site names are lowercase letters, digits and -, at most 32"))) }
            guard let tab = pick(args, engine, reply) else { return }
            let host = tab.web.url?.host ?? ""
            let filter = args.string("filter")?.lowercased()
            let seen = observed(tab).network.compactMap { entry -> URL? in
                guard ["fetch", "xhr"].contains(entry["via"] as? String), (entry["method"] as? String ?? "GET").uppercased() == "GET",
                      (200..<300).contains((entry["status"] as? NSNumber)?.intValue ?? 0), (entry["mime"] as? String ?? "").contains("json"),
                      let text = entry["url"] as? String, let url = URL(string: text.addingPercentEncoding(withAllowedCharacters: uriCharacters) ?? text),
                      let other = url.host, sameSite(host, other),
                      url.path.range(of: "(log|sign)[-_]?(out|off)", options: [.regularExpression, .caseInsensitive]) == nil,
                      filter.map({ text.lowercased().contains($0) }) ?? true else { return nil }
                return url
            }
            guard !seen.isEmpty else {
                return reply(.failure(UmbraError(4, "this tab's page made no JSON GET requests on \(host) to learn; use the site in the tab first (`network` shows what it fetched)")))
            }
            var all: Routes
            do { all = try readRoutes() } catch { return reply(.failure(error as! UmbraError)) }
            var routes = all[site] ?? [:], added: [String] = []
            for url in seen {
                guard let (base, route) = learned(url) else { continue }
                if let same = routes.first(where: { $0.value.url == route.url })?.key {
                    routes[same]!.query = route.query
                    routes[same]!.examples.merge(route.examples) { _, new in new }
                    if !added.contains(same) { added.append(same) }
                    continue
                }
                guard routes.count < 64 else { continue }
                var name = base, number = 2
                while routes[name] != nil { name = base.prefix(31 - "_\(number)".count) + "_\(number)"; number += 1 }  // the tool name stays within 64
                routes[name] = route
                added.append(name)
            }
            all[site] = routes
            do { try writeRoutes(all) } catch { return reply(.failure(UmbraError(1, "could not save \(routesFile.path): \(error.localizedDescription)"))) }
            // One GET of each new route with the values the page just sent, so its records are known
            // now; a route with a long-token param, or one still out after 45 s, learns them on its first call.
            var pending = added.filter { routes[$0]!.records == nil && routes[$0]!.examples.values.allSatisfy { !$0.isEmpty } }[...]
            let race = Race()
            func finish() {
                guard race.win() else { return }
                reply(.success(["site": site, "routes": added.map { entry(site, $0, routes[$0]!) },
                                "text": added.map { line(site, $0, routes[$0]!) }.joined(separator: "\n")]))
            }
            func sample() {
                guard !race.won, let name = pending.popFirst() else { return finish() }
                guard case .success(let url) = resolve(routes[name]!, routes[name]!.examples) else { return sample() }
                get(site, name, routes[name]!, url, args, engine) { result in
                    if case .success(let got) = result, let found = got.rows { routes[name]!.records = found.shape }
                    sample()
                }
            }
            clock.after(45, on: .main) { finish() }
            sample()
        },
        Command(name: "routes", help: "The routes `learn` saved, for one site or all, as `site route  GET url`: {param}s are required by `call`, query values are defaults. A route whose answer has been seen also shows its records' key and fields. --forget deletes the site's routes.",
                params: [Param(name: "site", kind: .string, help: "Only this site", positional: true),
                         Param(name: "forget", kind: .boolean, help: "Delete the site's routes")],
                usesTab: false) { args, _, reply in
            var all: Routes
            do { all = try readRoutes() } catch { return reply(.failure(error as! UmbraError)) }
            let site = args.string("site")
            if let site, all[site] == nil { return reply(.failure(UmbraError(64, "no routes learned for \(site)"))) }
            if args.bool("forget") {
                guard let site else { return reply(.failure(UmbraError(64, "--forget needs a site"))) }
                all[site] = nil
                do { try writeRoutes(all) } catch { return reply(.failure(UmbraError(1, "could not save \(routesFile.path): \(error.localizedDescription)"))) }
                return reply(.success(["site": site, "text": "forgot \(site)'s routes"]))
            }
            let chosen = all.filter { site == nil || $0.key == site }.sorted { $0.key < $1.key }
            let lines = chosen.flatMap { site, routes in routes.sorted { $0.key < $1.key }.map { line(site, $0.key, $0.value) } }
            reply(.success(["sites": chosen.map { site, routes in
                                ["site": site, "routes": routes.sorted { $0.key < $1.key }.map { entry(site, $0.key, $0.value) }] },
                            "text": lines.isEmpty ? "no routes learned; use a site in a tab, then `umbra learn SITE`" : lines.joined(separator: "\n")]))
        },
        Command(name: "call", help: "GET a learned route (see `routes`) with the browser's signed-in session and return its JSON, without loading the site's page. --params is a JSON object: every {param} in the route is required; other keys are sent as query values, replacing the learned ones of that name (include for include[]; when a b and a_b were both learned, a_b means a_b and a b is set only by its exact name); an array sends one each. --records answers {key, fields, count, rows} instead: the answer's records, each with a _key (its key field, or a digest of its content), one per line in text; --fields keeps only those fields. Exits 3 if the site answers 401 or 403 (sign in again), 5 for another HTTP error, 4 if the answer is not JSON (signed out, or the site changed: use it in a tab and `learn` again).",
                params: [Param(name: "site", kind: .string, help: "Site name given to learn", required: true, positional: true),
                         Param(name: "route", kind: .string, help: "Route name from routes", required: true, positional: true),
                         Param(name: "params", kind: .string, help: "JSON object of path parameters and query values"),
                         Param(name: "records", kind: .boolean, help: "Answer the records with their keys and field types instead of the raw JSON"),
                         Param(name: "fields", kind: .array, help: "Keep only this field of each record (repeat for more; implies --records)")],
                usesTab: false, timeout: 90) { args, engine, reply in
            let site = args.string("site") ?? "", name = args.string("route") ?? ""
            let routes: Routes
            do { routes = try readRoutes() } catch { return reply(.failure(error as! UmbraError)) }
            guard let route = routes[site]?[name] else {
                return reply(.failure(UmbraError(64, "no route \(name) for \(site); `routes` lists what was learned")))
            }
            var given: [String: Any] = [:]
            if let object = args.values["params"] as? [String: Any] { given = object }
            else if let text = args.string("params") {
                guard let object = (try? JSONSerialization.jsonObject(with: Data(text.utf8))) as? [String: Any] else {
                    return reply(.failure(UmbraError(64, "--params must be a JSON object")))
                }
                given = object
            }
            let url: URL
            switch resolve(route, given) {
            case .failure(let error): return reply(.failure(error))
            case .success(let resolved): url = resolved
            }
            let wanted = args.strings("fields")
            get(site, name, route, url, args, engine) { result in
                let status: Int, json: Any, found: (shape: RecordShape, rows: [[String: Any]])?
                switch result {
                case .failure(let error): return reply(.failure(error))
                case .success(let got): (status, json, found) = (got.status, got.json, got.rows)
                }
                guard args.bool("records") || !wanted.isEmpty else {
                    let text = (try? JSONSerialization.data(withJSONObject: json, options: [.fragmentsAllowed, .withoutEscapingSlashes]))
                        .map { String(decoding: $0, as: UTF8.self) } ?? ""
                    return reply(.success(["site": site, "route": name, "url": url.absoluteString, "status": status, "data": json, "text": text]))
                }
                let shape = found?.shape ?? route.records
                let rows = found.map { Array(zip($0.rows, recordKeys($0.rows, $0.shape))) } ?? []
                var fields = shape?.fields ?? [:]
                if !wanted.isEmpty {
                    if let unknown = wanted.first(where: { field in !rows.isEmpty && fields[field] == nil && !rows.contains { $0.0[field] != nil } }) {
                        return reply(.failure(UmbraError(64, "\(site) \(name) records have no field \(unknown); they have \(fields.keys.sorted().joined(separator: ", "))")))
                    }
                    fields = fields.filter { wanted.contains($0.key) }
                }
                let keyed = rows.map { row, key in
                    (wanted.isEmpty ? row : row.filter { wanted.contains($0.key) }).merging(["_key": key]) { _, new in new }
                }
                let shown = keyed.prefix(200).map { String(decoding: canonical($0), as: UTF8.self) }
                let text = keyed.isEmpty ? (found == nil ? "no records in the answer; call without --records for its JSON" : "no records")
                    : shown.joined(separator: "\n") + (keyed.count > shown.count ? "\n… and \(keyed.count - shown.count) more records" : "")
                var answer: [String: Any] = ["site": site, "route": name, "key": shape?.key ?? NSNull(), "fields": fields, "count": keyed.count, "rows": keyed, "text": text]
                if keyed.count > shown.count { answer["partial"] = true }  // so an MCP result keeps the rows the text left out
                reply(.success(answer))
            }
        },
    ]
}
