// The unit tier: properties of Umbra's pure functions over seeded random inputs, compiled with
// Sources/*.swift minus main.swift by tests/test_units.py. SEED picks the inputs; a failure prints
// the property and its first counterexample. The last line is a digest of outputs that must not
// depend on the process's hash seed: test_units.py compares it across runs.
import CryptoKit
import Foundation

var args: [String] = []  // main.swift's global, which some sources read

struct Rng {
    var s: UInt64
    mutating func next() -> UInt64 {
        s &+= 0x9E3779B97F4A7C15
        var z = s
        z = (z ^ (z >> 30)) &* 0xBF58476D1CE4E5B9
        z = (z ^ (z >> 27)) &* 0x94D049BB133111EB
        return z ^ (z >> 31)
    }
    mutating func int(_ n: Int) -> Int { Int(next() % UInt64(n)) }
    mutating func pick<T>(_ a: [T]) -> T { a[int(a.count)] }
    mutating func shuffled<T>(_ a: [T]) -> [T] {
        var a = a
        for i in stride(from: a.count - 1, to: 0, by: -1) { a.swapAt(i, int(i + 1)) }
        return a
    }
}

let seed = UInt64(ProcessInfo.processInfo.environment["SEED"] ?? "1") ?? 1
var r = Rng(s: seed)
var failed: [String: (count: Int, example: String)] = [:]
var digest = SHA256()

func check(_ ok: Bool, _ property: String, _ example: @autoclosure () -> String) {
    guard !ok else { return }
    failed[property] = ((failed[property]?.count ?? 0) + 1, failed[property]?.example ?? example())
}

func record(_ value: Any) { digest.update(data: canonical(value)) }

func queryItems(_ url: URL) -> [[String]] {
    (URLComponents(url: url, resolvingAgainstBaseURL: false)?.percentEncodedQueryItems ?? []).map { [$0.name, $0.value ?? ""] }
}

func aliasIdempotentAndInCharset() {
    let chars = Array("abcXYZ09_-.~ %/?#[]&=+@:é\u{0}")
    for _ in 0..<5000 {
        let s = String((0..<r.int(80)).map { _ in r.pick(chars) })
        let a = alias(s)
        check(alias(a) == a, "alias is idempotent", s)
        check(a.count <= 64 && a.allSatisfy { $0.isASCII && ($0.isLetter || $0.isNumber || "_.-".contains($0)) }, "alias is in charset", s)
    }
}

func learnedResolveRoundTrip() {
    let segs = ["courses", "users", "api", "v2", "123", "4567", "a1b2c3d4e5f6a7b8", "x", "items", "%E2%9C%93", "ab;jsessionid=9"]
    let names = ["page", "per_page", "include[]", "sort", "q", "filter[state]", "token", "a%20b"]
    let values = ["1", "a b", "x%2By", "", "%E2%9C%93", "a=b"]
    for _ in 0..<3000 {
        var text = "https://ex.com/" + (0..<r.int(5)).map { _ in r.pick(segs) }.joined(separator: "/")
        let query = (0..<r.int(4)).map { _ in "\(r.pick(names))=\(r.pick(values).addingPercentEncoding(withAllowedCharacters: .alphanumerics) ?? "")" }
        if !query.isEmpty { text += "?" + query.joined(separator: "&") }
        guard let url = URL(string: text), let (_, route) = learned(url), !route.examples.values.contains("") else { continue }
        guard case .success(let back) = resolve(route, route.examples) else { check(false, "resolve takes learned examples", text); continue }
        var want = URLComponents(url: url, resolvingAgainstBaseURL: false)!
        want.percentEncodedQueryItems = (want.percentEncodedQueryItems ?? []).filter { !secret($0.name) }
        if want.percentEncodedQueryItems?.isEmpty == true { want.percentEncodedQuery = nil }
        want.percentEncodedPath = want.percentEncodedPath.replacingOccurrences(of: ";jsessionid=9", with: "")
        check(back.absoluteString == want.string!, "learned -> resolve round trip", "\(text) => \(back.absoluteString)")
    }
}

func resolveStaysOnRoute() {
    let route = learned(URL(string: "https://ex.com/api/v1/courses/123/users/456?page=1")!)!.route
    let evil = ["..", ".", "/", "a/b", "../x", "%2e%2e", "?x=1", "#f", "@evil.com", "a b", "é", "%", "\\", "//evil.com", ":80", "a;b"]
    for _ in 0..<3000 {
        var given: [String: Any] = [:]
        for key in route.examples.keys { given[key] = (0..<1 + r.int(3)).map { _ in r.pick(evil) }.joined() }
        if r.int(2) == 0 { given[r.pick(["page", "x", "page[]", "a b"])] = r.pick(evil) }
        guard case .success(let url) = resolve(route, given) else { continue }
        let path = URLComponents(url: url, resolvingAgainstBaseURL: false)!.percentEncodedPath
        check(url.host == "ex.com" && url.scheme == "https" && path.split(separator: "/", omittingEmptySubsequences: false).count == 7,
              "resolve keeps scheme, host and segments", "\(given) -> \(url.absoluteString)")
    }
}

/// Names that alias alike (a b, a_b, a+b) never share a parameter: each offered parameter sets one
/// learned name, shows that name's defaults, and the same route always offers the same ones.
func queryParametersAreDistinct() {
    let names = ["a%20b", "a_b", "a+b", "a%5Fb", "sort%5B%5D", "sort", "a.b", "a-b", "page", "include%5B%5D", "include", "q"]
    for _ in 0..<2000 {
        var query: [String] = []
        for name in r.shuffled(names).prefix(2 + r.int(3)) {
            for _ in 0..<1 + r.int(2) { query.append(name + "=" + r.pick(["1", "2", "x", "y%20z"])) }
        }
        let route = learned(URL(string: "https://ex.com/api/items?" + r.shuffled(query).joined(separator: "&"))!)!.route
        let schema = routeSchema(route)
        for _ in 0..<3 {
            let again = Route(url: route.url, query: route.query.map { [String($0[0]), String($0[1])] }, examples: [:])
            check(canonical(routeSchema(again)) == canonical(schema), "routeSchema is deterministic", "\(route.query)")
        }
        let properties = (schema["properties"] as! [String: Any]).filter { !["records", "fields"].contains($0.key) }
        var owners: [String: String] = [:]
        for (key, property) in properties {
            guard case .success(let url) = resolve(route, [key: "ZZ"]) else { check(false, "an offered parameter resolves", "\(key) \(route.query)"); continue }
            let sent = queryItems(url)
            let changed = Set(route.query.map { $0[0] }).filter { name in
                sent.filter { $0[0] == name }.map { $0[1] } != route.query.filter { $0[0] == name }.map { $0[1] }
            }
            check(changed.count == 1, "a parameter sets exactly one learned name", "\(key) \(route.query) -> \(sent)")
            guard let name = changed.first else { continue }
            check(sent.filter { $0[0] == name }.map { $0[1] } == ["ZZ"], "a parameter replaces its name's values", "\(key) \(route.query) -> \(sent)")
            let defaults = route.query.filter { $0[0] == name }.map { $0[1].removingPercentEncoding ?? $0[1] }.joined(separator: ", ")
            check((property as! [String: Any])["description"] as? String == "Default \(defaults)", "a parameter shows its own name's defaults",
                  "\(key) sets \(name) \(route.query) but says \(property)")
            check(owners.updateValue(key, forKey: name) == nil, "two parameters set one name", "\(name) \(route.query)")
        }
        if case .success(let url) = resolve(route, [:]) {
            check(queryItems(url) == route.query, "resolve without values sends every learned name", "\(route.query) -> \(url)")
        }
    }
}

