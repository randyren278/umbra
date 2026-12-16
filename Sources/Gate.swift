// Contracts the daemon relies on, checked where they can break: a reply goes out once, a turn is
// held by one caller at a time. Production never crashes on a broken one (live jobs use the
// default profile); it counts it. UMBRA_CHECK=1 (the test suites) also logs it, for the harness to fail on.
import Foundation

private let checking = ProcessInfo.processInfo.environment["UMBRA_CHECK"] == "1"
private let violationLock = NSLock()
private var violations = 0

var invariantViolations: Int { violationLock.lock(); defer { violationLock.unlock() }; return violations }

func invariant(_ ok: @autoclosure () -> Bool, _ what: String) {
    guard !ok() else { return }
    violationLock.lock(); violations += 1; violationLock.unlock()
    if checking { FileHandle.standardError.write(Data("invariant: \(what)\n".utf8)) }
}

/// Passes on the first call only. A second call breaks the caller's contract: it is reported, never delivered.
final class Once<T> {
    private let what: String
    private var body: ((T) -> Void)?

    init(_ what: String, _ body: @escaping (T) -> Void) { self.what = what; self.body = body }

    func call(_ value: T) {
        guard let body else { return invariant(false, what) }
        self.body = nil
        body(value)
    }
}

/// Several finishers race (a completion, a timeout, a cancel) and the first wins. Unlike Once, a later
/// call is expected, so it is dropped quietly; `won` lets a timer or a loop stand down early.
final class Race {
    private(set) var won = false

    func win() -> Bool {
        guard !won else { return false }
        won = true
        return true
    }
}

/// One holder at a time per key, the others in arrival order. A holder that never releases loses its
/// turn after its timeout so the rest aren't stuck behind it; its late release is then a no-op, so it
/// can never end a turn that is no longer its own.
final class Gate {
    final class Turn {
        fileprivate weak var gate: Gate?
        fileprivate let key: String
        fileprivate let number: Int
        fileprivate init(_ gate: Gate, _ key: String, _ number: Int) { self.gate = gate; self.key = key; self.number = number }

        /// Still this turn: not released and not timed out.
        var held: Bool { gate?.holders[key] == number }
        func release() { gate?.end(key, number) }
    }
    typealias Work = (Turn) -> Void

    private let async: (@escaping () -> Void) -> Void
    private let after: (Double, @escaping () -> Void) -> Void
    private var holders: [String: Int] = [:]
    private var waiting: [String: [(number: Int, timeout: Double, work: Work)]] = [:]
    private var turns = 0

    init(async: @escaping (@escaping () -> Void) -> Void = { DispatchQueue.main.async(execute: $0) },
         after: @escaping (Double, @escaping () -> Void) -> Void = { DispatchQueue.main.asyncAfter(deadline: .now() + $0, execute: $1) }) {
        self.async = async; self.after = after
    }

    func run(_ key: String, timeout: Double, _ work: @escaping Work) {
        turns += 1
        guard holders[key] == nil else { return waiting[key, default: []].append((turns, timeout, work)) }
        start(key, turns, timeout, work)
    }

    private func start(_ key: String, _ number: Int, _ timeout: Double, _ work: Work) {
        holders[key] = number
        after(timeout) { [weak self] in self?.end(key, number) }
        work(Turn(self, key, number))
    }

    private func end(_ key: String, _ number: Int) {
        guard holders[key] == number else { return }
        guard var queue = waiting[key], !queue.isEmpty else { holders[key] = nil; return }
        // The next waiter owns the turn from now: nobody arriving before it starts can get in first.
        let next = queue.removeFirst()
        waiting[key] = queue.isEmpty ? nil : queue
        holders[key] = next.number
        async { [weak self] in self?.start(key, next.number, next.timeout, next.work) }
    }
}
