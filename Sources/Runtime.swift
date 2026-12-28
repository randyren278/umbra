// Main-thread ownership, admission and per-tab scheduling for the shared browser.
import Foundation
import Dispatch
import Darwin

private final class MemoryHeadroom {
    let reserve = UInt64(runtimeLimit("UMBRA_MIN_AVAILABLE_MB", 512, 0...16384)) * 1048576
    let job = UInt64(runtimeLimit("UMBRA_JOB_MB", 128, 1...4096)) * 1048576
    private let host = mach_host_self()
    private var checked = Date.distantPast
    private var sample: UInt64?

    deinit { mach_port_deallocate(mach_task_self_, host) }

    var available: UInt64? {
        guard Date().timeIntervalSince(checked) >= 1 else { return sample }
        checked = Date()
        var stats = vm_statistics64_data_t()
        var count = mach_msg_type_number_t(MemoryLayout<vm_statistics64_data_t>.stride / MemoryLayout<integer_t>.stride)
        let status = withUnsafeMutablePointer(to: &stats) { pointer in
            pointer.withMemoryRebound(to: integer_t.self, capacity: Int(count)) {
                host_statistics64(host, host_flavor_t(HOST_VM_INFO64), $0, &count)
            }
        }
        sample = status == KERN_SUCCESS ? (UInt64(stats.free_count) + UInt64(stats.inactive_count)) * UInt64(vm_page_size) : nil
        return sample
    }
}

/// A command's own arguments, as a compile recording keeps them: the runtime's plumbing (a request id, the
/// tab it acts on, ownership, a deadline) is not part of what the agent chose to do.
func replayArgs(_ values: [String: Any]) -> [String: Any] {
    let plumbing = ["request", "tab", "agent", "task", "deadline"]
    var args: [String: Any] = [:]
    for (key, value) in values where !key.hasPrefix("_") && !plumbing.contains(key) { args[key] = value }
    return args
}

let pressEffectHint = "The action may have taken effect. Check the page before retrying."

final class Runtime {
    struct Lease {
        let agent: String
        let task: String
        var expires: Date
        var json: [String: Any] { ["agent": agent, "task": task, "expires": expires.timeIntervalSince1970] }
    }
    final class Job {
        var obstacle: String?  // set once a click or submit looks for its target
        var pressed = false
        var stepHint: String?  // from a step that ran out of time with this request
        let id: String
        let operation: String
        let command: Command
        let args: Args
        let tab: Tab?
        var managedTarget: Tab?  // act and api browser take their own holds
        var scriptOutline = false
        let lane: String
        let accepted = Date()
        let deadline: Date
        let reply: Reply
        let bytes: Int
        var started: Date?
        var handedOff: Set<UUID> = []
        var scratchTabs: [Tab] = []
        var onCancel: [() -> Void] = []
        var onFinish: [() -> Void] = []
        var failureDetails: (() -> [String: Any])?
        var timer: DispatchSourceTimer?
        var hold: Hold?
        var finished = false
        var waitingForReplay = false
        var coordinator: Bool { waitingForReplay || ["batch", "workflow", "script", "habits", "events", "diagnose", "keep-signed-in"].contains(command.name) }
        init(_ id: String, _ operation: String, _ command: Command, _ args: Args, _ tab: Tab?, _ lane: String, _ deadline: Date, _ reply: @escaping Reply) {
            self.id = id; self.operation = operation; self.command = command; self.args = args; self.tab = tab
            self.lane = lane; self.deadline = deadline; self.reply = reply
            self.bytes = (try? JSONSerialization.data(withJSONObject: args.values).count) ?? 0
        }
        var json: [String: Any] {
            ["request": id, "command": command.name, "tab": tab?.name as Any? ?? NSNull(),
             "agent": args.string("agent") ?? "", "task": args.string("task") ?? "",
             "state": started == nil ? "queued" : "running", "accepted": accepted.timeIntervalSince1970,
             "deadline": deadline.timeIntervalSince1970]
        }
    }
    unowned let engine: Engine
    let pendingLimit = runtimeLimit("UMBRA_PENDING", 256, 1...4096)
    let queueByteLimit = runtimeLimit("UMBRA_QUEUE_BYTES", 32 * 1024 * 1024, 1024...268435456)
    let activeLimit = runtimeLimit("UMBRA_ACTIVE", 32, 1...256)
    let tabLimit = runtimeLimit("UMBRA_TABS", 128, 1...1024)
    var jobs: [Job] = []
    var leases: [String: Lease] = [:]
    private var cancellations: [String: (agent: String?, task: String?, until: Date)] = [:]
    var history: [[String: Any]] = []
    var completed = 0, rejected = 0, cancelled = 0, timedOut = 0, peakQueued = 0, peakActive = 0
    var connectionCount: (() -> Int)?
    var pressure = "normal"
    private let headroom = MemoryHeadroom()
    var effectiveActiveLimit: Int {
        let limit = pressure == "critical" ? 0 : pressure == "warning" ? max(1, activeLimit / 2) : activeLimit
        guard limit > 0, let available = headroom.available else { return limit }
        guard available > headroom.reserve else { return 0 }
        return min(limit, max(1, Int((available - headroom.reserve) / headroom.job)))
    }
    var reclaimed = 0
    private var draining = false
    private var finishing = 0
    private var admissionTimer: DispatchSourceTimer?
    private var pressureSource: DispatchSourceMemoryPressure?

