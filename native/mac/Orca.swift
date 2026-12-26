import AppKit
import Darwin
import WebKit

/// Running for the Orca plugin. The plugin starts Deban with `--orca`: the service
/// then opens its port for connected apps, and the window stays out of the way
/// until there is something to answer in it. Without the flag nothing here changes
/// how Deban starts, shows or closes.
///
/// While a meeting the plugin asked for is recording, the app is in the Dock, with
/// no window brought up for it: clicking there opens the meeting.
///
/// The app and its service speak over pipes only the two of them hold: the service
/// asks for the window and hands it back with a line on its output, and the app
/// tells a running service that the plugin wants it with a line on its input.
/// No signals: anything on this computer could send those.
final class Orca: NSObject {
    static let flag = "--orca"
    static let showFlag = "--show"  // after a restart in the middle of setting up
    static let asked = Notification.Name("app.deban.desktop.open-for-orca")
    /// Anything on this computer can post that notification: passed on this often at most.
    static let every: TimeInterval = 5
    /// The service's words, as app/shell.py writes them after "@deban ".
    enum Word: String { case show, hide, keep, recording, idle }

    let background: Bool
    private let forceShow: Bool
    private weak var window: NSWindow?
    private weak var webview: WKWebView?
    private let output = Pipe()           // the service's
    private var unread = Data()
    /// Sends a word to the service; set once it is running.
    var tell: ((String) -> Void)? {
        didSet { if wantedBeforeReady { wantedBeforeReady = false; openForPlugin() } }
    }
    private var wantedBeforeReady = false
    private var told = Date.distantPast
    private var toldAgain = false          // one is waiting its turn
    private(set) var asking = false        // the window is up with a question
    var broughtForward = false             // and was not up before it
    private(set) var recording = false     // in the Dock for a meeting of the plugin's
    private var ordinary = false           // started by the plugin, then opened by the person
    var policy: (NSApplication.ActivationPolicy) -> Void = { NSApp.setActivationPolicy($0) }  // a check looks instead

    init(arguments: [String]) {
        background = arguments.contains(Self.flag)
        forceShow = arguments.contains(Self.showFlag)
        super.init()
    }

    /// Whether the window comes up at launch. Started by the plugin it does not,
    /// unless a permission has still to be given in it.
    func showsWindow(screenAllowed: Bool, micAsked: Bool) -> Bool {
        !background || forceShow || !screenAllowed || !micAsked
    }

    /// What to add to `open` when Deban restarts itself.
    var relaunchArguments: [String] {
        background ? ["--args", Self.flag, Self.showFlag] : []
    }

    /// What the service is told, set before it starts, and its output to read.
    func prepare(service: Process, environment: inout [String: String]) {
        environment["MC_SHELL_WINDOW"] = "1"
        environment["MC_ORCA"] = background ? "1" : nil
        service.standardOutput = output
        output.fileHandleForReading.readabilityHandler = { [weak self] handle in
            let data = handle.availableData
            if data.isEmpty { handle.readabilityHandler = nil; return }
            guard let self else { return }
            for word in self.words(in: data) {
                DispatchQueue.main.async { self.obey(word) }
            }
        }
    }

    /// The words in what the service wrote. Everything else goes on to where it
    /// went before.
    func words(in data: Data) -> [Word] {
        unread.append(data)
        var found: [Word] = []
        while let end = unread.firstIndex(of: 10) {
            let line = Data(unread[unread.startIndex..<end])
            unread = Data(unread[unread.index(after: end)...])
            let text = String(data: line, encoding: .utf8)
            if let text, text.hasPrefix("@deban "), let word = Word(rawValue: String(text.dropFirst(7))) {
                found.append(word)
            } else if !line.isEmpty {
                try? FileHandle.standardError.write(contentsOf: line + Data([10]))
            }
        }
        if unread.count > 65536 {
            try? FileHandle.standardError.write(contentsOf: unread)
            unread = Data()
        }
        return found
    }

    func obey(_ word: Word) {
        switch word {
        case .show: ask(true)
        case .hide: ask(false)
        case .keep: asking = false; broughtForward = false; enterDock()  // answered, and the window is the person's now
        case .recording: indicate(true)
        case .idle: indicate(false)
        }
    }

