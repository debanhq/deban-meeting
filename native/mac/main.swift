import AppKit
import AVFoundation
import CoreGraphics
import Darwin
import Foundation
import WebKit

// Keep a launcher-level lock for the lifetime of the app. This is separate
// from the backend's data lock, so the child can acquire its own lock.
final class SingleInstanceLock {
    private let fd: Int32
    private init(_ fd: Int32) { self.fd = fd }

    static func acquire() throws -> SingleInstanceLock? {
        let directory = try FileManager.default.url(for: .applicationSupportDirectory, in: .userDomainMask,
                                                    appropriateFor: nil, create: true)
            .appendingPathComponent(Orca.supportFolder, isDirectory: true)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        let fd = open(directory.appendingPathComponent("launcher.lock").path, O_CREAT | O_RDWR | O_CLOEXEC, S_IRUSR | S_IWUSR)
        guard fd >= 0 else { throw NSError(domain: NSPOSIXErrorDomain, code: Int(errno)) }
        guard flock(fd, LOCK_EX | LOCK_NB) == 0 else {
            let error = errno
            close(fd)
            if error == EWOULDBLOCK || error == EAGAIN { return nil }
            throw NSError(domain: NSPOSIXErrorDomain, code: Int(error))
        }
        return SingleInstanceLock(fd)
    }

    deinit { flock(fd, LOCK_UN); close(fd) }
}

func activateExistingDeban() {
    guard let bundleID = Bundle.main.bundleIdentifier else { return }
    for running in NSRunningApplication.runningApplications(withBundleIdentifier: bundleID)
        where running.processIdentifier != getpid() {
        running.activate(options: [.activateAllWindows])
        return
    }
}

func availablePort() throws -> UInt16 {
    let fd = socket(AF_INET, SOCK_STREAM, 0)
    guard fd >= 0 else { throw NSError(domain: NSPOSIXErrorDomain, code: Int(errno)) }
    defer { close(fd) }
    var address = sockaddr_in()
    address.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
    address.sin_family = sa_family_t(AF_INET)
    address.sin_addr = in_addr(s_addr: in_addr_t(INADDR_LOOPBACK).bigEndian)
    address.sin_port = 0
    let bound = withUnsafePointer(to: &address) {
        $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
            bind(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
        }
    }
    guard bound == 0 else { throw NSError(domain: NSPOSIXErrorDomain, code: Int(errno)) }
    var size = socklen_t(MemoryLayout<sockaddr_in>.size)
    let found = withUnsafeMutablePointer(to: &address) {
        $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { getsockname(fd, $0, &size) }
    }
    guard found == 0 else { throw NSError(domain: NSPOSIXErrorDomain, code: Int(errno)) }
    return UInt16(bigEndian: address.sin_port)
}

// 256 bits from the system's generator, as text.
func randomSecret() -> String {
    var generator = SystemRandomNumberGenerator()
    return (0..<32).map { _ in String(format: "%02x", UInt8.random(in: .min ... .max, using: &generator)) }.joined()
}

#if INTERNAL_BENCH
// Looked for in everything given to anyone (scripts/check_bench_free.py): where it is found,
// nothing is packaged.
private let internalBenchMark = "DEBAN INTERNAL_BENCH BUILD, never to be given to anyone"
#endif