    init(_ engine: Engine) {
        self.engine = engine
        let source = DispatchSource.makeMemoryPressureSource(eventMask: [.normal, .warning, .critical], queue: .main)
        source.setEventHandler { [weak self] in
            guard let self, let source = self.pressureSource else { return }
            let event = source.data
            self.pressure = event.contains(.critical) ? "critical" : event.contains(.warning) ? "warning" : "normal"
            self.reclaimed += self.engine.reclaim(critical: self.pressure == "critical", pressured: self.pressure != "normal")
            self.drain()
        }
        source.resume()
        pressureSource = source
    }

    func lease(_ tab: Tab) -> Lease? {
        guard let lease = leases[tab.name] else { return nil }
        if lease.expires <= Date(), tab.busy == 0, !jobs.contains(where: { $0.tab === tab }) { leases.removeValue(forKey: tab.name); return nil }
        return lease
    }

    func ownerError(_ tab: Tab, _ args: Args) -> UmbraError? {
        if let owner = tab.extras["apiAgent"] as? String,
           (args.string("agent") ?? "") != owner || (args.string("task") ?? "") != (tab.extras["apiTask"] as? String ?? "") {
            return UmbraError(64, "tab \(tab.name) belongs to an API agent/task; provide its matching --agent and --task")
        }
        guard let owner = lease(tab), owner.agent != args.string("agent") || owner.task != (args.string("task") ?? "") else { return nil }
        return UmbraError(64, "tab \(tab.name) is leased by another agent/task; provide its matching --agent and --task")
    }

    private func accessError(_ tab: Tab, _ args: Args) -> UmbraError? {
        if let error = ownerError(tab, args) { return error }
        guard tab.handoff == nil else {
            return UmbraError(1, "tab is under human control. Wait for handoff to end, then take a fresh snapshot.")
        }
        if let operation = args.string("_parentOperation") ?? args.operation,
           jobs.contains(where: { $0.operation == operation && $0.handedOff.contains(tab.id) }) {
            return UmbraError(1, "handoff interrupted this request. Take a fresh snapshot before continuing.")
        }
        return nil
    }

    func scratchOwner(_ tab: Tab) -> Job? {
        jobs.first { job in job.scratchTabs.contains { $0 === tab } }
    }

    func hasWork(_ tab: Tab) -> Bool {
        jobs.contains { $0.tab === tab } || scratchOwner(tab) != nil
    }

    // A scratch tab belongs to one request until that request closes it. Check new
    // commands before they can take a hold and replace its operation.
    private func admissionError(_ tab: Tab, _ args: Args, replayTab: Tab? = nil) -> UmbraError? {
        if let error = accessError(tab, args) { return error }
        if tab !== replayTab, scratchOwner(tab) != nil {
            return UmbraError(1, "this tab is temporary. Open a named tab instead.")
        }
        return nil
    }

    private func changesAllTabs(_ command: Command, _ args: Args) -> Bool {
        command.name == "block" && args.bool("all") && (args.bool("none") || !args.strings("types").isEmpty)
    }

    // Both the target of an event subscription and the set of tabs can change in the queue.
    private func indirectTargetError(_ command: Command, _ args: Args) -> UmbraError? {
        if command.name == "events", let target = engine.tabs.first(where: { $0.name == args.string("target") }) {
            return admissionError(target, args)
        }
        if changesAllTabs(command, args) {
            for tab in engine.tabs {
                if let error = admissionError(tab, args) { return error }
            }
        }
        return nil
    }

    // act and api browser manage their own holds. They still target an existing tab
    // even when a full queue or a busy API session delays their command body.
    private func managedTab(_ command: Command, _ args: Args) -> Tab? {
        let name: String
        switch command.name {
        case "act":
            guard let site = args.string("site") else { return nil }
            if site == "here" { return try? engine.tab(args).get() }
            name = args.string("tab") ?? "act-\(site)"
        case "api" where args.string("action") == "browser":
            guard let session = args.string("name") else { return nil }
            name = args.string("tab") ?? "api-\(session)"
        default: return nil
        }
        return engine.tabs.first { $0.name == name }
    }

