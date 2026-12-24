// Goober Swarm.app for Apple silicon Macs (#274): one window that sets up the VM the first time, starts it, shows the web
// app, and stops the VM when it closes. All VM work is done by vm.sh, the same script Linux uses; this file only runs it.
import AppKit
import UserNotifications
import WebKit

let resources = Bundle.main.resourceURL!
let payload = resources.appendingPathComponent("goober-swarm")
let tools = resources.appendingPathComponent("tools")
let dataFolder = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".local/share/goober-swarm")
let appURL = URL(string: "http://127.0.0.1:5700/")!
let environment = ProcessInfo.processInfo.environment
let unattended = environment["GOOBER_UNATTENDED"] == "1"   // CI: set up without a click, quit without a question

// MARK: running vm.sh

final class Script {
    let process = Process()
    private var pending = Data()

    /// Runs `vm.sh <arguments>`. Both callbacks come on the main thread, and `done` after the last line.
    init(_ arguments: [String], line: @escaping (String) -> Void, done: @escaping (Bool) -> Void) {
        process.executableURL = URL(fileURLWithPath: "/bin/bash")
        process.arguments = [dataFolder.appendingPathComponent("vm.sh").path] + arguments
        process.currentDirectoryURL = dataFolder
        var env = environment
        env["PATH"] = "/usr/bin:/bin:/usr/sbin:/sbin"
        env["GOOBER_APP"] = "1"
        env["GOOBER_YES"] = "1"
        process.environment = env
        process.standardInput = FileHandle.nullDevice
        let pipe = Pipe()
        process.standardOutput = pipe
        process.standardError = pipe
        do { try process.run() } catch {
            DispatchQueue.main.async { line("\(error.localizedDescription)"); done(false) }
            return
        }
        DispatchQueue.global().async { [self] in
            while case let chunk = pipe.fileHandleForReading.availableData, !chunk.isEmpty {
                pending.append(chunk)
                while let end = pending.firstIndex(where: { $0 == 10 || $0 == 13 }) {
                    let text = String(decoding: pending[pending.startIndex..<end], as: UTF8.self)
                    pending.removeSubrange(pending.startIndex...end)
                    if !text.trimmingCharacters(in: .whitespaces).isEmpty { DispatchQueue.main.async { line(text) } }
                }
            }
            process.waitUntilExit()
            let ok = process.terminationStatus == 0
            DispatchQueue.main.async { done(ok) }
        }
    }

    /// Stops a build. Packer gets an interrupt, so it stops its own VM and removes the half-made image.
    func cancel() {
        let family = Script.descendants(of: process.processIdentifier)
        for pid in family where Script.name(of: pid).hasSuffix("packer") { kill(pid, SIGINT) }
        for _ in 0..<100 where process.isRunning { usleep(200_000) }
        for pid in Script.descendants(of: process.processIdentifier) { kill(pid, SIGKILL) }
        if process.isRunning { process.terminate() }
    }

    static func output(_ program: String, _ arguments: [String]) -> String {
        let process = Process(), pipe = Pipe()
        process.executableURL = URL(fileURLWithPath: program)
        process.arguments = arguments
        process.standardOutput = pipe
        process.standardError = FileHandle.nullDevice
        guard (try? process.run()) != nil else { return "" }
        let data = pipe.fileHandleForReading.readDataToEndOfFile()
        process.waitUntilExit()
        return String(decoding: data, as: UTF8.self)
    }
    private static func name(of pid: pid_t) -> String {
        output("/bin/ps", ["-o", "comm=", "-p", "\(pid)"]).trimmingCharacters(in: .whitespacesAndNewlines)
    }
    private static func descendants(of pid: pid_t) -> [pid_t] {
        let children = output("/usr/bin/pgrep", ["-P", "\(pid)"]).split(separator: "\n").compactMap { pid_t($0) }
        return children + children.flatMap(descendants)
    }
}

// MARK: build progress

