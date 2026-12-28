// The per-profile daemon that owns WebKit, and the client the CLI and MCP use to reach it.
// Wire format: one JSON object per line. Request {id, command, args}; reply {id, ok, result}
// or {id, ok: false, error: {code, message}}.
import AppKit
import Darwin

let socketPath = supportDir.appendingPathComponent(profileFile("daemon", "sock")).path
let daemonLog = supportDir.appendingPathComponent(profileFile("daemon", "log")).path
let idleLimit = environment["UMBRA_IDLE"].flatMap(Double.init) ?? 900
// For the test suite: the sign-in and handoff windows open as usual, but transparent and click-through,
// and Umbra never comes forward or shows a Dock icon, so the person at the Mac can keep working.
let unseen = environment["UMBRA_UNSEEN"] == "1"
let startedAt = Date()
/// The longest a stopping daemon takes to exit: persisting cookies gets this long, then it exits anyway.
let exitCap = 5.0

/// JSON-safe copy of a value that came from WebKit (dates, data and other objects included).
func jsonSafe(_ value: Any) -> Any {
    switch value {
    case let dictionary as [String: Any]: return dictionary.mapValues(jsonSafe)
    case let list as [Any]: return list.map(jsonSafe)
    case let date as Date: return ISO8601DateFormatter().string(from: date)
    case let data as Data: return data.base64EncodedString()
    case let number as NSNumber where !number.doubleValue.isFinite: return NSNull()  // JSON has no NaN or Infinity, and writing one aborts
    case is NSNull, is String, is NSNumber: return value
    default: return String(describing: value)
    }
}

func line(_ object: [String: Any]) -> Data {
    var data = (try? JSONSerialization.data(withJSONObject: jsonSafe(object), options: [.withoutEscapingSlashes])) ?? Data("{}".utf8)
    data.append(10)
    return data
}

func writeAll(_ fd: Int32, _ data: Data) {
    data.withUnsafeBytes { raw in
        var offset = 0
        while offset < raw.count {
            let written = write(fd, raw.baseAddress! + offset, raw.count - offset)
            if written <= 0 { return }
            offset += written
        }
    }
}

func socketAddress() -> sockaddr_un {
    var address = sockaddr_un()
    address.sun_family = sa_family_t(AF_UNIX)
    withUnsafeMutableBytes(of: &address.sun_path) { raw in
        let bytes = Array(socketPath.utf8.prefix(raw.count - 1))
        raw.copyBytes(from: bytes)
    }
    return address
}

func withAddress<T>(_ body: (UnsafePointer<sockaddr>, socklen_t) -> T) -> T {
    var address = socketAddress()
    return withUnsafePointer(to: &address) {
        $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { body($0, socklen_t(MemoryLayout<sockaddr_un>.size)) }
    }
}

// MARK: Daemon

final class Daemon {
    let engine = Engine()
    var lastUsed = Date()
    var inFlight = 0
    let connections = DispatchSemaphore(value: runtimeLimit("UMBRA_CONNECTIONS", 64, 2...1024))
    let connectionLock = NSLock()
    var activeConnections = 0
    var connected: Int { connectionLock.lock(); defer { connectionLock.unlock() }; return activeConnections }