    // Requests can queue while handoff is waiting for the tab or checking --until.
    // Refuse them when the person takes over, before a timeout or cancellation releases the lane.
    func handoffStarted(_ tab: Tab, parent: String?) {
        // Coordinators submit steps one by one. Only a plan that requested this handoff
        // can continue in the same tab after the person hands it back.
        tab.handoffCoordinator = parent
        stopRecordingForHandoff(tab)
        // Finish the whole group before releasing a slot. Otherwise interrupting an
        // earlier observer can start the next one midway through the handoff.
        finishing += 1
        defer { finishing -= 1; if finishing == 0 { drain() } }
        for job in jobs where job.coordinator && job.operation != parent { job.handedOff.insert(tab.id) }
        for job in jobs {
            let queued = job.started == nil && (job.tab ?? managedTab(job.command, job.args)) === tab
            let watching = job.command.name == "events" && job.args.string("target") == tab.name
            if queued || watching || changesAllTabs(job.command, job.args), let error = accessError(tab, job.args) {
                finish(job, .failure(error), interrupt: watching)
            }
        }
    }

    func submit(_ command: Command, _ input: Args, scriptOutline: Bool = false, replayTab: Tab? = nil, _ reply: @escaping Reply) {
        let reply = Once("\(command.name) answered its client twice", reply).call
        if let parentID = input.string("_parent") {
            guard let parent = jobs.first(where: { $0.id == parentID && !$0.finished && $0.deadline > Date() }),
                  input.string("_parentOperation").map({ $0 == parent.operation }) ?? true,
                  parent.args.string("agent") == input.string("agent"), parent.args.string("task") == input.string("task") else {
                return reply(.failure(UmbraError(2, "parent request is no longer active or has different ownership")))
            }
        }
        let controls = ["runtime", "tasks", "cancel", "stop", "status", "processes"]
        if controls.contains(command.name) { return command.run(input, engine, reply) }
        let id = input.string("request") ?? UUID().uuidString.lowercased()
        cancellations = cancellations.filter { $0.value.until > Date() }
        if let cancellation = cancellations[id], cancellation.agent == input.string("agent"), cancellation.task == input.string("task") {
            cancellations[id] = nil
            return reply(.failure(UmbraError(2, "request cancelled before dispatch")))
        }
        guard !id.isEmpty, id.count <= 256, !jobs.contains(where: { $0.id == id }) else { return reply(.failure(UmbraError(64, "request must be a unique nonempty identifier of at most 256 characters"))) }
        guard ["agent", "task", "tab", "name"].allSatisfy({ (input.string($0)?.count ?? 0) <= 256 }) else { return reply(.failure(UmbraError(64, "agent, task and tab labels must be at most 256 characters"))) }
        let bytes = (try? JSONSerialization.data(withJSONObject: input.values).count) ?? 0
        guard jobs.reduce(0, { $0 + $1.bytes }) + bytes + 512 <= queueByteLimit else { rejected += 1; return reply(.failure(UmbraError(1, "runtime argument byte budget exhausted; retry after an active task completes"))) }
        guard jobs.count < pendingLimit else { rejected += 1; return reply(.failure(UmbraError(1, "runtime queue full (\(pendingLimit)); retry after an active task completes"))) }
        let seconds = input.number("timeout") ?? command.timeout
        guard seconds.isFinite, seconds > 0, seconds <= 86400 else { return reply(.failure(UmbraError(64, "timeout must be between 0 and 86400 seconds"))) }
        let deadlineNumber = input.number("deadline") ?? Date().addingTimeInterval(seconds).timeIntervalSince1970
        guard deadlineNumber.isFinite else { return reply(.failure(UmbraError(64, "deadline must be finite UNIX seconds"))) }
        var deadline = min(Date().addingTimeInterval(seconds), Date(timeIntervalSince1970: deadlineNumber))
        if let parentID = input.string("_parent") {
            guard let parent = jobs.first(where: { $0.id == parentID && !$0.finished }),
                  input.string("_parentOperation").map({ $0 == parent.operation }) ?? true,
                  parent.args.string("agent") == input.string("agent"), parent.args.string("task") == input.string("task") else {
                return reply(.failure(UmbraError(2, "parent request is no longer active or has different ownership")))
            }
            deadline = min(deadline, parent.deadline)
        }
        guard deadline > Date() else { return reply(.failure(UmbraError(2, "request deadline has already elapsed"))) }
        var values = input.values
        let operation = UUID().uuidString.lowercased()
        values["_operation"] = operation
        values["_parentOperation"] = input.string("_parent").flatMap { id in jobs.first(where: { $0.id == id && !$0.finished })?.operation }
        if command.name == "open", normalizeURL(input.string("url") ?? "") == nil {
            return reply(.failure(UmbraError(64, "not a URL: \(input.string("url") ?? "")")))
        }
        var tab: Tab?
        if command.usesTab {
            if command.name == "open", input.bool("new"), let name = input.string("tab"), engine.tabs.contains(where: { $0.name == name }) {
                return reply(.failure(UmbraError(64, "a tab named \(name) is open")))
            }
            if command.name == "open", (input.bool("new") || (try? engine.tab(input).get()) == nil) {
                if let error = admissionError(newTab: true) { rejected += 1; return reply(.failure(error)) }
                tab = engine.open(name: input.string("tab"), select: false, nonvisual: input.bool("nonvisual"))
                values["new"] = false
            } else {
                switch engine.tab(input) { case .success(let found): tab = found; case .failure(let error): return reply(.failure(error)) }
            }
        } else if command.name == "tab", ["close", "select"].contains(input.string("action") ?? "") {
            if let name = input.string("name") {
                guard let target = engine.tabs.first(where: { $0.name == name }) else { return reply(.failure(engine.missingTab(name))) }
                tab = target
            } else {
                tab = engine.current
                values["name"] = tab?.name
            }
        } else if command.name == "tab", input.string("action") == "new", engine.tabs.count >= tabLimit || pressure == "critical" {
            rejected += 1; return reply(.failure(UmbraError(1, "new tab admission paused: tab limit or critical memory pressure")))
        }
        if !command.usesTab, input.bool("all"), let protected = engine.tabs.first(where: { ownerError($0, input) != nil }) {
            return reply(.failure(UmbraError(64, "tab \(protected.name) is leased; --all requires ownership of every tab")))
        }
        if let error = indirectTargetError(command, input) { return reply(.failure(error)) }
        let target = tab ?? managedTab(command, input)
        if let replayTab, target !== replayTab {
            return reply(.failure(UmbraError(4, "the replay step would leave its temporary tab")))
        }
        if let target {
            if let error = admissionError(target, input, replayTab: replayTab) { return reply(.failure(error)) }
            if command.name == "handoff", jobs.contains(where: { $0.command.name == "act" && $0.operation == target.operation }) {
                return reply(.failure(UmbraError(1, "tab is busy. Wait for the form to finish before handoff.")))
            }
            values["tab"] = target.name
        }
        values["request"] = id
        // A form takes its own hold, but must still serialize with every other command
        // on that tab, including the first use of a saved form that opens a new tab.
        let lane: String
        if command.name == "api" {
            if let session = input.string("name") { lane = "api:\(session)" }
            else { lane = "api:" }  // api list has no session
        } else if let target {
            lane = (target.extras["apiSession"] as? String).map { "api:\($0)" } ?? "tab:\(target.name)"
        } else if command.name == "act", let site = input.string("site") {
            if site == "here", case .failure(let error) = engine.tab(input) { return reply(.failure(error)) }
            lane = "tab:\(input.string("tab") ?? "act-\(site)")"
        } else {
            lane = ["batch", "workflow", "script", "habits"].contains(command.name) ? "coordinator:\(id)" : "global:\(id)"
        }
        // An automatic outline accompanies an already finished script. It can use an
        // idle page immediately, but must not queue behind somebody else's work.
        if scriptOutline, jobs.contains(where: { $0.lane == lane }) ||
            jobs.filter({ $0.started != nil && !$0.coordinator }).count >= effectiveActiveLimit {
            return reply(.failure(UmbraError(1, "the page is busy")))
        }
        let job = Job(id, operation, command, Args(values: values), tab, lane, deadline, reply)
        job.scriptOutline = scriptOutline
        if tab == nil { job.managedTarget = target }
        if job.coordinator {
            for tab in engine.tabs where tab.handoff != nil { job.handedOff.insert(tab.id) }
        }
        jobs.append(job)
        peakQueued = max(peakQueued, jobs.filter { $0.started == nil }.count)
        let timer = DispatchSource.makeTimerSource(queue: .main)
        job.timer = timer
        timer.schedule(deadline: .now() + max(0, deadline.timeIntervalSinceNow))
        timer.setEventHandler { [weak self, weak job] in
            guard let self, let job, !job.finished else { return }
            self.timedOut += 1
            self.finish(job, .failure(command.deadlineError?(job.args) ?? UmbraError(2, "\(command.name) exceeded its request deadline")), interrupt: true)
        }
        timer.resume()
        drain()
    }

