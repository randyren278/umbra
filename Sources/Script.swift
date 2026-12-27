// script: many commands in one call. The agent's JavaScript runs in a blank scratch tab's own web process,
// never in the daemon or in a site's page, so a loop that never ends costs only that tab. `umbra.open(…)`,
// `umbra.click(…)` and the rest each run one ordinary command as a step of the request.
import Foundation
import WebKit

private let scriptWorld = WKContentWorld.world(name: "umbra-script")
private let scriptSteps = 200
/// Commands whose answer is their text; eval's is its value, and every other command's is its whole reply.
private let textual: Set = ["text", "markdown", "html", "get", "snapshot", "observe"]

private let scriptJS = #"""
const log = [], recovery = new WeakMap(), messages = new Map();
const call = async (name, args) => {
  const answer = JSON.parse(await webkit.messageHandlers.umbraScript.postMessage(JSON.stringify([name, args])));
  if ('error' in answer) {
    const error = Object.assign(new Error([answer.error, answer.hint].filter(Boolean).join(' ')), { code: answer.code });
    if (answer.hint || answer.read) {
      recovery.set(error, answer);
      messages.set(error.message, answer);
    }
    throw error;
  }
  return answer.value;
};
const umbra = new Proxy({}, { get: (_, name) => typeof name === 'string' && name !== 'then' ? (...args) => call(name, args) : undefined });
const show = x => typeof x === 'string' ? x : JSON.stringify(x);
const print = { log: (...xs) => { log.push(xs.map(show).join(' ')); } };
const AsyncFunction = (async () => {}).constructor;
try {
  const value = await new AsyncFunction('umbra', 'console', body)(umbra, print);
  return JSON.stringify({ value: value === undefined ? null : value, log });
} catch (error) {
  // Only an escaping command error carries its recovery step. The script may have caught an earlier one.
  // A wrapper can add context with Error.cause. Don't invoke getters or follow a cycle forever.
  const steps = [];
  for (let i = 0, cause = error; i < 8 && cause instanceof Error; i++) {
    if (recovery.has(cause)) steps.push(recovery.get(cause));
    cause = Object.getOwnPropertyDescriptor(cause, 'cause')?.value;
  }
  // Some callers wrap the complete message instead of passing the original error.
  const message = messages.size ? String(error) : '';
  for (const [original, result] of messages) if (message.includes(original)) steps.push(result);
  const step = steps.find(x => x.hint) ?? steps[0];
  if (step) {
    const text = step.hint ? message.replace(' ' + step.hint, '') : message;
    return { error: text.includes(step.error) ? text : text + ': ' + step.error, hint: step.hint ?? null, read: steps.some(x => x.read) };
  }
  throw error;
}
"""#

/// The script's calls, positional arguments then an options object, as a command's named values.
private func scriptArguments(_ command: Command, _ given: [Any]) throws -> [String: Any] {
    var values: [String: Any] = [:], given = given.filter { !($0 is NSNull) }
    let params = parameters(command), positional = command.params.filter(\.positional)
    if let options = given.last as? [String: Any] {
        given.removeLast()
        for (key, value) in options where !(value is NSNull) { values[kebab(key)] = value }
    }
    for param in positional where !given.isEmpty {
        if param.kind == .array { values[param.name] = given.flatMap { $0 as? [Any] ?? [$0] }; given = [] } else { values[param.name] = given.removeFirst() }
    }
    if given.count == 1, given[0] is String, values["target"] == nil, command.params.contains(where: { $0.name == "target" }) {
        values["target"] = given.removeFirst()  // text("#total") for text --target
    }
    guard given.isEmpty else { throw UmbraError(64, "too many arguments; \(usageLine(command))") }
    for (key, value) in values {
        guard let param = params.first(where: { $0.name == key }) else { throw UmbraError(64, "\(command.name) has no option \(key); \(usageLine(command))") }
        switch param.kind {
        case .string where value is [String: Any] || value is [Any]:  // --values '{…}' is JSON text on the command line
            values[key] = String(decoding: try JSONSerialization.data(withJSONObject: value), as: UTF8.self)
        case .string: values[key] = "\(value)"
        case .array: values[key] = (value as? [Any] ?? [value]).map { "\($0)" }
        case .number, .boolean: break
        }
    }
    return values
}

/// learnForms as learn-forms.
private func kebab(_ name: String) -> String {
    name.reduce(into: "") { $0 += $1.isUppercase ? "-" + $1.lowercased() : String($1) }
}

private final class Script: NSObject, WKScriptMessageHandlerWithReply {
    let engine: Engine, args: Args
    var ran: [String] = []
    var usedPage = false
    init(_ engine: Engine, _ args: Args) { self.engine = engine; self.args = args }

    func step(_ command: Command, _ input: [String: Any], outline: Bool = false, _ reply: @escaping Reply) {
        var values = input
        for key in ["agent", "task", "deadline", "cwd", "sitesFile"] { values[key] = args.values[key] }
        values["_parent"] = args.string("request")
        values["_parentOperation"] = args.operation
        engine.runtime.submit(command, Args(values: values), scriptOutline: outline, reply)
    }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage,
                               replyHandler: @escaping @MainActor @Sendable (Any?, String?) -> Void) {
        let answer = { (value: [String: Any]) in
            let data = try? JSONSerialization.data(withJSONObject: jsonSafe(value))
            replyHandler(data.map { String(decoding: $0, as: UTF8.self) }, data == nil ? "the answer is not JSON" : nil)
        }
        do {
            let call = (message.body as? String).flatMap { try? JSONSerialization.jsonObject(with: Data($0.utf8)) } as? [Any]
            guard let name = (call?.first as? String).map(kebab), let given = call?.last as? [Any] else { throw UmbraError(64, "not a command") }
            guard let command = lookup(name), !coordinators.contains(command.name) else { throw UmbraError(64, "umbra.\(name) is not a command a script can run") }
            guard ran.count < scriptSteps else { throw UmbraError(64, "a script runs at most \(scriptSteps) commands") }
            var values = try scriptArguments(command, given)
            try validate(command, values)
            ran.append(command.name)
            let usesPage = command.usesTab || (command.name == "act" && values["site"] as? String == "here")
            if usesPage { usedPage = true }
            if let tab = args.string("tab") {
                // Only act here uses the current page. Saved forms keep their own site tab.
                if values["tab"] == nil, usesPage {
                    values["tab"] = tab
                }
                if command.name == "tab", values["name"] == nil, let action = values["action"] as? String,
                   action == "close" || action == "select" {
                    values["name"] = tab
                }
            }
            step(command, values) { result in
                switch result {
                case .failure(let error):
                    var failure: [String: Any] = ["error": "\(command.name): \(error.message)", "code": Int(error.code)]
                    failure["hint"] = error.details["hint"]
                    failure["read"] = command.name == "read"
                    answer(failure)
                case .success(let value):
                    answer(["value": command.name == "eval" ? value["value"] ?? NSNull() : textual.contains(command.name) ? value["text"] ?? value : value])
                }
            }
        } catch let error as UmbraError { answer(["error": error.message, "code": Int(error.code)]) } catch { answer(["error": "\(error)", "code": 64]) }
    }
}

func scriptCommands() -> [Command] {
    [
        Command(name: "script", help: """
            Run JavaScript that drives the browser with many commands in one call: `await umbra.open(url)`, `umbra.click("text=Next")`, \
            `umbra.fill(target, value)`, `umbra.act("here", "search", {values: {q: "x"}, submit: true})`. Every command is there under its own \
            name (learn-forms is learnForms), with its arguments in order, then its options as an object. text, markdown, html, get and snapshot give a \
            string, eval its value, the others their --json reply. A failed command throws an Error with its exit code as .code. Use \
            variables, if, loops and try as usual, and `return` the answer; with nothing returned, the reply is the page's outline.
            """,
                params: [Param(name: "body", kind: .string, help: "JavaScript (async function body); `-` or omitted reads stdin on the CLI", positional: true),
                         Param(name: "tab", kind: .string, help: "Default tab for page commands, act here and unnamed tab close or select. A step can specify another tab.")],
                usesTab: false, timeout: 120) { args, engine, reply in
            guard let body = args.string("body"), !body.isEmpty else { return reply(.failure(UmbraError(64, "script needs JavaScript, as an argument or on stdin"))) }
            guard let (tab, finish) = scratch(engine, "script", args, reply) else { return }
            let script = Script(engine, args), controller = tab.web.configuration.userContentController
            controller.addScriptMessageHandler(script, contentWorld: scriptWorld, name: "umbraScript")
            var done = false
            // Closing the tab doesn't stop a loop that never yields; ending its web process does.
            if let operation = args.operation { engine.runtime.onFinish(operation) { if !done { tab.restartWebProcess() } } }
            tab.run(scriptJS, ["body": body], in: scriptWorld) { result in
                done = true
                controller.removeScriptMessageHandler(forName: "umbraScript", contentWorld: scriptWorld)
                let page = { (done: @escaping (String?) -> Void) in
                    // A read and a status query can both finish without using the selected page.
                    if case .failure = result, !script.usedPage, script.ran.contains("read") { return done(nil) }
                    // A script holds its own scratch tab, not the page it describes.
                    // Reserve that page like any other step, including on the failure path.
                    guard !script.ran.isEmpty, let observe = lookup("observe"),
                          case .success(let shown) = engine.tab(args), shown.operation == nil,
                          let job = engine.runtime.jobs.first(where: { $0.operation == args.operation }) else { return done(nil) }
                    let budget = min(0.5, job.deadline.timeIntervalSinceNow - 0.1)
                    guard budget > 0 else { return done(nil) }
                    script.step(observe, ["tab": shown.name, "max": lookBudget, "timeout": budget], outline: true) { result in
                        guard case .success(let page) = result else { return done(nil) }
                        done(page["text"] as? String)
                    }
                }
                let after = script.ran.isEmpty ? "" : "\nafter: " + script.ran.joined(separator: ", ")
                switch result {
                case .failure(let error):
                    // The page as it stands goes with the failure: what the caller needs to try again.
                    page { text in
                        finish(.failure(UmbraError(error.code, ([error.message + after] + [text].compactMap { $0 }.map { "page:\n" + $0 }).joined(separator: "\n"), details: ["ran": script.ran])))
                    }
                case .success(let value):
                    if let step = value as? [String: Any], let reason = step["error"] as? String {
                        let report = { (text: String?) in
                            var message = "script failed: \(reason)" + after
                            if let text { message += "\npage:\n" + text }
                            var details: [String: Any] = ["ran": script.ran]
                            details["hint"] = step["hint"] as? String
                            finish(.failure(UmbraError(2, message, details: details)))
                        }
                        if step["read"] as? Bool == true || (!script.usedPage && script.ran.contains("read")) { return report(nil) }
                        return page(report)
                    }
                    guard let got = (value as? String).flatMap({ try? JSONSerialization.jsonObject(with: Data($0.utf8)) }) as? [String: Any],
                          let log = got["log"] as? [String], let returned = got["value"] else { return finish(.failure(UmbraError(1, "the script's answer is not JSON"))) }
                    let answer = { (text: String?) in
                        finish(.success(["value": returned, "log": log, "ran": script.ran, "text": (log + [text].compactMap { $0 }).joined(separator: "\n")]))
                    }
                    returned is NSNull && log.isEmpty ? page(answer) : answer(rendered(returned))
                }
            }
        },
    ]
}