    func run() -> Never {
        // A client that hangs up mid-reply must not take every tab down with it.
        signal(SIGPIPE, SIG_IGN)
        SignInWindow.engine = engine
        engine.runtime.connectionCount = { [weak self] in self?.connected ?? 0 }
        // One daemon per profile: a second one bows out before touching the socket. One already
        // serving answers the client; a stopping one (its socket gone) gets its whole exit cap to let
        // go, since the client spawns only once and giving up sooner would leave it no daemon at all.
        var owned = takeLock("daemon", wait: false)
        let patience = Date().addingTimeInterval(exitCap + 1)
        while owned == nil, Date() < patience {
            if let fd = daemonConnection().fd { close(fd); exit(0) }
            usleep(50_000)
            owned = takeLock("daemon", wait: false)
        }
        guard owned != nil else { exit(0) }
        _ = startedAt
        // Prohibited: no Dock icon, no menu bar, and the app can never become active, so it never
        // takes focus from the person. Tab windows still order in, so pages still see themselves as
        // visible. Only a handoff switches to accessory, for as long as the person needs the window.
        NSApplication.shared.setActivationPolicy(.prohibited)
        if let url = Bundle.main.url(forResource: "AppIcon", withExtension: "icns"), let icon = NSImage(contentsOf: url) {
            NSApplication.shared.applicationIconImage = icon
        }
        unlink(socketPath)
        let listener = socket(AF_UNIX, SOCK_STREAM, 0)
        guard listener >= 0, withAddress({ bind(listener, $0, $1) }) == 0, listen(listener, 32) == 0 else {
            fail(1, "could not listen on \(socketPath): \(String(cString: strerror(errno)))")
        }
        chmod(socketPath, 0o600)
        takeLock()  // the store: waits for a one-shot run already under way
        SignInWindow.handingOff = { self.engine.tabs.contains { $0.handoff != nil } }
        engine.afterRenewal = afterRenewal
        SignInWindow.tabBusy = { site in
            self.engine.tabs.contains { $0.usingSession(site.owns) }
        }
        NotificationCenter.default.addObserver(forName: NSApplication.didBecomeActiveNotification, object: nil, queue: .main) { _ in
            if !SignInWindow.handingOff() && SignInWindow.shown == nil { NSApp.deactivate() }
        }
        Thread.detachNewThread {
            while true {
                let client = accept(listener, nil, nil)
                if client >= 0 {
                    if self.connections.wait(timeout: .now()) == .success { self.serve(client) }
                    else {
                        writeAll(client, line(["ok": false, "error": ["code": 1, "message": "connection limit reached; retry later"]]))
                        close(client)
                    }
                }
            }
        }
        Timer.scheduledTimer(withTimeInterval: min(15, max(1, idleLimit / 8)), repeats: true) { _ in
            self.engine.rest(after: idleLimit)
            if !self.engine.tabs.isEmpty { self.engine.attend(knownSites().filter { $0.keepSignedIn == true }) }
            // A client connected counts as work: its request may be on its way or queued for main.
            let busy = self.inFlight > 0 || self.connected > 0 || SignInWindow.handingOff() || SignInWindow.shown != nil || self.engine.tabsIncludingDownloads.contains { $0.dirty || $0.activeDownloads > 0 || self.engine.runtime.lease($0) != nil }
            if !busy, Date().timeIntervalSince(self.lastUsed) > idleLimit {
                invariant(self.engine.runtime.jobs.isEmpty, "idle exit with \(self.engine.runtime.jobs.count) request(s) pending")
                for tab in self.engine.tabs { invariant(tab.busy == 0, "idle exit with tab \(tab.name) busy \(tab.busy)") }
                unlink(socketPath)  // a command arriving now starts the next daemon instead of waiting on this one
                Updates.installStaged()
                self.shutdown()
            }
        }
        Updates.checkIfDue()
        Timer.scheduledTimer(withTimeInterval: 3600, repeats: true) { _ in Updates.checkIfDue() }
        // Cookies reach the disk on the network process's own schedule, and kept session cookies only
        // when persisted: a daemon that crashes or is killed would lose a day's sign-ins.
        Timer.scheduledTimer(withTimeInterval: 300, repeats: true) { _ in persist {} }
        signal(SIGTERM, SIG_IGN)
        let terminate = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)
        terminate.setEventHandler { self.shutdown() }
        terminate.resume()
        let app = DaemonApp(self)
        NSApplication.shared.delegate = app  // a weak reference, kept alive below
        withExtendedLifetime((terminate, app)) { NSApplication.shared.run() }
        exit(0)
    }

    func shutdown() {
        unlink(socketPath)
        persist { exit(0) }
        DispatchQueue.main.asyncAfter(deadline: .now() + exitCap) { exit(0) }
    }

    /// One thread per connection; its requests run in order, on the main thread.
    func serve(_ fd: Int32) {
        connectionLock.lock(); activeConnections += 1; connectionLock.unlock()
        Thread.detachNewThread {
            defer {
                close(fd)
                self.connectionLock.lock(); self.activeConnections -= 1; self.connectionLock.unlock()
                self.connections.signal()
            }
            var interval = timeval(tv_sec: 30, tv_usec: 0)
            setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &interval, socklen_t(MemoryLayout<timeval>.size))
            setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &interval, socklen_t(MemoryLayout<timeval>.size))
            let limit = runtimeLimit("UMBRA_REQUEST_BYTES", 8 * 1024 * 1024, 1024...67108864)
            var buffer = Data()
            var chunk = [UInt8](repeating: 0, count: 65536)
            while true {
                while let newline = buffer.firstIndex(of: 10) {
                    let request = buffer[buffer.startIndex..<newline]
                    buffer.removeSubrange(buffer.startIndex...newline)
                    let done = DispatchSemaphore(value: 0)
                    var reply = Data()
                    DispatchQueue.main.async {
                        self.handle(Data(request)) { reply = line($0); done.signal() }
                    }
                    done.wait()
                    if reply.count > 64 * 1024 * 1024 {
                        reply = line(["ok": false, "error": ["code": 1, "message": "reply exceeds 64 MiB; use a smaller observation or file output"]])
                    }
                    writeAll(fd, reply)
                }
                let count = read(fd, &chunk, chunk.count)
                if count <= 0 { break }
                buffer.append(chunk, count: count)
                if buffer.count > limit {
                    writeAll(fd, line(["ok": false, "error": ["code": 64, "message": "request exceeds \(limit) bytes"]]))
                    break
                }
            }
        }
    }

    func handle(_ request: Data, reply: @escaping ([String: Any]) -> Void) {
        guard let object = try? JSONSerialization.jsonObject(with: request) as? [String: Any],
              let name = object["command"] as? String else {
            return reply(["ok": false, "error": ["code": 64, "message": "malformed request"]])
        }
        let used = name != "keep-signed-in"  // the launch agent's visits don't keep an idle daemon up
        if used { lastUsed = Date() }
        let id = object["id"] ?? NSNull()
        guard let command = lookup(name) else {
            return reply(["id": id, "ok": false, "error": ["code": 64, "message": "unknown command: \(name)"]])
        }
        let args = Args(values: object["args"] as? [String: Any] ?? [:])
        inFlight += 1
        engine.runtime.submit(command, args) { result in
            self.inFlight -= 1
            invariant(self.inFlight >= 0, "inFlight fell to \(self.inFlight)")
            if used { self.lastUsed = Date() }
            switch result {
            case .success(let value): reply(["id": id, "ok": true, "result": value])
            case .failure(let error): reply(["id": id, "ok": false, "error": error.json])
            }
        }
    }
}