    private func targetError(_ job: Job) -> UmbraError? {
        if let error = indirectTargetError(job.command, job.args) { return error }
        guard let tab = job.tab ?? job.managedTarget else {
            // A saved form can name a tab that did not exist until a read opened a popup.
            guard let created = managedTab(job.command, job.args) else { return nil }
            return admissionError(created, job.args)
        }
        guard engine.tabs.contains(where: { $0 === tab }) else { return UmbraError(64, "target tab closed before request started") }
        return accessError(tab, job.args)
    }

    func drain() {
        guard !draining, finishing == 0 else { return }
        draining = true
        defer { draining = false }
        if jobs.contains(where: { $0.started == nil }), effectiveActiveLimit == 0 {
            if admissionTimer == nil {
                let timer = DispatchSource.makeTimerSource(queue: .main)
                timer.schedule(deadline: .now() + 1, repeating: 1)
                timer.setEventHandler { [weak self] in self?.drain() }
                admissionTimer = timer; timer.resume()
            }
        } else { admissionTimer?.setEventHandler {}; admissionTimer?.cancel(); admissionTimer = nil }
        var blocked = Set(jobs.filter { $0.started != nil }.map(\.lane))
        var active = jobs.filter { $0.started != nil && !$0.coordinator }.count
        for job in Array(jobs) where !job.finished && job.started == nil {
            if job.deadline <= Date() {
                timedOut += 1
                finish(job, .failure(UmbraError(2, "request deadline elapsed in queue")), interrupt: true)
                continue
            }
            let cleanup = (job.command.name == "tab" && job.args.string("action") == "close")
                || (job.command.name == "lease" && job.args.bool("release"))
                || (job.command.name == "record" && job.args.string("action") == "stop")
                || (job.command.name == "inspector" && job.args.bool("stop"))
            if active >= effectiveActiveLimit && !job.coordinator && !cleanup { continue }
            if blocked.contains(job.lane) { continue }
            blocked.insert(job.lane)
            if let error = targetError(job) { finish(job, .failure(error)); continue }
            if let tab = job.tab { job.hold = tab.hold(job.operation) }
            job.started = Date(); if !job.coordinator { active += 1 }
            peakActive = max(peakActive, active)
            let native = ["click", "fill", "type", "press", "select", "check", "uncheck", "hover", "scroll", "drag", "upload", "focus", "pointer"]
            let action = job.command.name == "frame" ? job.args.string("operation") : job.command.name
            let input = action.map(native.contains) == true
            let execute = { [weak self, weak job] in
                guard let self, let job, !job.finished else { return }
                // A popup can close while wake waits for visibility or a recovery reload.
                // Don't let open recreate it or navigate a replacement with the same name.
                if job.tab != nil, let error = self.targetError(job) { return self.finish(job, .failure(error)) }
                // A page cannot grant itself more prints by reloading or changing its URL.
                if let tab = job.tab, input || ["open", "back", "forward", "reload"].contains(job.command.name) { tab.prints.allow(tab) }
                job.command.run(job.args, self.engine, Once("\(job.command.name) replied twice") { [weak self, weak job] result in
                    guard let self, let job else { return }
                    if case .success(let value) = result { Habits.note(job.command.name, job.args, value) }
                    self.finish(job, result)
                }.call)
            }
            if let tab = job.tab {
                let viewportChange = job.command.name == "viewport" && ["width", "height", "scale", "mobile"].contains { job.args.values[$0] != nil }
                let capture = ["screenshot", "pdf", "handoff", "render"].contains(job.command.name)
                    || (job.command.name == "record" && job.args.string("action") == "start")
                let geometry = ["get", "frames", "frame"].contains(job.command.name)
                let visibility = (job.command.name == "watch" && ["visible", "hidden"].contains(job.args.string("state") ?? "visible"))
                    || (job.command.name == "wait" && (job.args.string("selector") != nil || job.args.string("text") != nil || job.args.string("gone") != nil))
                tab.wake(render: input || viewportChange || capture || geometry || visibility, then: execute)
            } else { execute() }
        }
        // Synchronous commands may have released a slot while drain was traversing the snapshot.
        let occupied = Set(jobs.filter { $0.started != nil }.map(\.lane))
        if jobs.contains(where: { $0.started == nil && !occupied.contains($0.lane) }), jobs.filter({ $0.started != nil && !$0.coordinator }).count < effectiveActiveLimit {
            DispatchQueue.main.async { [weak self] in self?.drain() }
        }
    }

