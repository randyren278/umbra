// Learned forms: a page's <form>s saved by `learn-forms` as named actions of a site, which `act`
// fills (and, asked to, submits) in one call with native input. Only a form's shape is saved, never
// what it holds; forms asking for a password, a one-time code or a file are never learned.
import Foundation

struct FormOption: Codable {
    var value: String
    var label: String
}

struct FormField: Codable {
    var name: String
    var label: String
    var type: String                 // an input's type, or select or textarea
    var required: Bool
    var options: [FormOption]? = nil // select, radio, and checkboxes sharing a name
    var multiple: Bool? = nil
    var maxlength: Int? = nil
    var pattern: String? = nil
}

struct FormLocator: Codable {
    var id: String?
    var name: String?
    var index: Int                   // among the page's forms, to break a tie between equal matches
    var fields: [String]             // what finds it again once its id or name changed
}

struct FormAction: Codable {
    var url: String                  // the page, IDs as {params}
    var query: [[String]]
    var examples: [String: String]
    var method: String
    var locator: FormLocator
    var fields: [FormField]
    var submit: String               // the label of the control act presses
}

typealias Forms = [String: [String: FormAction]]  // site → action name → form

let formsFile = supportDir.appendingPathComponent(profileFile("forms", "json"))

func readForms() throws -> Forms {
    guard FileManager.default.fileExists(atPath: formsFile.path) else { return [:] }
    guard let data = try? Data(contentsOf: formsFile), let forms = try? JSONDecoder().decode(Forms.self, from: data) else {
        throw UmbraError(78, "could not read \(formsFile.path): fix or delete it")
    }
    return forms
}

func writeForms(_ forms: Forms) throws {
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes]
    try encoder.encode(forms).write(to: formsFile, options: .atomic)
    try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: formsFile.path)
}

/// The page's forms worth learning, as it shows them.
private struct Seen: Decodable {
    var url: String
    var forms: [SeenForm]
}

private struct SeenForm: Decodable {
    var index: Int
    var id: String?
    var name: String?
    var aria: String?
    var heading: String
    var submit: String
    var action: String
    var method: String
    var fields: [FormField]
}

/// Runs in umbraWorld with `a.op`: learn (the visible forms worth learning), find (a learned form
/// again, with a selector per control) or read (a form's values, validation and the page's messages).
/// The form's own properties are read through attributes and the prototype, since a control named id,
/// action or elements shadows them.
private let formsJS = #"""
const text = s => String(s || '').replace(/\s+/g, ' ').trim();
const shown = el => el.checkVisibility({ checkVisibilityCSS: true }) && el.getClientRects().length > 0;
const elementsOf = Object.getOwnPropertyDescriptor(HTMLFormElement.prototype, 'elements').get;
const unique = el => el.id && document.querySelectorAll('#' + CSS.escape(el.id)).length === 1;
const path = el => {
  const parts = [];
  for (let n = el; n && n !== document.documentElement; n = n.parentElement) {
    if (unique(n)) { parts.unshift('#' + CSS.escape(n.id)); return parts.join(' > '); }
    parts.unshift(`${n.localName}:nth-child(${[...n.parentElement.children].indexOf(n) + 1})`);
  }
  return ['html', ...parts].join(' > ');
};
const SKIP = new Set(['hidden', 'submit', 'button', 'reset', 'image']);
const controls = f => [...elementsOf.call(f)].filter(e => /^(input|select|textarea)$/.test(e.localName) && !SKIP.has(e.type));
const keyOf = e => e.name || e.id;
const kind = e => e.localName === 'input' ? e.type : e.localName;
const groups = (f, only = () => true) => {
  const m = new Map();
  for (const e of controls(f)) { const k = keyOf(e); if (k && only(e)) m.set(k, [...(m.get(k) || []), e]); }
  return m;
};
const labelOf = e => {
  for (const l of e.labels || []) { const t = text(l.innerText || l.textContent); if (t) return t; }
  const by = e.getAttribute('aria-labelledby');
  return text(e.getAttribute('aria-label') || (by && by.split(/\s+/).map(i => document.getElementById(i)?.textContent || '').join(' ')) || e.placeholder || e.title);
};
const submitOf = f => [...elementsOf.call(f)].filter(e => /^(button|input)$/.test(e.localName) && (e.type === 'submit' || e.type === 'image')).find(shown) || null;
const submitLabel = b => b ? text(b.innerText || b.value || b.getAttribute('aria-label') || b.alt) : '';
const OTP = /(^|[^a-z])(otp|totp|mfa|2fa)([^a-z]|$)|one.?time|verif\w*.?code|passcode/i;
const OUT = /(log|sign)[-_ ]?(out|off)/i;
const refused = f => [...elementsOf.call(f)].some(e => e.type === 'password' || e.type === 'file'
    || /one-time-code/i.test(e.getAttribute('autocomplete') || '') || (e.type !== 'hidden' && OTP.test(`${e.name} ${e.id}`)))
  || OUT.test(f.getAttribute('action') || '') || OUT.test(submitLabel(submitOf(f)));