func recordKeysDistinct() {
    for _ in 0..<2000 {
        let rows: [[String: Any]] = (0..<1 + r.int(6)).map { _ in
            var row: [String: Any] = [:]
            if r.int(4) > 0 { row["id"] = r.pick([1, 2, "1", "2", "", "1#x"] as [Any]) }
            row["v"] = r.int(3)
            return row
        }
        let keys = recordKeys(rows, RecordShape(path: [], key: r.pick(["id", "v", nil]), fields: [:]))
        check(Set(keys).count == Set(rows.map { canonical($0) }).count, "recordKeys distinct iff rows distinct", "\(rows) -> \(keys)")
    }
}

func inferShapeProperties() {
    // Past the 64-field cap the kept fields must not depend on the order a dictionary lists them in.
    let names = (0..<90).map { "f\($0)" } + ["id", "item_id", "zz_id"]
    let rows = { (order: [String]) -> [[String: Any]] in
        (0..<3).map { i in
            var row: [String: Any] = [:]
            for name in order { row[name] = name == "id" ? "\(i)" : i }
            return row
        }
    }
    let first = inferShape(rows(names), route: "items")!
    for _ in 0..<50 {
        let shape = inferShape(rows(r.shuffled(names)), route: "items")!
        check(shape == first, "inferShape is deterministic", "kept \(shape.fields.count) fields, first missing \(names.first { shape.fields[$0] == nil } ?? "-")")
    }
    record(["fields": first.fields, "key": first.key ?? ""])
    check(first.fields.keys.sorted() == Array(names.sorted().prefix(64)), "inferShape keeps the first 64 field names", "\(first.fields.keys.sorted())")
    let nulls = inferShape([["id": 1, "a": NSNull(), "b": NSNull()], ["id": 2, "a": "x", "b": NSNull()]], route: "items")!
    check(nulls.fields == ["id": "number", "a": "string"], "a null gives a field no type", "\(nulls.fields)")
    // A learned shape holds while its rows share a field with it; else the rows are found again.
    let learned = RecordShape(path: ["data"], key: "id", fields: ["id": "number", "name": "string"], list: true)
    let kept = answerRows(["data": [["id": 1, "name": "a", "extra": true]]], learned, route: "items")
    check(kept?.shape == learned, "a learned shape holds while its rows share a field", "\(String(describing: kept?.shape))")
    let moved = answerRows(["data": [["x": 1]], "items": [["id": 1, "name": "a"]]], learned, route: "items")
    check(moved?.shape.path == ["items"], "rows that share no field with the learned shape are found again", "\(String(describing: moved?.shape))")
    for _ in 0..<2000 {
        let list: [[String: Any]] = (0..<1 + r.int(5)).map { _ in
            var row: [String: Any] = ["v": r.int(3)]
            if r.int(5) > 0 { row["id"] = r.pick([1, 2, 3, "a", "", 2.5] as [Any]) }
            if r.int(2) == 0 { row["item_id"] = r.int(4) }
            return row
        }
        let json: Any = r.int(2) == 0 ? list : ["data": list]
        guard let shape = inferShape(json, route: "items"), let key = shape.key, let found = records(json, shape) else { continue }
        let values = found.map { $0[key].map { "\($0)" } ?? "" }
        check(!values.contains("") && Set(values).count == found.count, "an inferred key is unique over its rows", "\(json) keyed by \(key)")
    }
}

func parseRoundTrip() {
    let texts = ["a", "-1", "--x", "a=b", "", "1.5", "é", "true"]
    for command in registry {
        for _ in 0..<50 {
            var flags: [String] = [], bare: [String] = [], want: [String: Any] = [:]
            var positional = true  // bare words fill positionals in order, so stop at the first one given as a flag
            for p in parameters(command) {
                guard p.required || r.int(2) == 0 else { if p.positional { positional = false }; continue }
                var words: [String] = []
                switch p.kind {
                case .boolean:
                    let v = r.int(2) == 0
                    words = v ? [r.pick(["--\(p.name)", "--\(p.name)=true", "--\(p.name)=yes", "--\(p.name)=1", "--\(p.name)=True"])]
                        : [r.pick(["--\(p.name)=false", "--\(p.name)=no", "--\(p.name)=0", "--\(p.name)=FALSE"])]
                    want[p.name] = v
                case .number:
                    let v = Double(r.int(100))
                    words = ["--\(p.name)", "\(v)"]
                    want[p.name] = v
                case .string:
                    let v = r.pick(texts)
                    if positional, p.positional, !v.hasPrefix("--"), r.int(2) == 0 { bare.append(v); want[p.name] = v; continue }
                    words = ["--\(p.name)=\(v)"]
                    want[p.name] = v
                case .array:
                    let v = [r.pick(texts), r.pick(texts)]
                    words = v.flatMap { ["--\(p.name)=\($0)"] }
                    want[p.name] = v
                }
                if p.positional { positional = false }
                flags += words
            }
            let argv = bare + flags
            switch parseArguments(command, argv) {
            case .failure(let e): check(false, "parseArguments round trip", "\(command.name) \(argv): \(e.message)")
            case .success(let got): check(canonical(got) == canonical(want), "parseArguments round trip", "\(command.name) \(argv) -> \(got)")
            }
        }
    }
    for command in registry {
        let required = command.params.filter(\.required).map { "--\($0.name)=\($0.kind == .number ? "1" : "a")" }
        for p in parameters(command) where p.kind == .boolean {
            for typo in ["ture", "flase", "on", "off", "2", ""] {
                guard case .failure(let e) = parseArguments(command, required + ["--\(p.name)=\(typo)"]) else {
                    check(false, "a boolean flag refuses a word that isn't a boolean", "\(command.name) --\(p.name)=\(typo)"); continue
                }
                check(e.code == 64 && e.message.contains("--\(p.name)"), "a boolean flag refuses a word that isn't a boolean", "\(command.name) --\(p.name)=\(typo): \(e.message)")
            }
        }
    }
}