    // Keep only a known reason, never the page's text or the selector.
    func waitingToPress(_ operation: String?, status: String? = nil) {
        guard let operation, let job = jobs.first(where: { $0.operation == operation }) else { return }
        let reasons = ["hidden": "not visible", "disabled": "disabled", "missing": "missing",
                       "covered": "covered or unable to receive pointer events"]
        job.obstacle = ""
        if let status, let reason = reasons[status] { job.obstacle = " At the last check, the target was \(reason)." }
    }

    /// Only the press a click or act was waiting for counts, not the clicks and keys that fill a form.
    func pressSent(_ operation: String?) {
        guard let operation, let job = jobs.first(where: { $0.operation == operation }), job.obstacle != nil else { return }
        job.pressed = true
    }

    private func pressHint(_ job: Job, interrupt: Bool) -> String? {
        if job.pressed { return pressEffectHint }
        if let obstacle = job.obstacle, ["click", "frame"].contains(job.command.name) {
            guard job.args.string("_parentOperation") != nil else { return "No click sent." + obstacle }
            return "This step sent no click." + obstacle + " Earlier or parallel steps may have taken effect, so check the page before repeating them."
        }
        guard interrupt else { return nil }
        // An outer deadline can fire just before the step's timer or just after it.
        let steps = jobs.filter { $0.args.string("_parentOperation") == job.operation }
        let hints = (steps.map { pressHint($0, interrupt: true) } + [job.stepHint]).compactMap { $0 }
        return hints.contains(pressEffectHint) ? pressEffectHint : hints.first
    }

