import Foundation

/// Every time Umbra reads or waits on goes through `clock`, so a test moves time instead of waiting for it:
/// timestamps, timeouts, deadlines, schedules and intervals. `wallClock` is real time whatever the test does,
/// only for watching progress outside Umbra (a page's requests settling, another process); `pause` blocks
/// for it. `clock` is the system clock in use; under UMBRA_CHECK=1, UMBRA_CLOCK=<file> makes it a test clock: the file holds
/// the time in seconds since 1970, only the test moves it, and an alarm fires once the file's time passes
/// its deadline. A test clock that's never moved never fires, so a wait the test doesn't move stays put.
protocol Clock: AnyObject {
    /// Wall time.
    var now: Date { get }
    /// Runs work on queue once, seconds from now, unless the alarm is cancelled first.
    @discardableResult func after(_ seconds: Double, on queue: DispatchQueue, _ work: @escaping () -> Void) -> Alarm
    /// Runs work on queue every `seconds`, the first time `seconds` from now, until the alarm is cancelled.
    @discardableResult func every(_ seconds: Double, on queue: DispatchQueue, _ work: @escaping () -> Void) -> Alarm
}

/// A pending `after` or `every`. Cancelling is idempotent, and work already handed to its queue doesn't run.
final class Alarm {
    private let lock = NSLock()
    private let cancelled = Race()  // claimed under lock: alarms may be cancelled from their queue or the test's
    fileprivate var onCancel: (() -> Void)?

    var isCancelled: Bool { lock.withLock { cancelled.won } }

    func cancel() {
        let stop: (() -> Void)? = lock.withLock {
            guard cancelled.win() else { return nil }
            defer { onCancel = nil }
            return onCancel
        }
        stop?()
    }

    /// Runs work unless cancelled by the time its queue gets to it.
    fileprivate func fire(_ work: () -> Void) {
        if !isCancelled { work() }
    }
}

final class SystemClock: Clock {
    var now: Date { Date() }

    func after(_ seconds: Double, on queue: DispatchQueue, _ work: @escaping () -> Void) -> Alarm {
        let alarm = Alarm()
        queue.asyncAfter(deadline: .now() + max(0, seconds)) { alarm.fire(work) }
        return alarm
    }

    func every(_ seconds: Double, on queue: DispatchQueue, _ work: @escaping () -> Void) -> Alarm {
        let alarm = Alarm()
        let timer = DispatchSource.makeTimerSource(queue: queue)
        timer.schedule(deadline: .now() + max(0, seconds), repeating: max(0.001, seconds))
        timer.setEventHandler { alarm.fire(work) }
        alarm.onCancel = { timer.cancel() }
        timer.resume()
        return alarm
    }
}

/// Time that moves only when told. In-process tests call advance; the daemon under UMBRA_CLOCK follows a file.
final class TestClock: Clock {
    private struct Pending {
        var deadline: Double
        let order: Int
        let period: Double?
        let queue: DispatchQueue
        let work: () -> Void
        let alarm: Alarm
    }

    private let lock = NSLock()
    private var time: Double
    private var pending: [Pending] = []
    private var count = 0
    /// Where the time comes from when it isn't advanced by hand: read before every look at the time.
    private let source: (() -> Double?)?

    init(now: Double, source: (() -> Double?)? = nil) {
        time = now
        self.source = source
    }

    var now: Date {
        sync()
        return lock.withLock { Date(timeIntervalSince1970: time) }
    }

    func after(_ seconds: Double, on queue: DispatchQueue, _ work: @escaping () -> Void) -> Alarm {
        add(seconds, nil, queue, work)
    }

    func every(_ seconds: Double, on queue: DispatchQueue, _ work: @escaping () -> Void) -> Alarm {
        add(seconds, max(0.001, seconds), queue, work)
    }

    /// Moves time forward by seconds and hands every alarm due by then to its queue, earliest first.
    func advance(_ seconds: Double) {
        advance(to: lock.withLock { time } + max(0, seconds))
    }

    /// Moves time to t, never back, and hands every alarm due by then to its queue, earliest first.
    func advance(to t: Double) {
        var due: [Pending] = []
        lock.withLock {
            time = max(time, t)
            while let next = pending.indices.min(by: { (pending[$0].deadline, pending[$0].order) < (pending[$1].deadline, pending[$1].order) }),
                  pending[next].deadline <= time {
                var alarm = pending[next]
                due.append(alarm)
                if let period = alarm.period {
                    alarm.deadline += period
                    pending[next] = alarm
                } else {
                    pending.remove(at: next)
                }
            }
        }
        for alarm in due { alarm.queue.async { alarm.alarm.fire(alarm.work) } }
    }

    private func sync() {
        if let t = source?() { advance(to: t) }
    }

    private func add(_ seconds: Double, _ period: Double?, _ queue: DispatchQueue, _ work: @escaping () -> Void) -> Alarm {
        sync()
        let alarm = Alarm()
        lock.withLock {
            count += 1
            let order = count
            pending.append(Pending(deadline: time + max(0, seconds), order: order, period: period, queue: queue, work: work, alarm: alarm))
            alarm.onCancel = { [weak self] in self?.lock.withLock { self?.pending.removeAll { $0.order == order } } }
        }
        return alarm
    }
}

/// Blocks the calling thread for seconds of real time, whatever the clock: only for polling something outside
/// Umbra (another process, launchd, an operation's flag), never for a wait a person or a test would see as a delay.
func pause(_ seconds: Double) {
    usleep(useconds_t(max(0, seconds) * 1_000_000))
}

/// The test clock UMBRA_CLOCK names: the file's time, read on every look and every 5 ms on main (where its
/// alarms fire) so they fire on their own.
private func fileClock(_ path: String) -> TestClock {
    let read = { () -> Double? in
        (try? String(contentsOfFile: path, encoding: .utf8)).flatMap { Double($0.trimmingCharacters(in: .whitespacesAndNewlines)) }
    }
    guard let start = read() else {
        FileHandle.standardError.write(Data("umbra: UMBRA_CLOCK=\(path) holds no time (seconds since 1970)\n".utf8))
        exit(1)
    }
    let test = TestClock(now: start, source: read)
    let poll = DispatchSource.makeTimerSource(queue: .main)
    poll.schedule(deadline: .now(), repeating: 0.005)
    poll.setEventHandler { _ = test.now }
    poll.resume()
    polls.append(poll)
    return test
}

private var polls: [DispatchSourceTimer] = []

let wallClock: Clock = SystemClock()

let clock: Clock = {
    let environment = ProcessInfo.processInfo.environment  // read here, not from Store: Store's cookie expiry uses the clock
    if environment["UMBRA_CHECK"] == "1", let path = environment["UMBRA_CLOCK"] { return fileClock(path) }
    return wallClock
}()
