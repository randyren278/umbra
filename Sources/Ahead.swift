// What the caller would ask for next, answered with the command it just ran: the page as it now is
// (--look), the forms on it as one-call actions, and what Umbra already knows how to do on this site.
import Foundation

let lookParam = Param(name: "look", kind: .boolean, help: "Also return the page afterwards: its outline with text and refs, and its forms as `act here` actions")
let lookBudget = 6000

/// The page's outline as `observe` gives it, or nil when it can't be read. A PDF has no outline: its text, or why there is none.
func outline(_ engine: Engine, _ shown: Tab, _ args: Args, busy: Bool = false, _ done: @escaping ([String: Any]?) -> Void) {
    if showsPDF(shown) {
        let navigations = shown.navigations
        return readPDF(shown, args, max: lookBudget) { result in
            guard shown.navigations == navigations else { return done(nil) }
            if case .failure(let error) = result, error.code == 2 { return done(nil) }  // out of time
            var page: [String: Any] = ["url": shown.web.url?.absoluteString as Any? ?? NSNull(), "title": shown.web.title as Any? ?? NSNull()]
            switch result {
            case .success(let read): page["text"] = read["text"]
            case .failure(let error): page["text"] = error.message
            }
            done(page)
        }
    }
    var values: [String: Any] = ["max": lookBudget, "tab": shown.name]
    values["_frames"] = frameIDs(shown)
    if busy { values["_busy"] = true }
    engine.runtime.nested("observe", values, of: args) { result in
        guard case .success(let page) = result else { return done(nil) }
        done(page)
    }
}

/// An action holds its own tab. Its popup can be closed, handed to a person or leased
/// to another task while it loads. Resolve the same tab that a named read would use.
func previewTab(_ opener: Tab, _ popup: String?, _ args: Args) -> Tab? {
    let engine = opener.engine
    guard let shown = engine.tabs.first(where: { $0.name == (popup ?? opener.name) }),
          popup == nil ? shown === opener : shown.opener == opener.id,
          shown.handoff == nil, engine.runtime.ownerError(shown, args) == nil else { return nil }
    if popup != nil, shown.previewFor == nil || shown.previewFor != args.operation { return nil }
    return shown
}

/// Optional receipt reads leave time to report a completed submission.
func previewBudget(_ engine: Engine, _ args: Args, most: TimeInterval = 0.5) -> TimeInterval {
    let deadline = engine.runtime.jobs.first { $0.operation == args.operation }?.deadline
    return max(0, min(most, (deadline?.timeIntervalSinceNow ?? 1) - 0.1))
}

/// With --look, a successful reply also carries the page and its forms. Any failure to read them leaves the reply alone.
func looking(_ tab: Tab, _ engine: Engine, _ args: Args, _ reply: @escaping Reply, notices: String? = nil) -> Reply {
    guard args.bool("look") else { return reply }
    return { result in
        guard case .success(var value) = result else { return reply(result) }
        let opened = value["newTab"] as? String
        if opened != nil, value["url"] == nil { return reply(result) }
        let preview = Race()
        var pdf = false
        func unavailable() {
            guard preview.win() else { return }
            guard let opened else {
                if pdf, let text = value["text"] as? String { value["text"] = text + "\n(preview unavailable)" }
                return reply(.success(value))
            }
            value["title"] = nil
            value["url"] = nil
            let detail = notices ?? actionNotices(value)
            describeSubmission(&value, outcome: "opened tab \(opened) (preview unavailable)" + detail, unconfirmed: true)
            if var receipt = value["receipt"] as? [String: Any] {
                receipt["urlAfter"] = nil
                receipt["complete"] = false
                value["receipt"] = receipt
            }
            reply(.success(value))
        }
        guard let shown = previewTab(tab, opened, args) else { return unavailable() }
        func available() -> Bool {
            !preview.won && previewTab(tab, opened, args) === shown
        }
        pdf = showsPDF(shown)
        if opened != nil || pdf {
            // A command taking the popup can interrupt a read without calling back, and a PDF can be slow to arrive.
            // Don't lose the result of a completed action waiting for an optional preview.
            guard available() else { return unavailable() }
            let budget = previewBudget(engine, args, most: opened == nil ? 3 : 0.5)
            guard budget > 0 else { return unavailable() }
            DispatchQueue.main.asyncAfter(deadline: .now() + budget) { unavailable() }
        }
        outline(engine, shown, args, busy: true) { page in
            guard available(), let page, let text = page["text"] as? String,
                  let done = value["text"] as? String else { return unavailable() }
            pageForms(shown) { forms in
                guard available(), preview.win() else { return unavailable() }
                var lines = [done]
                if let busy = page["busy"] as? [String], !busy.isEmpty {
                    lines.append("still updating: \(busy.joined(separator: ", ")); read again before acting on it, without repeating the action")
                    value["busy"] = busy
                }
                lines.append(text)
                if let widgets = page["widgets"] as? [String] {
                    lines.append("to see inside a frame from another site: " + widgets.map { "umbra frame \($0) snapshot --tab \(shown.name)" }.joined(separator: " or "))
                }
                if !forms.isEmpty {
                    var command = "umbra act here NAME"
                    if shown.opener != nil { command += " --tab \(shown.name)" }
                    lines.append("forms, each filled and sent in one call: \(command) --values '{\"field\": \"value\"}' --submit --look")
                }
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