    func finish(_ job: Job, _ result: Result<[String: Any], UmbraError>, interrupt: Bool = false) {
        guard !job.finished else { return }
        var answer = result
        if case .failure(let error) = result, let details = job.failureDetails?() {
            answer = .failure(UmbraError(error.code, error.message, details: details.merging(error.details) { _, actual in actual }))
        }
        job.failureDetails = nil
        if case .failure(let error) = answer, error.code == 2, let hint = pressHint(job, interrupt: interrupt) {
            var details = error.details
            details["hint"] = details["hint"] ?? hint
            answer = .failure(UmbraError(error.code, error.message, details: details))
            if let id = job.args.string("_parentOperation"), let parent = jobs.first(where: { $0.operation == id }),
               parent.deadline <= Date(), parent.stepHint != pressEffectHint { parent.stepHint = hint }
        }
        if case .success(var value) = answer, !job.scriptOutline, job.started != nil, let tab = job.tab, let why = tab.recovered {
            tab.recovered = nil
            value["recovered"] = why
            if let text = value["text"] as? String { value["text"] = text + "\n(recovered: \(why))" }
            answer = .success(value)
        }
        if case .success = answer, !job.scriptOutline, let tab = job.tab, job.command.name != "compile",
           let recording = tab.extras["compile"] as? CompileRecording {
            recording.commands.append(["command": job.command.name, "args": replayArgs(job.args.values)])
        }
        job.timer?.setEventHandler {}; job.timer?.cancel(); job.timer = nil
        finishing += 1
        defer { finishing -= 1; if finishing == 0 { drain() } }
        job.finished = true
        jobs.removeAll { $0 === job }
        let finished = job.onFinish; job.onFinish = []
        finished.forEach { $0() }
        if interrupt {
            let cleanup = job.onCancel
            job.onCancel = []
            cleanup.forEach { $0() }
        }
        for tab in job.scratchTabs.reversed() where engine.tabs.contains(where: { $0 === tab }) {
            if interrupt { tab.cancelOperation() }
            engine.close(tab)
        }
        if interrupt {
            for child in Array(jobs) where child.args.string("_parent") == job.id && child.args.string("_parentOperation") == job.operation {
                finish(child, .failure(UmbraError(2, "parent request interrupted")), interrupt: true)
            }
        }
        if interrupt, !job.scriptOutline, job.started != nil, let tab = job.tab { tab.cancelOperation() }
        job.hold?.release()
        completed += 1
        var record = job.json
        record["state"] = interrupt ? "interrupted" : "completed"
        record["elapsedMs"] = Date().timeIntervalSince(job.accepted) * 1000
        record["queueMs"] = (job.started ?? Date()).timeIntervalSince(job.accepted) * 1000
        if case .failure(let error) = result { record["errorCode"] = Int(error.code) }
        history.append(record)
        if history.count > 128 { history.removeFirst(history.count - 128) }
        Activity.note(record)
        job.reply(answer.map { job.command.name == "keep-signed-in" ? $0 : $0.merging(["request": job.id]) { old, _ in old } })
    }

