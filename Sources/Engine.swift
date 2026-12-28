// The daemon's browser: retained tabs with opt-in windowless execution.
import AppKit
import WebKit

/// Snapshot, refs and actions run in this world: pages can neither see nor tamper with it.
let umbraWorld = WKContentWorld.world(name: "umbra")

/// Per-tab instrumentation (console, network, blocking…) that lanes install before a tab's first load.
var tabSetups: [(Tab) -> Void] = []
/// Brings the spare tab up to date when it is handed out: settings that changed since it was made
/// (block --all) apply to it as to any new tab.
var spareSyncs: [(Tab) -> Void] = []

let downloadsDir: URL = {
    let dir = FileManager.default.homeDirectoryForCurrentUser
        .appendingPathComponent("Downloads/Umbra" + (profile.map { "/" + $0.replacingOccurrences(of: "/", with: "_") } ?? ""))
    return dir
}()

private let conditionWaitScript = #"""
(() => {
  if (globalThis.__umbraConditionWait) return;
  const Promise0 = Promise, Observer = MutationObserver;
  const later = setTimeout.bind(globalThis), clear = clearTimeout.bind(globalThis);
  const add = Function.call.bind(EventTarget.prototype.addEventListener);
  const remove = Function.call.bind(EventTarget.prototype.removeEventListener);
  const observe = Function.call.bind(Observer.prototype.observe);
  const disconnect = Function.call.bind(Observer.prototype.disconnect);
  const entries = new Map(), get = entries.get.bind(entries), set = entries.set.bind(entries), drop = entries.delete.bind(entries);
  const api = {
    cancel(id) { get(id)?.(); },
    slice(id, predicate, remaining) {
      if (entries.size >= 16) return { state: 'budget' };
      return new Promise0(resolve => {
        let ended = false, checking = false, dirty = false, expired = false;
        let sliceTimer, deadlineTimer, eventTimer, observer;
        const listeners = [];
        const finish = state => {
          if (ended) return;
          ended = true; drop(id);
          clear(sliceTimer); clear(deadlineTimer); clear(eventTimer);
          if (observer) disconnect(observer);
          for (const [target, name, listener] of listeners) remove(target, name, listener, true);
          resolve({ state });
        };
        const schedule = () => {
          if (ended) return;
          dirty = true;
          if (checking || eventTimer !== undefined) return;
          eventTimer = later(() => { eventTimer = undefined; check(); }, 0);
        };
        const check = async () => {
          if (ended || checking) return;
          checking = true; dirty = false;
          let matched = false;
          try { matched = await predicate(); } catch {}
          checking = false;
          if (ended) return;
          if (matched) return finish('matched');
          if (expired) return finish('slice');
          if (dirty) schedule();
        };
        const listen = (target, name, listener) => {
          add(target, name, listener, true);
          listeners.push([target, name, listener]);
        };
        set(id, () => finish('cancelled'));
        observer = new Observer(schedule);
        observe(observer, document, { subtree: true, childList: true, attributes: true, characterData: true });
        for (const name of ['input', 'change', 'load', 'readystatechange', 'visibilitychange', 'DOMContentLoaded', 'transitionend', 'animationend']) listen(document, name, schedule);
        for (const name of ['pageshow', 'hashchange', 'popstate', 'resize']) listen(globalThis, name, schedule);
        listen(globalThis, 'pagehide', () => finish('retry'));
        sliceTimer = later(() => { expired = true; if (!checking) finish('slice'); }, 100);
        deadlineTimer = later(() => finish('timeout'), remaining);
        check();
      });
    }
  };
  Object.defineProperty(globalThis, '__umbraConditionWait', { value: Object.freeze(api) });
})();
"""#

private final class FormState: NSObject, WKScriptMessageHandler {
    static let shared = FormState()
    let tabs = NSMapTable<WKWebView, Tab>.weakToWeakObjects()
    static let world = WKContentWorld.world(name: "umbra-form-state")
    // Also tells the tab each keydown a frame received (not a modifier's), so it knows its keys arrived.
    static let script = "addEventListener('input', e => { if (e.isTrusted) webkit.messageHandlers.umbraDirty.postMessage(true) }, true); addEventListener('change', e => { if (e.isTrusted) webkit.messageHandlers.umbraDirty.postMessage(true) }, true); addEventListener('keydown', e => { if (e.isTrusted && !['Shift', 'Control', 'Alt', 'Meta', 'CapsLock', 'Fn'].includes(e.key)) webkit.messageHandlers.umbraKey.postMessage(true) }, true)"
    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let web = message.webView, let tab = tabs.object(forKey: web) else { return }
        if message.name == "umbraKey" { tab.keySeen() } else { tab.dirty = true }
    }
}

final class Tab: NSObject, WKNavigationDelegate, WKUIDelegate, WKDownloadDelegate, NSWindowDelegate {
    let id = UUID()
    var name: String                                 // set once, when a spare becomes a tab
    var opener: UUID?
    var previewFor: String?  // the action that opened this popup, until someone uses it
    let web: WKWebView
    var nonvisual: Bool
    private var renderWindow: NSWindow?
    var windowCreated: Bool { renderWindow != nil }
    var rendered: Bool { renderWindow?.isVisible ?? false }
    var window: NSWindow {
        if let renderWindow { return renderWindow }
        let frame = NSRect(origin: .zero, size: web.frame.size).offsetBy(dx: -30000, dy: -30000)
        let made = NSWindow(contentRect: frame, styleMask: [.borderless], backing: .buffered, defer: false)
        made.isReleasedWhenClosed = false
        made.hasShadow = false
        made.alphaValue = 0
        made.ignoresMouseEvents = true
        made.collectionBehavior = [.transient, .ignoresCycle, .stationary]
        made.contentView = web
        made.delegate = self
        renderWindow = made
        return made
    }
    unowned let engine: Engine
    var extras: [String: Any] = [:]                  // lanes keep per-tab state here
    var allowNavigation: ((URL) -> Bool)?            // a command that must not leave the page vetoes main-frame navigations, redirects included
    var status: Int?                                 // the last main-frame HTTP status
    var promised: (url: URL?, bytes: Int64)?         // the size the shown main-frame response announced (-1: none)
    var loading: [(Result<Void, UmbraError>) -> Void] = []
    private let persistent: Bool
    private var loadingURL: URL?                     // also covers the gap before WebKit reports the destination
    private var deferredLoad: ((Result<Void, UmbraError>) -> Void)?
    var dialogs: [[String: Any]] = []                // what each alert, confirm or prompt said and got
    var refusedPopups: [String] = []                 // why each pop-up the page asked for was not opened
    var nextDialog: (accept: Bool, text: String?)?   // the answer for the next one (default: accept)
    var uploads: [URL] = []                          // what the next file chooser receives
    var onUploadRejected: ((Int) -> Void)?           // called when a single-file chooser refuses multiple files
    var downloads: [[String: Any]] = []
    var prints = Prints()                            // shared with the pop-ups it opens
    private(set) var mainDocument = 0
    var handoff: (() -> Void)?
    private var browser: BrowserView?
    private var hiddenSize: NSSize?
    private var handoffParent: UUID?
    var handoffCoordinator: String?
    var onClose: (() -> Void)?
    var navigations = 0                              // main-frame navigations started; actions compare before and after
    var lastUsed = Date()                            // when a command on it last finished (Engine.rest)
    var operation: String?
    var dirty = false
    var activeDownloads: Int { saving.count + popupDownloads + (prints.running ? 1 : 0) }
    fileprivate(set) var busy = 0                    // holds on it: commands still running (see hold)
    private var watchdog = 0                         // the live load watch; older timers and late answers stand down
    var recovered: String?                           // what the next command reports: the web process crashed and the page reloaded
    private var recovering = false                   // the reload after a crash is under way; commands wait for it
    private var crashes: [Date] = []
    private var restarting = false                   // the web process was killed on purpose: not a crash
    fileprivate var saving: [WKDownload: (url: String, path: URL?, forOwner: Bool)] = [:]
    private var popupDownloads = 0                   // transfers still running on this tab's behalf
    private var downloadSources: [Int: UUID] = [:]   // which pop-up added each entry to downloads
    private weak var downloadOwner: Tab?
    private enum PopupLoad { case opening, download }
    private var popupLoad: PopupLoad?
    private var keysSent = 0, keysSeen = 0           // key presses sent to the page, and those a frame has had
    private var keyWaiters: [() -> Void] = []

    init(name: String, configuration: WKWebViewConfiguration, engine: Engine, nonvisual: Bool = false) {
        self.name = name
        self.nonvisual = nonvisual
        self.engine = engine
        let controller = configuration.userContentController
        if !controller.userScripts.contains(where: { $0.source == conditionWaitScript }) {
            controller.addUserScript(WKUserScript(source: conditionWaitScript, injectionTime: .atDocumentStart, forMainFrameOnly: true, in: .page))
        }
        let frame = NSRect(origin: .zero, size: engine.size)
        persistent = configuration.websiteDataStore.isPersistent
        web = WKWebView(frame: frame, configuration: configuration)
        super.init()
        if !nonvisual { conceal() }
        let occlusion = NSSelectorFromString("_setWindowOcclusionDetectionEnabled:")
        if web.responds(to: occlusion) { web.perform(occlusion, with: false) }
        prints.owner = self
        web.navigationDelegate = self
        web.uiDelegate = self
        FormState.shared.tabs.setObject(self, forKey: web)
        controller.removeScriptMessageHandler(forName: "umbraDirty", contentWorld: FormState.world)
        controller.add(FormState.shared, contentWorld: FormState.world, name: "umbraDirty")
        controller.removeScriptMessageHandler(forName: "umbraKey", contentWorld: FormState.world)
        controller.add(FormState.shared, contentWorld: FormState.world, name: "umbraKey")
        if !controller.userScripts.contains(where: { $0.source == FormState.script }) {
            controller.addUserScript(WKUserScript(source: FormState.script, injectionTime: .atDocumentStart, forMainFrameOnly: false, in: FormState.world))
        }
        for setup in tabSetups { setup(self) }
    }

    func keySent() { keysSent += 1 }

    /// A frame had a key; never counts past what was sent, so a person's typing isn't taken for Umbra's.
    func keySeen() {
        keysSeen = min(keysSeen + 1, keysSent)
        guard keysSeen == keysSent else { return }
        let waiting = keyWaiters
        keyWaiters = []
        waiting.forEach { $0() }
    }

    /// Runs `done` once the page has had every key sent so far. WebKit's queue of key events can be
    /// empty while a key is still with the input method, on its way. At most a second: a key the page
    /// never gets (it navigated away) is written off.
    func afterKeysSeen(_ done: @escaping () -> Void) {
        guard keysSeen < keysSent else { return done() }
        let sent = keysSent
        let race = Race()
        let once = { if race.win() { done() } }
        keyWaiters.append(once)
        DispatchQueue.main.asyncAfter(deadline: .now() + 1) { [weak self] in
            guard let self, !race.won else { return }
            self.keysSeen = max(self.keysSeen, sent)
            once()
        }
    }

    func cancelOperation() {
        operation = nil
        uploads = []
        onUploadRejected = nil
        watchdog += 1
        web.stopLoading()
        if handoff != nil { handoff = nil; endHandoff() }
        finishLoading(.failure(UmbraError(2, "request interrupted")))
    }

    func conceal() {
        window.styleMask = [.borderless]
        window.hasShadow = false
        window.alphaValue = 0
        window.ignoresMouseEvents = true
        window.collectionBehavior = [.transient, .ignoresCycle, .stationary]
        window.setFrameOrigin(NSPoint(x: -30000, y: -30000))
        window.orderFrontRegardless()
    }

    /// Opted-in views stay windowless until native input or rendering is requested.
    func wake(render: Bool = true, then go: @escaping () -> Void) {
        if recovering { return loading.append { [weak self] _ in self?.wake(render: render, then: go) } }
        // A page in window.print() answers nothing until its PDF is saved, and a click must not claim that PDF.
        if prints.running { return prints.waiting.append { [weak self] in self?.wake(render: render, then: go) } }
        if nonvisual && !windowCreated && !render { return go() }
        guard !rendered else { return go() }
        window.orderFrontRegardless()
        wait(until: "document.visibilityState == 'visible'", in: umbraWorld, timeout: 2) { _ in go() }
    }

    func restWindow() { renderWindow?.orderOut(nil) }

    func detachWindow() {
        renderWindow?.orderOut(nil)
        renderWindow?.contentView = nil
    }

    var summary: [String: Any] {
        ["tab": name, "url": web.url?.absoluteString ?? "", "title": web.title ?? "",
         "nonvisual": nonvisual, "rendered": rendered, "windowCreated": windowCreated]
    }

    // MARK: Navigation

    /// The URL may redirect while the page loads. A queued visit has no request in flight yet.
    func usingSession(_ owns: (URL?) -> Bool) -> Bool {
        guard persistent else { return false }
        let active = (busy > 0 && deferredLoad == nil) || Date().timeIntervalSince(lastUsed) < 3
        return owns(loadingURL) || (active && owns(web.url))
    }

    func load(_ url: URL, done: @escaping (Result<Void, UmbraError>) -> Void) {
        guard deferredLoad == nil else { return done(.failure(UmbraError(1, "tab is waiting for a session renewal"))) }
        deferredLoad = done
        watchdog += 1
        let generation = watchdog, owner = operation
        let start = { [weak self] in
            guard let self, self.watchdog == generation, let done = self.deferredLoad else { return }
            if let owner, !self.engine.runtime.isActive(owner) { return }
            self.deferredLoad = nil
            self.loadingURL = url
            self.loading.append(done)
            self.web.load(URLRequest(url: url))
            self.watch(url, from: self.navigations, tries: 1)
        }
        if persistent { engine.afterRenewal(url, start) } else { start() }
    }

    /// A watchdog for loads on a starved machine (seen on CI): a load that never starts is
    /// retried, then reported; a page that finished without WebKit saying so is finished; and a
    /// web process that stops answering (seen when several start at once) is replaced, and the
    /// load retried in the new one.
    private func watch(_ url: URL, from started: Int, tries: Int, silent: Int = 0) {
        watchdog += 1
        let generation = watchdog
        DispatchQueue.main.asyncAfter(deadline: .now() + 5) { [weak self] in
            guard let self, generation == self.watchdog, !self.loading.isEmpty else { return }
            if self.navigations == started, !self.web.isLoading {
                guard tries < 3 else { return self.finishLoading(.failure(UmbraError(4, "the page never started loading"))) }
                self.web.load(URLRequest(url: url))
                return self.watch(url, from: started, tries: tries + 1)
            }
            var answered = false
            self.web.evaluateJavaScript("document.readyState") { value, _ in
                answered = true
                guard generation == self.watchdog, !self.loading.isEmpty else { return }
                if (value as? String) == "complete", !self.web.isLoading { return self.finishLoading(.success(())) }
                self.watch(url, from: started, tries: tries)
            }
            DispatchQueue.main.asyncAfter(deadline: .now() + 5) {
                guard !answered, generation == self.watchdog, !self.loading.isEmpty else { return }
                // A busy page can be silent for a moment; silent twice running, it is stuck.
                guard silent > 0 else { return self.watch(url, from: started, tries: tries, silent: 1) }
                guard tries < 3, self.restartWebProcess() else {
                    if tries >= 3 { self.restartWebProcess() }  // the next load on this tab starts clean
                    return self.finishLoading(.failure(UmbraError(4, "the page's web process stopped answering")))
                }
                self.web.load(URLRequest(url: url))
                self.watch(url, from: self.navigations, tries: tries + 1)
            }
        }
    }

    /// Ends the page's web process; WebKit starts a new one for the next load. False where
    /// WebKit doesn't offer the call.
    @discardableResult
    func restartWebProcess() -> Bool {
        let kill = NSSelectorFromString("_killWebContentProcessAndResetState")
        guard web.responds(to: kill) else { return false }
        restarting = true
        web.perform(kill)
        DispatchQueue.main.asyncAfter(deadline: .now() + 3) { [weak self] in self?.restarting = false }
        return true
    }

    /// Back, forward or reload; fails at once when there is nowhere to go.
    func go(_ step: (WKWebView) -> WKNavigation?, done: @escaping (Result<Void, UmbraError>) -> Void) {
        status = nil  // a page from the back-forward cache brings no response
        loading.append(done)
        if step(web) == nil { finishLoading(.failure(UmbraError(4, "no page to go to"))) }
    }

    func finishLoading(_ result: Result<Void, UmbraError>) {
        // An old page finishing successfully cannot answer a visit that has not started.
        if case .failure = result, let deferredLoad {
            self.deferredLoad = nil
            loading.append(deferredLoad)
        }
        loadingURL = nil
        let waiting = loading
        loading = []
        waiting.forEach { $0(result) }
    }

    var ssoOriginSite: Site?
    var ssoCrossOrigins: [String] = []

    func webView(_ webView: WKWebView, didReceiveServerRedirectForProvisionalNavigation navigation: WKNavigation!) {
        if let url = webView.url, let host = url.host, let originSite = ssoOriginSite, !originSite.owns(url) {
            if !ssoCrossOrigins.contains(host) { ssoCrossOrigins.append(host) }
        }
    }

    func webView(_ webView: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
        navigations += 1
        if navigations > 1 || popupLoad == .download { popupLoad = nil }
        if let url = webView.url, let site = knownSites().first(where: { ($0.keepSignedIn == true || $0.keepSession == true) && $0.owns(url) }) {
            ssoOriginSite = site
            ssoCrossOrigins = []
        } else if let originSite = ssoOriginSite, let url = webView.url, let host = url.host, !originSite.owns(url) {
            if !ssoCrossOrigins.contains(host) { ssoCrossOrigins.append(host) }
        }
    }

    func webView(_ webView: WKWebView, didCommit navigation: WKNavigation!) {
        mainDocument += 1
        popupLoad = nil
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        dirty = false
        if let originSite = ssoOriginSite, let url = webView.url, originSite.owns(url), !ssoCrossOrigins.isEmpty {
            for host in ssoCrossOrigins { noteIdpDomain(originSite, host: host) }
            ssoCrossOrigins = []
            ssoOriginSite = nil
        }
        emitEvent(self, "url", ["url": webView.url?.absoluteString ?? "", "status": status as Any? ?? NSNull()])
        finishLoading(.success(()))
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        browser?.failed(error)
        failed(error)
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        browser?.failed(error)
        failed(error)
    }

    func failed(_ error: Error) {
        guard deferredLoad == nil else { return }  // The old page failed before this visit began.
        let error = error as NSError
        if error.code == NSURLErrorCancelled || restarting { return }  // replaced by a newer navigation, which will answer
        if error.domain == "WebKitErrorDomain" && error.code == 102 {  // became a download
            return finishLoading(.success(()))
        }
        popupLoad = nil
        finishLoading(.failure(UmbraError(4, "page failed to load: \(error.localizedDescription)")))
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if navigationAction.targetFrame?.isMainFrame != false, let url = navigationAction.request.url, let allow = allowNavigation, !allow(url) {
            decisionHandler(.cancel); return
        }
        if navigationAction.shouldPerformDownload, navigationAction.targetFrame?.isMainFrame != false, popupLoad == .opening { popupLoad = .download }
        decisionHandler(navigationAction.shouldPerformDownload ? .download : .allow)
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationResponse: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        let http = navigationResponse.response as? HTTPURLResponse
        if navigationResponse.isForMainFrame { status = http?.statusCode }
        // As in Safari, an attachment downloads even when WebKit could show it (a CSV export).
        let attachment = http?.value(forHTTPHeaderField: "Content-Disposition")?.lowercased().hasPrefix("attachment") == true
        let shown = navigationResponse.canShowMIMEType && !attachment
        if navigationResponse.isForMainFrame {
            if shown { promised = (navigationResponse.response.url, navigationResponse.response.expectedContentLength) }
            else if popupLoad == .opening { popupLoad = .download }
        }
        decisionHandler(shown ? .allow : .download)
    }

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
        startDownload(download)
    }

    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
        startDownload(download)
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        if restarting { return restarting = false }
        let now = Date(), url = webView.url
        crashes = crashes.filter { now.timeIntervalSince($0) < 60 } + [now]
        let again = crashes.count > 1
        finishLoading(.failure(UmbraError(4, again ? "the page's web process crashed again within a minute; open the page again" : "the page's web process crashed; reloading it")))
        guard !again, let url, url.absoluteString != "about:blank" else {
            recovered = again ? "web process crashed again within a minute; not reloaded (open the page again)" : nil
            return
        }
        recovering = true
        recovered = "web process restarted"
        loading.append { [weak self] _ in self?.recovering = false }
        webView.reload()
        // A reload that never ends must not hold every later command.
        DispatchQueue.main.asyncAfter(deadline: .now() + 20) { [weak self] in
            guard let self, self.recovering else { return }
            self.finishLoading(.failure(UmbraError(4, "the page did not reload after its web process crashed")))
        }
    }

    // MARK: Downloads started by the page

    var downloadOnly: Bool { popupLoad == .download && previewFor != nil && handoff == nil }

    /// A file that finishes during a later click belongs in the list and only the first click's reply.
    func downloaded(since count: Int, excluding tabs: Set<UUID>) -> [[String: Any]] {
        downloads[count...].indices.compactMap { index in
            if let source = downloadSources[index], tabs.contains(source) { return nil }
            return downloads[index]
        }
    }

    func awaitingDownload(for owner: Tab) -> Bool {
        guard downloadOwner === owner else { return false }
        // The direct pop-up can finish loading just before WebKit hands us its WKDownload.
        return (opener == owner.id && downloadOnly && downloads.isEmpty) || saving.values.contains { $0.forOwner }
    }

    private func startDownload(_ download: WKDownload) {
        let duringAction = previewFor != nil && previewFor == downloadOwner?.operation
        let owner = downloadOnly || duringAction ? downloadOwner : nil
        owner?.popupDownloads += 1
        saving[download] = ("", nil, owner != nil)
        download.delegate = self
    }

    func downloadPath(_ suggestedFilename: String) -> URL {
        try? FileManager.default.createDirectory(at: downloadsDir, withIntermediateDirectories: true)
        let base = URL(fileURLWithPath: suggestedFilename).lastPathComponent
        var path = downloadsDir.appendingPathComponent(base.isEmpty ? "download" : base)
        var copy = 1
        while FileManager.default.fileExists(atPath: path.path) || engine.tabsIncludingDownloads.contains(where: { tab in tab.saving.values.contains { $0.path == path } }) {
            copy += 1
            let stem = (base as NSString).deletingPathExtension, ext = (base as NSString).pathExtension
            path = downloadsDir.appendingPathComponent("\(stem) \(copy)" + (ext.isEmpty ? "" : ".\(ext)"))
        }
        return path
    }

    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse, suggestedFilename: String,
                  completionHandler: @escaping (URL?) -> Void) {
        let path = downloadPath(suggestedFilename)
        if let url = response.url { saving[download]?.url = url.absoluteString }
        saving[download]?.path = path
        completionHandler(path)
    }

    func downloadDidFinish(_ download: WKDownload) {
        guard let path = saving[download]?.path else { return }
        let size = (try? FileManager.default.attributesOfItem(atPath: path.path)[.size] as? Int) ?? 0  // lint:allow silent-default the file can be moved or deleted before WebKit reports completion
        endDownload(download) { $0.completedDownload($1, path, size) }
    }

    func completedDownload(_ url: String, _ path: URL, _ size: Int) {
        downloads.append(["url": url, "path": path.path, "bytes": size, "state": "complete"])
        emitEvent(self, "download", ["state": "complete", "bytes": size])
    }

    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        // WebKit can fail before asking for a destination.
        endDownload(download) { $0.failedDownload($1, error.localizedDescription) }
    }

    private func endDownload(_ download: WKDownload, _ record: (Tab, String) -> Void) {
        guard let entry = saving.removeValue(forKey: download) else { return }
        record(self, entry.url)
        if entry.forOwner, let owner = downloadOwner {
            owner.popupDownloads -= 1
            owner.downloadSources[owner.downloads.count] = id
            record(owner, entry.url)
        }
        guard saving.isEmpty else { return }
        if engine.closedDownloads.remove(self) != nil || !downloadOnly { return }
        // The opener may reuse the window, even by writing into it without a navigation.
        let count = downloads.count
        DispatchQueue.main.asyncAfter(deadline: .now() + 1) { [weak self] in
            guard let self, self.canCloseDownload(after: count) else { return }
            self.web.evaluateJavaScript("document.body.childNodes.length === 0 && document.title === ''", in: nil, in: umbraWorld) { [weak self] result in
                guard case .success(let empty) = result, empty as? Bool == true, let self, self.canCloseDownload(after: count) else { return }
                self.engine.close(self)
            }
        }
    }

    private func canCloseDownload(after count: Int) -> Bool {
        downloadOnly && downloads.count == count && activeDownloads == 0 && !web.isLoading && loading.isEmpty
            && busy == 0 && !engine.runtime.hasWork(self)
    }

    func failedDownload(_ url: String, _ message: String) {
        downloads.append(["url": url, "state": "failed", "error": message])
        emitEvent(self, "download", ["state": "failed"])
    }

    // MARK: Pop-ups, dialogs and file choosers

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        guard engine.tabs.contains(where: { $0 === self }) else { return nil }
        if let error = engine.runtime.admissionError(newTab: true) {
            refusedPopups.append(error.message)  // the action that asked for it reports it (outcome)
            return nil
        }
        let popup = engine.open(name: nil, config: configuration, select: false)
        if let owner = engine.runtime.scratchOwner(self) { engine.runtime.trackScratch(popup, operation: owner.operation) }
        popup.opener = id
        popup.previewFor = operation
        // An untouched pop-up passes the original action on to its own pop-ups.
        let owner = operation == nil ? downloadOwner : self
        if handoff == nil, let owner, let action = operation ?? previewFor, owner.operation == action {
            popup.downloadOwner = owner
            popup.previewFor = action
            // window.open('') can receive a whole document via document.write without committing a page.
            if let scheme = navigationAction.request.url?.scheme, scheme != "about", scheme != "javascript" { popup.popupLoad = .opening }
        }
        popup.prints = prints
        for key in ["apiSession", "apiAgent", "apiTask"] { popup.extras[key] = extras[key] }
        if let owner = engine.runtime.lease(self) { engine.runtime.leases[popup.name] = owner }
        if handoff != nil {
            popup.handoffParent = id
            popup.handoff = {}
            engine.runtime.handoffStarted(popup, parent: handoffCoordinator)
            popup.reveal("Browser popup")
        }
        return popup.web
    }

    func webViewDidClose(_ webView: WKWebView) {
        engine.close(self)
    }

    func answer(_ type: String, _ message: String, default text: String? = nil) -> (accept: Bool, text: String?) {
        let reply = nextDialog ?? (true, text)
        nextDialog = nil
        dialogs.append(["type": type, "message": message, "accepted": reply.accept, "text": reply.text as Any? ?? NSNull()])
        emitEvent(self, "dialog", ["type": type])
        return reply
    }

    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        if let browser, !unseen { return browser.dialog("alert", message: message) { _, _ in completionHandler() } }
        _ = answer("alert", message)
        completionHandler()
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        if let browser, !unseen { return browser.dialog("confirm", message: message) { accept, _ in completionHandler(accept) } }
        completionHandler(answer("confirm", message).accept)
    }

    func webView(_ webView: WKWebView, runJavaScriptTextInputPanelWithPrompt prompt: String, defaultText: String?,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (String?) -> Void) {
        if let browser, !unseen { return browser.dialog("prompt", message: prompt, text: defaultText) { accept, text in completionHandler(accept ? text : nil) } }
        let reply = answer("prompt", prompt, default: defaultText ?? "")
        completionHandler(reply.accept ? reply.text ?? "" : nil)
    }

    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        if let browser, !unseen, uploads.isEmpty { return browser.chooseFiles(parameters, done: completionHandler) }
        let pending = uploads, reject = onUploadRejected
        uploads = []
        onUploadRejected = nil
        if !parameters.allowsMultipleSelection && pending.count > 1 {
            completionHandler(nil)
            reject?(pending.count)
            return
        }
        completionHandler(pending.isEmpty ? nil : pending)
    }

    // MARK: Scripts

    /// Runs `body` as an async function in `world`; the page world sees the page's own globals.
    func run(_ body: String, _ arguments: [String: Any] = [:], in world: WKContentWorld = .page,
             done: @escaping (Result<Any?, UmbraError>) -> Void) {
        let generation = operation
        web.callAsyncJavaScript(body, arguments: arguments, in: nil, in: world) { result in
            guard generation == self.operation else { return done(.failure(UmbraError(2, "request interrupted"))) }
            switch result {
            case .success(let value): done(.success(value))
            case .failure(let error): done(.failure(UmbraError(2, "script failed: \(exceptionText(error))")))
            }
        }
    }

    /// Events recheck a condition promptly; globals and time keep a 100 ms fallback. Errors and
    /// navigation retry in the current document until the original deadline.
    func wait(until condition: String, _ arguments: [String: Any] = [:], in world: WKContentWorld = .page,
              timeout: Double, done: @escaping (Result<Void, UmbraError>) -> Void) {
        let deadline = Date().addingTimeInterval(timeout), id = UUID().uuidString
        let generation = operation
        let race = Race()
        var retry: DispatchSourceTimer?
        func finish(_ result: Result<Void, UmbraError>) {
            guard race.win() else { return }
            retry?.setEventHandler {}; retry?.cancel(); retry = nil
            web.callAsyncJavaScript("globalThis.__umbraConditionWait?.cancel('\(id)')", arguments: [:], in: nil, in: world) { _ in }
            done(result)
        }
        func timedOut() { finish(.failure(UmbraError(2, "timed out after \(duration(timeout)) waiting for \(condition)"))) }
        func check() {
            guard !race.won else { return }
            guard generation == self.operation else { return finish(.failure(UmbraError(2, "request interrupted"))) }
            guard deadline > Date() else { return timedOut() }
            let body = conditionWaitScript + "\nreturn globalThis.__umbraConditionWait.slice('\(id)', async () => !!(\(condition)), \(max(0, deadline.timeIntervalSinceNow * 1000)));"
            run(body, arguments, in: world) { result in
                guard !race.won else { return }
                guard generation == self.operation else { return finish(.failure(UmbraError(2, "request interrupted"))) }
                if case .success(let raw) = result, let state = (raw as? [String: Any])?["state"] as? String {
                    if state == "matched" { return finish(.success(())) }
                    if state == "timeout" || Date() >= deadline { return timedOut() }
                    if state == "budget" { return finish(.failure(UmbraError(2, "at most 16 condition waits per document"))) }
                    if state == "slice" || state == "retry" { return check() }
                }
                guard deadline > Date() else { return timedOut() }
                let timer = DispatchSource.makeTimerSource(queue: .main)
                retry = timer
                timer.schedule(deadline: .now() + 0.1)
                timer.setEventHandler { timer.setEventHandler {}; timer.cancel(); retry = nil; check() }
                timer.resume()
            }
        }
        if let generation { engine.runtime.onFinish(generation) { finish(.failure(UmbraError(2, "request interrupted"))) } }
        check()
    }

    // MARK: Handoff

    /// Shows the tab as an ordinary window so a person can finish a step Umbra can't: 2FA, a
    /// CAPTCHA, a consent screen. Closing the window hands control back.
    func reveal(_ message: String) {
        // A window the person can use, still no Dock icon (unless the sign-in window has one up).
        if SignInWindow.shown == nil && !unseen { NSApp.setActivationPolicy(.accessory) }
        installMenus()
        // Before the window gets a title bar: AppKit then fits it to the screen's height, and on a
        // short screen (1024×768) the tab came back from the handoff that short.
        let size0 = web.frame.size
        hiddenSize = size0
        window.styleMask = [.titled, .closable, .miniaturizable, .resizable]
        window.title = "Umbra · \(message)"
        window.collectionBehavior = unseen ? [.canJoinAllSpaces] : []  // unseen, it is up on whatever Space the person is on
        window.ignoresMouseEvents = unseen
        window.alphaValue = unseen ? 0 : 1
        let browser = BrowserView(web, headless: true)
        self.browser = browser
        browser.present(in: window)
        let screen = fault("short-screen") ? NSRect(x: 0, y: 0, width: 1024, height: 743)  // a 1024×768 display
            : NSScreen.main?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1440, height: 900)
        let content = window.frameRect(forContentRect: NSRect(origin: .zero, size: size0))
        let size = NSSize(width: min(content.width, screen.width), height: min(content.height, screen.height))
        window.setFrame(NSRect(x: screen.midX - size.width / 2, y: screen.midY - size.height / 2,
                               width: size.width, height: size.height), display: true)
        if unseen { return window.orderFrontRegardless() }
        NSApp.activate(ignoringOtherApps: true)
        window.makeKeyAndOrderFront(nil)
        window.makeFirstResponder(web)
    }

    func endHandoff() {
        for popup in engine.tabs where popup.handoffParent == id {
            popup.handoffParent = nil
            if popup.handoff != nil { popup.endHandoff() }
        }
        browser?.finish()
        browser = nil
        window.contentView = web
        conceal()
        if let hiddenSize { window.setContentSize(hiddenSize) }
        hiddenSize = nil
        let finished = handoff
        handoff = nil
        handoffCoordinator = nil
        if !unseen {
            if let next = engine.tabs.first(where: { $0.handoff != nil }) {
                next.window.makeKeyAndOrderFront(nil)
                next.window.makeFirstResponder(next.web)
            } else if let sign = SignInWindow.shown { sign.present() }
            else { NSApp.deactivate() }
        }
        if !engine.tabs.contains(where: { $0.handoff != nil }) && SignInWindow.shown == nil { NSApp.setActivationPolicy(.prohibited) }
        finished?()
    }

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        if handoff != nil { endHandoff() }
        return false  // the tab lives on, hidden again
    }
}

extension Tab {
    /// Claims the tab for a running command, so it never rests, closes for being idle or goes to
    /// another request; with an operation, the tab is that request's until the hold is released.
    func hold(_ operation: String?) -> Hold {
        busy += 1
        if let operation {
            previewFor = nil
            self.operation = operation
        }
        return Hold(self, operation)
    }
}

/// What a tab and its pop-ups may print: one PDF at a time, and one per agent action.
final class Prints {
    var allowed = true
    var denied = false                               // for a one-shot read's own tab
    weak var owner: Tab?                             // the tab whose action allowed the print
    var pending = false                              // WebKit has not reported the last one's end, even if its time ran out
    var waiting: [() -> Void] = []                   // commands held until the running print ends
    private(set) var turn: UUID?                     // the running print; one that timed out can't end the next
    private(set) var finish: ((String?) -> Void)?
    var running: Bool { turn != nil }

    func allow(_ tab: Tab) { allowed = true; owner = tab }

    /// True once, for the first to end this print: WebKit or its time.
    func claim(_ ending: UUID) -> Bool {
        guard turn == ending, finish != nil else { return false }
        finish = nil
        return true
    }

    func begin(_ next: UUID, _ end: @escaping (String?) -> Void) { allowed = false; turn = next; finish = end }

    func end() {
        turn = nil
        let held = waiting
        waiting = []
        held.forEach { $0() }
    }
}

/// A tab's claim, released once however many times `release` is called.
final class Hold {
    private weak var tab: Tab?
    private let operation: String?
    private var held = true

    fileprivate init(_ tab: Tab, _ operation: String?) { self.tab = tab; self.operation = operation }

    func release() {
        guard held else { return }
        held = false
        guard let tab else { return }
        invariant(tab.busy > 0, "tab \(tab.name) released more holds than it took")
        tab.busy = max(0, tab.busy - 1)
        if let operation, tab.operation == operation { tab.operation = nil }
        tab.lastUsed = Date()
    }
}

final class Engine {
    lazy var runtime = Runtime(self)
    var afterRenewal: (URL, @escaping () -> Void) -> Void = { _, visit in visit() }
    var tabs: [Tab] = []
    // WKDownload's delegate is weak. Keep closed tabs until their last transfer ends.
    fileprivate var closedDownloads: Set<Tab> = []
    var tabsIncludingDownloads: [Tab] { tabs + closedDownloads }
    var current: Tab?
    var size = NSSize(width: 1280, height: 900)
    private var counter = 0
    private var closedIdle: Set<String> = []  // so a command naming one hears why it is gone

    /// One windowless web view with its web process already running, so a new tab skips the launch.
    private var spare: Tab?

    func warm() {
        guard spare == nil, runtime.pressure != "critical" else { return }
        let tab = Tab(name: "", configuration: configuration(), engine: self, nonvisual: true)
        tab.web.loadHTMLString("", baseURL: nil)
        spare = tab
    }

    func dropSpare() {
        spare?.web.stopLoading()
        spare = nil
    }

    @discardableResult
    func open(name: String?, config: WKWebViewConfiguration? = nil, select: Bool = true, nonvisual: Bool = false) -> Tab {
        var named: String
        repeat {
            counter += 1
            named = name ?? (tabs.isEmpty ? "main" : "tab-\(counter)")
        } while name == nil && tabs.contains(where: { $0.name == named })
        let tab: Tab
        if config == nil, let spare, !spare.web.isLoading {  // a spare still loading its empty page could finish over the first real load
            self.spare = nil
            tab = spare
            tab.name = named
            for sync in spareSyncs { sync(tab) }
            if !nonvisual { tab.nonvisual = false; tab.conceal() }
        } else {
            tab = Tab(name: named, configuration: config ?? configuration(), engine: self, nonvisual: nonvisual)
        }
        if config == nil {
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { [weak self] in self?.warm() }
        }
        tabs.append(tab)
        closedIdle.remove(tab.name)
        if select || current == nil { current = tab }
        return tab
    }

    /// What becomes of a tab no command has used for a while. After a third of `limit` it is hidden,
    /// so its timers slow down and its animations pause as in a background tab in Safari (the next
    /// command shows it again). After `limit` it closes, as the daemon itself exits when unused: a
    /// tab an agent left behind doesn't keep a web process going for days.
    func rest(after limit: Double) {
        for tab in tabs where tab.busy == 0 && tab.handoff == nil && tab.activeDownloads == 0 && !tab.dirty && runtime.lease(tab) == nil && !runtime.hasWork(tab) {
            let idle = Date().timeIntervalSince(tab.lastUsed)
            if idle > limit, tab.loading.isEmpty {
                let wasCurrent = current === tab
                close(tab)
                if wasCurrent { current = nil }  // never some other agent's tab
                closedIdle.insert(tab.name)
            } else if idle > limit / 3, tab.rendered {
                tab.restWindow()
            }
        }
    }

    /// Only abandoned clean tabs may be reclaimed; active work and state belonging to an agent survive.
    @discardableResult
    func reclaim(critical: Bool, pressured: Bool = true) -> Int {
        guard pressured else { return 0 }
        if critical { dropSpare() }
        var reclaimed = 0
        for tab in tabs where tab.busy == 0 && tab.handoff == nil && tab.activeDownloads == 0 && !tab.dirty && tab.loading.isEmpty && runtime.lease(tab) == nil && !runtime.hasWork(tab) {
            guard Date().timeIntervalSince(tab.lastUsed) > (critical ? 5 : 30) else { continue }
            if critical {
                let wasCurrent = current === tab
                close(tab)
                if wasCurrent { current = nil }
                closedIdle.insert(tab.name)
                reclaimed += 1
            } else { tab.restWindow() }
        }
        return reclaimed
    }

    /// Tabs on a site kept signed in look attended, resting or not: some sites sign you out after
    /// minutes with no input in an open page (Air Canada after 15), and an agent's tab has none.
    func attend(_ kept: [Site]) {
        for tab in tabs where tab.busy == 0 && tab.handoff == nil {
            guard let host = tab.web.url?.host, kept.contains(where: { host == $0.domain || host.hasSuffix("." + $0.domain) }) else { continue }
            if tab.nonvisual && !tab.windowCreated {
                tab.wake(render: true) { [weak tab] in
                    guard let tab, self.tabs.contains(where: { $0 === tab }), tab.busy == 0, tab.handoff == nil else { return }
                    tab.nudge()
                }
            } else { tab.nudge() }
        }
    }

    func close(_ tab: Tab) {
        guard let index = tabs.firstIndex(where: { $0 === tab }) else { return }
        // Closing a subscription or finishing a load can start queued work synchronously.
        // Retire this exact tab and its lease before any of those callbacks run.
        tabs.remove(at: index)
        if !tab.saving.isEmpty { closedDownloads.insert(tab) }
        runtime.scratchOwner(tab)?.scratchTabs.removeAll { $0 === tab }
        runtime.leases.removeValue(forKey: tab.name)
        if current === tab {
            // A script may close the current page while its own scratch tab is still open.
            current = tabs.last { runtime.scratchOwner($0) == nil }
        }
        closeEvents(tab)
        if tab.handoff != nil { tab.endHandoff() }
        FormState.shared.tabs.removeObject(forKey: tab.web)
        tab.operation = nil
        tab.uploads = []
        tab.onUploadRejected = nil
        tab.web.stopLoading()
        tab.finishLoading(.failure(UmbraError(4, "the tab closed")))
        tab.detachWindow()
        let closed = tab.onClose
        tab.onClose = nil
        closed?()
    }

    /// Why a named tab isn't there: it rested closed, or never was.
    func missingTab(_ name: String) -> UmbraError {
        if closedIdle.contains(name) {
            return UmbraError(64, "tab \(name) closed after \(duration(idleLimit)) unused; `umbra --tab \(name) open <url>` opens it again")
        }
        return UmbraError(64, "no tab named \(name); see `umbra tabs`")
    }

    /// The tab a command acts on: --tab by name, else the current one, created on demand when
    /// `create` is set.
    func tab(_ args: Args, create: Bool = false) -> Result<Tab, UmbraError> {
        if let name = args.string("tab") {
            if let tab = tabs.first(where: { $0.name == name }) { return .success(tab) }
            if create { return .success(open(name: name, nonvisual: args.bool("nonvisual"))) }
            return .failure(missingTab(name))
        }
        if let current { return .success(current) }
        return create ? .success(open(name: nil, nonvisual: args.bool("nonvisual"))) : .failure(UmbraError(64, "no open tab; start with `umbra open <url>`"))
    }
}
