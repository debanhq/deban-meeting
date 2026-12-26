import AppKit
import Darwin
import WebKit

/// Running for the Orca plugin. The plugin starts Deban with `--orca`: the service
/// then opens its port for connected apps, and the window stays out of the way
/// until there is something to answer in it. Without the flag nothing here changes
/// how Deban starts, shows or closes.
///
/// The service asks for the window with SIGUSR1 and hands it back with SIGUSR2.
/// The app tells a running service that the plugin wants it with SIGUSR1.
final class Orca: NSObject {
    static let flag = "--orca"
    static let showFlag = "--show"  // after a restart in the middle of setting up
    static let asked = Notification.Name("app.deban.desktop.open-for-orca")

    let background: Bool
    private let forceShow: Bool
    private weak var window: NSWindow?
    private weak var webview: WKWebView?
    private var sources: [DispatchSourceSignal] = []
    private var service: pid_t = 0
    private var wantedBeforeReady = false
    private(set) var asking = false        // the window is up with a question
    private var broughtForward = false     // and was not up before it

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

    /// What the service is told, set before it starts. An early signal is ignored
    /// by it, and by this app, rather than ending either.
    func prepare(environment: inout [String: String]) {
        signal(SIGUSR1, SIG_IGN)
        signal(SIGUSR2, SIG_IGN)
        environment["MC_CONNECTOR_SIGNAL"] = "1"
        environment["MC_ORCA"] = background ? "1" : nil
    }

    func attach(_ window: NSWindow, _ webview: WKWebView, showing: Bool) {
        self.window = window
        self.webview = webview
        if background && showing {
            NSApp.setActivationPolicy(.regular)
            NSApp.unhide(nil)
        }
        for (number, wanted) in [(SIGUSR1, true), (SIGUSR2, false)] {
            signal(number, SIG_IGN)
            let source = DispatchSource.makeSignalSource(signal: number, queue: .main)
            source.setEventHandler { [weak self] in self?.ask(wanted) }
            source.resume()
            sources.append(source)
        }
        DistributedNotificationCenter.default().addObserver(self, selector: #selector(openForPlugin), name: Self.asked,
                                                            object: nil, suspensionBehavior: .deliverImmediately)
    }

    /// The service answers: it can be told now.
    func serviceReady(pid: pid_t) {
        service = pid
        if wantedBeforeReady { openForPlugin() }
    }

    @objc private func openForPlugin() {
        guard service > 1 else { wantedBeforeReady = true; return }
        kill(service, SIGUSR1)
    }

    private func ask(_ wanted: Bool) {
        guard let window else { return }
        asking = wanted
        if wanted {
            if !window.isVisible || NSApp.isHidden { broughtForward = true }
            NSApp.unhide(nil)
            window.makeKeyAndOrderFront(nil)
            NSApp.activate(ignoringOtherApps: true)
        } else if broughtForward {
            broughtForward = false
            window.orderOut(nil)
        }
    }

    /// The person opened Deban themselves: it is an ordinary app from here on.
    func opened() {
        broughtForward = false
        if background { NSApp.setActivationPolicy(.regular) }
    }

    /// Closing the window while it asks answers no.
    func windowClosed() {
        guard asking else { return }
        asking = false
        broughtForward = false
        webview?.evaluateJavaScript("window.dispatchEvent(new Event('deban-window-closed'))", completionHandler: nil)
    }

    /// Deban is already running and this copy is about to end.
    static func handOver(arguments: [String], activate: () -> Void) {
        guard arguments.contains(flag) else { activate(); return }
        DistributedNotificationCenter.default().postNotificationName(asked, object: nil, userInfo: nil,
                                                                     deliverImmediately: true)
    }
}
