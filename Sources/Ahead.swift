// What the caller would ask for next, answered with the command it just ran: the page as it now is
// (--look), the forms on it as one-call actions, and what Umbra already knows how to do on this site.
import Foundation

let lookParam = Param(name: "look", kind: .boolean, help: "Also show the page outline, forms for `act here`, and visible widget previews. Use `frame f3` for a target marked [frame=f3 target=e2]")
private let lookBudget = 6000

/// The page's outline as `observe` gives it, or nil when it can't be read.
func outline(_ engine: Engine, _ tab: String?, _ args: Args, _ done: @escaping ([String: Any]?) -> Void) {
    var values: [String: Any] = ["max": lookBudget]
    values["tab"] = tab
    engine.runtime.nested("observe", values, of: args) { result in
        guard case .success(let page) = result else { return done(nil) }
        done(page)
    }
}

/// With --look, a successful reply also carries the page and its forms. Any failure to read them leaves the reply alone.
func looking(_ tab: Tab, _ engine: Engine, _ args: Args, _ reply: @escaping Reply) -> Reply {
    guard args.bool("look") else { return reply }
    return { result in
        guard case .success(var value) = result else { return reply(result) }
        let opened = value["newTab"] as? String
        let shown: Tab
        if let opened {
            guard let popup = engine.tabs.first(where: { $0.name == opened }) else { return reply(result) }
            shown = popup
        } else { shown = tab }
        frameLook(shown, budget: lookBudget, request: args.operation) { page in
            guard let page, let text = page["text"] as? String, let done = value["text"] as? String else { return reply(.success(value)) }
            pageForms(shown) { forms in
                var lines = [done, text]
                if !forms.isEmpty { lines.append("forms, each filled and sent in one call: umbra act here NAME --values '{\"field\": \"value\"}' --submit --look") }
                lines += forms.sorted { $0.key < $1.key }.map { "  " + brief($0.key, $0.value) }
                value["page"] = ["url": page["url"] ?? NSNull(), "title": page["title"] ?? NSNull(), "text": text]
                value["forms"] = forms.keys.sorted()
                value["text"] = lines.joined(separator: "\n")
                reply(.success(value))
            }
        }
    }
}

/// After open: the programs, form actions and routes saved for this site, so an agent that was never
/// told about them finds them where it would start browsing.
func offering(_ reply: @escaping Reply) -> Reply {
    { result in
        guard case .success(var value) = result, let text = value["text"] as? String, let host = (value["url"] as? String).flatMap(URL.init(string:))?.host else { return reply(result) }
        let here = { (url: Any?) in (url as? String).flatMap { $0.split(separator: "/").dropFirst().first }.map { $0 == host || $0.hasPrefix(host + ":") } == true }
        var lines: [String] = []
        let programs: Programs, forms: Forms, routes: Routes
        do { (programs, forms, routes) = (try readPrograms(), try readForms(), try readRoutes()) } catch {
            // The page did open: say what is wrong with the saved file beside it.
            value["text"] = text + "\n" + ((error as? UmbraError)?.message ?? "\(error)")
            return reply(.success(value))
        }
        for (site, programs) in programs.sorted(by: { $0.key < $1.key }) {
            for (name, program) in programs.sorted(by: { $0.key < $1.key }) where here(program["origin"]) {
                guard let params = program["params"] as? [[String: Any]] else { continue }
                let names = params.compactMap { $0["name"] as? String }
                lines.append("umbra run \(site) \(name) --params '{\(names.map { "\"\($0)\": …" }.joined(separator: ", "))}'  (add --commit to do it for real)")
            }
        }
        for (site, forms) in forms.sorted(by: { $0.key < $1.key }) {
            for (name, form) in forms.sorted(by: { $0.key < $1.key }) where here(form.url) { lines.append("umbra act \(site) \(brief(name, form))") }
        }
        for (site, routes) in routes.sorted(by: { $0.key < $1.key }) {
            for (name, route) in routes.sorted(by: { $0.key < $1.key }) where here(route.url) { lines.append("umbra call \(site) \(name)") }
        }
        guard !lines.isEmpty else { return reply(result) }
        value["saved"] = lines
        value["text"] = text + "\nsaved for this site, faster than browsing:\n" + lines.prefix(8).map { "  " + $0 }.joined(separator: "\n")
        reply(.success(value))
    }
}
