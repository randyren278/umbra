// `explore`: from the page a tab is on, walks the site's own links in a scratch tab and learns each
// page's JSON reads, so one visit becomes the site's routes. It only loads link addresses (GET).
import Foundation

/// A GET can still act: sites log out, delete, pay or vote from a plain link, and this walks the
/// person's real signed-in sessions. A word of a link's path or query (or two run together, as
/// log/out) starting with a stem, or equal to a word, marks an action, not a page; so does a query that
/// carries an anti-forgery token (_wpnonce, sesskey, csrf_token): a GET that needs one changes state.
private let actionStems = ["logout", "logoff", "signout", "signoff", "delete", "remove", "destroy", "erase", "purge", "wipe",
                           "unsubscribe", "unenrol", "unregister", "cancel", "revoke", "deactivate", "disable", "disconnect", "unlink",
                           "approve", "reject", "decline", "accept", "pay", "checkout", "purchase", "buy", "confirm", "archive", "leave",
                           "reset", "transfer", "send", "resend", "submit", "publish", "unpublish", "vote", "upvote", "downvote", "flag",
                           "impersonate", "masquerade", "terminate", "suspend", "withdraw", "dismiss", "snooze", "rollback", "restore",
                           "uninstall", "deauthori", "unshare", "kick", "trash", "spam", "activate", "upgrade", "duplicate", "endsession"]
private let actionWords: Set = ["close", "drop", "join", "hide", "unhide", "block", "unblock", "mute", "unmute", "follow", "unfollow",
                                "like", "unlike", "star", "unstar", "pin", "unpin", "watch", "unwatch", "subscribe", "enroll", "rsvp",
                                "install", "undo", "ban", "unban", "mark", "markread", "toggle", "fave", "unfave", "favorite", "unfavorite", "report"]
/// Sign-in and sign-up pages hold no data, and an OAuth authorize link can grant access.
private let signInStems = ["login", "logon", "signin", "signup", "register", "oauth", "saml", "sso", "authori"]
private let fileTypes: Set = ["pdf", "zip", "gz", "tgz", "tar", "bz2", "7z", "rar", "dmg", "pkg", "exe", "msi", "iso", "apk", "ipa",
                              "doc", "docx", "xls", "xlsx", "ppt", "pptx", "odt", "ods", "odp", "rtf", "csv", "tsv", "ics", "vcf", "epub",
                              "txt", "json", "xml", "rss", "atom", "mp3", "mp4", "m4a", "m4v", "mov", "avi", "mkv", "webm", "wav", "flac",
                              "png", "jpg", "jpeg", "gif", "webp", "svg", "heic", "tif", "tiff", "bmp", "ico"]

private func words(_ url: URL) -> [String] {
    let query = url.query.map { $0.removingPercentEncoding ?? $0 } ?? ""
    let parts = (url.path + " " + query).lowercased().split { !$0.isLetter }.map(String.init)
    return parts + zip(parts, parts.dropFirst()).map { $0 + $1 }
}

private func acts(_ url: URL) -> Bool {
    let names = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems?.map { $0.name.lowercased() } ?? []
    return words(url).contains { word in actionWords.contains(word) || actionStems.contains { word.hasPrefix($0) } }
        || names.contains { name in (secretStems + ["sesskey"]).contains { name.contains($0) } }
}

private func signsIn(_ url: URL) -> Bool { words(url).contains { word in signInStems.contains { word.hasPrefix($0) } } }

/// Why a link is not followed, or nil to follow it.
func skip(_ url: URL, from start: URL, filter: String?) -> String? {
    guard ["http", "https"].contains(url.scheme?.lowercased() ?? "") else { return "not-http" }
    guard url.host?.lowercased() == start.host?.lowercased(), url.port == start.port else { return "off-site" }
    if fileTypes.contains(url.pathExtension.lowercased()) { return "file" }
    if acts(url) { return "action" }
    if signsIn(url) { return "sign-in" }
    if let filter, !url.absoluteString.lowercased().contains(filter) { return "filter" }
    return nil
}

/// Why a navigation the server or page starts (a redirect, a refresh, a script) is refused, or nil.
/// A sign-in page may load, here or on another host, because landing on one is how a wall is seen.
func refuse(_ url: URL, from start: URL) -> String? {
    let why = skip(url, from: start, filter: nil)
    if why == "sign-in" || why == "off-site" && !acts(url) && (signsIn(url) || LoginPage.isShared(url.host ?? "")) { return nil }
    return why
}

// SVG links have no string href, and one would fail the whole list.
private let hrefsJS = """
return [...document.querySelectorAll('a[href], area[href]')].slice(0, 2000).map(a => {
  try { return [new URL(a.getAttribute('href'), document.baseURI).href, a.hasAttribute('download')] } catch { return [null, false] }
})
"""

/// UMBRA_TIME_SCALE multiplies explore's waits (load cap, settle, pacing, deadline margins), so tests
/// can prove them in seconds rather than minutes.
private let timeScale = Double(environment["UMBRA_TIME_SCALE"] ?? "").flatMap { $0 > 0 ? $0 : nil } ?? 1
private let loadCap = 30 * timeScale