/// Turns vm.sh's output into a percentage and a sentence. The steps are the "[STEP n/m]" lines of the provision scripts.
struct BuildProgress {
    var percent = 1
    var step = "Getting ready"
    private var base = 6, span = 38      // the part of the bar the current layer fills

    mutating func read(_ line: String) {
        if line.contains("Downloading Packer") { step = "Downloading the build tool" }
        else if line.contains("Building the OS layer") { advance(3, "Downloading Ubuntu"); (base, span) = (8, 36) }
        else if line.contains("Building the base image") { advance(45, "Preparing the agents"); (base, span) = (47, 45) }
        else if line.contains("Starting VM") { advance(base - 1, step == "Downloading Ubuntu" ? "Starting Ubuntu" : step) }
        else if line.contains("Converting hard drive") { advance(base + span, "Compressing the disk") }
        else if line.contains("Base image ready") { advance(98, "Almost done") }
        else if let match = line.firstMatch(of: #/==> \[STEP (\d+)/(\d+)\] ([^'"]+)/#), let n = Int(match.1), let m = Int(match.2) {
            advance(base + span * (n - 1) / max(m, 1), String(match.3))
        }
    }
    private mutating func advance(_ to: Int, _ text: String) { percent = max(percent, min(to, 99)); step = text }
}

// MARK: the app