    func cancel(_ id: String, args: Args) -> Result<[String: Any], UmbraError> {
        guard let job = jobs.first(where: { $0.id == id }) else {
            if args.bool("_pending"), !id.isEmpty, id.count <= 256 {
                cancellations = cancellations.filter { $0.value.until > Date() }
                guard cancellations.count < 256 else { return .failure(UmbraError(1, "pending cancellation budget exhausted")) }
                cancellations[id] = (args.string("agent"), args.string("task"), Date().addingTimeInterval(120))
                return .success(["cancelled": id, "beforeDispatch": true, "text": "cancelled before dispatch"])
            }
            return .failure(UmbraError(64, "no pending request \(id)"))
        }
        guard job.args.string("agent") == args.string("agent"), job.args.string("task") == args.string("task") else { return .failure(UmbraError(64, "cancellation requires the request's matching agent/task")) }
        cancelled += 1
        let running = job.started != nil
        finish(job, .failure(UmbraError(2, "request \(id) cancelled")), interrupt: true)
        return .success(["cancelled": id, "wasRunning": running, "text": "cancelled \(id)", "limitation": "Cancellation stops queued work and browser wait continuations. JavaScript or side effects already dispatched cannot be rolled back."])
    }

    func admissionError(newTab: Bool) -> UmbraError? {
        if newTab, engine.tabs.count >= tabLimit || pressure == "critical" { return UmbraError(1, "new tab admission paused: tab limit or critical memory pressure") }
        if newTab, let available = headroom.available, available <= headroom.reserve { return UmbraError(1, "new tab admission paused: estimated system memory headroom below reserve") }
        return nil
    }

    func onCancel(_ operation: String, _ action: @escaping () -> Void) {
        guard let job = jobs.first(where: { $0.operation == operation && !$0.finished }) else { return action() }
        job.onCancel.append(action)
    }

    func onFinish(_ operation: String, _ action: @escaping () -> Void) {
        guard let job = jobs.first(where: { $0.operation == operation && !$0.finished }) else { return action() }
        job.onFinish.append(action)
    }

    func failureContext(_ operation: String, _ context: @escaping () -> [String: Any]) {
        jobs.first(where: { $0.operation == operation && !$0.finished })?.failureDetails = context
    }

    var memoryStatus: [String: Any] {
        var info = task_vm_info_data_t()
        var count = mach_msg_type_number_t(MemoryLayout<task_vm_info_data_t>.size / MemoryLayout<integer_t>.size)
        let result = withUnsafeMutablePointer(to: &info) { pointer in
            pointer.withMemoryRebound(to: integer_t.self, capacity: Int(count)) { task_info(mach_task_self_, task_flavor_t(TASK_VM_INFO), $0, &count) }
        }
        guard result == KERN_SUCCESS else { return ["available": false, "scope": "daemon only; excludes WebKit helpers"] }
        return ["available": true, "physicalFootprintBytes": info.phys_footprint, "residentBytes": info.resident_size,
                "scope": "daemon only; excludes WebKit helpers"]
    }

    @discardableResult
    func trackScratch(_ tab: Tab, operation: String?) -> Bool {
        guard let operation, let job = jobs.first(where: { $0.operation == operation && !$0.finished }) else { return false }
        tab.operation = operation
        tab.prints.denied = true
        job.scratchTabs.append(tab)
        if engine.current === tab { engine.current = nil }
        return true
    }

    /// Whether a request may still act: unfinished and inside its deadline. Its deadline timer can lag a
    /// native callback that is already queued, and that callback must not write or type late.
    func isActive(_ operation: String) -> Bool { jobs.contains { $0.operation == operation && !$0.finished && $0.deadline > Date() } }

    /// Seconds until the request's deadline; 0 once it has finished.
    func timeLeft(_ operation: String) -> Double {
        jobs.first { $0.operation == operation && !$0.finished }?.deadline.timeIntervalSinceNow ?? 0  // lint:allow silent-default a finished request has no time left
    }

    func run(command name: String, args: [String: Any], reply: @escaping Reply) {
        guard let command = lookup(name) else { return reply(.failure(UmbraError(64, "unknown command: \(name)"))) }
        submit(command, Args(values: args), reply)
    }

    /// Runs another command as a step of the caller's request: under the caller's operation, agent and
    /// task, so it shares that request's tab, deadline and cancellation instead of queueing behind it.
    func nested(_ name: String, _ values: [String: Any], of caller: Args, _ reply: @escaping Reply) {
        guard let command = lookup(name) else { return reply(.failure(UmbraError(1, "no command named \(name)"))) }
        var values = values
        for key in ["_operation", "agent", "task"] { values[key] = caller.values[key] }
        let args = Args(values: values)
        if command.usesTab, case .success(let tab) = engine.tab(args), let error = accessError(tab, args) {
            return reply(.failure(error))
        }
        command.run(args, engine, Once("\(name) replied twice", reply).call)
    }

    func snapshot() -> [String: Any] {
        status.merging(["pending": jobs.map(\.json), "history": history,
                        "leases": engine.tabs.compactMap { tab -> [String: Any]? in
                            guard let owner = lease(tab) else { return nil }
                            return owner.json.merging(["tab": tab.name]) { _, new in new }
                        }]) { _, new in new }
    }

