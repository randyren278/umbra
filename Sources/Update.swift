// Updates from GitHub Releases. A release build asks once a day, from the daemon and never in a
// command's way, and keeps the answer in updates.json; the Accounts window, the MCP server's
// instructions and the CLI (once a day, on stderr) then say a newer Umbra exists. `umbra update`
// installs it in place as `make install` does; with auto on, an idle daemon does that itself.
import AppKit
import CryptoKit


/// Where to ask: UMBRA_UPDATES (a URL answering like GitHub's releases/latest, or "off"), else
/// GitHub. A source build asks only when told to (`umbra update`), never by itself.
func releasesURL(asked: Bool) -> URL? {
    if let value = environment["UMBRA_UPDATES"] { return value == "off" ? nil : URL(string: value) }
    #if UMBRA_RELEASE
    let release = true
    #else
    let release = false
    #endif
    return release || asked ? URL(string: "https://api.github.com/repos/randyren278/umbra/releases/latest") : nil
}

func realPath(_ path: String) -> String? {
    guard let resolved = realpath(path, nil) else { return nil }
    defer { free(resolved) }
    return String(cString: resolved)
}

/// This app: the bundle around the running binary, however it was reached (~/.local/bin/umbra is a
/// link, and through it Bundle.main is the link's folder).
let appBundle: URL? = {
    guard let binary = Bundle.main.executablePath.flatMap(realPath) else { return nil }
    let app = URL(fileURLWithPath: binary).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
    return app.pathExtension == "app" ? app : nil
}()

/// This app's version, from its Info.plist (the copy linked into the binary when there is no app).
let thisVersion = (appBundle.flatMap { Bundle(url: $0)?.infoDictionary } ?? Bundle.main.infoDictionary)?["CFBundleShortVersionString"] as? String ?? "0"

/// Whether `umbra update` may replace this app: a release build, or a test pointing UMBRA_UPDATES somewhere.
var installable: Bool {
    #if UMBRA_RELEASE
    return appBundle != nil
    #else
    return environment["UMBRA_UPDATES"] != nil && appBundle != nil
    #endif
}

/// "0.10.0" is newer than "0.9.2".
func isNewer(_ version: String, than other: String) -> Bool {
    let a = version.split(separator: ".").map { Int($0) ?? 0 }, b = other.split(separator: ".").map { Int($0) ?? 0 }
    for index in 0..<max(a.count, b.count) where (index < a.count ? a[index] : 0) != (index < b.count ? b[index] : 0) {
        return (index < a.count ? a[index] : 0) > (index < b.count ? b[index] : 0)
    }
    return false
}

enum Updates {
    struct Release { let version: String, zip: URL, sha: URL }

    static let file = environment["UMBRA_UPDATES_STATE"].map { URL(fileURLWithPath: $0) }
        ?? supportDir.appendingPathComponent("updates.json")
    private static var checking = false

