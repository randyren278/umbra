// Drives Sources/Gate.swift through every interleaving of three callers on one key: arrivals, the
// main queue's handoffs, releases, a second (late) release and each holder's timeout, in any order.
// Each step is checked against a reference model of the protocol. Built and run by tests/test_gate.py.
import Foundation

// What Sources/Clock.swift needs from the app, so Gate's default timer (the clock) compiles here too.
let environment = ProcessInfo.processInfo.environment
func fail(_ code: Int32, _ message: String) -> Never { FileHandle.standardError.write(Data((message + "\n").utf8)); exit(code) }

let callers = 3

enum Event: Hashable, CustomStringConvertible {
    case arrive(Int), release(Int), again(Int), fire(Int), handoff
    var description: String {
        switch self {
        case .arrive(let i): return "caller \(i) asks for the turn"
        case .release(let i): return "caller \(i) releases"
        case .again(let i): return "caller \(i) releases again"
        case .fire(let i): return "caller \(i)'s timeout fires"
        case .handoff: return "the main queue runs the next handoff"
        }
    }
}

enum Phase: Hashable { case idle, waiting, holding, released, twice }

/// The protocol as specified: one owner, a FIFO queue, the next waiter owning the turn from the
/// moment it is handed over, and a timeout or release ending only the turn it belongs to.
struct Model: Hashable {
    var owner: Int?
    var queue: [Int] = []
    var handoffs: [Int] = []   // owners handed the turn, not yet started (the main queue, in order)
    var started: [Int] = []
    var arrived: [Int] = []

    mutating func arrive(_ i: Int) {
        arrived.append(i)
        if owner == nil { owner = i; started.append(i) } else { queue.append(i) }
    }

    mutating func end(_ i: Int) {
        guard owner == i, !handoffs.contains(i) else { return }
        owner = nil
        guard !queue.isEmpty else { return }
        let next = queue.removeFirst()
        owner = next
        handoffs.append(next)
    }

    mutating func handoff() { started.append(handoffs.removeFirst()) }
}

final class World {
    var gate: Gate!
    var main: [() -> Void] = []
    var timers: [(owner: Int?, fire: () -> Void)] = []
    var turns: [Gate.Turn?] = Array(repeating: nil, count: callers)
    var runs = Array(repeating: 0, count: callers)
    var phases = Array(repeating: Phase.idle, count: callers)
    var model = Model()
    var trace: [Event] = []

    init() {
        gate = Gate(async: { [unowned self] in self.main.append($0) },
                    after: { [unowned self] _, fire in self.timers.append((nil, fire)) })
    }

    func enabled() -> [Event] {
        var events: [Event] = []
        for i in 0..<callers {
            switch phases[i] {
            case .idle: events.append(.arrive(i))
            case .holding: events.append(.release(i))
            case .released: events.append(.again(i))
            default: break
            }
        }
        for timer in timers { if let owner = timer.owner { events.append(.fire(owner)) } }
        if !main.isEmpty { events.append(.handoff) }
        return events
    }

    func apply(_ event: Event) {
        trace.append(event)
        switch event {
        case .arrive(let i):
            phases[i] = .waiting
            model.arrive(i)
            gate.run("site", timeout: 150) { [unowned self] turn in
                self.runs[i] += 1
                self.turns[i] = turn
                self.phases[i] = .holding
                // Gate schedules the timeout just before it hands over the turn.
                if let last = self.timers.indices.last, self.timers[last].owner == nil { self.timers[last].owner = i }
            }
        case .release(let i):
            phases[i] = .released
            model.end(i)
            turns[i]!.release()
        case .again(let i):
            phases[i] = .twice
            turns[i]!.release()
        case .fire(let i):
            let index = timers.firstIndex { $0.owner == i }!
            let timer = timers.remove(at: index)
            model.end(i)
            timer.fire()
        case .handoff:
            model.handoff()
            main.removeFirst()()
        }
        check()
    }

    func fail(_ why: String) -> Never {
        fatalError("\(why)\n    " + trace.map(\.description).joined(separator: "\n    "))
    }