    var status: [String: Any] {
        let active = jobs.filter { $0.started != nil && !$0.coordinator }.count
        let coordinators = jobs.filter { $0.started != nil && $0.coordinator }.count
        let queued = jobs.filter { $0.started == nil }.count
        return ["active": active, "coordinators": coordinators, "connections": connectionCount?() ?? 0, "effectiveActiveLimit": effectiveActiveLimit, "queued": queued, "completed": completed,
                "cancelled": cancelled, "timedOut": timedOut, "rejected": rejected,
                "peakActive": peakActive, "peakQueued": peakQueued, "pressure": pressure,
                "reclaimedTabs": reclaimed, "tabs": engine.tabs.count, "memory": memoryStatus,
                "headroom": ["estimatedAvailableBytes": headroom.available as Any? ?? NSNull(), "reserveBytes": headroom.reserve,
                             "perActiveJobEstimateBytes": headroom.job, "scope": "system free (includes speculative) + inactive pages; estimate, not a process memory budget"],
                "argumentBytes": jobs.reduce(0, { $0 + $1.bytes }),
                "limits": ["pending": pendingLimit, "active": activeLimit, "tabs": tabLimit, "argumentBytes": queueByteLimit,
                           "connections": runtimeLimit("UMBRA_CONNECTIONS", 64, 2...1024), "requestBytes": runtimeLimit("UMBRA_REQUEST_BYTES", 8 * 1024 * 1024, 1024...67108864)],
                "text": "\(active) active · \(queued) queued · \(completed) completed · memory \(pressure)"]
    }
}

func runtimeLimit(_ key: String, _ fallback: Int, _ range: ClosedRange<Int>) -> Int {
    guard let text = environment[key], let value = Int(text), range.contains(value) else { return fallback }
    return value
}

func runtimeCommands() -> [Command] {
    [
        Command(name: "runtime", help: "Inspect bounded scheduler, memory pressure, admission and queue counters.", params: [Param(name: "reclaim", kind: .boolean, help: "Reclaim clean abandoned tabs using critical-pressure policy")], usesTab: false) { args, engine, reply in
            if args.bool("reclaim") { engine.runtime.reclaimed += engine.reclaim(critical: true) }
            reply(.success(engine.runtime.snapshot()))
        },
        Command(name: "tasks", help: "List pending requests and the last 128 completion records (no command arguments).", usesTab: false) { _, engine, reply in
            reply(.success(["pending": engine.runtime.jobs.map(\.json), "history": engine.runtime.history, "text": "\(engine.runtime.jobs.count) pending requests"]))
        },
        Command(name: "cancel", help: "Cancel a request by its --request identifier; requires matching agent/task.", params: [Param(name: "id", kind: .string, help: "Request identifier", required: true, positional: true)], usesTab: false) { args, engine, reply in
            let tab = engine.runtime.jobs.first { $0.id == args.string("id") && $0.started != nil }?.tab
            let result = engine.runtime.cancel(args.string("id") ?? "", args: args)
            // Keys and clicks the request already sent reach the page before the answer, never after it.
            guard case .success = result, let tab, engine.tabs.contains(where: { $0 === tab }) else { return reply(result) }
            tab.deliverInput { reply(result) }
        },
        Command(name: "lease", help: "Acquire or renew exclusive agent/task ownership of a tab; release with --release.", params: [Param(name: "seconds", kind: .number, help: "Lease duration, 1–86400 seconds (default 300)"), Param(name: "release", kind: .boolean, help: "Release this agent/task's lease")]) { args, engine, reply in
            guard case .success(let tab) = engine.tab(args) else { return reply(.failure(UmbraError(64, "no target tab"))) }
            guard let agent = args.string("agent"), !agent.isEmpty, agent.count <= 256, (args.string("task") ?? "").count <= 256 else { return reply(.failure(UmbraError(64, "lease requires --agent (at most 256 characters)"))) }
            if let error = engine.runtime.ownerError(tab, args) { return reply(.failure(error)) }
            if args.bool("release") {
                engine.runtime.leases.removeValue(forKey: tab.name)
                return reply(.success(["released": tab.name, "text": "released \(tab.name)"]))
            }
            let seconds = args.number("seconds") ?? 300
            guard seconds.isFinite, seconds >= 1, seconds <= 86400 else { return reply(.failure(UmbraError(64, "seconds must be 1–86400"))) }
            let owner = Runtime.Lease(agent: agent, task: args.string("task") ?? "", expires: Date().addingTimeInterval(seconds))
            engine.runtime.leases[tab.name] = owner
            reply(.success(["tab": tab.name, "lease": owner.json, "text": "leased \(tab.name) to \(agent)"]))
        }
    ]
}