func exploreSkips() {
    let start = URL(string: "https://ex.com/courses")!
    let safe = ["courses", "users", "grades", "modules", "items", "news", "people", "calendar", "inbox", "topics", "123", "page2"]
    let actions = ["logout", "log/out", "sign-out", "Log_Off", "delete", "deleteItem", "remove", "unsubscribe", "pay", "checkout", "confirm",
                   "vote", "approve", "cancel", "archive", "destroy", "reset", "transfer", "masquerade", "like", "follow", "close", "join", "markread"]
    let secrets = ["access_token", "csrf", "authenticity_token", "_wpnonce", "sesskey", "PHPSESSID", "X-Amz-Signature", "apikey", "jwt", "client_secret"]
    let hosts = ["evil.com", "ex.com.evil.com", "sub.ex.com", "ex.co", "127.0.0.1", "ex.com:8443"]
    func path() -> String { (0..<r.int(3)).map { _ in r.pick(safe) }.joined(separator: "/") }
    for _ in 0..<3000 {
        let page = URL(string: "https://ex.com/\(path())?page=\(r.int(9))")!
        check(skip(page, from: start, filter: nil) == nil, "explore follows a plain page", page.absoluteString)
        let off = URL(string: "https://\(r.pick(hosts))/\(path())")!
        check(skip(off, from: start, filter: nil) == "off-site", "explore skips another host", off.absoluteString)
        check(refuse(off, from: start) != nil, "explore refuses a redirect to another host", off.absoluteString)
        let action = r.pick(actions)
        let acting = URL(string: r.pick(["https://ex.com/\(path())/\(action)", "https://ex.com/\(path())?do=\(action)", "https://ex.com/\(path())?\(action)=1"]))!
        check(skip(acting, from: start, filter: nil) == "action", "explore skips an action", acting.absoluteString)
        check(refuse(acting, from: start) == "action", "explore refuses a redirect to an action", acting.absoluteString)
        let keyed = URL(string: "https://ex.com/\(path())?\(r.pick(secrets))=abc")!
        check(skip(keyed, from: start, filter: nil) == "action", "explore skips a link carrying a secret", keyed.absoluteString)
        check(refuse(keyed, from: start) == "action", "explore refuses a redirect carrying a secret", keyed.absoluteString)
    }
}

/// Three checks of a credential-like name: act refuses to fill credential(), learn drops query
/// values with secret(), and learn-forms refuses a whole form with a field matching formsJS's OTP.
/// They differ by design only as listed, each with its reason; anything else is a drift.
func credentialChecksAgree() {
    let source = formsJS.split(separator: "\n").first { $0.hasPrefix("const OTP = /") }!
    let pattern = String(source.dropFirst("const OTP = /".count).dropLast("/i;".count))
    let otp = try! NSRegularExpression(pattern: pattern, options: .caseInsensitive)
    func isOTP(_ name: String) -> Bool {
        let split = name.replacingOccurrences(of: "([a-z0-9])([A-Z])", with: "$1 $2", options: .regularExpression)  // formsJS's words()
        return otp.firstMatch(in: "\(split) ", range: NSRange(location: 0, length: split.utf16.count + 1)) != nil
    }
    // name → (credential, secret, otp) where they differ.
    let intended: [String: (Bool, Bool, Bool)] = [
        // A form's code, state or key field is a coupon or an address; as a query value it may be an OAuth code.
        "code": (false, true, false), "state": (false, true, false), "key": (false, true, false), "coupon_code": (false, false, false),
        // A form's PIN is a credential; a query's pin (?pin=true, pinned posts) is a page option.
        "pin": (true, false, false),
        // The OTP check refuses the whole form at learn time, so act never sees these fields; credential() is
        // the second line for words act's help names (otp, mfa, totp, passcode).
        "otp": (true, true, true), "mfa": (true, false, true), "totp": (true, false, true),
        "2fa": (false, false, true), "one_time_code": (false, false, true), "verification_code": (false, false, true), "verifyCode": (false, false, true),
        "mfa_code": (true, false, true),
        // A camelCase field name is split into words before the OTP check, and a passcode is never learned.
        "otpCode": (true, false, true), "passcode": (true, true, true),
        // Credentials the OTP check leaves to learn-forms' password-type and autocomplete checks.
        "password": (true, true, false), "passwd": (true, true, false), "pass": (true, true, false), "token": (true, true, false),
        "access_token": (true, true, false), "csrf_token": (true, true, false), "PHPSESSID": (true, true, false), "sessionid": (true, true, false),
        "session": (true, true, false), "sid": (true, true, false), "auth": (true, true, false), "ticket": (true, true, false),
        "sig": (true, true, false), "signature": (true, true, false), "nonce": (true, true, false), "jwt": (true, true, false),
        "apikey": (true, true, false), "api_key": (true, true, false), "client_secret": (true, true, false), "authToken": (true, true, false),
        "session_id": (true, true, false), "user_sid": (true, true, false), "x-auth": (true, true, false), "sessionToken": (true, true, false),
        "credentials": (true, true, false), "code_verifier": (true, true, false),
        // An empty query name can't be replayed under a name.
        "": (false, true, false),
    ]
    let plain = ["email", "username", "name", "q", "page", "zip", "address", "keyword", "stateful", "author", "side", "signal",
                 "pinned", "passage", "otpaddress", "ticketing", "codename", "per_page", "sort", "include[]"]
    for name in intended.keys.sorted() + plain {
        let got = (credential(name), secret(name), isOTP(name))
        let want = intended[name] ?? (false, false, false)
        check(got == want, "credential checks differ only as listed", "\(name): credential \(got.0) secret \(got.1) otp \(got.2)")
    }
}

/// `query` runs one read on a read-only connection with an authorizer: nothing that writes, attaches
/// or changes settings gets through, and the database files stay byte for byte the same.
func sqlOnlyReads() {
    guard let name = ProcessInfo.processInfo.environment["UMBRA_PROFILE"], name.hasPrefix("unit-") else {
        return check(false, "the SQL check runs under a unit- profile", "UMBRA_PROFILE=\(ProcessInfo.processInfo.environment["UMBRA_PROFILE"] ?? "")")
    }
    _ = try? selectRows("select 1", limit: 1, seconds: 1)  // creates the profile's database
    func state() -> [String] {
        let dir = databaseFile.deletingLastPathComponent()
        // -shm is the WAL index every reader rewrites (macOS 15's SQLite does on each read); the data is the database and its WAL.
        let files = (try? FileManager.default.contentsOfDirectory(atPath: dir.path)
            .filter { $0.hasPrefix(databaseFile.lastPathComponent) && !$0.hasSuffix("-shm") }.sorted()) ?? []
        return files.map { $0 + " " + SHA256.hash(data: (try? Data(contentsOf: dir.appendingPathComponent($0))) ?? Data()).description }
    }
    let reads = ["select 1", "select * from meta", "with x as (select 1) select * from x", "values(1)", "pragma table_info(meta)",
                 "select * from sqlite_master", "select 1;", "select 1; -- x", "/* */ select 1", "  \n select 1", "select * from pragma_table_info('meta')",
                 "select (with recursive c(n) as (select 1 union all select n+1 from c where n<1000) select count(*) from c)"]
    let writes = ["with x as (insert into meta values('a','b') returning *) select * from x", "insert into meta values('z','z')",
                  "update meta set value='q'", "delete from meta", "drop table meta", "create table t(a)", "create temp table t(a)",
                  "attach 'x.db' as x", "attach ':memory:' as m", "detach x", "pragma writable_schema=1", "pragma journal_mode=delete",
                  "pragma user_version=5", "vacuum", "vacuum into '/tmp/umbra-unit-vacuum.db'", "reindex", "analyze", "begin", "commit",
                  "savepoint s", "select load_extension('x')", "select writefile('x','y')", "explain insert into meta values('e','e')",
                  "replace into meta values('id','x')", "select 1; insert into meta values('w','w')", "create view v as select 1",
                  "create trigger g after insert on meta begin select 1; end", "insert or replace into meta select 'id', 'y'",
                  "update meta set value = (select 1) where name = 'id'", "pragma foreign_keys=off", "select * from pragma_journal_mode('delete')"]
    for sql in reads { do { _ = try selectRows(sql, limit: 5, seconds: 2) } catch { check(false, "query reads", "\(sql): \(error)") } }
    let before = state()
    check(!before.isEmpty, "the SQL check has a database", databaseFile.path)
    for sql in writes {
        let accepted = (try? selectRows(sql, limit: 5, seconds: 2)) != nil
        check(!accepted, "query refuses a writing statement", sql)
        check(state() == before, "a refused statement leaves the database unchanged", sql)
    }
    check(!FileManager.default.fileExists(atPath: "/tmp/umbra-unit-vacuum.db"), "vacuum into wrote nothing", "")
}