    /// Into the Dock, or out of it again. An app the person started is there anyway.
    /// Also called when the service ends, however it ends.
    func indicate(_ on: Bool) {
        guard background, on != recording else { return }
        recording = on
        if on { enterDock() } else { settle() }
    }

    /// Not while a question has the app in front: an app that changes its kind then
    /// stays in front after it hides. The icon comes once the window is away.
    private func enterDock() {
        if recording && !broughtForward { policy(.regular) }
    }

    /// Out of the Dock, unless the window is up, a meeting records, or the person
    /// has made this an ordinary app.
    func settle() {
        if background && !recording && !ordinary && !hasWindow() { policy(.accessory) }
    }

    /// On the screen, or waiting minimized in the Dock. A check answers this itself.
    lazy var hasWindow: () -> Bool = { [weak self] in
        self?.window?.isVisible == true || self?.window?.isMiniaturized == true
    }

    /// With the service gone, an app started for the plugin that the person has not made
    /// theirs, and that has no window, would only keep the next start from doing anything.
    var nothingToStayFor: Bool {
        background && !ordinary && !hasWindow()
    }

    func attach(_ window: NSWindow, _ webview: WKWebView, showing: Bool) {
        self.window = window
        self.webview = webview
        if background && showing {
            ordinary = true
            policy(.regular)
            NSApp.unhide(nil)
        }
        DistributedNotificationCenter.default().addObserver(self, selector: #selector(openForPlugin), name: Self.asked,
                                                            object: nil, suspensionBehavior: .deliverImmediately)
    }

    /// Another copy was started for the plugin.
    @objc func openForPlugin() {
        guard let tell else { wantedBeforeReady = true; return }
        let wait = Self.every - Date().timeIntervalSince(told)
        if wait <= 0 {
            told = Date()
            tell("orca")
        } else if !toldAgain {  // however many arrive, one more, later
            toldAgain = true
            Timer.scheduledTimer(withTimeInterval: wait, repeats: false) { [weak self] _ in
                self?.toldAgain = false
                self?.openForPlugin()
            }
        }
    }

    private func ask(_ wanted: Bool) {
        guard let window else { return }
        asking = wanted
        if wanted {
            if !window.isVisible || NSApp.isHidden { broughtForward = true }
            NSApp.unhide(nil)
            window.makeKeyAndOrderFront(nil)
            window.makeFirstResponder(webview)  // so the page knows it is in front
            NSApp.activate(ignoringOtherApps: true)
        } else if broughtForward {
            putAway()
        }
    }

    /// Away again, and the keyboard back to whatever had it: a window taken off the
    /// screen alone leaves this app in front.
    private func putAway() {
        broughtForward = false
        window?.orderOut(nil)
        NSApp.hide(nil)
        // Once the keyboard has gone back: the icon of a meeting, or out of the Dock if it ended meanwhile.
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { [weak self] in
            self?.enterDock()
            self?.settle()
        }
    }

    /// The person opened Deban, from the Dock or the app itself. While a meeting of
    /// the plugin's records, that meeting is what they see; otherwise it is an
    /// ordinary app from here on.
    func opened() {
        broughtForward = false
        guard background else { return }
        policy(.regular)
        if recording {
            webview?.evaluateJavaScript("window.dispatchEvent(new Event('deban-show-meeting'))", completionHandler: nil)
        } else {
            ordinary = true
        }
    }

    /// Closing the window while it asks answers no.
    func windowClosed() {
        guard asking else { return }
        asking = false
        if broughtForward { putAway() }
        webview?.evaluateJavaScript("window.dispatchEvent(new Event('deban-window-closed'))", completionHandler: nil)
    }

    /// Deban is already running and this copy is about to end.
    static func handOver(arguments: [String], activate: () -> Void) {
        guard arguments.contains(flag) else { activate(); return }
        DistributedNotificationCenter.default().postNotificationName(asked, object: nil, userInfo: nil,
                                                                     deliverImmediately: true)
    }
}