/// The person opening Umbra.app while its daemon runs reaches the daemon (macOS hands the launch to
/// the running app), so the daemon answers it with the sign-in window.
final class DaemonApp: NSObject, NSApplicationDelegate {
    let daemon: Daemon
    init(_ daemon: Daemon) { self.daemon = daemon }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        SignInWindow.request((try? readSites()) ?? [], opensApp: true, timeout: 0) { _ in }
        return false
    }

    /// Quit (the menu, Command-Q, the Dock) closes the windows the person sees, the sign-in window
    /// and any handoff; Umbra keeps working for agents. Logging out, restarting or shutting down quits it.
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        let event = NSAppleEventManager.shared().currentAppleEvent
        let reason = event?.paramDescriptor(forKeyword: AEKeyword(kAEQuitReason)) ?? event?.attributeDescriptor(forKeyword: AEKeyword(kAEQuitReason))
        guard reason != nil else {
            SignInWindow.shown?.close()
            daemon.engine.tabs.filter { $0.handoff != nil }.forEach { $0.endHandoff() }
            return .terminateCancel
        }
        daemon.shutdown()  // writes the cookies to disk, then exits: the quit goes ahead
        return .terminateLater
    }
}

/// The app menu, and an Edit menu: Command-V routes through the main menu even when no menu bar
/// shows (a handoff), and the person must be able to paste a password.
func installMenus() {
    let app = NSMenu(title: "Umbra")
    app.addItem(withTitle: "About Umbra", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
    app.addItem(.separator())
    app.addItem(withTitle: "Quit Umbra", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
    let edit = NSMenu(title: "Edit")
    edit.addItem(withTitle: "Undo", action: Selector(("undo:")), keyEquivalent: "z")
    edit.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
    edit.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
    edit.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
    edit.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
    edit.addItem(withTitle: "Close", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
    let view = NSMenu(title: "View")
    view.addItem(withTitle: "Reload Page", action: #selector(BrowserView.browserReload(_:)), keyEquivalent: "r")
    view.addItem(withTitle: "Stop Loading", action: #selector(BrowserView.browserStop(_:)), keyEquivalent: ".")
    view.addItem(.separator())
    view.addItem(withTitle: "Zoom In", action: #selector(BrowserView.browserZoomIn(_:)), keyEquivalent: "+")
    view.addItem(withTitle: "Zoom Out", action: #selector(BrowserView.browserZoomOut(_:)), keyEquivalent: "-")
    view.addItem(withTitle: "Actual Size", action: #selector(BrowserView.browserActualSize(_:)), keyEquivalent: "0")
    view.addItem(.separator())
    let full = view.addItem(withTitle: "Enter Full Screen", action: #selector(NSWindow.toggleFullScreen(_:)), keyEquivalent: "f")
    full.keyEquivalentModifierMask = [.command, .control]  // AppKit retitles it Exit Full Screen while full screen
    let history = NSMenu(title: "History")
    history.addItem(withTitle: "Back", action: #selector(BrowserView.browserBack(_:)), keyEquivalent: "[")
    history.addItem(withTitle: "Forward", action: #selector(BrowserView.browserForward(_:)), keyEquivalent: "]")
    NSApp.mainMenu = NSMenu()
    for menu in [app, edit, view, history] {
        let item = NSMenuItem()
        item.submenu = menu
        NSApp.mainMenu?.addItem(item)
    }
}

// MARK: Client

private func daemonError(_ operation: String, action: String, _ error: Int32) -> UmbraError {
    let name = profile ?? "default"
    return UmbraError(1, "could not \(action) Umbra's daemon for profile \(name): \(String(cString: strerror(error))) (errno \(error))",
                      details: ["operation": operation, "errno": error, "profile": name])
}

struct DaemonConnection {
    let fd: Int32?
    let error: Int32

    var absent: Bool { error == ENOENT || error == ECONNREFUSED }
    var retryable: Bool { absent || error == EAGAIN || error == EINTR }
    var failure: UmbraError { daemonError("connect", action: "connect to", error) }
}

func daemonConnection() -> DaemonConnection {
    let fd = socket(AF_UNIX, SOCK_STREAM, 0)
    guard fd >= 0 else { return DaemonConnection(fd: nil, error: errno) }
    if withAddress({ connect(fd, $0, $1) }) == 0 { return DaemonConnection(fd: fd, error: 0) }
    let error = errno
    close(fd)
    return DaemonConnection(fd: nil, error: error)
}

func daemonConnection(until limit: Date) -> DaemonConnection {
    var connection = daemonConnection()
    // Darwin refuses a live UNIX listener when its accept backlog is full.
    let deadline = min(Date().addingTimeInterval(1), limit)
    while connection.fd == nil, [ECONNREFUSED, EAGAIN, EINTR].contains(connection.error), Date() < deadline {
        usleep(useconds_t(min(0.02, max(0, deadline.timeIntervalSinceNow)) * 1_000_000))
        connection = daemonConnection()
    }
    return connection
}

func requestDeadline(_ values: [String: Any], started: Date = Date()) -> Date? {
    let input = Args(values: values)
    var deadline: Date?
    // Invalid budgets stay with normal command validation, preserving usage errors.
    if values["timeout"] != nil {
        guard let seconds = input.number("timeout"), seconds.isFinite, seconds > 0, seconds <= 86400 else { return nil }
        deadline = started.addingTimeInterval(seconds)
    }
    if values["deadline"] != nil {
        guard let value = input.number("deadline"), value.isFinite else { return nil }
        deadline = min(deadline ?? .distantFuture, Date(timeIntervalSince1970: value))
    }
    return deadline
}

/// Starts `umbra serve` in its own session, so it outlives this process and the terminal.
private func spawnDaemon() -> Int32 {
    let executable = Bundle.main.executableURL?.resolvingSymlinksInPath().path ?? CommandLine.arguments[0]
    var attributes: posix_spawnattr_t?
    let attributesError = posix_spawnattr_init(&attributes)
    guard attributesError == 0 else { return attributesError }
    defer { posix_spawnattr_destroy(&attributes) }
    let flagsError = posix_spawnattr_setflags(&attributes, Int16(POSIX_SPAWN_SETSID))
    guard flagsError == 0 else { return flagsError }
    var files: posix_spawn_file_actions_t?
    let filesError = posix_spawn_file_actions_init(&files)
    guard filesError == 0 else { return filesError }
    defer { posix_spawn_file_actions_destroy(&files) }
    let inputError = posix_spawn_file_actions_addopen(&files, 0, "/dev/null", O_RDONLY, 0)
    guard inputError == 0 else { return inputError }
    let outputError = posix_spawn_file_actions_addopen(&files, 1, daemonLog, O_WRONLY | O_CREAT | O_APPEND, 0o600)
    guard outputError == 0 else { return outputError }
    let redirectError = posix_spawn_file_actions_adddup2(&files, 1, 2)
    guard redirectError == 0 else { return redirectError }
    let argv: [UnsafeMutablePointer<CChar>?] = [strdup(executable), strdup("serve"), nil]
    defer { argv.forEach { free($0) } }
    var pid: pid_t = 0
    return posix_spawn(&pid, executable, &files, &attributes, argv, environ)
}

/// Sends one command to this profile's daemon, starting it first when `spawn` is set.
func call(_ command: String, _ args: [String: Any], spawn: Bool = true) -> Result<[String: Any], UmbraError> {
    let requestUntil = requestDeadline(args) ?? .distantFuture
    func elapsed(_ phase: String = "before daemon connection") -> Result<[String: Any], UmbraError> { .failure(UmbraError(2, "request deadline elapsed \(phase)")) }
    // The daemon has the request, and what it did is unknown.
    func unanswered() -> Result<[String: Any], UmbraError> {
        let input: Set = ["click", "fill", "type", "press", "select", "check", "uncheck", "drag", "upload", "frame", "pointer", "act", "batch", "workflow", "script", "run"]
        return .failure(UmbraError(2, "request deadline elapsed while waiting for daemon reply", details: input.contains(command) ? ["hint": pressEffectHint] : [:]))
    }
    guard Date() < requestUntil else { return elapsed() }
    var connection = daemonConnection(until: requestUntil)
    if connection.fd == nil, connection.retryable, spawn, Date() < requestUntil {
        let error = spawnDaemon()
        guard error == 0 else { return .failure(daemonError("spawn", action: "start", error)) }
        let deadline = min(Date().addingTimeInterval(20), requestUntil)
        while connection.fd == nil, connection.retryable, Date() < deadline {
            usleep(20_000)
            connection = daemonConnection()
        }
    }
    if connection.fd == nil, !connection.retryable { return .failure(connection.failure) }
    guard Date() < requestUntil else {
        if let fd = connection.fd { close(fd) }
        return elapsed()
    }
    guard let fd = connection.fd else { return .failure(UmbraError(1, "could not reach Umbra's daemon; see \(daemonLog)")) }
    defer { close(fd) }
    var values = args
    if requestUntil != .distantFuture { values["deadline"] = requestUntil.timeIntervalSince1970 }
    writeAll(fd, line(["id": 1, "command": command, "args": values]))
    let replyDeadline = DaemonReplyDeadline(requestUntil)
    var buffer = Data()
    var chunk = [UInt8](repeating: 0, count: 65536)
    while true {  // a reply can be megabytes (screenshots): look for the newline in new bytes only
        if requestUntil != .distantFuture {
            let remaining = replyDeadline.delivery.timeIntervalSinceNow
            guard remaining > 0 else { return unanswered() }
            var ready = pollfd(fd: fd, events: Int16(POLLIN), revents: 0)
            let count = poll(&ready, 1, Int32(min(ceil(remaining * 1000), Double(Int32.max))))
            if count == 0 || count < 0 && errno == EINTR { continue }
            if count < 0 { return .failure(UmbraError(1, "could not read Umbra's daemon; see \(daemonLog)")) }
        }
        let count = read(fd, &chunk, chunk.count)
        if count <= 0 { return .failure(UmbraError(1, "Umbra's daemon closed the connection; see \(daemonLog)")) }
        buffer.append(chunk, count: count)
        if chunk[..<count].contains(10) { break }
    }
    switch replyDeadline.decode(buffer, receivedAt: Date()) {
    case .elapsed: return unanswered()
    case .unreadable: return .failure(UmbraError(1, "unreadable reply from Umbra's daemon"))
    case .success(let result): return .success(result)
    case .failure(let error):
        return .failure(UmbraError(Int32(error["code"] as? Int ?? 1), error["message"] as? String ?? "failed", details: error))
    }
}