    func check() {
        let holders = (0..<callers).filter { turns[$0]?.held == true }
        if holders.count > 1 { fail("two holders at once: \(holders)") }
        if let extra = runs.firstIndex(where: { $0 > 1 }) { fail("caller \(extra) ran twice") }
        let order = (0..<callers).filter { runs[$0] == 1 }
        if Set(order) != Set(model.started) { fail("started \(order), the model started \(model.started)") }
        for i in 0..<callers where turns[i] != nil {
            let should = model.owner == i && !model.handoffs.contains(i)
            if turns[i]!.held != should { fail("caller \(i) held=\(turns[i]!.held), the model says \(should)") }
        }
        if model.started != Array(model.arrived.prefix(model.started.count)) { fail("not first come, first served: arrived \(model.arrived), started \(model.started)") }
    }

    func finished() {
        if runs != Array(repeating: 1, count: callers) { fail("a waiter never ran: runs \(runs)") }
        if (0..<callers).contains(where: { turns[$0]!.held }) { fail("a turn is still held after everyone released") }
    }

    var key: [AnyHashable] { [model, phases, timers.map(\.owner), main.count, (0..<callers).map { turns[$0]?.held }] }
}

func replay(_ path: [Event]) -> World {
    let world = World()
    path.forEach(world.apply)
    return world
}

func explore() -> (states: Int, ends: Int) {
    var seen: Set<[AnyHashable]> = []
    var ends = 0
    var stack: [[Event]] = [[]]
    while let path = stack.popLast() {
        let world = replay(path)
        guard seen.insert(world.key).inserted else { continue }
        let events = world.enabled()
        if events.isEmpty { world.finished(); ends += 1 }
        for event in events { stack.append(path + [event]) }
    }
    return (seen.count, ends)
}

/// What the exhaustive run can't reach: a release inside the work itself, a caller asking again
/// while it holds the turn, separate keys, and a gate that is gone before its timer fires.
func directed() {
    var main: [() -> Void] = [], timers: [() -> Void] = []
    let gate = Gate(async: { main.append($0) }, after: { _, fire in timers.append(fire) })
    var order: [String] = []
    gate.run("a", timeout: 1) { turn in
        order.append("a1")
        gate.run("a", timeout: 1) { inner in order.append("a2"); inner.release() }
        turn.release()
        turn.release()
    }
    gate.run("b", timeout: 1) { turn in order.append("b1"); precondition(turn.held); turn.release() }
    precondition(order == ["a1", "b1"], "\(order)")
    while !main.isEmpty { main.removeFirst()() }
    precondition(order == ["a1", "b1", "a2"], "\(order)")
    timers.forEach { $0() }
    var late: Gate? = Gate(async: { main.append($0) }, after: { _, fire in timers.append(fire) })
    var kept: Gate.Turn?
    late!.run("c", timeout: 1) { kept = $0 }
    late = nil
    timers.forEach { $0() }
    precondition(kept?.held == false)
    kept?.release()

    invariant(true, "a contract that holds")
    precondition(invariantViolations == 0, "a contract that holds was counted as broken")
    var replies: [Int] = []
    let once = Once("fixture replied twice") { replies.append($0) }
    once.call(1)
    precondition(invariantViolations == 0)
    once.call(2)
    precondition(replies == [1] && invariantViolations == 1, "\(replies) \(invariantViolations)")

    // A Race's later calls are expected: the first wins, the rest lose without a report, even from inside the winner.
    let race = Race()
    precondition(!race.won)
    var wins: [Int] = []
    func finish(_ n: Int) {
        guard race.win() else { return }
        precondition(race.won)
        wins.append(n)
        finish(n + 1)
    }
    finish(1); finish(2)
    precondition(wins == [1] && race.won && invariantViolations == 1, "\(wins) \(invariantViolations)")
}

@main
struct GateTest {
    static func main() {
        directed()
        let result = explore()
        print("gate: \(result.states) states, \(result.ends) complete runs, first come first served, one holder at a time")
    }
}