const HEAD = 'h1,h2,h3,h4,h5,h6,[role=heading]';
const heading = f => {
  const inner = [...f.querySelectorAll(HEAD)].map(h => text(h.textContent)).find(Boolean);
  if (inner) return inner;
  let best = '';
  for (const h of document.querySelectorAll(HEAD)) if (h.compareDocumentPosition(f) & Node.DOCUMENT_POSITION_FOLLOWING && text(h.textContent)) best = text(h.textContent);
  return best;
};
const forms = [...document.forms];

if (a.op === 'learn') return JSON.stringify({ url: location.href, forms: forms.map((f, index) => {
  if (!shown(f) || refused(f)) return null;
  const fields = [...groups(f, e => shown(e) || [...(e.labels || [])].some(shown))].map(([name, els]) => {
    const e = els[0], field = { name, label: labelOf(e), type: kind(e), required: els.some(x => x.required) };
    if (e.type === 'radio' || (e.type === 'checkbox' && els.length > 1)) {
      field.label = text(e.closest('fieldset')?.querySelector('legend')?.textContent);
      field.options = els.map(x => ({ value: x.value, label: labelOf(x) }));
    }
    if (e.localName === 'select') {
      field.options = [...e.options].map(o => ({ value: o.value, label: text(o.label || o.textContent) }));
      if (e.multiple) field.multiple = true;
    }
    if (e.hasAttribute('maxlength') && e.maxLength >= 0) field.maxlength = e.maxLength;
    if (e.getAttribute('pattern')) field.pattern = e.getAttribute('pattern');
    return field;
  });
  if (!fields.length) return null;
  const action = new URL(f.getAttribute('action') || location.href, location.href).pathname;
  return { index, id: f.getAttribute('id'), name: f.getAttribute('name'), aria: f.getAttribute('aria-label'), heading: heading(f),
           submit: submitLabel(submitOf(f)), action, method: (f.getAttribute('method') || 'get').toUpperCase(), fields };
}).filter(Boolean) });

if (a.op === 'find') {
  const loc = a.locator;
  let f = null, how = '';
  if (loc.id) { f = forms.find(x => x.getAttribute('id') === loc.id); how = 'id'; }
  if (!f && loc.name) { f = forms.find(x => x.getAttribute('name') === loc.name); how = 'name'; }
  if (!f) {
    let best = 0;
    forms.forEach((x, index) => {
      const keys = new Set(controls(x).map(keyOf)), hits = loc.fields.filter(k => keys.has(k)).length;
      if (hits > best || (hits && hits === best && index === loc.index)) { best = hits; f = x; }
    });
    how = 'fields';
    if (best * 2 < loc.fields.length) f = null;
  }
  if (!f) return JSON.stringify({ missing: true });
  if (refused(f)) return JSON.stringify({ refused: true });
  const fields = {};
  for (const [k, els] of groups(f)) fields[k] = { type: kind(els[0]), els: els.map(e => ({ sel: path(e), label: labelOf(e), value: /^(radio|checkbox)$/.test(e.type) ? e.value : '' })) };
  const b = submitOf(f);
  return JSON.stringify({ how, form: path(f), fields, submit: b ? { sel: path(b), label: submitLabel(b) } : null });
}