    static func state() -> [String: Any] {
        (try? Data(contentsOf: file)).flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] } ?? [:]
    }

    static func save(_ change: (inout [String: Any]) -> Void) {
        try? withFileLock(file) { file in
            var value = state()
            change(&value)
            guard let data = try? JSONSerialization.data(withJSONObject: value, options: [.prettyPrinted, .sortedKeys]) else { return }
            try data.write(to: file, options: .atomic)
        }
    }

    static var auto: Bool { state()["auto"] as? Bool == true }

    /// Turned on, the next daemon asks again at once, so a newer release is ready by its first idle exit.
    static func setAuto(_ on: Bool) {
        save { $0["auto"] = on; if on { $0["checked"] = nil } }
    }

    /// The newer version last seen, if any.
    static var available: String? {
        guard releasesURL(asked: false) != nil, let latest = state()["latest"] as? String, isNewer(latest, than: thisVersion) else { return nil }
        return latest
    }

    static var notice: String? {
        available.map { "Umbra \($0) is available (this is \(thisVersion)). Ask the person to run `umbra update`, or to click Update in Umbra's Accounts window." }
    }

    /// Says so on stderr at most once a day.
    static func tellOnce() {
        guard let notice, Date().timeIntervalSince1970 - (state()["told"] as? Double ?? 0) > 86_400 else { return }
        say("umbra: " + notice)
        save { $0["told"] = Date().timeIntervalSince1970 }
    }

    /// The latest release, remembered unless `remember` is false. `done` runs on a background queue.
    static func check(_ source: URL, remember: Bool = true, done: @escaping (Result<Release, UmbraError>) -> Void) {
        var request = URLRequest(url: source, timeoutInterval: 30)
        request.setValue("application/vnd.github+json", forHTTPHeaderField: "Accept")
        request.setValue("umbra/\(thisVersion)", forHTTPHeaderField: "User-Agent")
        URLSession.shared.dataTask(with: request) { data, response, error in
            let status = (response as? HTTPURLResponse)?.statusCode ?? 0
            if status == 404, source.lastPathComponent != "latest" {
                return done(.failure(UmbraError(4, "there is no Umbra release \(source.lastPathComponent) (\(source.host ?? "GitHub") answered 404); nothing was changed")))
            }
            guard let data, status == 200, let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
                  let tag = json["tag_name"] as? String else {
                return done(.failure(UmbraError(4, "couldn't ask \(source.host ?? "GitHub") for the latest Umbra: " + (error?.localizedDescription ?? "HTTP \(status)"))))
            }
            let version = tag.hasPrefix("v") ? String(tag.dropFirst()) : tag
            let assets = (json["assets"] as? [[String: Any]] ?? []).reduce(into: [String: URL]()) {
                if let name = $1["name"] as? String, let url = ($1["browser_download_url"] as? String).flatMap(URL.init) { $0[name] = url }
            }
            guard let zip = assets["Umbra-\(version).zip"], let sha = assets["Umbra-\(version).zip.sha256"] else {
                return done(.failure(UmbraError(4, "release \(tag) has no Umbra-\(version).zip and .sha256")))
            }
            if remember { save { $0["checked"] = Date().timeIntervalSince1970; $0["latest"] = version } }
            done(.success(Release(version: version, zip: zip, sha: sha)))
        }.resume()
    }

    /// Asks again once `every` seconds have passed since the last answer (a day for the daemon, an hour
    /// when a person opens the Accounts window); with auto on, gets a newer release ready to swap in.
    static func checkIfDue(every: TimeInterval = 86_400, then done: @escaping () -> Void = {}) {
        guard let source = releasesURL(asked: false), !checking,
              Date().timeIntervalSince1970 - (state()["checked"] as? Double ?? 0) > every else { return done() }
        checking = true
        check(source) { result in
            DispatchQueue.main.async {
                checking = false
                done()
                guard auto, installable, case .success(let release) = result, isNewer(release.version, than: thisVersion),
                      state()["staged"] as? String != release.version else { return }
                DispatchQueue.global().async {
                    if case .success(let app) = stage(release) { save { $0["staged"] = release.version; $0["stagedApp"] = app.path } }
                }
            }
        }
    }

    /// Beside the state file, named after it, so it is never anyone else's folder.
    private static var stagingRoot: URL { URL(fileURLWithPath: file.path + "-staging") }

    /// A signed Umbra of this version, whole: checked when staged and again just before the swap.
    private static func verified(_ app: URL, _ version: String) -> Bool {
        run("/usr/bin/codesign", ["--verify", "--strict", app.path]).status == 0
            && run("/usr/bin/codesign", ["-dv", app.path]).output.contains("Identifier=com.randyren.umbra\n")
            && Bundle(url: app)?.infoDictionary?["CFBundleShortVersionString"] as? String == version
    }

    /// Downloads a release and checks it: the sha256 published with it, Umbra's signature and its
    /// version. Answers the app, ready to swap in. Blocks; never on the main thread.
    static func stage(_ release: Release) -> Result<URL, UmbraError> {
        func get(_ url: URL) -> Result<Data, UmbraError> {
            var result: Result<Data, UmbraError> = .failure(UmbraError(4, "couldn't download \(url.lastPathComponent)"))
            let done = DispatchSemaphore(value: 0)
            URLSession.shared.dataTask(with: URLRequest(url: url, timeoutInterval: 300)) { data, response, error in
                let status = (response as? HTTPURLResponse)?.statusCode ?? 0
                if let data, status == 200 { result = .success(data) }
                else { result = .failure(UmbraError(4, "couldn't download \(url.lastPathComponent): " + (error?.localizedDescription ?? "HTTP \(status)"))) }
                done.signal()
            }.resume()
            done.wait()
            return result
        }
        // A folder of its own: a daemon and `umbra update` may stage at the same time.
        let dir = stagingRoot.appendingPathComponent(UUID().uuidString)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        func failed(_ error: UmbraError) -> Result<URL, UmbraError> {
            try? FileManager.default.removeItem(at: dir)
            return .failure(error)
        }
        let zip: Data, sum: Data
        switch get(release.zip) { case .success(let data): zip = data; case .failure(let error): return failed(error) }
        switch get(release.sha) { case .success(let data): sum = data; case .failure(let error): return failed(error) }
        let expected = String(decoding: sum, as: UTF8.self).split(whereSeparator: \.isWhitespace).first.map { $0.lowercased() }
        guard expected == SHA256.hash(data: zip).map({ String(format: "%02x", $0) }).joined() else {
            return failed(UmbraError(4, "Umbra-\(release.version).zip doesn't match its sha256; nothing was changed"))
        }
        let archive = dir.appendingPathComponent("Umbra.zip"), app = dir.appendingPathComponent("Umbra.app")
        guard (try? zip.write(to: archive)) != nil, run("/usr/bin/ditto", ["-x", "-k", archive.path, dir.path]).status == 0,
              verified(app, release.version) else {
            return failed(UmbraError(4, "Umbra-\(release.version).zip isn't a signed Umbra \(release.version); nothing was changed"))
        }
        return .success(app)
    }

    /// The daemons running from this app (every profile's), but not this process.
    static func daemons() -> [pid_t] {
        let me = Bundle.main.executablePath.flatMap(realPath)
        return run("/bin/ps", ["-axo", "pid=,command="]).output.split(separator: "\n").compactMap { line in
            let fields = line.trimmingCharacters(in: .whitespaces).split(separator: " ", maxSplits: 1).map(String.init)
            guard fields.count == 2, fields[1].hasSuffix(" serve"), realPath(String(fields[1].dropLast(6))) == me,
                  let pid = pid_t(fields[0]), pid != getpid() else { return nil }
            return pid
        }
    }

    /// Swaps the staged app in for this one, by rename so nothing ever runs half an app. Its daemons
    /// stop first (they save their cookies on SIGTERM); the next command starts the new build.
    static func install(_ staged: URL, _ version: String) -> Result<Void, UmbraError> {
        guard let target = appBundle else { return .failure(UmbraError(1, "this umbra isn't inside Umbra.app")) }
        guard verified(staged, version) else { return .failure(UmbraError(4, "the downloaded Umbra \(version) changed after its check; nothing was changed")) }
        let new = target.appendingPathExtension("new"), old = target.appendingPathExtension("old")
        for pid in daemons() { kill(pid, SIGTERM) }
        for _ in 0..<80 where !daemons().isEmpty { usleep(100_000) }
        if let stuck = daemons().first { return .failure(UmbraError(1, "Umbra's daemon \(stuck) didn't stop; nothing was changed")) }
        let files = FileManager.default
        try? files.removeItem(at: new)
        try? files.removeItem(at: old)
        guard run("/usr/bin/ditto", [staged.path, new.path]).status == 0, verified(new, version) else {
            try? files.removeItem(at: new)
            return .failure(UmbraError(1, "couldn't write a whole Umbra \(version) beside \(target.path); nothing was changed"))
        }
        do {
            try files.moveItem(at: target, to: old)
            do { try files.moveItem(at: new, to: target) } catch {
                try? files.moveItem(at: old, to: target)
                throw error
            }
        } catch {
            try? files.removeItem(at: new)
            return .failure(UmbraError(1, "couldn't replace \(target.path): \(error.localizedDescription)"))
        }
        try? files.removeItem(at: old)
        try? files.removeItem(at: stagingRoot)
        save { $0["staged"] = nil; $0["stagedApp"] = nil }
        return .success(())
    }

    /// With auto on, swaps in a release staged earlier; for a daemon about to exit for idleness, and
    /// only when no other daemon is using this app.
    static func installStaged() {
        let staged = state()
        guard auto, installable, let version = staged["staged"] as? String, let app = staged["stagedApp"] as? String,
              isNewer(version, than: thisVersion), daemons().isEmpty else { return }
        if case .failure(let error) = install(URL(fileURLWithPath: app), version) { say("umbra: auto-update: \(error.message)") }
    }

    /// Checks, downloads and installs the latest release, or with `wanted` that release, older ones
    /// included (a rollback); says what happened and whether it installed one. Blocks; never on the main thread.
    static func update(_ source: URL, to wanted: String? = nil) -> Result<(text: String, installed: Bool), UmbraError> {
        var checked: Result<Release, UmbraError>!
        let done = DispatchSemaphore(value: 0)
        check(source, remember: wanted == nil) { checked = $0; done.signal() }  // updates.json keeps the latest, not a chosen one
        done.wait()
        switch checked! {
        case .failure(let error): return .failure(error)
        case .success(let release):
            if let wanted {
                guard release.version == wanted else {
                    return .failure(UmbraError(4, "asked for Umbra \(wanted), \(source.host ?? "GitHub") answered \(release.version); nothing was changed"))
                }
                guard wanted != thisVersion else { return .success(("Umbra \(thisVersion) is already this one", false)) }
            } else {
                guard isNewer(release.version, than: thisVersion) else { return .success(("Umbra \(thisVersion) is up to date", false)) }
            }
            switch stage(release) {
            case .failure(let error): return .failure(error)
            case .success(let app):
                if case .failure(let error) = install(app, release.version) { return .failure(error) }
                return .success((wanted == nil ? "Updated Umbra \(thisVersion) → \(release.version)" : "Installed Umbra \(release.version) in place of \(thisVersion)", true))
            }
        }
    }

    private static func run(_ tool: String, _ arguments: [String]) -> (status: Int32, output: String) {
        let process = Process(), pipe = Pipe()
        process.executableURL = URL(fileURLWithPath: tool)
        process.arguments = arguments
        process.standardOutput = pipe
        process.standardError = pipe
        guard (try? process.run()) != nil else { return (-1, "") }
        let output = pipe.fileHandleForReading.readDataToEndOfFile()
        process.waitUntilExit()
        return (process.terminationStatus, String(decoding: output, as: UTF8.self))
    }
}