func loginPageNames() {
    let cases: [(String, [String], String?)] = [
        ("github.com", ["", "GitHub: Let's build from here · GitHub"], "GitHub"),
        ("linkedin.com", ["LinkedIn", "LinkedIn: Log In or Sign Up"], "LinkedIn"),
        ("canvas.ubc.ca", ["", "Canvas LMS"], "Canvas"),
        ("news.ycombinator.com", ["", "Hacker News"], nil),  // nothing in its name spells the domain: the host's own is used
        ("example.com", ["", "Example Domain"], "Example"),
        ("shop.test", ["", "Welcome to the best shop on the whole internet, really"], "shop"),
        ("acme.io", ["", ""], nil),
        ("acme.io", ["", "A title far too long to be anyone's name for a site"], nil),
        ("acme.io", ["Twenty-four letters long", ""], "Twenty-four letters long"),
        ("acme.io", ["Twenty-five letters long.", ""], nil),
    ]
    for (domain, texts, want) in cases {
        let got = LoginPage.name(domain, texts)
        check(got == want, "a site is named as it names itself", "\(domain) \(texts) -> \(String(describing: got)), want \(String(describing: want))")
    }
    check(LoginPage.address("bbc", used: ["news.example", "bbc.co.uk"])?.host == "bbc.co.uk", "a bare name is a site agents used by that name", "bbc")
    check(LoginPage.address("GitHub", used: ["gist.github.com"])?.absoluteString == "https://github.com/", "a bare name no used site starts with is its .com", "GitHub")
    check(LoginPage.address("shop.test/login", used: ["shop.test"])?.path == "/login", "an address is taken as typed", "shop.test/login")
    check(LoginPage.address("localhost", used: ["http://localhost:8811"])?.absoluteString.hasPrefix("http://localhost:8811") == true, "a used site keeps its scheme and port", "localhost")
    for _ in 0..<200 {
        let label = String((0..<(3 + r.int(8))).map { _ in r.pick(Array("abcdefghij")) })
        let title = r.pick(["", "Welcome", "Home | \(label.uppercased())", "\(label) — the app"])
        let got = LoginPage.name(label + ".com", ["", title])
        check(got == nil || got!.count <= 24 || got!.lowercased().filter(\.isLetter) == label, "a name is the site's own or short", "\(label) \(title) -> \(got ?? "nil")")
    }
}

func siteFieldsHelped() {
    let fields = Mirror(reflecting: Site(name: "a", domain: "a.test", login: "https://a.test/login")).children.compactMap(\.label)
    check(fields == siteFields.map(\.name), "every sites.json field has a help line, in declaration order", "\(fields) against \(siteFields.map(\.name))")
    check(siteFields.allSatisfy { !$0.help.isEmpty && !$0.help.hasSuffix(".") }, "a field's help is one clause", "\(siteFields)")
}