final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate, WKNavigationDelegate, WKScriptMessageHandlerWithReply {
    private var window: NSWindow!
    private var webview: WKWebView!
    private let files = FilePanels()
    private var backend: Process?
    private var quitting: QuitAfterSaving?
    private var capture: NativeAudioCapture?
    private var fifo: URL?
    private var port: UInt16 = 0
    // Sent to the service down a pipe: the first lets this window in once, the
    // second shows that what answers on the port is the service started here.
    private let launchCode = randomSecret()
    private let instanceValue = randomSecret()
    private let statusKey = randomSecret()  // for the question asked before quitting
    private var launchedWithScreenCapture = true
    private var watchingScreenCapture = false
    private var onboardingActive = false
    private var relaunchedForScreenGrant = false
    let orca = Orca(arguments: CommandLine.arguments)
    private let recordingMark = RecordingMark()
    private static let screenGrantRelaunchKey = "screenGrantRelaunchAt"
    var lock: SingleInstanceLock?  // given up by an app that stays only to say its service died
    private var endSignal: DispatchSourceSignal?
    private var poweringOff = false

    func applicationDidFinishLaunching(_ notification: Notification) {
#if INTERNAL_BENCH
        debanLog(internalBenchMark)
#endif
        orca.showMark = { [recordingMark] on in recordingMark.show(on) }
        orca.holdSound = { [weak self] on in self?.capture?.hold(on) }
        orca.markLanguage = { [recordingMark] language in recordingMark.speak(language) }
        orca.markPaused = { [recordingMark] on in recordingMark.pause(on) }
        orca.markTextOnly = { [recordingMark] on in recordingMark.textOnly(on) }
        orca.questionPending = { [recordingMark] in recordingMark.question() }
        orca.soundWord = { [weak self] word in self?.sound(word) }
        orca.showFault = { [recordingMark] title, putAside, open in recordingMark.warn(title, putAside: putAside, open: open) }
        recordingMark.onEnd = { [weak orca] in orca?.tell?("end") }
        recordingMark.onStill = { [weak orca] in orca?.tell?("still") }
        recordingMark.onResume = { [weak orca] in orca?.tell?("resume") }
        recordingMark.onSeen = { [weak orca] in
            guard let orca else { return }
            if orca.dead { orca.leave() } else { orca.tell?("seen") }
        }
        recordingMark.onOpen = { [weak self] in self?.openFromTheMenu() }
        orca.forgetOpened()
        installMainMenu()
        launchedWithScreenCapture = CGPreflightScreenCaptureAccess()
        if let at = UserDefaults.standard.object(forKey: Self.screenGrantRelaunchKey) as? Date {
            UserDefaults.standard.removeObject(forKey: Self.screenGrantRelaunchKey)
            relaunchedForScreenGrant = Date().timeIntervalSince(at) < 60
        }
        do {
            port = try availablePort()
            let pipe = FileManager.default.temporaryDirectory.appendingPathComponent("deban-\(UUID().uuidString).fifo")
            guard mkfifo(pipe.path, S_IRUSR | S_IWUSR) == 0 else { throw NSError(domain: NSPOSIXErrorDomain, code: Int(errno)) }
            fifo = pipe
            capture = NativeAudioCapture(fifo: pipe)
            #if !BLIND_TEST
            capture?.start()
            #endif
            let config = WKWebViewConfiguration()
            config.userContentController.addScriptMessageHandler(self, contentWorld: .page, name: "debanPermissions")
            webview = WKWebView(frame: .zero, configuration: config)
            webview.navigationDelegate = self
            webview.uiDelegate = files
            window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1200, height: 780),
                              styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
            window.title = Orca.appName
            window.contentMinSize = NSSize(width: 600, height: 500)  // narrow enough to stand beside a meeting app
            window.contentView = webview
            window.delegate = self
            window.center()
            // Screen recording is asked for only when it is how the computer's sound is taken.
            #if BLIND_TEST
            let shows = orca.showsWindow(screenAllowed: true, micAsked: !BlindTest.firstUse())  // macOS is not asked
            #else
            let shows = orca.showsWindow(screenAllowed: NativeAudioCapture.throughTap || launchedWithScreenCapture,
                                         micAsked: AVCaptureDevice.authorizationStatus(for: .audio) != .notDetermined)
            #endif
            orca.attach(window, webview, showing: shows)
            if shows {
                window.makeKeyAndOrderFront(nil)
                NSApp.activate(ignoringOtherApps: true)
            }
            try launchBackend(pipe: pipe)
            waitForBackend(attempt: 0)
        } catch {
            fail("Unable to start \(Orca.appName): \(error.localizedDescription)")
        }
    }

    private func installMainMenu() {
        let mainMenu = NSMenu()
        let appItem = NSMenuItem()
        mainMenu.addItem(appItem)
        let appMenu = NSMenu()
        let name = Bundle.main.object(forInfoDictionaryKey: "CFBundleDisplayName") as? String ?? "Deban Meeting"
        appMenu.addItem(withTitle: "Quit \(name)", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = appMenu

        // Send standard editing commands to the focused responder, including WKWebView.
        let editItem = NSMenuItem()
        mainMenu.addItem(editItem)
        let editMenu = NSMenu(title: "Edit")
        editMenu.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        editMenu.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editMenu.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        editMenu.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = editMenu

        let windowItem = NSMenuItem()
        mainMenu.addItem(windowItem)
        let windowMenu = NSMenu(title: "Window")
        windowMenu.addItem(withTitle: "Close Window", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        windowItem.submenu = windowMenu
        NSApp.mainMenu = mainMenu
    }

    private func launchBackend(pipe: URL) throws {
        let resources = Bundle.main.resourceURL!
        let root = resources.appendingPathComponent("backend/approot")
        let python = resources.appendingPathComponent("backend/python/bin/python3")
        let process = Process()
        process.executableURL = python
        process.arguments = ["-u", root.appendingPathComponent("main.pyc").path]
        process.currentDirectoryURL = root
        var env = ServiceEnvironment.base()  // nothing handed on from whoever started this app
        env["MC_PORT"] = String(port)
        env["MC_DESKTOP_NATIVE_AUDIO"] = "1"
        env["MC_APP_NAME"] = Bundle.main.object(forInfoDictionaryKey: "CFBundleDisplayName") as? String ?? ""
        env["MC_AUDIO_FIFO"] = pipe.path
        env["PYTHONNOUSERSITE"] = "1"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["MC_OPEN_CODE_STDIN"] = "1"
        orca.prepare(service: process, environment: &env)
        quitting = QuitAfterSaving(service: process, environment: &env, statusKey: statusKey)
        process.environment = env
        process.terminationHandler = { [weak self] _ in QuitAfterSaving.onMain { self?.serviceEnded() } }
        try process.run()
        backend = process
        watchForTheEndSignal()
        try quitting?.send([launchCode, instanceValue, statusKey])
        orca.tell = { [weak quitting] word in quitting?.pass(word) }
        if orca.background { saySound() }  // the plugin's page shows it from the start
    }

    /// SIGTERM would end this app at once, and its service with what it holds only in memory.
    /// Watched from after the service has started. A handler that does nothing, not "ignore":
    /// what this app starts is not to inherit that.
    private func watchForTheEndSignal() {
        NSWorkspace.shared.notificationCenter.addObserver(forName: NSWorkspace.willPowerOffNotification, object: nil,
                                                          queue: .main) { [weak self] _ in self?.poweringOff = true }
        signal(SIGTERM, { _ in })
        let source = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .global())
        source.setEventHandler { [weak self] in
            guard let self else { return }
            let end = { signal(SIGTERM, SIG_DFL); _ = raise(SIGTERM) }  // as it would have been
            guard let quitting = self.quitting else { end(); return }
            quitting.heldInMemory(port: self.port) { holds in
                if !holds { end(); return }  // also with the main thread stuck
                QuitAfterSaving.onMain { self.orca.toldToEnd(holds: true, poweringOff: self.poweringOff, end) }
            }
        }
        source.resume()
        endSignal = source
    }

    private func waitForBackend(attempt: Int) {
        guard backend?.isRunning == true else {
            if !orca.nothingToStayFor { fail("The local service stopped unexpectedly.") }  // else it just quits
            return
        }
        guard attempt < 150 else { fail("The local service did not start in time."); return }
        let url = URL(string: "http://127.0.0.1:\(port)/health")!
        var request = URLRequest(url: url)
        request.timeoutInterval = 1
        URLSession.shared.dataTask(with: request) { [weak self] _, response, _ in
            DispatchQueue.main.async {
                guard let self else { return }
                let http = response as? HTTPURLResponse
                if http?.statusCode == 204, http?.value(forHTTPHeaderField: "X-Deban-Instance") == self.instanceValue {
                    self.webview.load(URLRequest(url: URL(string: "http://127.0.0.1:\(self.port)/open?code=\(self.launchCode)")!))
                } else {
                    DispatchQueue.main.asyncAfter(deadline: .now() + 0.4) { self.waitForBackend(attempt: attempt + 1) }
                }
            }
        }.resume()
    }

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage,
                               replyHandler: @escaping (Any?, String?) -> Void) {
        guard message.name == "debanPermissions", message.frameInfo.isMainFrame,
              message.frameInfo.request.url?.scheme == "http",
              message.frameInfo.securityOrigin.host == "127.0.0.1",
              message.frameInfo.securityOrigin.port == Int(port),
              let action = message.body as? String,
              ["status", "screen", "screenSettings", "computer", "useScreenAudio", "useSystemAudio", "prepareSound",
               "prepareSoundAndMic", "mic", "micSettings", "onboardingDone"].contains(action) else {
            replyHandler(nil, "Invalid request"); return
        }
        #if BLIND_TEST
        onboardingActive = false
        if action == "onboardingDone" { orca.setupDone() }
        replyHandler(BlindTest.permissionState(), nil)  // no question is ever put to macOS
        return
        #endif
        if action == "onboardingDone" {
            onboardingActive = false
            orca.setupDone()
            replyHandler(permissionState(), nil)
            return
        }
        let throughTap = NativeAudioCapture.throughTap
        if !throughTap && (action == "status" || action == "screen" || action == "screenSettings") {
            onboardingActive = true
            watchForScreenCaptureGrant()
        }
        if action == "useScreenAudio" {
            // Only for someone who gave screen recording already: this never asks for it.
            if CGPreflightScreenCaptureAccess() { capture?.useScreenRecording() }
            replyHandler(permissionState(), nil)
            return
        }
        if action == "useSystemAudio" {
            UserDefaults.standard.removeObject(forKey: NativeAudioCapture.switchKey)  // from the next meeting
            replyHandler(permissionState(), nil)
            return
        }
        if action == "prepareSound" || action == "prepareSoundAndMic" {
            let askMicrophone = action == "prepareSoundAndMic" && AVCaptureDevice.authorizationStatus(for: .audio) == .notDetermined
            // Through the tap nothing is waited for. The meeting begins at once, records what
            // it already may, says what is being asked and takes the rest up when answered:
            // the capture itself asks about the computer's sound.
            if throughTap {
                if askMicrophone { AVCaptureDevice.requestAccess(for: .audio) { _ in } }
                replyHandler(permissionState(), nil)
                return
            }
            // Screen recording takes the microphone only as it was allowed when it began.
            if !askMicrophone { replyHandler(permissionState(), nil); return }
            DispatchQueue.global(qos: .userInitiated).async {
                let ask: ((@escaping () -> Void) -> Void) = { done in AVCaptureDevice.requestAccess(for: .audio) { _ in done() } }
                _ = awaitAnswers(microphone: ask, computer: nil, limit: 60)
                DispatchQueue.main.async { replyHandler(self.permissionState(), nil) }
            }
            return
        }
        if action == "computer" {
            DispatchQueue.global(qos: .userInitiated).async {
                if throughTap, #available(macOS 14.2, *), let heard = computerSoundAllowed(SystemAudioHardware()) {
                    UserDefaults.standard.set(heard, forKey: NativeAudioCapture.heardKey)
                    UserDefaults.standard.set(true, forKey: NativeAudioCapture.askedKey)  // it was answered
                }
                DispatchQueue.main.async { replyHandler(self.permissionState(), nil) }
            }
            return
        }
        if action == "screenSettings" || action == "micSettings" {
            let pane = action == "screenSettings" ? "Privacy_ScreenCapture" : "Privacy_Microphone"
            guard let url = URL(string: "x-apple.systempreferences:com.apple.preference.security?\(pane)"),
                  NSWorkspace.shared.open(url) else {
                replyHandler(nil, "Unable to open System Settings"); return
            }
            replyHandler(permissionState(), nil)
            return
        }
        if action == "screen" {
            if throughTap { replyHandler(permissionState(), nil); return }  // never asked for in this way
            DispatchQueue.main.async {
                if !CGPreflightScreenCaptureAccess() { _ = CGRequestScreenCaptureAccess() }
                replyHandler(self.permissionState(), nil)
            }
            return
        }
        if action == "mic" {
            AVCaptureDevice.requestAccess(for: .audio) { _ in DispatchQueue.main.async { replyHandler(self.permissionState(), nil) } }
            return
        }
        replyHandler(permissionState(), nil)
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = navigationAction.request.url else { decisionHandler(.cancel); return }
        if url.scheme == "about" || (url.scheme == "http" && url.host == "127.0.0.1" && url.port == Int(port)) {
            decisionHandler(FilePanels.policy(for: navigationAction))
        } else {
            if navigationAction.navigationType == .linkActivated, ["https", "http", "mailto"].contains(url.scheme ?? "") {
                NSWorkspace.shared.open(url)
            }
            decisionHandler(.cancel)
        }
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationResponse: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        decisionHandler(FilePanels.policy(for: navigationResponse))
    }

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
        download.delegate = files
    }

    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
        download.delegate = files
    }

    /// The plugin's page asked about recording sound. Asking macOS happens on the person's
    /// click there and at no other time.
    private func sound(_ word: Orca.Word) {
        #if BLIND_TEST
        return
        #else
        switch word {
        case .soundAskMicrophone:
            AVCaptureDevice.requestAccess(for: .audio) { _ in DispatchQueue.main.async { self.saySound() } }
        case .soundAskComputer:
            guard NativeAudioCapture.throughTap else {
                if !CGPreflightScreenCaptureAccess() { _ = CGRequestScreenCaptureAccess() }
                saySound()
                return
            }
            DispatchQueue.global(qos: .userInitiated).async {
                if #available(macOS 14.2, *), let heard = computerSoundAllowed(SystemAudioHardware()) {
                    UserDefaults.standard.set(heard, forKey: NativeAudioCapture.heardKey)
                    UserDefaults.standard.set(true, forKey: NativeAudioCapture.askedKey)
                }
                DispatchQueue.main.async { self.saySound() }
            }
        case .soundOpenMicrophone, .soundOpenComputer:
            let pane = word == .soundOpenMicrophone ? "Privacy_Microphone" : "Privacy_ScreenCapture"
            if let url = URL(string: "x-apple.systempreferences:com.apple.preference.security?\(pane)") {
                NSWorkspace.shared.open(url)
            }
        default:
            saySound()
        }
        #endif
    }

    /// Whether sound may be recorded, in the service's words. macOS has no way to ask about
    /// the computer's sound through a tap: what the last try found, if there was one.
    private func saySound() {
        #if BLIND_TEST
        return  // no question is ever put to macOS
        #else
        let status = AVCaptureDevice.authorizationStatus(for: .audio)
        let microphone = status == .authorized ? "granted" : status == .notDetermined ? "notAsked" : "denied"
        let computer: String
        if NativeAudioCapture.throughTap {
            if let heard = UserDefaults.standard.object(forKey: NativeAudioCapture.heardKey) as? Bool {
                computer = heard ? "granted" : "denied"
            } else {
                computer = UserDefaults.standard.bool(forKey: NativeAudioCapture.askedKey) ? "unknown" : "notAsked"
            }
        } else {
            computer = CGPreflightScreenCaptureAccess() ? "granted" : "notAsked"
        }
        orca.tell?("sound microphone=\(microphone) computer=\(computer)")
        #endif
    }

    private func permissionState() -> [String: Any] {
        let mic = AVCaptureDevice.authorizationStatus(for: .audio)
        var state: [String: Any] = ["mic": mic == .authorized, "micDenied": mic == .denied || mic == .restricted]
        if NativeAudioCapture.throughTap {
            // There is no asking macOS about this one: what the last try found, if there was one.
            state["screen"] = NSNull()
            state["computer"] = UserDefaults.standard.object(forKey: NativeAudioCapture.heardKey) as? Bool ?? NSNull()
            state["screenGranted"] = CGPreflightScreenCaptureAccess()
        } else {
            state["screen"] = CGPreflightScreenCaptureAccess()
            state["oldWayChosen"] = NativeAudioCapture.oldWayChosen
        }
        return state
    }

    // ScreenCaptureKit can retain the pre-grant TCC state until the process
    // restarts. Mirror the validated desktop launcher, but only relaunch while
    // onboarding is open so an active meeting is never interrupted.
    private func watchForScreenCaptureGrant() {
        guard !launchedWithScreenCapture, !watchingScreenCapture, !relaunchedForScreenGrant else { return }
        watchingScreenCapture = true
        DispatchQueue.global(qos: .utility).async { [weak self] in
            while !CGPreflightScreenCaptureAccess() { Thread.sleep(forTimeInterval: 0.5) }
            DispatchQueue.main.async {
                guard let self, self.onboardingActive else { return }
                self.scheduleReopenAfterExit(arguments: self.orca.relaunchArguments)
                NSApp.terminate(nil)
            }
        }
    }

    private func scheduleReopenAfterExit(arguments: [String]) {
        UserDefaults.standard.set(Date(), forKey: Self.screenGrantRelaunchKey)
        let reopen = Process()
        reopen.executableURL = URL(fileURLWithPath: "/bin/sh")
        reopen.arguments = ["-c", "i=0; while kill -0 \"$1\" 2>/dev/null && [ $i -lt 300 ]; do sleep 0.2; i=$((i+1)); done; shift; exec /usr/bin/open \"$@\"", "deban-reopen", String(getpid()), Bundle.main.bundlePath] + arguments
        reopen.environment = ServiceEnvironment.base()  // a shell takes functions from what it is given
        do { try reopen.run() } catch { NSLog("Deban reopen helper failed: %@", error.localizedDescription) }
    }

    private func serviceEnded() {
        orca.serviceGone()
        // Nobody asked for that. With no window to say it in, the app stays to say it.
        if orca.windowless && quitting?.underway != true { stayToSay(); return }
        leaveIfServiceGone()
    }

    /// The mark and a notification say the service is gone. The launcher's lock is given up,
    /// so that the next start runs, and this one leaves when it does.
    private func stayToSay() {
        guard !orca.dead else { return }
        capture?.stop()
        orca.crashed()
        lock = nil
        DistributedNotificationCenter.default().addObserver(self, selector: #selector(replaced), name: Orca.replaced,
                                                            object: nil, suspensionBehavior: .deliverImmediately)
    }

    @objc private func replaced() { NSApp.terminate(nil) }

    /// Nothing is removed on the way out: what was recording is finished at the next start.
    private func leaveIfServiceGone() {
        guard let backend, !backend.isRunning, quitting?.underway != true, orca.nothingToStayFor else { return }
        NSApp.terminate(nil)
    }

    private func fail(_ message: String) {
        if orca.windowless {  // no box for the plugin's own copy: the menu bar and a notification say it
            NSLog("Deban: %@", message)
            if backend?.isRunning == true { backend?.terminate() } else { stayToSay() }  // its end says it
            return
        }
        let alert = NSAlert()
        alert.messageText = Orca.appName
        alert.informativeText = message
        alert.runModal()
        NSApp.terminate(nil)
    }

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        orca.windowClosed()
        sender.orderOut(nil)
        orca.settle()
        leaveIfServiceGone()
        return false
    }

    /// Opened by the person with the service gone: started again, as theirs, with its window.
    /// Not for the plugin, or the copy that shows no window would show none.
    private func startAgain() {
        scheduleReopenAfterExit(arguments: [])
        NSApp.terminate(nil)
    }

    /// "Open Deban Meeting" in the menu bar: the person's, as from the Finder. Only then does
    /// the copy that shows no window bring one.
    private func openFromTheMenu() {
        if orca.dead { startAgain(); return }
        orca.opened()
        orca.unhide()
        window?.makeKeyAndOrderFront(nil)
        window?.makeFirstResponder(webview)
        NSApp.activate(ignoringOtherApps: true)
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if orca.dead { startAgain(); return true }
        orca.opened()
        if !flag { window?.makeKeyAndOrderFront(nil); window?.makeFirstResponder(webview) }
        return true
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        quitting?.shouldTerminate(port: port) ?? .terminateNow
    }

    func applicationWillTerminate(_ notification: Notification) {
        capture?.stop()
        if let fifo { try? FileManager.default.removeItem(at: fifo) }
    }
}

if CommandLine.arguments.contains(ProbeTone.flag) { ProbeTone.run() }  // the helper only plays, and leaves

var instanceLock: SingleInstanceLock?
do {
    guard let acquired = try SingleInstanceLock.acquire() else {
        Orca.handOver(arguments: CommandLine.arguments, activate: activateExistingDeban)
        exit(0)
    }
    instanceLock = acquired
} catch {
    NSLog("Deban cannot acquire its launcher lock: %@", error.localizedDescription)
    exit(1)
}

signal(SIGPIPE, SIG_IGN)  // a service that died is reported, not fatal to the window
let application = NSApplication.shared
let delegate = AppDelegate()
application.delegate = delegate
delegate.lock = instanceLock
instanceLock = nil
if delegate.orca.background {  // one that stayed to say its service died goes now
    DistributedNotificationCenter.default().postNotificationName(Orca.replaced, object: nil, userInfo: nil,
                                                                 deliverImmediately: true)
}
application.setActivationPolicy(delegate.orca.background ? .accessory : .regular)  // no Dock icon until it shows
application.run()