final class App: NSObject, NSApplicationDelegate, NSWindowDelegate, WKNavigationDelegate, WKUIDelegate, WKDownloadDelegate,
                 WKScriptMessageHandler, WKScriptMessageHandlerWithReply, UNUserNotificationCenterDelegate {
    enum Phase { case checking, welcome, building, starting, running, stopping, failed }
    var phase = Phase.checking
    var window: NSWindow!
    var web: WKWebView!
    var popups: [NSWindow] = []
    var screen: [String: Any] = ["title": "Goober Swarm", "progress": -1]
    var setupLoaded = false
    var script: Script?
    var log: [String] = []
    var progress = BuildProgress()
    var began = Date()
    var timer: Timer?
    var awake: NSObjectProtocol?

    // MARK: start

    func applicationDidFinishLaunching(_ notification: Notification) {
        makeMenu()
        let config = WKWebViewConfiguration()
        config.userContentController.add(self, name: "setup")
        config.userContentController.addScriptMessageHandler(self, contentWorld: .page, name: "native")
        config.userContentController.addUserScript(WKUserScript(source: bridge, injectionTime: .atDocumentStart, forMainFrameOnly: true))
        web = makeWebView(config)
        window = makeWindow(web, size: NSSize(width: 1400, height: 900))
        window.setFrameAutosaveName("main")
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        UNUserNotificationCenter.current().delegate = self
        web.loadFileURL(resources.appendingPathComponent("setup.html"), allowingReadAccessTo: resources)

        do { try installPayload() } catch {
            return fail("Goober Swarm could not copy its files", error.localizedDescription)
        }
        guard hasVirtualization() else {
            return fail("This Mac can't run the swarm", "It does not offer hardware virtualization (kern.hv_support is not 1).", retry: false)
        }
        if hasImage { start() } else if unattended { build() } else { welcome() }
    }

    var hasImage: Bool { FileManager.default.fileExists(atPath: dataFolder.appendingPathComponent("images/base/base-ai.qcow2").path) }

    func hasVirtualization() -> Bool {
        if environment["GOOBER_ACCEL"] == "tcg" { return true }
        var value: Int32 = 0, size = MemoryLayout<Int32>.size
        return sysctlbyname("kern.hv_support", &value, &size, nil, 0) == 0 && value == 1
    }

    /// Copies the scripts to a writable folder, where the VM's disks live too. Never touches images/.
    func installPayload() throws {
        let files = FileManager.default
        try files.createDirectory(at: dataFolder, withIntermediateDirectories: true)
        try tools.path.write(to: dataFolder.appendingPathComponent(".app-tools"), atomically: true, encoding: .utf8)
        let version = try String(contentsOf: payload.appendingPathComponent("VERSION"), encoding: .utf8)
        let stamp = dataFolder.appendingPathComponent(".version")
        if (try? String(contentsOf: stamp, encoding: .utf8)) == version { return }
        let copy = Process()
        copy.executableURL = URL(fileURLWithPath: "/bin/cp")
        copy.arguments = ["-R", payload.path + "/.", dataFolder.path]
        try copy.run()
        copy.waitUntilExit()
        guard copy.terminationStatus == 0 else { throw CocoaError(.fileWriteUnknown) }
        try version.write(to: stamp, atomically: true, encoding: .utf8)
    }

    // MARK: screens

    func show(_ next: Phase, _ content: [String: Any]) {
        phase = next
        screen = content
        if web.url?.isFileURL != true {     // coming back from the web app
            setupLoaded = false
            web.loadFileURL(resources.appendingPathComponent("setup.html"), allowingReadAccessTo: resources)
        }
        draw()
    }

    func draw() {
        guard setupLoaded, let json = try? JSONSerialization.data(withJSONObject: screen) else { return }
        web.evaluateJavaScript("show(\(String(decoding: json, as: UTF8.self)))")
    }

    func welcome() {
        let values = try? dataFolder.resourceValues(forKeys: [.volumeAvailableCapacityForImportantUsageKey])
        let free = Int((values?.volumeAvailableCapacityForImportantUsage ?? 0) / 1_000_000_000)
        let memory = Int(ProcessInfo.processInfo.physicalMemory / 1_073_741_824)
        show(.welcome, [
            "title": "Welcome to Goober Swarm",
            "text": "The swarm works inside its own virtual computer on this Mac, so it can't touch your files. Let's build it. You only do this once.",
            "facts": [
                ["name": "Time", "value": "20 to 60 minutes"],
                ["name": "Disk space", "value": "about 25 GB (you have \(free) GB)", "bad": free < 25],
                ["name": "Memory", "value": "the swarm uses 8 GB (you have \(memory) GB)", "bad": memory < 16],
                ["name": "Power", "value": "stay plugged in, with the lid open"],
            ],
            "buttons": [["action": "build", "label": "Set up"]],
        ])
    }

    func fail(_ title: String, _ text: String, retry: Bool = true) {
        endWork()
        var content: [String: Any] = ["title": title, "text": text, "failed": true, "log": log.suffix(200).joined(separator: "\n")]
        content["buttons"] = (retry ? [["action": "retry", "label": "Try again"]] : [])
            + [["action": "folder", "label": "Show the logs"], ["action": "help", "label": "Get help"]]
        show(.failed, content)
        if unattended { print("FAILED: \(title): \(text)"); fflush(stdout) }
    }

    // MARK: build, start, stop

    func build(rebuild: Bool = false) {
        log = []
        progress = BuildProgress()
        began = Date()
        awake = ProcessInfo.processInfo.beginActivity(options: [.userInitiated, .idleSystemSleepDisabled], reason: "Building the swarm's VM")
        drawBuild()
        timer = Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] _ in self?.drawBuild() }
        run(["deps"]) { [self] ok in
            guard ok else { return fail("The build tools could not be downloaded", "Check the internet connection, then try again.") }
            run([rebuild ? "rebuild" : "build"]) { [self] ok in
                endWork()
                guard ok, hasImage else { return fail("The build did not finish", "The last messages are below. Trying again starts a fresh build.") }
                start()
            }
        }
    }

    func drawBuild() {
        let minutes = Int(Date().timeIntervalSince(began) / 60)
        show(.building, [
            "title": "Building the swarm's computer", "text": "You can use your Mac for other things. Keep it plugged in, with the lid open.",
            "progress": progress.percent, "step": progress.step, "time": minutes < 1 ? "just started" : "\(minutes) min",
            "log": log.suffix(200).joined(separator: "\n"),
        ])
    }

    func run(_ arguments: [String], done: @escaping (Bool) -> Void) {
        script = Script(arguments, line: { [self] line in
            log.append(line)
            if log.count > 2000 { log.removeFirst(1000) }
            progress.read(line)
            if unattended { print(line); fflush(stdout) }
        }, done: { [self] ok in
            script = nil
            if phase != .stopping { done(ok) }
        })
    }

    func endWork() {
        timer?.invalidate()
        timer = nil
        awake.map(ProcessInfo.processInfo.endActivity)
        awake = nil
    }

    func start() {
        log = []
        show(.starting, ["title": "Waking the swarm", "text": "This takes about a minute.", "progress": -1])
        run(["status"]) { [self] running in
            if running { return waitForPage(Date()) }
            run(["up"]) { [self] ok in
                ok ? waitForPage(Date()) : fail("The swarm's computer did not start", "The last messages are below.")
            }
        }
    }

    /// Asks for the page itself, not /api/...: the API answers 401 until someone signs in.
    func waitForPage(_ since: Date) {
        var request = URLRequest(url: appURL, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 5)
        request.httpMethod = "GET"
        URLSession.shared.dataTask(with: request) { _, response, _ in
            DispatchQueue.main.async { [self] in
                guard phase == .starting else { return }
                if (response as? HTTPURLResponse)?.statusCode == 200 {
                    phase = .running
                    web.load(URLRequest(url: appURL))
                } else if Date().timeIntervalSince(since) > (environment["GOOBER_ACCEL"] == "tcg" ? 1500 : 240) {
                    log += (try? String(contentsOf: dataFolder.appendingPathComponent("images/vm.log"), encoding: .utf8))?.components(separatedBy: "\n") ?? []
                    fail("The swarm does not answer", "Its computer started, but the app did not appear at \(appURL.absoluteString). Is something else using port 5700?")
                } else {
                    DispatchQueue.main.asyncAfter(deadline: .now() + 1) { self.waitForPage(since) }
                }
            }
        }.resume()
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        switch phase {
        case .stopping: return .terminateLater
        case .building:
            if !unattended, !confirm("Stop building?", "The swarm's computer isn't finished. Next time it starts building again.", "Stop and quit") { return .terminateCancel }
            phase = .stopping
            endWork()
            let running = script
            DispatchQueue.global().async { running?.cancel(); DispatchQueue.main.async { NSApp.reply(toApplicationShouldTerminate: true) } }
            return .terminateLater
        case .starting, .running:
            if !unattended {
                let choice = askHowToQuit()
                if choice == .alertThirdButtonReturn { return .terminateCancel }
                if choice == .alertSecondButtonReturn { return .terminateNow }
            }
            show(.stopping, ["title": "Stopping the swarm", "text": "Your logins and work are kept.", "progress": -1])
            let starting = script      // a VM that is just being started must be up before it can be stopped
            DispatchQueue.global().async {
                starting?.process.waitUntilExit()
                DispatchQueue.main.async { [self] in
                    script = Script(["down"], line: { if unattended { print($0); fflush(stdout) } },
                                    done: { _ in NSApp.reply(toApplicationShouldTerminate: true) })
                }
            }
            return .terminateLater
        default: return .terminateNow
        }
    }

    func askHowToQuit() -> NSApplication.ModalResponse {
        let saved = UserDefaults.standard.integer(forKey: "quitChoice")
        if saved != 0 { return NSApplication.ModalResponse(saved) }
        let alert = NSAlert()
        alert.messageText = "Stop the swarm?"
        alert.informativeText = "Your logins and work are kept either way. In the background, the swarm keeps working and using 8 GB of memory."
        ["Stop and Quit", "Keep Working in the Background", "Cancel"].forEach { alert.addButton(withTitle: $0) }
        alert.showsSuppressionButton = true
        let choice = alert.runModal()
        if alert.suppressionButton?.state == .on, choice != .alertThirdButtonReturn { UserDefaults.standard.set(choice.rawValue, forKey: "quitChoice") }
        return choice
    }

    func confirm(_ title: String, _ text: String, _ button: String) -> Bool {
        let alert = NSAlert()
        alert.messageText = title
        alert.informativeText = text
        alert.addButton(withTitle: button)
        alert.addButton(withTitle: "Cancel")
        return alert.runModal() == .alertFirstButtonReturn
    }

    // MARK: window and menu

    func makeWindow(_ view: NSView, size: NSSize) -> NSWindow {
        let window = NSWindow(contentRect: NSRect(origin: .zero, size: size), styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        window.title = "Goober Swarm"
        window.contentView = view
        window.contentMinSize = NSSize(width: 480, height: 560)
        window.backgroundColor = NSColor(red: 0.05, green: 0.07, blue: 0.09, alpha: 1)
        window.appearance = NSAppearance(named: .darkAqua)
        window.isReleasedWhenClosed = false
        window.delegate = self
        window.center()
        return window
    }

    func makeWebView(_ config: WKWebViewConfiguration) -> WKWebView {
        let view = WKWebView(frame: .zero, configuration: config)
        view.navigationDelegate = self
        view.uiDelegate = self
        view.allowsMagnification = true
        view.underPageBackgroundColor = NSColor(red: 0.05, green: 0.07, blue: 0.09, alpha: 1)
        return view
    }

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        if sender === window { NSApp.terminate(nil); return false }
        popups.removeAll { $0 === sender }
        return true
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows: Bool) -> Bool { window.makeKeyAndOrderFront(nil); return true }
    func applicationSupportsSecureRestorableState(_ app: NSApplication) -> Bool { true }

    func makeMenu() {
        func item(_ title: String, _ action: Selector?, _ key: String = "", _ target: AnyObject? = nil, option: Bool = false) -> NSMenuItem {
            let item = NSMenuItem(title: title, action: action, keyEquivalent: key)
            if option { item.keyEquivalentModifierMask = [.command, .option] }
            item.target = target
            return item
        }
        let menus: [(String, [NSMenuItem])] = [
            ("Goober Swarm", [
                item("About Goober Swarm", #selector(NSApplication.orderFrontStandardAboutPanel(_:))), .separator(),
                item("Rebuild the Swarm's Computer…", #selector(rebuild), "", self), item("Show Logs in Finder", #selector(showFolder), "", self), .separator(),
                item("Hide Goober Swarm", #selector(NSApplication.hide(_:)), "h"), item("Hide Others", #selector(NSApplication.hideOtherApplications(_:)), "h", option: true), .separator(),
                item("Ask Again How to Quit", #selector(forgetQuitChoice), "", self), item("Quit Goober Swarm", #selector(NSApplication.terminate(_:)), "q")]),
            ("Edit", [   // without this menu, copy and paste keys do nothing in the web app
                item("Undo", Selector(("undo:")), "z"), item("Redo", Selector(("redo:")), "Z"), .separator(),
                item("Cut", #selector(NSText.cut(_:)), "x"), item("Copy", #selector(NSText.copy(_:)), "c"),
                item("Paste", #selector(NSText.paste(_:)), "v"), item("Select All", #selector(NSText.selectAll(_:)), "a")]),
            ("View", [
                item("Reload", #selector(reload), "r", self), .separator(),
                item("Actual Size", #selector(zoomReset), "0", self), item("Zoom In", #selector(zoomIn), "+", self), item("Zoom Out", #selector(zoomOut), "-", self), .separator(),
                item("Open in Browser", #selector(openInBrowser), "", self)]),
            ("Window", [item("Minimize", #selector(NSWindow.performMiniaturize(_:)), "m"), item("Close", #selector(NSWindow.performClose(_:)), "w")]),
            ("Help", [item("Goober Swarm Docs", #selector(help), "?", self)]),
        ]
        let bar = NSMenu()
        for (title, items) in menus {
            let menu = NSMenu(title: title), holder = NSMenuItem()
            items.forEach(menu.addItem)
            holder.submenu = menu
            bar.addItem(holder)
        }
        NSApp.mainMenu = bar
    }

    @objc func reload() { if phase == .running { web.reload() } }
    @objc func zoomReset() { web.pageZoom = 1 }
    @objc func zoomIn() { web.pageZoom = min(web.pageZoom + 0.1, 2) }
    @objc func zoomOut() { web.pageZoom = max(web.pageZoom - 0.1, 0.5) }
    @objc func openInBrowser() { if phase == .running { NSWorkspace.shared.open(appURL) } }
    @objc func help() { NSWorkspace.shared.open(URL(string: "https://supernihil.party/sites/goober/docs/install.html#macos")!) }
    @objc func showFolder() { NSWorkspace.shared.open(dataFolder.appendingPathComponent("images")) }
    @objc func forgetQuitChoice() { UserDefaults.standard.removeObject(forKey: "quitChoice") }
    @objc func rebuild() {
        guard phase == .running || phase == .failed, hasImage else { return }
        if confirm("Rebuild the swarm's computer?", "This installs the newest agents and takes 20 to 60 minutes. Running tasks stop. Your logins, settings and work are kept.", "Rebuild") {
            build(rebuild: true)
        }
    }

    // MARK: messages from pages

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.name == "setup", message.frameInfo.isMainFrame, message.frameInfo.request.url?.isFileURL == true else { return }
        switch message.body as? String {
        case "ready": setupLoaded = true; draw()
        case "build" where phase == .welcome: build()
        case "retry" where phase == .failed: hasImage ? start() : build()
        case "folder": showFolder()
        case "help": help()
        default: break
        }
    }

    /// What a web view lacks compared with a browser: notifications, and writing to the clipboard over plain http.
    /// Only for the web app's own page, not for pages the Goobers made (/view/...), which share its address.
    let bridge = """
    (() => {
      if (location.origin !== 'http://127.0.0.1:5700' || location.pathname !== '/') return;
      const call = (action, data) => webkit.messageHandlers.native.postMessage({action, ...data});
      const shown = new Map(); let next = 1, permission = 'default';
      window.Notification = class {
        constructor(title, options = {}) {
          this.id = String(next++); shown.set(this.id, this);
          call('notify', {id: this.id, title: String(title), body: String(options.body || '')});
        }
        close() { call('unnotify', {id: this.id}); }
        static get permission() { return permission; }
        static async requestPermission() { return permission = await call('askNotify'); }
      };
      window.__notificationClicked = id => shown.get(id)?.onclick?.(new Event('click'));
      call('canNotify').then(p => permission = p);
      const clipboard = {writeText: text => call('copy', {text: String(text)}).then(() => undefined)};
      if (navigator.clipboard) navigator.clipboard.writeText = clipboard.writeText;
      else Object.defineProperty(navigator, 'clipboard', {value: clipboard});
    })();
    """

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage, replyHandler: @escaping (Any?, String?) -> Void) {
        let origin = message.frameInfo.securityOrigin
        guard message.webView === web, message.frameInfo.isMainFrame, origin.host == "127.0.0.1", origin.port == 5700,
              message.frameInfo.request.url?.path == "/", let body = message.body as? [String: Any] else { return replyHandler(nil, "not allowed") }
        let center = UNUserNotificationCenter.current()
        switch body["action"] as? String {
        case "copy":
            NSPasteboard.general.clearContents()
            NSPasteboard.general.setString(body["text"] as? String ?? "", forType: .string)
            replyHandler("ok", nil)
        case "canNotify":
            center.getNotificationSettings { settings in
                let answer = settings.authorizationStatus == .authorized ? "granted" : settings.authorizationStatus == .denied ? "denied" : "default"
                DispatchQueue.main.async { replyHandler(answer, nil) }
            }
        case "askNotify":
            center.requestAuthorization(options: [.alert, .sound]) { ok, _ in DispatchQueue.main.async { replyHandler(ok ? "granted" : "denied", nil) } }
        case "notify":
            let content = UNMutableNotificationContent()
            content.title = body["title"] as? String ?? ""
            content.body = body["body"] as? String ?? ""
            center.add(UNNotificationRequest(identifier: body["id"] as? String ?? UUID().uuidString, content: content, trigger: nil))
            replyHandler("ok", nil)
        case "unnotify":
            center.removeDeliveredNotifications(withIdentifiers: [body["id"] as? String ?? ""])
            replyHandler("ok", nil)
        default: replyHandler(nil, "unknown action")
        }
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse, withCompletionHandler done: @escaping () -> Void) {
        let id = response.notification.request.identifier
        DispatchQueue.main.async { [self] in
            window.makeKeyAndOrderFront(nil)
            NSApp.activate(ignoringOtherApps: true)
            if phase == .running, id.allSatisfy(\.isNumber) { web.evaluateJavaScript("window.__notificationClicked?.('\(id)')") }
            done()
        }
    }

    // MARK: the web view as a browser

    func isOurs(_ url: URL?) -> Bool { url?.host == "127.0.0.1" && url?.port == 5700 }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        let url = action.request.url
        if action.shouldPerformDownload { return decisionHandler(.download) }
        if action.targetFrame?.isMainFrame == true, let url, !isOurs(url), !url.isFileURL, url.scheme != "about" {
            openOutside(url)               // sign-in pages and docs open in the person's own browser
            return decisionHandler(.cancel)
        }
        decisionHandler(.allow)
    }

    func openOutside(_ url: URL) { if ["http", "https", "mailto"].contains(url.scheme ?? "") { NSWorkspace.shared.open(url) } }

    func webView(_ webView: WKWebView, createWebViewWith config: WKWebViewConfiguration, for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        guard let url = action.request.url, isOurs(url) else { action.request.url.map(openOutside); return nil }
        let view = makeWebView(config), popup = makeWindow(view, size: NSSize(width: 1100, height: 760))
        popups.append(popup)
        popup.makeKeyAndOrderFront(nil)
        return view
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        if webView === web, isOurs(web.url), unattended { print("PAGE: \(web.title ?? "")"); fflush(stdout) }
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        let code = (error as NSError).code
        if webView === web, phase == .running, code != NSURLErrorCancelled, code != 102 {   // 102: we opened it elsewhere
            fail("The swarm stopped answering", error.localizedDescription)
        }
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) { webView.reload() }

    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let alert = NSAlert()
        alert.messageText = message
        alert.runModal()
        completionHandler()
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        completionHandler(confirm(message, "", "OK"))
    }

    func webView(_ webView: WKWebView, runJavaScriptTextInputPanelWithPrompt prompt: String, defaultText: String?, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (String?) -> Void) {
        let alert = NSAlert(), field = NSTextField(frame: NSRect(x: 0, y: 0, width: 300, height: 24))
        field.stringValue = defaultText ?? ""
        alert.messageText = prompt
        alert.accessoryView = field
        alert.addButton(withTitle: "OK")
        alert.addButton(withTitle: "Cancel")
        alert.window.initialFirstResponder = field
        completionHandler(alert.runModal() == .alertFirstButtonReturn ? field.stringValue : nil)
    }

    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.canChooseDirectories = parameters.allowsDirectories
        completionHandler(panel.runModal() == .OK ? panel.urls : nil)
    }

    func webView(_ webView: WKWebView, decidePolicyFor response: WKNavigationResponse, decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        decisionHandler(response.canShowMIMEType ? .allow : .download)
    }
    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) { download.delegate = self }
    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) { download.delegate = self }

    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse, suggestedFilename name: String, completionHandler: @escaping (URL?) -> Void) {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = name
        panel.directoryURL = FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask).first
        guard panel.runModal() == .OK, let url = panel.url else { return completionHandler(nil) }
        try? FileManager.default.removeItem(at: url)   // the panel already asked about replacing it
        completionHandler(url)
    }
}

let app = NSApplication.shared
let delegate = App()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
