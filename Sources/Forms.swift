// Learned forms: a page's <form>s saved by `learn-forms` as named actions of a site, which `act`
// fills (and, asked to, submits) in one call with native input. Only a form's shape is saved, never
// what it holds; forms asking for a password, a one-time code or a file are never learned. A form is
// its page, where it submits, how, its button's label and its field names: act presses only that
// button of that form.
import Foundation

struct FormOption: Codable {
    var value: String
    var label: String
    var unavailable: Bool? = nil     // true for a select's option that was hidden or disabled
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
    var id: String?                  // nil for forms that look alike (one per row): theirs don't say which row
    var name: String?
    var index: Int                   // among the page's forms when learned; act never picks by position
    var fields: [String]
}

struct FormAction: Codable {
    var url: String                  // the page, IDs as {params}
    var query: [[String]]            // empty since query values are page data; older files may have some
    var examples: [String: String]
    var method: String
    var action: String? = nil        // the path it submits to; nil in files from before it was kept
    var locator: FormLocator
    var fields: [FormField]
    var submit: String               // the label of the control act presses

    var identity: [String] { [url, action ?? "", method, submit] + fields.map(\.name).sorted() }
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
/// again, by `a.want`), mark (tag one control of that form, found again right now, and return a
/// selector only it matches) or read (a form's values, validation and the page's messages).
/// The form's own properties are read through attributes and the prototype, since a control named id,
/// action or elements shadows them.
let formsJS = #"""
const text = s => String(s || '').replace(/\s+/g, ' ').trim();
const shown = el => el.checkVisibility({ checkVisibilityCSS: true }) && el.getClientRects().length > 0;
const elementsOf = Object.getOwnPropertyDescriptor(HTMLFormElement.prototype, 'elements').get;
const SKIP = new Set(['hidden', 'submit', 'button', 'reset', 'image']);
const controls = f => [...elementsOf.call(f)].filter(e => /^(input|select|textarea)$/.test(e.localName) && !SKIP.has(e.type));
const keyOf = e => e.name || e.id;
const kind = e => e.localName === 'input' ? e.type : e.localName;
const groups = (f, only = () => true) => {
  const m = new Map();
  for (const e of controls(f)) { const k = keyOf(e); if (k && only(e)) m.set(k, [...(m.get(k) || []), e]); }
  return m;
};
const visibleGroups = f => groups(f, e => shown(e) || [...(e.labels || [])].some(shown));
// A label's own words: a control wrapped in it would add what it holds (a textarea's text, a select's options).
const labelText = l => {
  const c = l.cloneNode(true);
  for (const x of c.querySelectorAll('input,select,textarea,button,datalist,output,script,style')) x.remove();
  return text(c.textContent);
};
const labelOf = e => {
  for (const l of e.labels || []) { const t = labelText(l); if (t) return t; }
  const by = e.getAttribute('aria-labelledby');
  return text(e.getAttribute('aria-label') || (by && by.split(/\s+/).map(i => document.getElementById(i)?.textContent || '').join(' ')) || e.placeholder || e.title);
};
// Options need no layout boxes, so `shown` can't tell; display can.
const unavailable = o => o.matches(':disabled') || !!o.closest('[aria-disabled="true"]')
  || [o, o.closest('optgroup')].some(n => n && getComputedStyle(n).display === 'none');
const submits = f => [...elementsOf.call(f)].filter(e => /^(button|input)$/.test(e.localName) && (e.type === 'submit' || e.type === 'image'));
const submitOf = f => submits(f).find(shown) || null;
const submitLabel = b => b ? text(b.innerText || b.value || b.getAttribute('aria-label') || b.alt) : '';
const actionOf = f => new URL(f.getAttribute('action') || location.href, location.href).pathname;
const methodOf = f => (f.getAttribute('method') || 'get').toUpperCase();
// A learned action path is a template: /orders/{order_id}/refund matches /orders/2048/refund.
const pathFits = (tpl, path) => new RegExp('^' + tpl.split(/\{[^}]*\}/).map(p => p.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('[^/]+') + '$').test(path);
const sameFields = (a, b) => JSON.stringify([...a].sort()) === JSON.stringify([...b].sort());
const OTP = /(^|[^a-z])(otp|totp|mfa|2fa)([^a-z]|$)|one.?time|verif\w*.?code|passcode/i;
const words = s => s.replace(/([a-z0-9])([A-Z])/g, '$1 $2');  // otpCode reads as otp Code: the OTP check is case-blind
const OUT = /(log|sign)[-_ ]?(out|off)/i;
const refused = f => [...elementsOf.call(f)].some(e => e.type === 'password' || e.type === 'file'
    || /one-time-code/i.test(e.getAttribute('autocomplete') || '') || (e.type !== 'hidden' && OTP.test(words(`${e.name} ${e.id}`))))
  || OUT.test(f.getAttribute('action') || '') || OUT.test(submitLabel(submitOf(f)));
const HEAD = 'h1,h2,h3,h4,h5,h6,[role=heading]';
const heading = f => {
  const inner = [...f.querySelectorAll(HEAD)].map(h => text(h.textContent)).find(Boolean);
  if (inner) return inner;
  let best = '';
  for (const h of document.querySelectorAll(HEAD)) if (h.compareDocumentPosition(f) & Node.DOCUMENT_POSITION_FOLLOWING && text(h.textContent)) best = text(h.textContent);
  return best;
};
// Commit the previous edit before finding the next control, while navigation is still blocked.
if (a.after) globalThis.__umbra.blurField(a.after.ref);
const forms = [...document.forms];

if (a.op === 'learn') return JSON.stringify({ url: location.href, forms: forms.map((f, index) => {
  if (!shown(f) || refused(f)) return null;
  const fields = [...visibleGroups(f)].map(([name, els]) => {
    const e = els[0], field = { name, label: labelOf(e), type: kind(e), required: els.some(x => x.required) };
    if (e.type === 'radio' || (e.type === 'checkbox' && els.length > 1)) {
      field.label = text(e.closest('fieldset')?.querySelector('legend')?.textContent);
      field.options = els.map(x => ({ value: x.value, label: labelOf(x) }));
    }
    if (e.localName === 'select') {
      field.options = [...e.options].map(o => ({ value: o.value, label: text(o.label || o.textContent), ...(unavailable(o) && { unavailable: true }) }));
      if (e.multiple) field.multiple = true;
    }
    if (e.hasAttribute('maxlength') && e.maxLength >= 0) field.maxlength = e.maxLength;
    if (e.getAttribute('pattern')) field.pattern = e.getAttribute('pattern');
    return field;
  });
  if (!fields.length) return null;
  return { index, id: f.getAttribute('id'), name: f.getAttribute('name'), aria: f.getAttribute('aria-label'), heading: heading(f),
           submit: submitLabel(submitOf(f)), action: actionOf(f), method: methodOf(f), fields };
}).filter(Boolean) });

for (const x of document.querySelectorAll('[data-umbra-act]')) x.removeAttribute('data-umbra-act');

// Only a form that submits where the learned one did, with every learned field, is that form; when its
// id and name are gone, a form that is another learned action's is never taken for it.
const find = w => {
  if (!w) return {};
  const fits = f => methodOf(f) === w.method && (w.action == null || pathFits(w.action, actionOf(f)))
    && (keys => w.fields.every(k => keys.has(k)))(new Set(controls(f).map(keyOf)));
  const another = f => w.others.some(o => o.method === methodOf(f) && pathFits(o.action, actionOf(f))
    && o.submit === submitLabel(submitOf(f)) && sameFields(o.fields, visibleGroups(f).keys()));
  const pick = (list, how) => list.length === 1 ? { f: list[0], how } : list.length ? { ambiguous: list.length } : null;
  const hit = (w.id && pick(forms.filter(x => x.getAttribute('id') === w.id && fits(x)), 'id'))
    || (w.name && pick(forms.filter(x => x.getAttribute('name') === w.name && fits(x)), 'name'))
    || pick(forms.filter(x => fits(x) && !another(x)), 'fields')
    || { missing: true };
  if (hit.f && refused(hit.f)) return { refused: true };
  return hit;
};

if (a.op === 'find') {
  const { f, how, ...status } = find(a.want);
  if (!f) return JSON.stringify(status);
  const fields = {};
  for (const [k, els] of groups(f)) fields[k] = { type: kind(els[0]), els: els.map(e => ({ label: labelOf(e), value: /^(radio|checkbox)$/.test(e.type) ? e.value : '' })) };
  return JSON.stringify({ how, url: location.href, fields });
}

if (a.op === 'mark') {
  const { f, how, ...status } = find(a.want);
  // Steps for a checkbox group are consecutive. Its last click may have toggled the other boxes.
  const accepted = a.after && a.after.field !== a.field ? { ...a.after, ...globalThis.__umbra.fieldState(a.after, f) } : undefined;
  if (!f) return JSON.stringify({ ...status, accepted });
  let el = null;
  if (a.field != null) {
    const els = groups(f).get(a.field) || [];
    el = a.value == null ? els[0] : els.find(e => e.value === a.value);
    if (!el) return JSON.stringify({ gone: a.field });
  } else if (a.press) {
    const buttons = submits(f).filter(shown), want = a.press.toLowerCase();
    el = buttons.find(b => submitLabel(b).toLowerCase() === want);
    if (!el) return JSON.stringify({ button: buttons.map(submitLabel) });
  } else {
    if (submits(f).length) return JSON.stringify({ button: submits(f).map(submitLabel) });
    el = a.enter.map(k => groups(f).get(k)?.[0]).find(Boolean);
    if (!el) return JSON.stringify({ button: [] });
  }
  el.setAttribute('data-umbra-act', a.token);
  const sel = `[data-umbra-act="${a.token}"]` + (el.name ? `[name="${CSS.escape(el.name)}"]` : el.id ? `[id="${CSS.escape(el.id)}"]` : '')
    + (a.value != null && el.hasAttribute('value') ? `[value="${CSS.escape(el.value)}"]` : '');
  if (document.querySelectorAll(sel).length !== 1) return JSON.stringify({ gone: a.field ?? 'button' });
  return JSON.stringify({ sel, accepted });
}

if (a.op === 'read') {
  const { f } = find(a.want), values = {}, invalid = {};
  if (f) for (const [k, els] of groups(f)) {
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
  return JSON.stringify({ url: location.href, title: document.title, found: !!f, values, invalid, messages });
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

/// The native commands that give each value: fill, select, or check and uncheck, each with the control
/// to mark right before it runs (radio and checkbox options by value or label).
private typealias Step = (field: String, command: String, args: [String: Any], control: [String: Any])

private func steps(_ form: FormAction, _ values: [String: Any], _ live: [String: Any], site: String) -> Result<[Step], UmbraError> {
    var out: [Step] = []
    for field in form.fields {
        guard let given = values[field.name], !(given is NSNull) else { continue }
        guard let control = live[field.name] as? [String: Any], let els = control["els"] as? [[String: String]], !els.isEmpty else {
            return .failure(UmbraError(4, "the form no longer has a \(field.name) field; open the page and run `learn-forms \(site)` again"))
        }
        let matches = { (el: [String: String], want: String) in el["value"] == want || el["label"]?.caseInsensitiveCompare(want) == .orderedSame }
        let choices = els.map { $0["value"] ?? "" }.joined(separator: ", ")
        let mark = { (value: String?) -> [String: Any] in ["field": field.name, "value": value ?? NSNull()] }
        switch control["type"] as? String ?? "" {
        case "radio":
            guard let el = els.first(where: { matches($0, "\(given)") }) else { return .failure(UmbraError(64, "\(field.name) takes one of: \(choices)")) }
            out.append((field.name, "check", [:], mark(el["value"])))
        case "checkbox" where els.count > 1:
            let wanted = strings(given)
            if let odd = wanted.first(where: { want in !els.contains { matches($0, want) } }) {
                return .failure(UmbraError(64, "\(field.name) has no option \(odd); it takes: \(choices)"))
            }
            for el in els { out.append((field.name, wanted.contains { matches(el, $0) } ? "check" : "uncheck", [:], mark(el["value"]))) }
        case "checkbox":
            guard let on = truth(given) else { return .failure(UmbraError(64, "\(field.name) is a checkbox: give true or false")) }
            out.append((field.name, on ? "check" : "uncheck", [:], mark(nil)))
        case "select":
            out.append((field.name, "select", ["values": strings(given)], mark(nil)))
        default:
            out.append((field.name, "fill", ["value": "\(given)"], mark(nil)))
        }
    }
    return .success(out)
}

/// What a find or mark that found no single control means.
private func lost(_ got: [String: Any], _ form: FormAction, site: String, name: String, page: String) -> UmbraError {
    let again = "open the page and run `learn-forms \(site)` again"
    if got["refused"] as? Bool == true { return UmbraError(4, "the \(name) form now asks for a password, a one-time code or a file; act won't fill it") }
    if let count = got["ambiguous"] as? Int {
        return UmbraError(4, "\(count) forms on \(page) match \(name), so which one is ambiguous; act won't guess (fill one yourself with fill and click)")
    }
    if let field = got["gone"] as? String { return UmbraError(4, "the \(name) form's \(field) control is gone; \(again)") }
    if let buttons = got["button"] as? [String] {
        let now = buttons.isEmpty ? "no button" : buttons.map { "\"\($0)\"" }.joined(separator: ", ")
        return UmbraError(4, form.submit.isEmpty ? "the \(name) form had no button and now has \(now); act won't press it; \(again)"
                                                 : "the \(name) form's button changed: learned \"\(form.submit)\", now \(now); act presses only the learned one; \(again)")
    }
    return UmbraError(4, "the \(name) form is not on \(page) any more; \(again)")
}

/// An action path with its IDs as {params}, as the page URL has them: a form without an action
/// attribute submits to its own page, /orders/1017/refund.
private func template(_ path: String) -> String {
    guard let url = URL(string: "http://h" + path), let route = learned(url)?.route else { return path }
    return String(route.url.dropFirst("http://h".count))
}

/// A refused navigation, without its query: a GET form's would carry the form's hidden values.
private func bare(_ url: URL) -> String {
    guard var parts = URLComponents(url: url, resolvingAgainstBaseURL: false) else { return "" }
    parts.query = nil; parts.fragment = nil
    return parts.string ?? ""
}

private func validSite(_ site: String) -> Bool {
    site.range(of: "^[a-z0-9][a-z0-9-]{0,31}\\z", options: .regularExpression) != nil
}

/// A form's state, code or key field is an address or a coupon, not a credential, so unlike a query
/// name those words alone don't refuse it.
private let credentialWords: Set = ["pass", "passcode", "otp", "pin", "session", "sid", "auth", "ticket", "sig", "mfa", "totp"]

func credential(_ name: String) -> Bool {
    let letters = name.lowercased().filter(\.isLetter)
    var words: [String] = [], word = ""
    for c in name {
        if !c.isLetter || (c.isUppercase && word.last?.isLowercase == true) { if !word.isEmpty { words.append(word) }; word = "" }
        if c.isLetter { word.append(c) }
    }
    words.append(word)
    return secretStems.contains { letters.contains($0) } || words.contains { credentialWords.contains($0.lowercased()) }
}

/// A form as the page shows it now, as an action of `route`'s page. `alike`: others on the page look the same.
private func action(_ form: SeenForm, _ route: Route, alike: Bool) -> FormAction {
    let locator = FormLocator(id: alike ? nil : form.id, name: alike ? nil : form.name, index: form.index, fields: form.fields.map(\.name))
    return FormAction(url: route.url, query: [], examples: route.examples, method: form.method, action: template(form.action),
                      locator: locator, fields: form.fields, submit: form.submit)
}

private func freeName(_ form: SeenForm, _ taken: [String: FormAction]) -> String {
    let base = [form.aria, form.heading, form.submit, form.action].map(snake).first { !$0.isEmpty } ?? "form"
    var name = base, number = 2
    while taken[name] != nil { name = base.prefix(31 - "_\(number)".count) + "_\(number)"; number += 1 }
    return name
}

/// The page's forms as `act here` takes them: found now, never saved. Forms that look alike are left out, as act couldn't tell which one is meant.
func pageForms(_ tab: Tab, _ done: @escaping ([String: FormAction]) -> Void) {
    formJS(tab, ["op": "learn"]) { result in
        guard case .success(let json) = result, let seen = try? JSONDecoder().decode(Seen.self, from: Data(json.utf8)),
              let page = URL(string: seen.url), let (_, route) = learned(page) else { return done([:]) }
        let all = seen.forms.map { action($0, route, alike: false) }
        var named: [String: FormAction] = [:]
        for (form, act) in zip(seen.forms, all) where all.filter({ $0.identity == act.identity }).count == 1 { named[freeName(form, named)] = act }
        done(named)
    }
}

/// Whether a value says what its option's label does: s Small, xl Extra large, 24 "24 hours", but not 24 Market.
private func explains(_ option: FormOption) -> Bool {
    if option.value == option.label { return true }
    let words = { (text: String) in
        text.folding(options: [.caseInsensitive, .diacriticInsensitive], locale: nil).split { !$0.isLetter && !$0.isNumber }
    }
    let numbers = { (words: [Substring]) in Set(words.flatMap { $0.split { !$0.isNumber } }) }
    let value = words(option.value), label = words(option.label)
    guard let first = value.first?.first, label.contains(where: { $0.first == first || (first == "x" && $0.hasPrefix("ex")) }),
          numbers(value).isSubset(of: numbers(label)) else { return false }
    // The value's letters, in order, among the label's.
    var rest = label.joined()[...]
    for character in value.joined() {
        guard let found = rest.firstIndex(of: character) else { return false }
        rest = rest[rest.index(after: found)...]
    }
    return true
}

/// Whether an empty-valued option only asks for a choice ("Choose a size", "----") or can't be submitted.
private func prompts(_ option: FormOption, first: Bool, _ field: FormField) -> Bool {
    guard option.value.isEmpty else { return false }
    if !option.label.contains(where: { $0.isLetter || $0.isNumber }) { return true }
    return first && (field.required || option.label.caseInsensitiveCompare(field.label) == .orderedSame
        || option.label.range(of: #"^\W*(choose|select|please|pick(?!\W?up))\b"#, options: [.regularExpression, .caseInsensitive]) != nil)
}

/// What a field's choices take: their values, or "label"→"value" when a select's values alone could mislead.
private func choices(_ field: FormField) -> [String] {
    guard let all = field.options else { return [] }
    let plain = all.map(\.value).filter { !$0.isEmpty }
    guard field.type == "select" else { return plain }
    // A value chooses the first option that has it, even one that is hidden or disabled.
    var taken: Set<String> = []
    let open = all.enumerated().filter { index, option in
        taken.insert(option.value).inserted && option.unavailable != true && !prompts(option, first: index == 0, field)
    }.map(\.element)
    let labels = Set(open.map { $0.label.lowercased() })
    let misleading = plain.prefix(8).contains { value in value.contains { "|[]\"→".contains($0) || $0.isNewline } }
        || open.prefix(8).contains { option in
            let value = option.value.lowercased(), label = option.label.lowercased()
            return value.isEmpty || (!label.isEmpty && (!explains(option) || (value != label && labels.contains(value))))
        }
    guard misleading else { return plain }
    let pairs = open.map { option in
        let label = option.label.count > 48 ? String(option.label.prefix(47)) + "…" : option.label
        return (label.isEmpty ? "" : literal(label) + "→") + literal(option.value)
    }
    // An option that shares an earlier one's value is chosen only by its label: say there is more.
    let more = all.contains { option in
        option.unavailable != true && !option.value.isEmpty && !open.contains { $0.value == option.value && $0.label == option.label }
    }
    return pairs + (more ? ["…"] : [])
}

/// An action on one line: its name, then its fields (* required) with what a choice takes.
func brief(_ name: String, _ form: FormAction) -> String {
    name + "  " + form.fields.map { field in
        let options = choices(field)
        return field.name + (field.required ? "*" : "") + (options.isEmpty ? "" : "[" + options.prefix(8).joined(separator: "|") + (options.count > 8 ? "|…" : "") + "]")
    }.joined(separator: " ")
}

/// Keep the form's own acknowledgment and warnings even if its popup can no longer be read.
func describeSubmission(_ result: inout [String: Any], outcome: String, unconfirmed: Bool) {
    guard result["submitted"] as? Bool == true, let site = result["site"] as? String,
          let name = result["action"] as? String else { result["text"] = outcome; return }
    var lines = ["submitted \(site) \(name): \(outcome)"]
    if let messages = result["messages"] as? [String], !messages.isEmpty {
        lines.append("messages:")
        lines += messages.map { "  " + $0 }
    }
    // CLI JSON omits text, so a caller must also get the advice in warnings.
    var warnings: [String] = []
    if let existing = result["warnings"] as? [String] { warnings = existing }
    if unconfirmed {
        let warning = "Check the page before submitting again."
        if !warnings.contains(warning) { warnings.append(warning) }
        result["warnings"] = warnings
    }
    result["text"] = (lines + warnings).joined(separator: "\n")
}

func formCommands() -> [Command] {
    [
        Command(name: "learn-forms", help: "Save the visible forms on this tab's page as actions of SITE, so `act SITE ACTION` fills (and with --submit, submits) one in a single call. Each action keeps the page URL (IDs become {params}, query dropped), the method, the action path, how to find the form again, its fields (name, label, type, required, options) and its submit button's label; never what the fields hold. Hidden inputs are left to the page (it keeps its own CSRF tokens). Forms asking for a password, a one-time code or a file, and log-out forms, are never learned. A page without forms saves nothing and is not an error. Learning again updates the same actions.",
                params: [Param(name: "site", kind: .string, help: "Name for the site: lowercase letters, digits and -", required: true, positional: true)]) { args, engine, reply in
            let site = args.string("site") ?? ""
            guard validSite(site) else { return reply(.failure(UmbraError(64, "site names are lowercase letters, digits and -, at most 32"))) }
            guard site != "here" else { return reply(.failure(UmbraError(64, "here means the current page to act; pick another site name"))) }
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
                    // Only actions from before this call are found again, so two forms seen now never merge.
                    let before = all[site] ?? [:]
                    var actions = before, saved: [String] = [], taken: Set<String> = []
                    let shape = { (form: SeenForm) in [route.url, template(form.action), form.method, form.submit] + form.fields.map(\.name).sorted() }
                    for form in seen.forms {
                        let key = shape(form)
                        guard !saved.contains(where: { actions[$0]?.identity == key }) else { continue }
                        // Forms that look alike (one per row of a cart) are one action; their ids don't say which row.
                        let alike = seen.forms.filter { shape($0) == key }.count > 1
                        let action = action(form, route, alike: alike)
                        let old = before.keys.sorted().filter { !taken.contains($0) && before[$0]!.url == route.url }
                        let name = old.first { action.locator.id != nil && before[$0]!.locator.id == action.locator.id } ?? old.first { before[$0]!.identity == key } ?? freeName(form, actions)
                        taken.insert(name)
                        actions[name] = action
                        saved.append(name)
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
        Command(name: "act", help: "Run a form action learned by learn-forms: load its page in a tab (default act-SITE), find the form again (same action path, method and fields), and fill --values (a JSON object, field name → value: text, an option's value or label for a select or radio, true or false for a checkbox, a list for several) with native input. Without --submit it only fills and returns a preview: each field's value read back, validation messages, and the button it would press; the page's own navigations are refused while it fills (listed as blocked), though a page script's fetch autosave can't be. With --submit it presses only the learned button and returns the page it led to, what changed and any message the page showed. Refuses unknown fields, and credential-like names: containing token, secret, passw, csrf, xsrf, sessid, sessionid, apikey, credential, signature, nonce, jwt, verifier or passcode, or with the word pass, otp, pin, session, sid, auth, ticket, sig, mfa or totp (code, state and key fill). Exits 4 if the form is gone or its button changed (learn-forms again) or several forms match (ambiguous).",
                params: [Param(name: "site", kind: .string, help: "Site name given to learn-forms", required: true, positional: true),
                         Param(name: "action", kind: .string, help: "Action name from forms", required: true, positional: true),
                         Param(name: "values", kind: .string, help: "JSON object of field name → value"),
                         Param(name: "params", kind: .string, help: "JSON object of the page's {params}"),
                         Param(name: "submit", kind: .boolean, help: "Press the submit button (otherwise only fill and preview)"),
                         Param(name: "tab", kind: .string, help: "Tab to work in (default: act-SITE, created if new; for here, the current tab)"), lookParam],
                usesTab: false, timeout: 120, run: withForms { args, engine, actions, page, reply in
            let site = args.string("site") ?? "", name = args.string("action") ?? ""
            guard let form = actions[name] else {
                let known = actions.isEmpty ? "no forms it can fill" : actions.keys.sorted().joined(separator: ", ")
                return reply(.failure(UmbraError(64, page == nil ? "no form action \(name) for \(site); `forms` lists what was learned" : "no form \(name) on this page; it has \(known)")))
            }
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
            switch page?.web.url.map(Result.success) ?? resolve(Route(url: form.url, query: form.query, examples: form.examples), params) {
            case .failure(let error): return reply(.failure(error))
            case .success(let resolved): url = resolved
            }
            let tabName = page?.name ?? args.string("tab") ?? "act-\(site)"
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
            let hold = tab.hold(operation)
            if let operation {
                engine.runtime.onCancel(operation) { [weak tab] in tab?.cancelOperation() }
                engine.runtime.onFinish(operation, hold.release)
            }
            let run = { (command: String, input: [String: Any], done: @escaping Reply) in
                engine.runtime.nested(command, input.merging(["tab": tabName]) { $1 }, of: args, done)
            }
            let others = actions.filter { $0.key != name && $0.value.url == form.url && $0.value.action != nil }.values
                .map { ["action": $0.action!, "method": $0.method, "submit": $0.submit, "fields": $0.fields.map(\.name)] as [String: Any] }
            let want: [String: Any] = ["id": form.locator.id ?? NSNull(), "name": form.locator.name ?? NSNull(), "action": form.action ?? NSNull(),
                                       "method": form.method, "fields": form.fields.map(\.name), "others": others]
            var blocked: [String] = []
            var blockedNote: String { "the page tried to send the form when a field changed; Umbra stopped it: " + blocked.joined(separator: ", ") }
            var popupNotices: String?
            let finish: Reply = { [weak tab] result in
                guard let tab else { return reply(result) }
                tab.allowNavigation = nil
                if args.bool("submit"), !blocked.isEmpty, case .failure(let error) = result {
                    let details = error.details.merging(["blocked": blocked, "hint": blockedNote]) { old, _ in old }
                    return reply(.failure(UmbraError(error.code, error.message, details: details)))
                }
                looking(tab, engine, args, reply, notices: popupNotices)(result)
            }
            if let operation { engine.runtime.onCancel(operation) { [weak tab] in tab?.allowNavigation = nil } }
            let token = UUID().uuidString.lowercased()
            var marks = 0
            var previous: [String: Any]?
            var accepted: [[String: Any]] = []
            // Each command gets its control from the form found again just before it, so a page that
            // changed in between can't turn one control's address into another's.
            func mark(_ target: [String: Any], _ done: @escaping (String) -> Void) {
                marks += 1
                formJS(tab, ["op": "mark", "want": want, "token": "\(token)-\(marks)", "after": previous ?? NSNull()].merging(target) { $1 }) { result in
                    guard case .success(let json) = result else { if case .failure(let e) = result { finish(.failure(e)) }; return }
                    let got = object(json)
                    if let field = got["accepted"] as? [String: Any] { accepted.append(field) }
                    if let sel = got["sel"] as? String { return done(sel) }
                    let error = lost(got, form, site: site, name: name, page: tab.web.url.map(bare) ?? url.absoluteString)
                    // A removed field can prevent finding the form even before the final check.
                    guard got["missing"] as? Bool == true, !accepted.isEmpty else { return finish(.failure(error)) }
                    tab.umbra("changedField", ["accepted": accepted]) { result in
                        let message = (try? result.get())?["changedField"] as? String
                        finish(.failure(message.map { UmbraError(4, $0) } ?? error))
                    }
                }
            }
            tab.status = nil
            // Loaded here rather than through open, which would make this tab the caller's current one.
            let begin: Reply = { opened in
                if case .failure(let error) = opened { return reply(.failure(error)) }
                // Until it presses the learned button, nothing act does may send the form: a page that
                // submits when a field changes is stopped. Its own fetch or XHR can't be.
                tab.allowNavigation = { url in blocked.append(bare(url)); return false }
                formJS(tab, ["op": "find", "want": want]) { result in
                    guard case .success(let json) = result else { if case .failure(let e) = result { finish(.failure(e)) }; return }
                    let found = object(json)
                    guard let live = found["fields"] as? [String: Any] else {
                        return finish(.failure(lost(found, form, site: site, name: name, page: tab.web.url.map(bare) ?? url.absoluteString)))
                    }
                    let plan: [Step]
                    switch steps(form, values, live, site: site) {
                    case .failure(let error): return finish(.failure(error))
                    case .success(let list): plan = list
                    }
                    let start = found["url"] as? String ?? ""
                    var base: [String: Any] = ["site": site, "action": name, "found": found["how"] ?? "", "submit": form.submit]
                    var notes: [String] = []
                    func reportBlocked() {
                        if !blocked.isEmpty { base["blocked"] = blocked; notes.append(blockedNote) }
                    }
                    func fill(_ index: Int, then: @escaping () -> Void) {
                        guard index < plan.count else { return then() }
                        let step = plan[index]
                        mark(step.control) { sel in
                            run(step.command, step.args.merging(["target": sel]) { $1 }) { result in
                                if case .failure(let error) = result { return finish(.failure(UmbraError(error.code, "\(step.field): \(error.message)", details: error.details))) }
                                if args.bool("submit"), case .success(let state) = result {
                                    previous = ["field": step.field]
                                    previous?["ref"] = state["ref"]
                                    previous?["type"] = (live[step.field] as? [String: Any])?["type"]
                                }
                                fill(index + 1, then: then)
                            }
                        }
                    }
                    fill(0) {
                        guard args.bool("submit") else {
                            reportBlocked()
                            return formJS(tab, ["op": "read", "want": want]) { read in
                                let state: [String: Any]
                                switch read {
                                case .failure(let error):
                                    return finish(.failure(UmbraError(error.code, "\(site) \(name): could not read the form back after filling it: \(error.message)", details: error.details)))
                                case .success(let text): state = object(text)
                                }
                                let shownValues = state["values"] as? [String: Any] ?? [:], invalid = state["invalid"] as? [String: String] ?? [:]
                                let messages = state["messages"] as? [String] ?? []
                                let now = state["url"] as? String ?? url.absoluteString
                                if !start.isEmpty, now != start {
                                    base["moved"] = now
                                    notes.append("the page changed its address to \(now) while filling (no new page loaded; a script may have saved something)")
                                }
                                let button = form.submit.isEmpty ? "Enter" : "\"\(form.submit)\""
                                var lines = ["filled \(site) \(name) at \(now); not submitted (--submit would press \(button))"]
                                lines += form.fields.filter { shownValues.keys.contains($0.name) }.map { "  \($0.name) = \(literal(shownValues[$0.name]))" }
                                if !invalid.isEmpty { lines.append("invalid:"); lines += invalid.sorted { $0.key < $1.key }.map { "  \($0.key): \($0.value)" } }
                                if !messages.isEmpty { lines.append("messages:"); lines += messages.map { "  " + $0 } }
                                lines += notes
                                base.merge(["submitted": false, "url": now, "values": shownValues, "invalid": invalid,
                                            "messages": messages, "text": lines.joined(separator: "\n")]) { $1 }
                                finish(.success(base))
                            }
                        }
                        let target: [String: Any] = form.submit.isEmpty
                            ? ["enter": form.fields.filter { !["checkbox", "radio", "select", "textarea"].contains($0.type) }.map(\.name)]
                            : ["press": form.submit]
                        mark(target) { sel in
                            engine.runtime.waitingToPress(operation)
                            var input: [String: Any] = ["target": sel, "_submission": FormSubmission(fields: accepted)]
                            if form.submit.isEmpty { input["keys"] = ["Enter"] }
                            run(form.submit.isEmpty ? "press" : "click", input) { pressed in
                                guard case .success(let value) = pressed else { return finish(pressed) }
                                reportBlocked()
                                let navigated = value["navigated"] as? Bool == true || value["newTab"] != nil
                                let status = Race()
                                func report(_ read: Result<String, UmbraError>) {
                                    guard status.win(), operation == tab.operation else { return }
                                    let state: [String: Any]
                                    var unconfirmed = value["text"] == nil || (value["newTab"] != nil && value["url"] == nil)
                                    switch read {
                                    case .success(let json): state = object(json)
                                    case .failure:
                                        notes.append("Could not read the result.")
                                        unconfirmed = true
                                        state = [:]
                                    }
                                    let invalid = state["invalid"] as? [String: String] ?? [:], messages = state["messages"] as? [String] ?? []
                                    if !navigated, !invalid.isEmpty {
                                        return finish(.failure(UmbraError(4, "the page did not accept the form: " + invalid.sorted { $0.key < $1.key }.map { "\($0.key): \($0.value)" }.joined(separator: "; "),
                                                                          details: ["invalid": invalid, "messages": messages])))
                                    }
                                    base.merge(["submitted": true, "navigated": navigated, "changed": [],
                                                "messages": messages]) { $1 }
                                    if !notes.isEmpty { base["warnings"] = notes }
                                    describeSubmission(&base, outcome: value["text"] as? String ?? "no confirmation", unconfirmed: unconfirmed)
                                    if value["newTab"] != nil { popupNotices = actionNotices(value) }
                                    // Keep status messages from the form, but never use its page as the popup's destination.
                                    let page = value["newTab"] == nil ? state : [:]
                                    for key in ["newTab", "url", "title", "changed"] {
                                        if let field = value[key] ?? page[key] { base[key] = field }
                                    }
                                    finish(.success(base))
                                }
                                if value["newTab"] != nil {
                                    DispatchQueue.main.asyncAfter(deadline: .now() + previewBudget(engine, args)) {
                                        report(.failure(UmbraError(2, "status unavailable")))
                                    }
                                }
                                formJS(tab, ["op": "read", "want": navigated ? NSNull() : want], report)
                            }
                        }
                    }
                }
            }
            tab.wake(render: true) { page == nil ? tab.load(url, done: settle(tab, engine, Args(values: [:]), begin, requested: url)) : begin(.success([:])) }
        }),
    ]
}

/// act's forms: a site's saved ones, or with `here` those of the page its tab shows (`page`), found now.
private func withForms(_ act: @escaping (Args, Engine, [String: FormAction], Tab?, @escaping Reply) -> Void) -> (Args, Engine, @escaping Reply) -> Void {
    { args, engine, reply in
        let site = args.string("site")
        guard site == "here" else {
            // A site nothing was learned for has no forms, and act says so.
            do { return act(args, engine, try readForms().first { $0.key == site }?.value ?? [:], nil, reply) }  // lint:allow silent-default see above
            catch { return reply(.failure(error as! UmbraError)) }
        }
        guard let tab = pick(args, engine, reply) else { return }
        guard tab.handoff == nil, tab.busy == 0 else {
            return reply(.failure(UmbraError(1, "tab \(tab.name) is busy. Wait for the current action to finish.")))
        }
        // This page may still be loading. Hold it through discovery, then transfer
        // control synchronously to the form action, which takes its own hold.
        let hold = tab.hold(args.operation)
        // Closing a loading tab invalidates the operation that settled is waiting for.
        // Answer the caller even if the page never reaches the discovery callback.
        tab.onClose = { reply(.failure(UmbraError(4, "tab closed during form discovery"))) }
        if let operation = args.operation {
            engine.runtime.onFinish(operation) { tab.onClose = nil; hold.release() }
        }
        settled(tab) {
            pageForms(tab) { forms in
                if let operation = args.operation, !engine.runtime.isActive(operation) { return }
                tab.onClose = nil
                hold.release()
                act(args, engine, forms, tab, reply)
            }
        }
    }
}