private func pattern(_ url: URL) -> String { learned(url)?.route.url ?? url.absoluteString }

private func unfragmented(_ url: URL) -> URL {
    guard var parts = URLComponents(url: url, resolvingAgainstBaseURL: false), parts.fragment != nil else { return url }
    parts.fragment = nil
    return parts.url ?? url
}

func exploreCommands() -> [Command] {
    [
        Command(name: "explore", help: "Learn a whole site's JSON reads from the page this tab is on: runs `learn SITE` here, then loads the site's links (same host only) one page at a time in a scratch tab, breadth first, letting each page settle and learning it, until --pages pages. The tab you are on is never navigated. Pages that share a URL pattern (/courses/1, /courses/2) are visited once. Safe on signed-in sessions: links are only loaded, never clicked, and links that look like actions (log out, delete, pay, confirm, unsubscribe…), sign-in pages, files (pdf, zip, csv…), other sites and same-page anchors are skipped, and a redirect or refresh to such an address is refused before it is requested. Stops with exit 3 if a page lands on a sign-in wall; what it learned is kept either way. Then `routes SITE` and `call SITE ROUTE`.",
                params: [Param(name: "site", kind: .string, help: "Name for the site, as for learn: lowercase letters, digits and -", required: true, positional: true),
                         Param(name: "pages", kind: .number, help: "Most pages to visit, counting this one (default 20, at most 100)"),
                         Param(name: "filter", kind: .string, help: "Only follow links whose URL contains this (stay under a section)")],
                timeout: 600, deadlineError: { args in
                    UmbraError(2, "explore ran out of time; the routes it learned are kept (`routes \(args.string("site") ?? "")`)")
                }) { args, engine, reply in
            let site = args.string("site") ?? "", limit = args.number("pages") ?? 20, filter = args.string("filter")?.lowercased()
            guard limit >= 1, limit <= 100, limit.rounded() == limit else { return reply(.failure(UmbraError(64, "pages is a whole number from 1 to 100"))) }
            guard let tab = pick(args, engine, reply), let operation = args.operation else { return }
            guard let start = tab.web.url.map(unfragmented), ["http", "https"].contains(start.scheme ?? "") else {
                return reply(.failure(UmbraError(64, "tab \(tab.name) shows no web page; `open` a page of the site first")))
            }
            guard let (walker, end) = scratch(engine, "explore", args, reply) else { return }
            let finish: Reply = { walker.allowNavigation = nil; end($0) }
            let before = Set(((try? readRoutes())?[site] ?? [:]).keys)
            let deadline = engine.runtime.jobs.first(where: { $0.operation == operation })?.deadline ?? Date()
            var queue: [URL] = [], seen: Set<String> = [], patterns: Set = [pattern(start)]
            var pages: [[String: Any]] = [], skipped: [String: Int] = [:], refused = false
            walker.allowNavigation = { url in
                guard let why = refuse(url, from: start) else { return true }
                skipped["redirect-\(why)", default: 0] += 1
                refused = true
                return false
            }
            var given = args.values
            given["pages"] = nil
            given["filter"] = nil

            func summary(_ stopped: String) -> [String: Any] {
                let names = Set(((try? readRoutes())?[site] ?? [:]).keys), fresh = names.subtracting(before).count
                let skips = skipped.sorted { $0.key < $1.key }.map { "\($0.value) \($0.key)" }.joined(separator: ", ")
                return ["site": site, "pages": pages, "skipped": skipped, "routes": names.count, "new": fresh, "stopped": stopped, "unvisited": queue.count,
                        "text": "explored \(pages.count) page\(pages.count == 1 ? "" : "s") of \(site): \(names.count) route\(names.count == 1 ? "" : "s") (\(fresh) new)"
                            + (skips.isEmpty ? "" : "\nskipped links: \(skips)")]
            }

            /// Queues the page's links; done gets an error when they could not be read.
            func links(_ page: Tab, _ here: URL, done: @escaping (String?) -> Void) {
                page.run(hrefsJS, in: umbraWorld) { result in
                    if case .failure(let error) = result { return done("could not read the page's links: \(error.message)") }
                    for item in (try? result.get()) as? [[Any]] ?? [] {
                        guard let href = item.first as? String, let raw = URL(string: href) else { skipped["not-http", default: 0] += 1; continue }
                        let url = unfragmented(raw), key = url.absoluteString
                        if key == here.absoluteString { skipped["same-page", default: 0] += 1; continue }
                        guard seen.insert(key).inserted else { continue }
                        if let why = item.last as? Bool == true ? "file" : skip(url, from: start, filter: filter) { skipped[why, default: 0] += 1; continue }
                        guard patterns.insert(pattern(url)).inserted else { skipped["duplicate", default: 0] += 1; continue }
                        queue.append(url)
                    }
                    done(nil)
                }
            }

            /// Learns the page a tab shows and queues its links; false when the walk must stop (replied).
            func examine(_ page: Tab, requested: URL?, done: @escaping (Bool) -> Void) {
                landed(page, engine, args, { landing in
                    var record: [String: Any] = ["url": requested?.absoluteString ?? start.absoluteString, "routes": [String]()]
                    if let status = page.status { record["status"] = status }
                    if case .failure(let error) = landing {
                        guard error.code == 3 else { record["error"] = error.message; pages.append(record); return done(true) }
                        record["signInWall"] = true; pages.append(record)
                        finish(.failure(UmbraError(3, "\(error.message); explore stopped at \(record["url"]!), keeping what it learned",
                                                   details: error.details.merging(summary("signed out")) { _, new in new })))
                        return done(false)
                    }
                    let info = (try? landing.get()) ?? [:]
                    let here = (info["url"] as? String).flatMap(URL.init(string:)).map(unfragmented) ?? page.web.url ?? start
                    record["url"] = here.absoluteString
                    seen.insert(here.absoluteString)
                    record["pattern"] = pattern(here)
                    patterns.insert(pattern(here))
                    let moved = requested.map { $0.host != here.host || $0.path != here.path } ?? false
                    let away = here.host != start.host || here.port != start.port
                    if moved && (info["signInWall"] as? Bool == true || away && LoginPage.isShared(here.host ?? "")) {
                        record["signInWall"] = true; pages.append(record)
                        finish(.failure(UmbraError(3, "\(requested!.absoluteString) went to a sign-in page (\(here.absoluteString)): sign in to \(start.host ?? site), then explore again; what was learned is kept",
                                                   details: summary("signed out"))))
                        return done(false)
                    }
                    guard !away else { record["offSite"] = true; pages.append(record); return done(true) }
                    given["tab"] = page.name
                    engine.runtime.nested("learn", given, of: args) { learnt in
                        switch learnt {
                        case .success(let value): record["routes"] = (value["routes"] as? [[String: Any]] ?? []).compactMap { $0["name"] as? String }
                        case .failure(let error) where error.code == 4: break  // a page with no JSON reads
                        case .failure(let error): finish(.failure(error)); return done(false)
                        }
                        engine.runtime.nested("learn-forms", given, of: args) { found in
                            if case .success(let value) = found, let list = value["forms"] as? [Any] { record["forms"] = list.count }
                            links(page, here) { error in
                                if let error { record["error"] = error }
                                pages.append(record)
                                done(true)
                            }
                        }
                    }
                })
            }

            func next() {
                guard engine.runtime.isActive(operation) else { return }
                if pages.count >= Int(limit) { return finish(.success(summary("pages"))) }
                guard !queue.isEmpty else { return finish(.success(summary("done"))) }
                // A page can take its load (30 s at most), a settle and learn's sampling (45 s at most).
                if deadline.timeIntervalSinceNow < 60 * timeScale { return finish(.success(summary("time"))) }
                let url = queue.removeFirst()
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.5 * timeScale) {  // a person's pace, not a crawler's
                    guard engine.runtime.isActive(operation) else { return }
                    walker.status = nil
                    refused = false
                    let files = walker.downloads.count + walker.activeDownloads, was = walker.web.url
                    var answered = false
                    DispatchQueue.main.asyncAfter(deadline: .now() + loadCap) {
                        guard !answered else { return }
                        walker.web.stopLoading()
                        walker.finishLoading(.failure(UmbraError(4, "the page did not load within \(String(format: "%g", loadCap)) seconds")))
                    }
                    walker.load(url) { loaded in
                        answered = true
                        guard engine.runtime.isActive(operation) else { return }
                        // A refused redirect leaves the previous page in place: nothing was visited.
                        if refused, walker.web.url == was { return next() }
                        if case .failure(let error) = loaded {
                            pages.append(["url": url.absoluteString, "pattern": pattern(url), "routes": [String](), "error": error.message])
                            return next()
                        }
                        walker.run(idleJS, ["seconds": 5 * timeScale, "token": UUID().uuidString], in: umbraWorld) { _ in
                            // An attachment leaves the previous page in place: nothing new to learn.
                            guard walker.downloads.count + walker.activeDownloads == files else {
                                pages.append(["url": url.absoluteString, "pattern": pattern(url), "routes": [String](), "download": true])
                                return next()
                            }
                            examine(walker, requested: url) { go in if go { next() } }
                        }
                    }
                }
            }

            // Answers with what was learned even when a page's learning runs into the deadline.
            let late = DispatchSource.makeTimerSource(queue: .main)
            late.schedule(deadline: .now() + deadline.timeIntervalSinceNow - 2 * timeScale)
            late.setEventHandler {
                // The runtime closes scratch tabs only for an interrupted request: close learn's (its sampling fetch).
                for other in engine.runtime.jobs.first(where: { $0.operation == operation })?.scratchTabs ?? [] where other !== walker && engine.tabs.contains(where: { $0 === other }) {
                    other.cancelOperation()
                    engine.close(other)
                }
                finish(.success(summary("time")))
            }
            late.resume()
            engine.runtime.onFinish(operation) { late.setEventHandler {}; late.cancel() }
            examine(tab, requested: nil) { go in if go { next() } }
        },
    ]
}