if (a.op === 'read') {
  const f = a.form ? document.querySelector(a.form) : null, values = {}, invalid = {};
  if (f && f.localName === 'form') for (const [k, els] of groups(f)) {
    const e = els[0];
    if (e.type === 'password') continue;
    if (e.type === 'radio') values[k] = els.find(x => x.checked)?.value ?? null;
    else if (e.type === 'checkbox') values[k] = els.length > 1 ? els.filter(x => x.checked).map(x => x.value) : e.checked;
    else if (e.localName === 'select') values[k] = e.multiple ? [...e.selectedOptions].map(o => o.value) : e.value;
    else values[k] = e.value;
    const bad = els.find(x => !x.validity.valid);
    if (bad) invalid[k] = bad.validationMessage || 'invalid';
  }
  const messages = [];
  for (const m of document.querySelectorAll('[role=alert],[role=status],[aria-live]:not([aria-live=off]),.error,.errors,.alert,.flash,.notice,.success,.message,.invalid-feedback,.field-error')) {
    const t = text(m.innerText).slice(0, 200);
    if (t && shown(m) && messages.length < 8 && !messages.some(x => x.includes(t) || t.includes(x))) messages.push(t);
  }
  return JSON.stringify({ url: location.href, title: document.title, found: !!(f && f.localName === 'form'), values, invalid, messages });
}
"""#

private func formJS(_ tab: Tab, _ input: [String: Any], _ done: @escaping (Result<String, UmbraError>) -> Void) {
    tab.run(formsJS, ["a": input], in: umbraWorld) { result in done(result.map { $0 as? String ?? "" }) }
}

private func object(_ text: String) -> [String: Any] {
    (try? JSONSerialization.jsonObject(with: Data(text.utf8))) as? [String: Any] ?? [:]
}

/// A label as an action name: snake_case words, numbers (an order's ID) dropped.
private func snake(_ text: String?) -> String {
    let words = (text ?? "").lowercased().split { !($0.isASCII && ($0.isLetter || $0.isNumber)) }.filter { !$0.allSatisfy(\.isNumber) }
    return String(words.joined(separator: "_").prefix(31)).trimmingCharacters(in: CharacterSet(charactersIn: "_"))
}

private func line(_ site: String, _ name: String, _ form: FormAction) -> String {
    let query = form.query.map { "\($0[0])=\($0[1])" }.joined(separator: "&")
    return "\(site) \(name)  \(form.method) \(form.url)" + (query.isEmpty ? "" : "?" + query)
        + "  " + form.fields.map { $0.name + ($0.required ? "*" : "") }.joined(separator: " ")
}

private func summary(_ name: String, _ form: FormAction) -> [String: Any] {
    ["name": name, "url": form.url, "method": form.method, "params": form.examples.keys.sorted(), "submit": form.submit,
     "fields": form.fields.map { field -> [String: Any] in
         var out: [String: Any] = ["name": field.name, "label": field.label, "type": field.type, "required": field.required]
         if let options = field.options { out["options"] = options.map { ["value": $0.value, "label": $0.label] } }
         if let multiple = field.multiple { out["multiple"] = multiple }
         if let maxlength = field.maxlength { out["maxlength"] = maxlength }
         if let pattern = field.pattern { out["pattern"] = pattern }
         return out
     }]
}

/// A JSON object option: from MCP as an object, from the CLI as text.
private func jsonObject(_ args: Args, _ key: String) -> Result<[String: Any], UmbraError> {
    if let object = args.values[key] as? [String: Any] { return .success(object) }
    guard let text = args.string(key) else { return .success([:]) }
    guard let object = (try? JSONSerialization.jsonObject(with: Data(text.utf8))) as? [String: Any] else {
        return .failure(UmbraError(64, "--\(key) must be a JSON object"))
    }
    return .success(object)
}

private func truth(_ value: Any) -> Bool? {
    if let number = value as? NSNumber { return number.boolValue }
    switch "\(value)".lowercased() {
    case "true", "on", "yes", "1": return true
    case "false", "off", "no", "0", "": return false
    default: return nil
    }
}

private func strings(_ value: Any) -> [String] { (value as? [Any] ?? [value]).map { "\($0)" } }

private func literal(_ value: Any?) -> String {
    guard let value, !(value is NSNull) else { return "(none)" }
    return (try? JSONSerialization.data(withJSONObject: value, options: [.fragmentsAllowed, .withoutEscapingSlashes]))
        .map { String(decoding: $0, as: UTF8.self) } ?? "\(value)"
}

/// The native commands that give each value: fill, select, or check and uncheck, against the live
/// form's controls (radio and checkbox options by value or label).
private func steps(_ form: FormAction, _ values: [String: Any], _ live: [String: Any], site: String) -> Result<[(field: String, command: String, args: [String: Any])], UmbraError> {
    var out: [(String, String, [String: Any])] = []
    for field in form.fields {
        guard let given = values[field.name], !(given is NSNull) else { continue }
        guard let control = live[field.name] as? [String: Any], let els = control["els"] as? [[String: String]], let first = els.first else {
            return .failure(UmbraError(4, "the form no longer has a \(field.name) field; open the page and run `learn-forms \(site)` again"))
        }
        let matches = { (el: [String: String], want: String) in el["value"] == want || el["label"]?.caseInsensitiveCompare(want) == .orderedSame }
        let choices = els.map { $0["value"] ?? "" }.joined(separator: ", ")
        switch control["type"] as? String ?? "" {
        case "radio":
            guard let el = els.first(where: { matches($0, "\(given)") }) else { return .failure(UmbraError(64, "\(field.name) takes one of: \(choices)")) }
            out.append((field.name, "check", ["target": el["sel"] ?? ""]))
        case "checkbox" where els.count > 1:
            let wanted = strings(given)
            if let odd = wanted.first(where: { want in !els.contains { matches($0, want) } }) {
                return .failure(UmbraError(64, "\(field.name) has no option \(odd); it takes: \(choices)"))
            }
            for el in els { out.append((field.name, wanted.contains { matches(el, $0) } ? "check" : "uncheck", ["target": el["sel"] ?? ""])) }
        case "checkbox":
            guard let on = truth(given) else { return .failure(UmbraError(64, "\(field.name) is a checkbox: give true or false")) }
            out.append((field.name, on ? "check" : "uncheck", ["target": first["sel"] ?? ""]))
        case "select":
            out.append((field.name, "select", ["target": first["sel"] ?? "", "values": strings(given)]))
        default:
            out.append((field.name, "fill", ["target": first["sel"] ?? "", "value": "\(given)"]))
        }
    }
    return .success(out)
}

private func validSite(_ site: String) -> Bool {
    site.range(of: "^[a-z0-9][a-z0-9-]{0,31}\\z", options: .regularExpression) != nil
}

/// Only unambiguous names: a form's state, code or key field is an address or a coupon, not a credential.
private func credential(_ name: String) -> Bool {
    let lower = name.lowercased()
    return secretStems.contains { lower.filter(\.isLetter).contains($0) } || lower.split { !$0.isLetter }.contains("otp")
}

func formCommands() -> [Command] {
    [
        Command(name: "learn-forms", help: "Save the visible forms on this tab's page as actions of SITE, so `act SITE ACTION` fills (and with --submit, submits) one in a single call. Each action keeps the page URL (IDs become {params}), the method, how to find the form again, its fields (name, label, type, required, options) and its submit button's label; never what the fields hold. Hidden inputs are left to the page (it keeps its own CSRF tokens). Forms asking for a password, a one-time code or a file, and log-out forms, are never learned. A page without forms saves nothing and is not an error. Learning again updates the same actions.",
                params: [Param(name: "site", kind: .string, help: "Name for the site: lowercase letters, digits and -", required: true, positional: true)]) { args, engine, reply in
            let site = args.string("site") ?? ""
            guard validSite(site) else { return reply(.failure(UmbraError(64, "site names are lowercase letters, digits and -, at most 32"))) }
            guard let tab = pick(args, engine, reply) else { return }
            settled(tab) {
                formJS(tab, ["op": "learn"]) { result in
                    guard case .success(let json) = result else { if case .failure(let e) = result { reply(.failure(e)) }; return }
                    let seen = (try? JSONDecoder().decode(Seen.self, from: Data(json.utf8)))
                    guard let seen, !seen.forms.isEmpty, let page = URL(string: seen.url), let (_, route) = learned(page) else {
                        return reply(.success(["site": site, "actions": [], "text": "no forms to learn on this page"]))
                    }
                    var all: Forms
                    do { all = try readForms() } catch { return reply(.failure(error as! UmbraError)) }
                    var actions = all[site] ?? [:], saved: [String] = []
                    for form in seen.forms {
                        let locator = FormLocator(id: form.id, name: form.name, index: form.index, fields: form.fields.map(\.name))
                        let action = FormAction(url: route.url, query: route.query, examples: route.examples, method: form.method,
                                                locator: locator, fields: form.fields, submit: form.submit)
                        let same = actions.first { _, old in
                            old.url == route.url && (form.id != nil && old.locator.id == form.id || Set(old.locator.fields) == Set(locator.fields))
                        }?.key
                        var name = same ?? ""
                        if same == nil {
                            let base = [form.aria, form.heading, form.submit, form.action].map(snake).first { !$0.isEmpty } ?? "form"
                            name = base
                            var number = 2
                            while actions[name] != nil { name = base.prefix(31 - "_\(number)".count) + "_\(number)"; number += 1 }
                        }
                        actions[name] = action
                        if !saved.contains(name) { saved.append(name) }
                    }
                    all[site] = actions
                    do { try writeForms(all) } catch { return reply(.failure(UmbraError(1, "could not save \(formsFile.path): \(error.localizedDescription)"))) }
                    reply(.success(["site": site, "actions": saved.map { summary($0, actions[$0]!) },
                                    "text": saved.map { line(site, $0, actions[$0]!) }.joined(separator: "\n")]))
                }
            }
        },
        Command(name: "forms", help: "The form actions `learn-forms` saved, for one site or all, as `site action  METHOD page  fields` (* marks a required field; {param}s in the page are required by `act --params`). --forget deletes the site's actions.",
                params: [Param(name: "site", kind: .string, help: "Only this site", positional: true),
                         Param(name: "forget", kind: .boolean, help: "Delete the site's form actions")],
                usesTab: false) { args, _, reply in
            var all: Forms
            do { all = try readForms() } catch { return reply(.failure(error as! UmbraError)) }
            let site = args.string("site")
            if let site, all[site] == nil { return reply(.failure(UmbraError(64, "no forms learned for \(site)"))) }
            if args.bool("forget") {
                guard let site else { return reply(.failure(UmbraError(64, "--forget needs a site"))) }
                all[site] = nil
                do { try writeForms(all) } catch { return reply(.failure(UmbraError(1, "could not save \(formsFile.path): \(error.localizedDescription)"))) }
                return reply(.success(["site": site, "text": "forgot \(site)'s forms"]))
            }
            let chosen = all.filter { site == nil || $0.key == site }.sorted { $0.key < $1.key }
            let lines = chosen.flatMap { site, forms in forms.sorted { $0.key < $1.key }.map { line(site, $0.key, $0.value) } }
            reply(.success(["sites": chosen.map { site, forms in ["site": site, "actions": forms.sorted { $0.key < $1.key }.map { summary($0.key, $0.value) }] },
                            "text": lines.isEmpty ? "no forms learned; open a page with a form, then `umbra learn-forms SITE`" : lines.joined(separator: "\n")]))
        },
        Command(name: "act", help: "Run a form action learned by learn-forms: load its page in a tab (default act-SITE), find the form again, and fill --values (a JSON object, field name → value: text, an option's value or label for a select or radio, true or false for a checkbox, a list for several) with native input. Without --submit it only fills and returns a preview: each field's value read back, validation messages, and the button it would press. With --submit it presses that button and returns the page it led to, what changed and any message the page showed. Refuses unknown fields and credential-like names (passwords, tokens, codes). Exits 4 if the form is gone (learn-forms again).",
                params: [Param(name: "site", kind: .string, help: "Site name given to learn-forms", required: true, positional: true),
                         Param(name: "action", kind: .string, help: "Action name from forms", required: true, positional: true),
                         Param(name: "values", kind: .string, help: "JSON object of field name → value"),
                         Param(name: "params", kind: .string, help: "JSON object of the page's {params}"),
                         Param(name: "submit", kind: .boolean, help: "Press the submit button (otherwise only fill and preview)"),
                         Param(name: "tab", kind: .string, help: "Tab to work in (default: act-SITE, created if new)")],
                usesTab: false, timeout: 120) { args, engine, reply in
            let site = args.string("site") ?? "", name = args.string("action") ?? ""
            let all: Forms
            do { all = try readForms() } catch { return reply(.failure(error as! UmbraError)) }
            guard let form = all[site]?[name] else { return reply(.failure(UmbraError(64, "no form action \(name) for \(site); `forms` lists what was learned"))) }
            let values: [String: Any], params: [String: Any]
            switch (jsonObject(args, "values"), jsonObject(args, "params")) {
            case (.failure(let error), _), (_, .failure(let error)): return reply(.failure(error))
            case (.success(let v), .success(let p)): values = v; params = p
            }
            if let key = values.keys.sorted().first(where: credential) {
                return reply(.failure(UmbraError(64, "act won't fill \(key): it looks like a credential or one-time code; type those yourself with fill")))
            }
            let known = form.fields.map(\.name)
            if let key = values.keys.sorted().first(where: { !known.contains($0) }) {
                return reply(.failure(UmbraError(64, "\(name) has no field \(key); its fields are \(known.joined(separator: ", "))")))
            }
            let url: URL
            switch resolve(Route(url: form.url, query: form.query, examples: form.examples), params) {
            case .failure(let error): return reply(.failure(error))
            case .success(let resolved): url = resolved
            }
            let tabName = args.string("tab") ?? "act-\(site)"
            let tab: Tab
            if let open = engine.tabs.first(where: { $0.name == tabName }) {
                if let error = engine.runtime.ownerError(open, args) { return reply(.failure(error)) }
                guard open.handoff == nil, open.busy == 0 else { return reply(.failure(UmbraError(1, "tab \(tabName) is busy; try again, or pass another --tab"))) }
                tab = open
            } else {
                if let error = engine.runtime.admissionError(newTab: true) { return reply(.failure(error)) }
                tab = engine.open(name: tabName, select: false)
            }
            // The tab is this request's while it runs, as a command's own tab is (see Runtime.drain).
            let operation = args.operation
            tab.busy += 1; tab.operation = operation
            if let operation {
                engine.runtime.onCancel(operation) { [weak tab] in tab?.cancelOperation() }
                engine.runtime.onFinish(operation) { [weak tab] in
                    guard let tab else { return }; tab.busy = max(0, tab.busy - 1); tab.operation = nil; tab.lastUsed = Date()
                }
            }
            let run = { (command: String, input: [String: Any], done: @escaping Reply) in
                lookup(command)!.run(Args(values: input.merging(["tab": tabName]) { $1 }), engine, done)
            }
            let locator: [String: Any] = ["id": form.locator.id ?? NSNull(), "name": form.locator.name ?? NSNull(), "index": form.locator.index, "fields": form.locator.fields]
            tab.status = nil
            // Loaded here rather than through open, which would make this tab the caller's current one.
            tab.wake(render: true) { tab.load(url, done: settle(tab, engine, Args(values: [:]), { opened in
                if case .failure(let error) = opened { return reply(.failure(error)) }
                formJS(tab, ["op": "find", "locator": locator]) { result in
                    guard case .success(let json) = result else { if case .failure(let e) = result { reply(.failure(e)) }; return }
                    let found = object(json)
                    if found["refused"] as? Bool == true {
                        return reply(.failure(UmbraError(4, "the \(name) form now asks for a password, a one-time code or a file; act won't fill it")))
                    }
                    guard let formPath = found["form"] as? String, let live = found["fields"] as? [String: Any] else {
                        return reply(.failure(UmbraError(4, "the \(name) form is not on \(tab.web.url?.absoluteString ?? url.absoluteString) any more; open the page and run `learn-forms \(site)` again")))
                    }
                    let plan: [(field: String, command: String, args: [String: Any])]
                    switch steps(form, values, live, site: site) {
                    case .failure(let error): return reply(.failure(error))
                    case .success(let list): plan = list
                    }
                    let button = found["submit"] as? [String: Any]
                    let label = button?["label"] as? String ?? form.submit
                    var base: [String: Any] = ["site": site, "action": name, "found": found["how"] ?? "", "submit": label]
                    func fill(_ index: Int, then: @escaping () -> Void) {
                        guard index < plan.count else { return then() }
                        let step = plan[index]
                        run(step.command, step.args) { result in
                            if case .failure(let error) = result { return reply(.failure(UmbraError(error.code, "\(step.field): \(error.message)", details: error.details))) }
                            fill(index + 1, then: then)
                        }
                    }
                    fill(0) {
                        guard args.bool("submit") else {
                            return formJS(tab, ["op": "read", "form": formPath]) { read in
                                let state = object((try? read.get()) ?? "")
                                let shownValues = state["values"] as? [String: Any] ?? [:], invalid = state["invalid"] as? [String: String] ?? [:]
                                let messages = state["messages"] as? [String] ?? []
                                var lines = ["filled \(site) \(name) at \(state["url"] as? String ?? url.absoluteString); not submitted (--submit would press \"\(label)\")"]
                                lines += form.fields.filter { shownValues.keys.contains($0.name) }.map { "  \($0.name) = \(literal(shownValues[$0.name]))" }
                                if !invalid.isEmpty { lines.append("invalid:"); lines += invalid.sorted { $0.key < $1.key }.map { "  \($0.key): \($0.value)" } }
                                if !messages.isEmpty { lines.append("messages:"); lines += messages.map { "  " + $0 } }
                                base.merge(["submitted": false, "url": state["url"] ?? url.absoluteString, "values": shownValues, "invalid": invalid,
                                            "messages": messages, "text": lines.joined(separator: "\n")]) { $1 }
                                reply(.success(base))
                            }
                        }
                        let press: (String, [String: Any])
                        if let sel = button?["sel"] as? String { press = ("click", ["target": sel]) }
                        else if let field = form.fields.first(where: { !["checkbox", "radio", "select"].contains($0.type) }),
                                let sel = ((live[field.name] as? [String: Any])?["els"] as? [[String: String]])?.first?["sel"] {
                            press = ("press", ["target": sel, "keys": ["Enter"]])  // a form without a button submits on Enter
                        } else { return reply(.failure(UmbraError(4, "the \(name) form has no submit button to press"))) }
                        run(press.0, press.1) { pressed in
                            guard case .success(let value) = pressed else { return reply(pressed) }
                            let navigated = value["navigated"] as? Bool == true || value["newTab"] != nil
                            formJS(tab, ["op": "read", "form": navigated ? "" : formPath]) { read in
                                let state = object((try? read.get()) ?? "")
                                let invalid = state["invalid"] as? [String: String] ?? [:], messages = state["messages"] as? [String] ?? []
                                if !navigated, !invalid.isEmpty {
                                    return reply(.failure(UmbraError(4, "the page did not accept the form: " + invalid.sorted { $0.key < $1.key }.map { "\($0.key): \($0.value)" }.joined(separator: "; "),
                                                                     details: ["invalid": invalid, "messages": messages])))
                                }
                                var text = "submitted \(site) \(name): \(value["text"] as? String ?? "")"
                                if !messages.isEmpty { text += "\nmessages:\n" + messages.map { "  " + $0 }.joined(separator: "\n") }
                                base.merge(["submitted": true, "navigated": navigated, "url": value["url"] ?? state["url"] ?? "", "title": value["title"] ?? state["title"] ?? "",
                                            "changed": value["changed"] ?? [], "messages": messages, "text": text]) { $1 }
                                reply(.success(base))
                            }
                        }
                    }
                }
            }, requested: url)) }
        },
    ]
}
