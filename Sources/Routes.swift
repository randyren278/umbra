// Learned routes: the JSON GETs a site's own pages made while an agent used it in a tab, saved by
// `learn` as named routes that `call` (and an MCP tool per route) replays with the browser's
// session, without loading the page again. Reads only: writes are never learned or replayed.
import Foundation

struct Route: Codable {
    var url: String                  // https://host/api/v1/courses/{course_id}/assignments
    var query: [[String]]            // [name, value] pairs as the page sent them (percent-encoded, repeats kept)
    var examples: [String: String]   // a short value seen for each {param}; "" when it was a long token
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
private let secretStems = ["token", "secret", "passw", "csrf", "xsrf", "sessid", "sessionid", "apikey", "credential", "signature", "nonce", "jwt", "verifier"]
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
    for (key, given) in given.sorted(by: { $0.key < $1.key }) where route.examples[key] == nil {
        let learned = query.first { alias($0[0]) == key || ($0[0].removingPercentEncoding ?? $0[0]) == key }?[0]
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

/// Its {params} (required) and learned query values (optional), under names both clients accept;
/// a query name that can't be one is still sent, just not offered.
func routeSchema(_ route: Route) -> [String: Any] {
    var properties: [String: Any] = [:]
    for (param, example) in route.examples { properties[param] = ["type": "string", "description": example.isEmpty ? "Required" : "For example \(example)"] }
    for name in Set(route.query.map { $0[0] }) {
        let key = alias(name)
        guard properties[key] == nil, key.range(of: "^[a-zA-Z0-9_.-]{1,64}$", options: .regularExpression) != nil else { continue }
        let values = route.query.filter { $0[0] == name }.map { $0[1].removingPercentEncoding ?? $0[1] }
        properties[key] = values.count > 1 ? ["type": "array", "items": ["type": "string"], "description": "Default \(values.joined(separator: ", "))"]
            : ["type": "string", "description": "Default \(values[0])"]
    }
    var schema: [String: Any] = ["type": "object", "properties": properties, "additionalProperties": false]
    if !route.examples.isEmpty { schema["required"] = route.examples.keys.sorted() }
    return schema
}

private func line(_ site: String, _ name: String, _ route: Route) -> String {
    let query = route.query.map { "\($0[0])=\($0[1])" }.joined(separator: "&")
    return "\(site) \(name)  GET \(route.url)" + (query.isEmpty ? "" : "?" + query)
}

private func validSite(_ site: String) -> Bool {
    site.range(of: "^[a-z0-9][a-z0-9-]{0,31}\\z", options: .regularExpression) != nil
}

func routeCommands() -> [Command] {
    [
        Command(name: "learn", help: "Save the JSON reads this tab's page made (fetch and XMLHttpRequest GETs answered 2xx with JSON, on the page's own site) as named routes of SITE, so `call SITE ROUTE` (and an MCP tool SITE_ROUTE in new MCP sessions) gets the same data with the browser's session in one request, without the page. Use the site in the tab first, then learn. IDs in a path become parameters; query values whose names look like credentials are dropped. Only the current page's requests are seen: learn on each page whose data you want, before moving on. Reads only: nothing that writes is learned. Learning again adds to the site's routes and updates the same ones.",
                params: [Param(name: "site", kind: .string, help: "Name for the site: lowercase letters, digits and -", required: true, positional: true),
                         Param(name: "filter", kind: .string, help: "Only requests whose URL contains this")]) { args, engine, reply in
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
            reply(.success(["site": site, "routes": added.map { ["name": $0, "tool": "\(site)_\($0)", "url": routes[$0]!.url,
                                                                 "params": routes[$0]!.examples.keys.sorted(), "query": routes[$0]!.query] },
                            "text": added.map { line(site, $0, routes[$0]!) }.joined(separator: "\n")]))
        },
        Command(name: "routes", help: "The routes `learn` saved, for one site or all, as `site route  GET url`: {param}s are required by `call`, query values are defaults. --forget deletes the site's routes.",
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
                                ["site": site, "routes": routes.sorted { $0.key < $1.key }.map { ["name": $0.key, "tool": "\(site)_\($0.key)", "url": $0.value.url,
                                                                                              "params": $0.value.examples.keys.sorted(), "query": $0.value.query] }] },
                            "text": lines.isEmpty ? "no routes learned; use a site in a tab, then `umbra learn SITE`" : lines.joined(separator: "\n")]))
        },
        Command(name: "call", help: "GET a learned route (see `routes`) with the browser's signed-in session and return its JSON, without loading the site's page. --params is a JSON object: every {param} in the route is required; other keys are sent as query values, replacing the learned ones of that name (include for include[]); an array sends one each. Exits 3 if the site answers 401 or 403 (sign in again), 5 for another HTTP error, 4 if the answer is not JSON (signed out, or the site changed: use it in a tab and `learn` again).",
                params: [Param(name: "site", kind: .string, help: "Site name given to learn", required: true, positional: true),
                         Param(name: "route", kind: .string, help: "Route name from routes", required: true, positional: true),
                         Param(name: "params", kind: .string, help: "JSON object of path parameters and query values")],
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
            var values = args.values
            for key in ["site", "route", "params"] { values[key] = nil }
            values["url"] = url.absoluteString
            lookup("fetch")!.run(Args(values: values), engine) { result in
                guard case .success(let answer) = result else { return reply(result) }
                let status = answer["status"] as? Int ?? 0, body = answer["body"] as? String ?? ""
                let host = url.host ?? site
                if [401, 403].contains(status) { return reply(.failure(UmbraError(3, "signed out of \(host) (HTTP \(status))", details: ["status": status]))) }
                guard (200..<300).contains(status) else {
                    return reply(.failure(UmbraError(5, "HTTP \(status) from \(url.absoluteString)" + (status == 404 ? "; the site may have changed: use it in a tab and `learn \(site)` again" : ""), details: ["status": status])))
                }
                guard let json = routeJSON(body) else {
                    return reply(.failure(UmbraError(4, "\(host) answered with something other than JSON: signed out, or the site changed (use it in a tab and `learn \(site)` again)", details: ["status": status])))
                }
                let text = (try? JSONSerialization.data(withJSONObject: json, options: [.fragmentsAllowed, .withoutEscapingSlashes]))
                    .map { String(decoding: $0, as: UTF8.self) } ?? body
                reply(.success(["site": site, "route": name, "url": url.absoluteString, "status": status, "data": json, "text": text]))
            }
        },
    ]
}