/// Each decision LoginPage makes without a page: what typed text names, which link is the sign-in, and
/// when a landed page is a sign-in wall. A case per boundary, so a flipped comparison changes an answer.
func loginPageDecisions() {
    for (text, want) in [("example.com", true), ("Example.COM", true), ("localhost", true), ("127.0.0.1", true), ("example.co", true),
                         ("example.c", false), ("example", false), ("example.c0", false), ("", false), ("a b", false),
                         ("https://intranet", false), ("https://example.c", false), ("https://example.c0", false)] {
        check(LoginPage.complete(text) == want, "complete names a whole host", "\(text): \(!want)")
    }
    for (text, used, want) in [("github", [String](), "https://github.com/"), ("bbc", ["https://news.example.org/", "https://bbc.co.uk/news"], "https://bbc.co.uk/news"),
                               ("bbc", ["https://www.bbc.co.uk/"], "https://bbc.com/"), ("example.com/login", [], "https://example.com/login")] {
        let got = LoginPage.address(text, used: used)?.absoluteString
        check(got == want, "address reads a bare name as a used site or its .com", "\(text): \(got ?? "nil")")
    }
    let shop = Site(name: "shop", domain: "shop.test", login: "https://shop.test/login")
    let base = URL(string: "https://shop.test/")!
    let pages: [(String, String?)] = [
        (#"<a href="/account">Sign in</a>"#, "https://shop.test/account"),
        (#"<a href="/x">Help with sign in</a><a href="/y">Log in</a>"#, "https://shop.test/y"),
        (#"<a href="/x">Please sign in here</a>"#, "https://shop.test/x"),
        (#"<a href="/login">Account</a>"#, "https://shop.test/login"),
        (#"<a href="/about">About</a>"#, nil),
        (#"<a href="/signup">Sign up</a><a href="/forgot">Forgot? Sign in</a>"#, nil),
        (#"<a href="/register/login">Log in</a>"#, nil),
        (#"<a href="/a">Sign in</a><a href="https://other.test/login">Log in</a>"#, "https://other.test/login"),
        (#"<a href="https://other.test/x">Sign in</a><a href="/account">Sign in</a>"#, "https://shop.test/account"),
        (#"<a href="/a">Sign in</a><a href="/b">Sign in</a>"#, "https://shop.test/a"),
        (#"<a href="https://accounts.google.com/x">Sign in</a>"#, nil),
        (#"<a href="mailto:a@shop.test">Sign in</a>"#, nil),
        (#"<a href="/a" aria-label="Log in"><img></a>"#, "https://shop.test/a"),
    ]
    for (html, want) in pages {
        let got = LoginPage.signIn(in: html, base: base, shop)?.absoluteString
        check(got == want, "signIn picks the likeliest sign-in link", "\(html): \(got ?? "nil")")
    }
    let sso = Site(name: "work", domain: "work.test", login: "https://idp.test/saml/start")
    for (url, want) in [("https://work.test/home", true), ("https://app.work.test/", true), ("https://idp.test/saml/start?x=1", true),
                        ("https://idp.test/other", false), ("https://elsewhere.test/saml/start", false)] {
        check(LoginPage.lists(sso, URL(string: url)!) == want, "lists: the site's domain or its login page", url)
    }
    for (url, want) in [("https://shop.test/login?next=/", true), ("https://shop.test/login#top", true), ("http://shop.test/login", false),
                        ("https://www.shop.test/login", false), ("https://shop.test:8443/login", false), ("https://shop.test/logins", false)] {
        check(LoginPage.isLoginPage(shop, URL(string: url)!) == want, "isLoginPage: origin and path", url)
    }
    check(!LoginPage.isLoginPage(Site(name: "x", domain: "x.test", login: ""), URL(string: "https://x.test/")!), "isLoginPage: no login page, no match", "")
    var checked = shop
    checked.cookie = "sid"
    let walls: [(Site, String, Bool, Bool, Bool)] = [
        (checked, "https://shop.test/home", true, false, true), (checked, "https://shop.test/login", false, true, true),
        (checked, "https://shop.test/login", false, false, false), (checked, "https://shop.test/home", false, true, false),
        (shop, "https://shop.test/home", true, false, false), (shop, "https://shop.test/login", true, false, true),
        (shop, "https://shop.test/oauth/authorize", true, false, true), (shop, "https://shop.test/login", false, true, false),
    ]
    for (site, url, password, redirected, want) in walls {
        let got = LoginPage.looksSignedOut(site, URL(string: url)!, passwordShown: password, redirected: redirected)
        check(got == want, "looksSignedOut", "\(site.checkable ? "checkable" : "unchecked") \(url) password=\(password) redirected=\(redirected): \(got)")
    }
}

/// Every profile's daemon and the CLI save updates.json: no writer's change may erase another's.
func updatesKeepEveryChange() {
    let file = Updates.file
    guard environment["UMBRA_UPDATES_STATE"] == file.path else { return check(false, "test_units.py points updates.json elsewhere", file.path) }
    try? FileManager.default.removeItem(at: file)
    defer { try? FileManager.default.removeItem(at: file); try? FileManager.default.removeItem(at: file.deletingLastPathComponent().appendingPathComponent(".\(file.lastPathComponent).lock")) }
    DispatchQueue.concurrentPerform(iterations: 8) { writer in
        for n in 0..<25 { Updates.save { $0["w\(writer)-\(n)"] = n } }
    }
    let kept = Updates.state().count
    check(kept == 200, "concurrent saves keep all 200 changes", "kept \(kept)")
}

/// A pasted login link comes out as the link alone: no quotes, brackets or Markdown around it, one
/// scheme, and no tracking parameters, with every other parameter kept in order.
func loginLinksClean() {
    for (paste, want) in [("https://ex.com/login?utm_source=mail&utm_medium=x", "https://ex.com/login"),
                          ("[log in](https://https://ex.com/login?next=/a&utm_campaign=b&gclid=1)", "https://ex.com/login?next=/a"),
                          ("<https://ex.com/login?fbclid=z&a=1&mc_eid=2&b=2>", "https://ex.com/login?a=1&b=2"),
                          ("\"https://ex.com/login?msclkid=q\"", "https://ex.com/login"),
                          ("https://ex.com/login?utmost=1&UTM_Source=2", "https://ex.com/login?utmost=1"),
                          ("https://ex.com/login?next=https%3A%2F%2Fex.com%2F%3Futm_source%3Dx", "https://ex.com/login?next=https%3A%2F%2Fex.com%2F%3Futm_source%3Dx"),
                          ("Sign in at https://ex.com/sso#utm_source=x", "https://ex.com/sso#utm_source=x"),
                          ("open https://ex.com/login?utm_source=a, then https://other.test/x", "https://ex.com/login")] {
        check(webLink(paste)?.absoluteString == want, "a pasted login link loses its tracking parameters", "\(paste) -> \(webLink(paste)?.absoluteString ?? "nil")")
    }
}

/// Doctor's judgment of what it saw: each known problem from its evidence alone, each fix naming the
/// site, and the exit code of the most severe. A case per problem and per boundary.
func doctorFindings() {
    let good = Site(name: "Shop", domain: "shop.test", login: "https://shop.test/login", cookie: "sess")
    let soon = Date().addingTimeInterval(86_400)
    func healthy() -> Checkup {
        var seen = Checkup(sitesPath: "/x/sites.json", sites: [good])
        seen.copies = [Copy(path: "/bin/a/umbra", target: "/Apps/Umbra.app/Contents/MacOS/umbra")]
        seen.apps = ["/Apps/Umbra.app"]
        seen.cookies = ["Shop": [CheckupCookie(name: "sess", expires: soon)]]
        seen.page = CheckupPage(url: "https://example.com/", status: 200)
        return seen
    }
    func codes(_ seen: Checkup) -> [String] { findings(seen).map(\.problem.rawValue) }
    check(findings(healthy()).isEmpty && exitCode(findings(healthy())) == 0, "a healthy install has no finding and exits 0", "\(codes(healthy()))")

    var seen = healthy(); seen.sitesError = "key 'login' not found"; seen.sites = []; seen.cookies = [:]
    check(codes(seen) == ["sites-file"] && exitCode(findings(seen)) == 78, "a sites file that doesn't parse is sites-file, exit 78", "\(codes(seen))")
    check(findings(seen).first?.evidence.contains("key 'login' not found") == true, "sites-file names the bad key", "\(findings(seen))")

    for (domain, login, want) in [("https", "https://https://shop.test/login", "domain-is-scheme"), ("http", "https://shop.test/login", "domain-is-scheme"),
                                  ("shop.test", "https://https://shop.test/login", "domain-is-scheme"), ("shop.test", "https://shop.test/login https://x.test", "domain-is-scheme"),
                                  ("shop.test/login", "https://shop.test/login", "site-entry"), ("https://shop.test", "https://shop.test/login", "domain-is-scheme"),
                                  ("shop.test", "shop.test/login", "site-entry"), ("shop.test", "ftp://shop.test/", "site-entry"),
                                  ("shop.test:8080", "https://shop.test/login", "site-entry"), ("shop.test", "http://shop.test/login", ""),
                                  ("127.0.0.1", "http://127.0.0.1:8080/login", ""), ("a.shop.test", "https://a.shop.test/", "")] {
        var seen = healthy()
        seen.sites = [Site(name: "Shop", domain: domain, login: login, cookie: "sess")]
        let got = codes(seen)
        check(got == (want.isEmpty ? [] : [want]), "an entry's domain and login are checked", "\(domain) \(login): \(got)")
        if !want.isEmpty { check(exitCode(findings(seen)) == 78, "a bad entry exits 78", "\(domain) \(login)") }
    }
    seen = healthy(); seen.sites = [Site(name: "Shop", domain: "https", login: "https://https://shop.test/login?utm_source=x", cookie: "sess")]
    let scheme = findings(seen).first
    check(scheme?.fix.first?.contains("Remove Account") == true, "a mangled entry is removed first", "\(scheme?.fix ?? [])")
    check(scheme?.fix.contains { $0.contains("umbra sign-in 'https://shop.test/login' --save 'Shop'") } == true, "and added again with its clean link", "\(scheme?.fix ?? [])")

    seen = healthy(); seen.sites = [Site(name: "Shop", domain: "shop.test", login: "https://shop.test/login")]; seen.cookies = [:]
    check(codes(seen) == ["no-check"] && exitCode(findings(seen)) == 3, "a site with neither cookie nor probe is no-check, exit 3", "\(codes(seen))")
    seen.sites = [Site(name: "Shop", domain: "shop.test", login: "https://shop.test/login", probe: "/me")]
    check(codes(seen).isEmpty, "a probe is a check", "\(codes(seen))")

    seen = healthy(); seen.copies = []
    check(codes(seen) == ["not-on-path"] && exitCode(findings(seen)) == 1, "no umbra on PATH is not-on-path, exit 1", "\(codes(seen))")
    seen = healthy(); seen.copies.append(Copy(path: "/bin/b/umbra", target: nil))
    check(codes(seen) == ["wrong-copy"] && exitCode(findings(seen)) == 1, "a link into a moved app is wrong-copy", "\(codes(seen))")
    check(findings(seen).first?.evidence.contains("/bin/b/umbra") == true, "wrong-copy names the broken link", "\(findings(seen))")
    seen = healthy(); seen.copies.append(Copy(path: "/bin/b/umbra", target: "/Old/Umbra.app/Contents/MacOS/umbra"))
    check(codes(seen) == ["wrong-copy"], "two different copies on PATH is wrong-copy", "\(codes(seen))")
    seen = healthy(); seen.copies.append(Copy(path: "/bin/b/umbra", target: "/Apps/Umbra.app/Contents/MacOS/umbra"))
    check(codes(seen).isEmpty, "two links to one copy are one copy", "\(codes(seen))")
    seen = healthy(); seen.apps.append("/Volumes/x/Umbra.app")
    check(codes(seen) == ["wrong-copy"], "two installed apps is wrong-copy", "\(codes(seen))")

    for (code, status, want) in [(NSURLErrorCannotFindHost, nil, "page-network"), (NSURLErrorCannotConnectToHost, nil, "page-network"),
                                 (NSURLErrorNotConnectedToInternet, nil, "page-network"), (NSURLErrorTimedOut, nil, "page-network"),
                                 (NSURLErrorSecureConnectionFailed, nil, "page-network"), (NSURLErrorBadURL, nil, "bad-link"),
                                 (NSURLErrorUnsupportedURL, nil, "bad-link"), (nil, 400, "bad-link"), (nil, 404, "bad-link"), (nil, 410, "bad-link"), (nil, 499, "bad-link"),
                                 (nil, 399, ""), (nil, 200, ""), (nil, 500, "page-network"), (nil, 503, "page-network")] as [(Int?, Int?, String)] {
        var seen = healthy()
        seen.page = CheckupPage(url: "http://127.0.0.1:9/", error: code.map { NSError(domain: NSURLErrorDomain, code: $0) }, status: status)
        check(codes(seen) == (want.isEmpty ? [] : [want]), "a page load is judged by how it failed", "\(String(describing: code)) \(String(describing: status)): \(codes(seen))")
        if !want.isEmpty { check(exitCode(findings(seen)) == 4, "a page that couldn't load exits 4", want) }
    }
    seen = healthy(); seen.page = nil
    check(codes(seen).isEmpty, "a page not loaded is no finding", "\(codes(seen))")

    seen = healthy(); seen.sites = [Site(name: "Shop", domain: "shop.test", login: "https://shop.test/login", cookie: "sess", keepSignedIn: true)]
    seen.keepLog = ["Shop": "2026-12-13T07:00:00Z Shop: couldn't check (HTTP 503)"]
    check(codes(seen) == ["couldnt-check"] && exitCode(findings(seen)) == 4, "a couldn't-check last visit is couldnt-check, exit 4", "\(codes(seen))")
    check(findings(seen).first?.evidence.contains("HTTP 503") == true, "couldnt-check quotes the log line", "\(findings(seen))")
    seen.keepLog = ["Shop": "2026-12-13T07:00:00Z Shop: signed in"]
    check(codes(seen).isEmpty, "a signed-in last visit is no finding", "\(codes(seen))")

    seen = healthy(); seen.cookies = ["Shop": [CheckupCookie(name: "sess", expires: nil)]]
    check(codes(seen) == ["session-expiry"] && exitCode(findings(seen)) == 3, "a session-only sign-in cookie is session-expiry, exit 3", "\(codes(seen))")
    check(findings(seen).first?.fix.contains { $0.contains("\"keepSession\": true") } == true, "its fix is keepSession", "\(findings(seen))")
    for keep in [Site(name: "Shop", domain: "shop.test", login: "https://shop.test/login", cookie: "sess", keepSession: true),
                 Site(name: "Shop", domain: "shop.test", login: "https://shop.test/login", cookie: "sess", keepSignedIn: true)] {
        seen.sites = [keep]
        check(codes(seen).isEmpty, "keepSession, or keepSignedIn which implies it, keeps a session cookie", "\(keep)")
    }
    seen = healthy(); seen.cookies = ["Shop": [CheckupCookie(name: "other", expires: nil)]]
    check(codes(seen) == ["idle-sign-out"] && exitCode(findings(seen)) == 3, "a site whose sign-in cookie is gone is idle-sign-out, exit 3", "\(codes(seen))")
    check(findings(seen).first?.fix == ["umbra sign-in 'Shop'", "umbra keep-signed-in 'Shop'"], "it signs in again, then keeps signed in", "\(findings(seen))")
    seen.sites = [Site(name: "Shop", domain: "shop.test", login: "https://shop.test/login", cookie: "sess", keepSignedIn: true)]
    check(findings(seen).first?.fix == ["umbra sign-in 'Shop'"], "a kept site only signs in again", "\(findings(seen))")
    seen = healthy(); seen.cookies = [:]
    check(codes(seen) == ["idle-sign-out"], "no cookies at all is signed out too", "\(codes(seen))")
    seen.checkedCookies = false
    check(codes(seen).isEmpty, "cookies not read are no finding", "\(codes(seen))")

    for (latest, want) in [("99.0.0", ["old-version"]), (thisVersion, []), (nil, [])] as [(String?, [String])] {
        var seen = healthy(); seen.latest = latest
        check(codes(seen) == want, "a newer release is old-version", "\(String(describing: latest)): \(codes(seen))")
    }
    seen = healthy(); seen.latest = "99.0.0"
    check(exitCode(findings(seen)) == 1 && findings(seen).first?.fix.first == "umbra update", "an old release build updates itself, exit 1", "\(findings(seen))")
    seen.fromSource = true
    check(findings(seen).first?.fix.first?.contains("git pull && make install") == true, "a source build pulls", "\(findings(seen))")

    // The most severe finding decides the exit code, whatever order the evidence came in.
    seen = healthy(); seen.latest = "99.0.0"; seen.cookies = ["Shop": [CheckupCookie(name: "sess", expires: nil)]]
    seen.copies.append(Copy(path: "/bin/b/umbra", target: nil))
    seen.page = CheckupPage(url: "http://127.0.0.1:9/", status: 404)
    check(codes(seen) == ["wrong-copy", "bad-link", "session-expiry", "old-version"] && exitCode(findings(seen)) == 1,
          "findings come most severe first", "\(codes(seen))")
    check(Problem.allCases.allSatisfy { [1, 3, 4, 78].contains($0.exit) }, "every problem exits with a code from the table", "\(Problem.allCases.map(\.exit))")
    check(Set(Problem.allCases.map(\.rawValue)).count == Problem.allCases.count, "codes are unique", "")
    var many = healthy()
    many.sites = [good, Site(name: "Bad", domain: "https", login: "https://https://b.test/", cookie: "c")]
    // A mangled entry is the finding: its cookies, read under a domain like "https", say nothing.
    check(findings(many).map { "\($0.problem.rawValue) \($0.site ?? "-")" } == ["domain-is-scheme Bad"], "each finding names its site", "\(findings(many).map { "\($0.problem.rawValue) \($0.site ?? "-")" })")
}

/// Nothing doctor prints holds a secret: URLs lose their query and fragment, and a value after a
/// cookie, token, bearer, password or session word goes.
func doctorRedacts() {
    for (line, gone) in [("GET http://127.0.0.1:9/x?token=SECRET1#SECRET2 200", ["SECRET1", "SECRET2"]),
                         ("Cookie: sess=SECRET3; other=SECRET4", ["SECRET3", "SECRET4"]),
                         ("set-cookie: a=SECRET5; Path=/", ["SECRET5"]),
                         ("Authorization: Bearer SECRET6", ["SECRET6"]),
                         ("token=SECRET7 password: SECRET8 session_id=SECRET9", ["SECRET7", "SECRET8", "SECRET9"]),
                         ("api_key: SECRETa, access_token=\"SECRETb\"", ["SECRETa", "SECRETb"])] {
        let out = redact(line)
        check(gone.allSatisfy { !out.contains($0) }, "redact drops secrets", "\(line) -> \(out)")
    }
    for line in ["2026-12-13T07:00:00Z Shop: signed in", "page failed to load: A server with the specified hostname could not be found.",
                 "https://shop.test/login opened in tab main", "a basic check failed"] {
        check(redact(line) == line, "redact keeps a line with no secret", "\(line) -> \(redact(line))")
    }
    check(redact("https://shop.test/a/b?x=1") == "https://shop.test/a/b", "a URL keeps its path", redact("https://shop.test/a/b?x=1"))
    for (line, want) in [("id=SECRETd, next", "id=<redacted>, next"), ("a=SECRETe; b=SECRETf", "a=<redacted>; b=<redacted>"),
                         ("x-token=SECRETg", "x-token=<redacted>"), ("couldn't check (token=SECRETh)", "couldn't check (token=<redacted>)"), ("[sid=SECRETi]", "[sid=<redacted>]"), ("Authorization: Basic SECRETj", "Authorization: Basic <redacted>"), ("proxy-authorization: Digest SECRETk next", "proxy-authorization: Digest <redacted> next"), ("Authorization: Basic", "Authorization: <redacted>"), ("trailing Bearer", "trailing Bearer"), ("ends with password:", "ends with password:"),
                         ("two  spaces stay", "two  spaces stay")] {
        check(redact(line) == want, "redact replaces only the secret", "\(line) -> \(redact(line))")
    }
}

/// keep-signed-in's timing over random session lengths and check schedules, in the time it says: the idle
/// limit it learns brackets the site's, a fixed lifetime is learned and reminded of once while the session
/// still lives, and a scheduled run is due only after its interval.
func keepSignedInTiming() {
    func seen(_ m: inout Memory, _ result: Signed, _ strategy: String, _ now: Double) -> Event? {
        Sessions.record(&m, result, contact: true, strategy: strategy, recoveredBy: nil, override: nil, at: now)
    }
    for _ in 0..<300 {
        let limit = Double(5 + r.int(7200)), step = Double(1 + r.int(Int(limit))), past = limit + Double(1 + r.int(3600))
        var m = Memory(), now = Double(1_800_000_000 + r.int(1_000_000))
        _ = seen(&m, .yes, "ping", now)
        for _ in 0...r.int(5) { now += step; _ = seen(&m, .yes, "ping", now) }
        now += past
        let event = seen(&m, .no, "ping", now)
        let idle = m.idle
        check(event == .lapse && idle.map { $0.over <= limit && limit < $0.upTo } == true,
              "the learned idle limit brackets the site's", "limit \(limit) step \(step) past \(past): \(String(describing: idle))")
        check(m.strategy == "render", "a ping that didn't keep it moves to render", "\(String(describing: m.strategy))")

        let life = Double(80 + r.int(86400)), every = Double(1 + r.int(Int(life / 8)))
        var f = Memory(), t = Double(1_800_000_000 + r.int(1_000_000)), reminded: [Double] = []
        for session in 0..<3 {
            let strategy = f.strategy ?? "ping", born = t
            _ = seen(&f, .yes, strategy, t)
            while t - born < life {
                t += every
                let alive = t - born < life
                if seen(&f, alive ? .yes : .no, strategy, t) == .remind { reminded.append(t - born) }
            }
            if session == 1 {
                check(f.lifetime.map { $0 >= life && $0 < life + every } == true, "a fixed lifetime is learned within one check of it",
                      "life \(life) every \(every): \(String(describing: f.lifetime))")
                check(f.strategy == "remind", "a render that didn't move the expiry moves to remind", "\(String(describing: f.strategy))")
            }
            t += every
        }
        check(reminded.count == 1 && reminded.allSatisfy { $0 < life }, "remind is told once, before the session ends",
              "life \(life) every \(every): reminded at \(reminded)")

        var due = Memory()
        due.state = r.pick(["signedIn", "signedOut"])
        due.fatal = Double(1 + r.int(20000)); due.survived = 0
        let last = Double(1_800_000_000), wait = Double(r.int(7200))
        due.lastContact = last; due.checkedAt = last
        let want = due.state == "signedOut" ? wait >= 3540 : due.interval <= 600 || wait >= due.interval - 60
        check(Sessions.due(due, at: last + wait) == want, "a scheduled run is due only after its interval",
              "\(due.state) interval \(due.interval) waited \(wait)")
    }
}

func testClockFires() {
    let queue = DispatchQueue(label: "unit.clock")
    for _ in 0..<200 {
        let clock = TestClock(now: Double(1_800_000_000 + r.int(1_000_000)))
        var fired: [Int] = []
        var deadlines: [Int: Double] = [:], cancelled = Set<Int>(), alarms: [Int: Alarm] = [:]
        for i in 0..<(1 + r.int(12)) {
            let seconds = Double(r.int(100)) / 4
            deadlines[i] = seconds
            alarms[i] = clock.after(seconds, on: queue) { fired.append(i) }
            if r.int(4) == 0 { alarms[i]!.cancel(); cancelled.insert(i) }
        }
        let period = Double(1 + r.int(20)) / 2
        var ticks = 0
        let every = clock.every(period, on: queue) { ticks += 1 }
        var moved = 0.0
        while moved < 30 { let step = Double(r.int(40)) / 4; clock.advance(step); moved += step; queue.sync {} }
        every.cancel()
        clock.advance(100)
        queue.sync {}
        let want = deadlines.keys.filter { !cancelled.contains($0) }.sorted { (deadlines[$0]!, $0) < (deadlines[$1]!, $1) }
        check(fired == want, "a test clock fires every uncancelled alarm once, earliest first", "want \(want) fired \(fired) deadlines \(deadlines)")
        check(ticks == Int(moved / period), "every fires once per period it was advanced through, and not after cancel",
              "period \(period) moved \(moved) ticks \(ticks)")
        let before = clock.now
        clock.advance(to: before.timeIntervalSince1970 - 10)
        check(clock.now == before, "a test clock never moves back", "\(before) then \(clock.now)")
    }
}

func idpDomainLearning() {
    let file = privateFile("sessions", "json")
    let previous = try? Data(contentsOf: file)
    defer {
        if let previous { writePrivate(previous, to: file) } else { try? FileManager.default.removeItem(at: file) }
    }
    let site = Site(name: "TestIdpUnit", domain: "app.test", login: "https://app.test/login", keepSignedIn: true)
    Sessions.recordIdpDomain(site, host: "idp.test")
    Sessions.recordIdpDomain(site, host: "app.test")
    Sessions.recordIdpDomain(site, host: "sub.app.test")
    Sessions.recordIdpDomain(site, host: "google-analytics.com")
    Sessions.recordIdpDomain(site, host: "d123.cloudfront.net")
    let learned = Sessions.allIdpDomains(for: [site])
    check(learned == ["idp.test"], "idpDomainLearning records cross-origin IdP and filters trackers/same-domain", "\(learned)")
}

/// What an answer says about its list's other pages, in the names and shapes sites use.
func pagingSaid() {
    func says(_ json: String, link: String = "", total: String = "", list: Bool? = nil) -> String {
        let value = routeJSON(json) ?? NSNull()
        let path = (value as? [String: Any])?["items"] == nil ? [] : ["items"]
        let p = paging(value, RecordShape(path: path, key: nil, fields: [:], list: list), link: link, total: total)
        let flags = [(p.more, "more"), (p.earlier, "earlier"), (p.ended, "ended"), (p.failed, "failed")].filter(\.0).map(\.1)
        return (p.next.sorted() + flags + [p.total.map { "total \($0)" }, p.pages.map { "pages \($0)" }].compactMap { $0 }).joined(separator: " ")
    }
    func expect(_ got: String, _ want: String, _ example: String) { check(got == want, "paging", "\(example): \(got), not \(want)") }
    for (fields, want) in [
        ("", ""), (#","next":"https://a.test/2""#, "https://a.test/2"), (#","next":"list?p=2""#, "list?p=2"), (#","next_url":"/2""#, "/2"),
        (#","next":{"href":"/2"}"#, "/2"), (#","nextCursor":"abc""#, "more"), (#","next":null"#, "ended"), (#","prev":"/1""#, "earlier"), (#","prev":null"#, ""),
        (#","has_more":true"#, "more"), (#","has_more":false"#, "ended"), (#","incomplete_results":true"#, "more"), (#","incomplete_results":false"#, ""),
        (#","error":"no""#, "failed"), (#","errors":[]"#, ""), (#","ok":false"#, "failed"), (#","ok":true"#, ""),
        (#","total":7"#, "total 7"), (#","total_pages":3"#, "pages 3"), (#","meta":{"total":7,"count":2}"#, "total 7"),
        (#","user":{"next":"/2"}"#, ""), (#","links":[{"rel":"self","href":"/1"},{"rel":"next","href":"/2"}]"#, "/2"),
    ] { expect(says(#"{"items":[{"id":1}]"# + fields + "}"), want, fields) }
    expect(says(#"{"items":[{"id":1},5]}"#), "failed", "a list with a number")
    expect(says(#"{"items":{"id":1},"next":"/2"}"#, list: false), "", "one object")
    expect(says(#"{"items":[{"id":1}],"next":"/2"}"#, list: true), "/2", "a list by its shape")
    for (link, want) in [(#"</2,x>; rel="next", </9>; rel="last""#, "/2,x ended"), ("</2>; rel=next", "/2"), (#"</2>; rel="prev next""#, "/2 earlier"),
                         (#"</1>; rel="previous""#, "earlier"), (#"</1>; rel="first""#, "ended"), ("</2>; title=next", "")] {
        expect(says("[]", link: link), want, link)
    }
    expect(says(#"{"items":[],"total":3}"#, total: "9"), "total 9", "X-Total-Count")
    check(hasNextPage(#"while(1);[{"id":1}]"#, link: "", total: "2") && !hasNextPage(#"[{"id":1}]"#, link: "", total: "1"), "paging", "hasNextPage")

    for (p, on, why) in [(Paging(), false, nil), (Paging(next: ["/2"]), true, nil), (Paging(more: true), true, "the site has more rows but gives no URL for them"),
                         (Paging(total: 5), false, nil), (Paging(total: 6), true, "the site counts 6 rows and gave 5"), (Paging(pages: 1), false, nil),
                         (Paging(pages: 2), true, "the site counts 2 pages and gave 1"),
                         (Paging(failed: true), false, "the site answered with an error or something other than rows")] as [(Paging, Bool, String?)] {
        check(p.goesOn(after: 5) == on && p.missing(rows: 5, pages: 1) == why, "paging", "after 5 rows, \(p)")
    }

    let late = "it starts after the list's first page", one = "the site was asked for one page and does not say it is the last"
    for (name, value, rows, ended, want) in [
        ("page", "2", 0, false, late), ("offset", "10", 0, false, late), ("starting_after", "abc", 0, false, late),
        ("page", "1", 0, false, nil), ("offset", "0", 0, false, nil), ("cursor", "", 0, false, nil), ("page", "1", 3, false, one), ("page", "1", 3, true, nil),
        ("per_page", "10", 10, false, one), ("per_page", "10", 9, false, nil), ("per_page", "10", 10, true, nil), ("q", "x", 3, false, nil),
    ] as [(String, String, Int, Bool, String?)] {
        check(onePage([name: [value]], rows: rows, ended: ended) == want, "one page", "\(name)=\(value), \(rows) rows, ended \(ended)")
    }
}

let properties: [(String, () -> Void)] = [
    ("alias", aliasIdempotentAndInCharset), ("learned/resolve", learnedResolveRoundTrip), ("resolve", resolveStaysOnRoute),
    ("query parameters", queryParametersAreDistinct), ("recordKeys", recordKeysDistinct), ("inferShape", inferShapeProperties),
    ("parseArguments", parseRoundTrip), ("explore", exploreSkips), ("credentials", credentialChecksAgree), ("sql", sqlOnlyReads),
    ("login page names", loginPageNames), ("site fields", siteFieldsHelped), ("updates", updatesKeepEveryChange),
    ("login page decisions", loginPageDecisions),
    ("login links", loginLinksClean), ("doctor", doctorFindings), ("doctor redacts", doctorRedacts),
    ("keep-signed-in timing", keepSignedInTiming), ("idp domain learning", idpDomainLearning), ("paging", pagingSaid), ("test clock", testClockFires),
]

loadRegistry()
let only = Set(CommandLine.arguments.dropFirst())
for (name, run) in properties where only.isEmpty || only.contains(name) {
    let start = Date()
    run()
    print(name.padding(toLength: 18, withPad: " ", startingAt: 0) + String(format: "%.2fs", Date().timeIntervalSince(start)))
}
let route = learned(URL(string: "https://ex.com/api/items?a%20b=1&a_b=2&a+b=3&sort%5B%5D=x&sort=y")!)!.route
record(routeSchema(route))
print("digest", digest.finalize().map { String(format: "%02x", $0) }.joined())
for (property, failure) in failed.sorted(by: { $0.key < $1.key }) {
    print("FAIL \(property): \(failure.count)x, e.g. \(failure.example)")
}
print(failed.isEmpty ? "all properties held (seed \(seed))" : "\(failed.count) properties failed (seed \(seed))")
exit(failed.isEmpty ? 0 : 1)
