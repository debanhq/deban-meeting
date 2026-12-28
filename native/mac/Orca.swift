import AppKit
import Darwin
import UserNotifications
import WebKit

/// Running for the Orca plugin. The plugin starts Deban with `--orca`: the service
/// then opens its port for connected apps, and the window stays out of the way
/// until there is something to answer in it. Without the flag nothing here changes
/// how Deban starts, shows or closes.
///
/// While a meeting the plugin asked for is recording, the app is in the Dock, with
/// no window brought up for it: clicking there opens the meeting.
///
/// Nor does it stay for ever: with the plugin gone and nothing left to do, the service
/// says so, and an app the person has neither opened nor has a window of leaves.
///
/// The app and its service speak over pipes only the two of them hold: the service
/// asks for the window and hands it back with a line on its output, and the app
/// tells a running service that the plugin wants it, or that the person has opened
/// it, with a line on its input.
/// No signals: anything on this computer could send those.
final class Orca: NSObject {
    static let flag = "--orca"
    static let showFlag = "--show"  // after a restart in the middle of setting up
    static let pairFlag = "--orca-pair="  // the one-time file of the plugin that started this run
    /// Each build of Deban has its own, so that a copy being tried never reaches the installed one.
    static let asked = Notification.Name("\(Bundle.main.bundleIdentifier ?? "app.deban.desktop").open-for-orca")
    /// Where this build keeps the lock that lets one of it run.
    static let supportFolder = Bundle.main.object(forInfoDictionaryKey: "DebanSupportFolder") as? String ?? "Deban-Desktop"
    /// Anything on this computer can post that notification: passed on this often at most.
    static let every: TimeInterval = 5
    /// The service's words, as app/shell.py writes them after "@deban ".
    enum Word: String {
        case show, hide, keep, recording, idle
        case putaway  // nothing is wanted in the window Deban brought up by itself
        case setupNeeded = "setup-needed"  // the service has no first use on record
        case gone, quit  // leave: on its own, or because the plugin's panel asked
        case setupDone = "setup-done"  // the first-use guide is behind the person
        case theirs  // the person began a meeting of their own in the window
        case askEnglish = "ask-en", askChinese = "ask-zh", askTraditional = "ask-zh-Hant", askJapanese = "ask-ja"
        // The same question while the recording is off for lack of room.
        case askEnglishOff = "ask-en-off", askChineseOff = "ask-zh-off"
        case askTraditionalOff = "ask-zh-Hant-off", askJapaneseOff = "ask-ja-off"
        // A meeting has just begun, whoever began it.
        case beganEnglish = "began-en", beganChinese = "began-zh"
        case beganTraditional = "began-zh-Hant", beganJapanese = "began-ja"
        // Said in place of a window, by the copy the plugin downloaded: the plugin is gone, the
        // meeting was ended for want of an answer, a recording waits for room on the disk.
        case awayEnglish = "away-en", awayChinese = "away-zh", awayTraditional = "away-zh-Hant", awayJapanese = "away-ja"
        case endedEnglish = "ended-en", endedChinese = "ended-zh", endedTraditional = "ended-zh-Hant", endedJapanese = "ended-ja"
        case heldEnglish = "held-en", heldChinese = "held-zh", heldTraditional = "held-zh-Hant", heldJapanese = "held-ja"
        // The plugin's page about recording sound: say again whether it may, ask, or open the settings.
        case soundCheck = "sound-check", soundAskMicrophone = "sound-ask-microphone", soundAskComputer = "sound-ask-computer"
        case soundOpenMicrophone = "sound-open-microphone", soundOpenComputer = "sound-open-computer"
    }

    static let notes: [Word: (title: String, body: String)] = [
        .awayEnglish: ("The Orca plugin disconnected, the meeting goes on", "Use {app}'s icon in the menu bar to end and save it."),
        .awayChinese: ("Orca 插件断开了，会议还在进行", "点菜单栏里 {app} 的图标，可以结束并保存。"),
        .awayTraditional: ("Orca 外掛程式斷線了，會議還在進行", "按選單列裡 {app} 的圖示，可以結束並儲存。"),
        .awayJapanese: ("Orca プラグインとの接続が切れました。会議は続いています", "メニューバーの {app} のアイコンから、終了して保存できます。"),
        .endedEnglish: ("The meeting was ended and saved", "Nobody answered, so {app} ended it. You can find it in {app}'s History."),
        .endedChinese: ("会议已自动结束并保存", "没有人回答，所以 {app} 结束了这场会议。可以在 {app} 的历史里看。"),
        .endedTraditional: ("會議已自動結束並儲存", "沒有人回答，所以 {app} 結束了這場會議。可以在 {app} 的歷史裡看。"),
        .endedJapanese: ("会議を自動で終了して保存しました", "応答がなかったため、{app} が会議を終了しました。{app} の履歴で確認できます。"),
        .heldEnglish: ("A recording is still waiting to be written", "Free up disk space, and don't shut down until it is written."),
        .heldChinese: ("有录音还没写出来", "请腾出磁盘空间，写好之前不要关机。"),
        .heldTraditional: ("有錄音還沒寫出來", "請騰出磁碟空間，寫好之前不要關機。"),
        .heldJapanese: ("まだ書き出せていない録音があります", "ディスクの空き容量を増やし、書き出しが終わるまでシステム終了しないでください。"),
    ]

    // The question about a meeting left running, where there is no window to answer it in.
    static let fromTheMenu: [String: String] = [
        "en": "The meeting did not stop. Click {app}'s icon in the menu bar: keep recording, or end and save. If nobody answers and the computer stays untouched, it is ended and saved.",
        "zh": "会议没有停。请点菜单栏里 {app} 的图标：继续录，或结束并保存。如果没人回答，电脑也一直没人碰，就会结束并保存。",
        "zh-Hant": "會議沒有停。請按選單列裡 {app} 的圖示：繼續錄，或結束並儲存。如果沒人回答，電腦也一直沒人碰，就會結束並儲存。",
        "ja": "会議は終了していません。メニューバーの {app} のアイコンから、録音を続けるか、終了して保存するかを選んでください。応答がなく、コンピューターの操作もない状態が続くと、終了して保存します。",
    ]

    /// The language a word ends in, before "-off" where there is one.
    static func language(of word: Word) -> String {
        let base = word.rawValue.hasSuffix("-off") ? String(word.rawValue.dropLast(4)) : word.rawValue
        return base.hasSuffix("-zh-Hant") ? "zh-Hant" : String(base.suffix(2))
    }

    /// Whether this is where the plugin keeps the copy it downloaded. The service asks the same
    /// of itself (app/connector.py, own_copy).
    static func keptByThePlugin(bundle: String, home: String) -> Bool {
        let parts = URL(fileURLWithPath: bundle).standardizedFileURL.pathComponents
        let base = URL(fileURLWithPath: home).appendingPathComponent("Library/Application Support").pathComponents
        return parts.count == base.count + 3 && Array(parts.prefix(base.count)) == base
            && parts[base.count].hasPrefix("Deban-Orca") && parts[base.count + 1] == "app" && parts.last!.hasSuffix(".app")
    }

    // Said quietly at each start. The mark in the menu bar does not depend on it.
    static let began: [Word: (title: String, body: String)] = [
        .beganEnglish: ("Recording started", "{app} is recording. Its icon stays in the menu bar while it does."),
        .beganChinese: ("开始录音了", "{app} 正在录音。录音时菜单栏一直有它的图标。"),
        .beganTraditional: ("開始錄音了", "{app} 正在錄音。錄音時選單列一直有它的圖示。"),
        .beganJapanese: ("録音を開始しました", "{app} が録音しています。録音中はメニューバーにアイコンが表示されます。"),
    ]

    /// The name the window uses too ({app}): what main.swift hands the service.
    static let appName = Bundle.main.object(forInfoDictionaryKey: "CFBundleDisplayName") as? String ?? "Deban Meeting"

    // The notification beside the question in the window, when a meeting has been left running.
    static let question: [Word: (title: String, body: String)] = [
        .askEnglish: ("Still recording. Is the meeting still going?", "The Orca plugin disconnected, but the meeting did not stop. Answer in the {app} window. If nobody answers and the computer stays untouched, the meeting is ended and saved. Everything recorded up to then is kept."),
        .askChinese: ("还在录音。会议还在开吗？", "Orca 插件断开了，会议没有停。请到 {app} 窗口里回答。如果没人回答，电脑也一直没人碰，就会结束并保存。停之前录到的都会保存。"),
        .askTraditional: ("還在錄音。會議還在開嗎？", "Orca 外掛程式斷線了，會議沒有停。請到 {app} 視窗裡回答。如果沒人回答，電腦也一直沒人碰，就會結束並儲存。停止前錄到的都會儲存。"),
        .askEnglishOff: ("Recording has stopped, the transcript goes on. Is the meeting still going?", "The Orca plugin disconnected, but the meeting did not stop. Answer in the {app} window. If nobody answers and the computer stays untouched, the meeting is ended and saved. The transcript up to then is kept."),
        .askChineseOff: ("录音已停，文字还在记。会议还在开吗？", "Orca 插件断开了，会议没有停。请到 {app} 窗口里回答。如果没人回答，电脑也一直没人碰，就会结束并保存。停之前记下的文字都会保存。"),
        .askTraditionalOff: ("錄音已停，逐字稿還在記。會議還在開嗎？", "Orca 外掛程式斷線了，會議沒有停。請到 {app} 視窗裡回答。如果沒人回答，電腦也一直沒人碰，就會結束並儲存。停止前記下的逐字稿都會儲存。"),
        .askJapaneseOff: ("録音は停止し、文字起こしは続いています。会議はまだ続いていますか？", "Orca プラグインとの接続が切れましたが、会議は終了していません。{app} のウィンドウで答えてください。応答がなく、コンピューターの操作もない状態が続くと、終了して保存します。終了までの文字起こしはすべて保存されます。"),
        .askJapanese: ("録音中です。会議はまだ続いていますか？", "Orca プラグインとの接続が切れましたが、会議は終了していません。{app} のウィンドウで答えてください。応答がなく、コンピューターの操作もない状態が続くと、終了して保存します。終了までに録音した内容はすべて保存されます。"),
    ]

    let background: Bool
    var keptByPlugin = Orca.keptByThePlugin(bundle: Bundle.main.bundlePath, home: NSHomeDirectory())
    /// The plugin's own copy, until the person opens it: nothing of it comes on the screen by
    /// itself. No window at launch, no Dock icon, no box.
    var windowless: Bool { background && keptByPlugin && !byPerson }
    private let forceShow: Bool
    private let pairName: String?          // only a name: the file's content proves who knows it
    private weak var window: NSWindow?
    // Any view: a check hands an empty one, so that it never starts WebKit, which asks macOS
    // about the microphone as it starts.
    private weak var webview: NSView?
    private let output = Pipe()           // the service's
    private var unread = Data()
    /// Sends a word to the service; set once it is running.
    var tell: ((String) -> Void)? {
        didSet {
            if byPerson { tell?("person") }
            if wantedBeforeReady { wantedBeforeReady = false; openForPlugin() }
        }
    }
    private var wantedBeforeReady = false
    private var told = Date.distantPast
    private var toldAgain = false          // one is waiting its turn
    private(set) var asking = false        // the window is up with a question
    var broughtForward = false             // and was not up before it
    private(set) var used = false          // clicked, typed or scrolled in since it was brought up
    private var watching: Any?             // this app's own events, to know that
    private var askedAt = Date.distantPast  // when it last brought itself to the front
    var now: () -> Date = { Date() }        // a check sets the time, the pointer and what lies under it
    var pointer: () -> NSPoint = { NSEvent.mouseLocation }
    var frontWindow: (NSPoint) -> Int = { NSWindow.windowNumber(at: $0, belowWindowWithWindowNumber: 0) }  // of any app
    /// On the window where it shows: covered by another window it is not pointed at.
    lazy var pointerOn: () -> Bool = { [weak self] in
        guard let self, let window = self.window, window.isVisible else { return false }
        return self.frontWindow(self.pointer()) == window.windowNumber
    }
    private var again: Timer?              // to look once more at a window that could not be put away
    static let lookAgain: TimeInterval = 3
    static let ownActivation: TimeInterval = 1  // coming to the front this soon after asking is our own doing
    private(set) var recording = false     // in the Dock for a meeting of the plugin's
    private(set) var ordinary = false      // started by the plugin, then opened by the person
    private(set) var settingUp = false     // the window Deban put up at launch: first use, or a permission
    var policy: (NSApplication.ActivationPolicy) -> Void = { NSApp.setActivationPolicy($0) }  // a check looks instead
    var hidden: () -> Bool = { NSApp.isHidden }        // and answers these two
    var unhide: () -> Void = { NSApp.unhide(nil) }
    /// The plugin opens Deban hidden (`open -j`). That takes hold around the end of
    /// launching, after what was asked for during it, so it is looked at again.
    static let looks: [TimeInterval] = [0.1, 0.5, 1, 2, 4]
    private(set) var byPerson = false      // opened from the Dock or the app: never left on its own
    // From the run loop, not the main queue: see QuitAfterSaving.onMain. A check looks instead.
    var leave: () -> Void = { NSApp.perform(#selector(NSApplication.terminate(_:)), with: nil, afterDelay: 0) }
    lazy var notify: (_ title: String, _ body: String) -> Void = { [weak self] title, body in self?.post(title, body) }

    init(arguments: [String]) {
        background = arguments.contains(Self.flag)
        forceShow = arguments.contains(Self.showFlag)
        let named = arguments.first { $0.hasPrefix(Self.pairFlag) }.map { String($0.dropFirst(Self.pairFlag.count)) }
        pairName = named.flatMap { $0.count == 32 && $0.allSatisfy { "0123456789abcdef".contains($0) } ? $0 : nil }
        super.init()
    }

    /// Whether the window comes up at launch. Started by the plugin it does not,
    /// unless a permission has still to be given in it. Whoever has been through first
    /// use and left the microphone for later is asked when it is wanted, not at launch.
    func showsWindow(screenAllowed: Bool, micAsked: Bool) -> Bool {
        lacking = !screenAllowed
        if windowless { return false }  // what it still needs, the plugin's page asks for
        return !background || forceShow || !screenAllowed || (!micAsked && !setUpBefore())
    }
    private var lacking = false            // a permission the window came for is still to be given

    /// First use has been finished here: a mark beside the lock of this build.
    private static var setUpMark: URL? {
        FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first?
            .appendingPathComponent(supportFolder, isDirectory: true).appendingPathComponent("setup-done")
    }
    var setUpBefore: () -> Bool = { Orca.setUpMark.map { FileManager.default.fileExists(atPath: $0.path) } ?? false }
    var forgetSetUp: () -> Void = { Orca.setUpMark.map { try? FileManager.default.removeItem(at: $0) } }
    var noteSetUp: () -> Void = {
        guard let mark = Orca.setUpMark else { return }
        try? FileManager.default.createDirectory(at: mark.deletingLastPathComponent(), withIntermediateDirectories: true)
        FileManager.default.createFile(atPath: mark.path, contents: nil)
    }

    /// What to add to `open` when Deban restarts itself.
    var relaunchArguments: [String] {
        background ? ["--args", Self.flag, Self.showFlag] : []
    }

    /// What the service is told, set before it starts, and its output to read.
    func prepare(service: Process, environment: inout [String: String]) {
        environment["MC_SHELL_WINDOW"] = "1"
        environment["MC_ORCA"] = background ? "1" : nil
        environment["MC_ORCA_PAIR"] = background ? pairName : nil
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
        case .soundCheck, .soundAskMicrophone, .soundAskComputer, .soundOpenMicrophone, .soundOpenComputer:
            soundWord(word)
        case .show: ask(true)
        case .hide: ask(false)
        case .keep: asking = false; broughtForward = false; enterDock()  // answered, and the window is the person's now
        case .putaway: putAwayIfLeft()
        case .setupNeeded:
            // Marked finished here, but the data has gone since: first use again.
            guard background, !windowless, setUpBefore() else { return }
            forgetSetUp()
            if !settingUp, !byPerson, let window, !window.isVisible || hidden() {
                comeForSetUp()
                window.makeKeyAndOrderFront(nil)
                NSApp.activate(ignoringOtherApps: true)
            }
        case .setupDone: setupDone()
        case .theirs: adopt()
        case .recording: showMark(true); indicate(true)
        case .idle: showMark(false); indicate(false)
        case .awayEnglish, .awayChinese, .awayTraditional, .awayJapanese,
             .endedEnglish, .endedChinese, .endedTraditional, .endedJapanese,
             .heldEnglish, .heldChinese, .heldTraditional, .heldJapanese:
            markLanguage(Self.language(of: word))
            if let words = Self.notes[word] {
                notify(words.title.replacingOccurrences(of: "{app}", with: Self.appName),
                       words.body.replacingOccurrences(of: "{app}", with: Self.appName))
            }
        case .beganEnglish, .beganChinese, .beganTraditional, .beganJapanese:
            markLanguage(Self.language(of: word))
            if let words = Self.began[word] { notify(words.title, words.body.replacingOccurrences(of: "{app}", with: Self.appName)) }
        case .gone: if background && !byPerson && !ordinary && !hasWindow() { leave() }
        case .quit: if background && !byPerson { leave() }  // asked for, also with a window Deban brought up
        case .askEnglish, .askChinese, .askTraditional, .askJapanese,
             .askEnglishOff, .askChineseOff, .askTraditionalOff, .askJapaneseOff:
            questionPending()
            if !windowless {
                ask(true)
                window?.orderFrontRegardless()
                NSApp?.requestUserAttention(.criticalRequest)
            }
            if let words = Self.question[word] {
                let body = windowless ? Self.fromTheMenu[Self.language(of: word)] ?? words.body : words.body
                notify(words.title, body.replacingOccurrences(of: "{app}", with: Self.appName))
            }
        }
    }

    /// Delivered quietly to Notification Center: asking macOS for leave to interrupt
    /// would itself be a box nobody is there to answer. The window is the question.
    private func post(_ title: String, _ body: String) {
        let center = UNUserNotificationCenter.current()
        center.requestAuthorization(options: [.alert, .sound, .provisional]) { granted, _ in
            guard granted else { return }
            let content = UNMutableNotificationContent()
            content.title = title
            content.body = body
            content.sound = .default
            center.add(UNNotificationRequest(identifier: "deban-still-there", content: content, trigger: nil))
        }
    }

    /// The mark in the menu bar. The app gives the real one; a check looks instead, and puts
    /// nothing on the screen.
    var showMark: (Bool) -> Void = { _ in }
    var markLanguage: (String) -> Void = { _ in }
    var soundWord: (Word) -> Void = { _ in }  // the app's to answer: only it asks macOS anything
    var questionPending: () -> Void = {}  // "keep recording" is offered in the mark's menu

    /// The service has ended, however it ended: nothing is being recorded any more.
    func serviceGone() {
        showMark(false)
        indicate(false)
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
        if recording && !broughtForward && !windowless { policy(.regular) }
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

    private func tellPage(_ script: String) {
        (webview as? WKWebView)?.evaluateJavaScript(script, completionHandler: nil)
    }

    func attach(_ window: NSWindow, _ webview: NSView, showing: Bool) {
        self.window = window
        self.webview = webview
        // Only what reaches this app: nothing elsewhere on the computer is watched.
        watching = NSEvent.addLocalMonitorForEvents(matching: [.leftMouseDown, .rightMouseDown, .otherMouseDown,
                                                               .keyDown, .scrollWheel]) { [weak self] event in
            self?.noted(event.window)
            return event
        }
        NotificationCenter.default.addObserver(self, selector: #selector(cameToFront),
                                               name: NSApplication.didBecomeActiveNotification, object: nil)
        if background && showing { comeForSetUp() }
        DistributedNotificationCenter.default().addObserver(self, selector: #selector(openForPlugin), name: Self.asked,
                                                            object: nil, suspensionBehavior: .deliverImmediately)
    }

    /// First use, or a permission: Deban's own window, which does not make it the person's.
    private func comeForSetUp() {
        settingUp = true
        policy(.regular)
        unhide()
        for seconds in Self.looks {
            RunLoop.main.add(Timer(timeInterval: seconds, repeats: false) { [weak self] _ in self?.stayUp() },
                             forMode: .common)
        }
    }

    /// The window Deban puts up at launch is really on the screen, not hidden with the app.
    private func stayUp() {
        guard settingUp, !byPerson, let window, hidden() else { return }
        unhide()
        window.makeKeyAndOrderFront(nil)
        window.makeFirstResponder(webview)
        NSApp.activate(ignoringOtherApps: true)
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
            again?.invalidate()  // something is wanted in it again
            again = nil
            askedAt = now()
            // The window of first use, or of a permission, is up in its own right: a card on
            // it does not make it one that goes away with the card.
            if !settingUp && (!window.isVisible || hidden()) { broughtForward = true; used = false }
            unhide()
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

    /// Only a window that came by itself and that the person has not used. One they are
    /// pointing at is looked at again, not given up.
    private func putAwayIfLeft() {
        again?.invalidate()
        again = nil
        guard broughtForward, !used else { return }
        if pointerOn() {
            let timer = Timer(timeInterval: Self.lookAgain, repeats: false) { [weak self] _ in self?.putAwayIfLeft() }
            RunLoop.main.add(timer, forMode: .common)
            again = timer
            return
        }
        asking = false
        putAway()
    }

    /// The person switched to Deban themselves, with Command-Tab say: it is theirs to read.
    @objc private func cameToFront() {
        if now().timeIntervalSince(askedAt) > Self.ownActivation { used = true }
    }

    /// The person did something in a window of this app.
    func noted(_ place: NSWindow?) {
        if let place, place === window { used = true }
    }

    /// Nothing is left to do in the window Deban put up for the plugin: away with it,
    /// unless a question is still on it or the person has opened Deban meanwhile.
    func setupDone() {
        noteSetUp()
        guard background, settingUp, !byPerson, !asking, !lacking else { return }
        settingUp = false
        putAway()
    }

    /// The person is using the window Deban put up: an ordinary app from here on.
    func adopt() {
        guard background else { return }
        byPerson = true
        ordinary = true
        broughtForward = false
        policy(.regular)
    }

    /// The person opened Deban, from the Finder, Launchpad or the Dock. While a meeting
    /// of the plugin's records, that is a look at it: closing the window puts Deban back.
    /// Otherwise it is theirs from here on.
    func opened() {
        broughtForward = false
        guard background else { return }
        policy(.regular)
        if recording {
            tellPage("window.dispatchEvent(new Event('deban-show-meeting'))")
        } else {
            byPerson = true
            ordinary = true
            tell?("person")
        }
    }

    /// Closing the window while it asks answers no.
    func windowClosed() {
        settingUp = false
        guard asking else { return }
        asking = false
        if broughtForward { putAway() }
        tellPage("window.dispatchEvent(new Event('deban-window-closed'))")
    }

    /// Deban is already running and this copy is about to end.
    static func handOver(arguments: [String], activate: () -> Void) {
        guard arguments.contains(flag) else { activate(); return }
        DistributedNotificationCenter.default().postNotificationName(asked, object: nil, userInfo: nil,
                                                                     deliverImmediately: true)
    }
}

/// The mark in the menu bar while a meeting records or is paused, for every meeting. It asks
/// nobody's leave, and nothing a connected app can send takes it down. Its menu ends the
/// meeting and saves it, and answers "is it still going".
final class RecordingMark: NSObject {
    private var item: NSStatusItem?
    private var language = RecordingMark.preferred
    private var asked = false
    var onEnd: () -> Void = {}
    var onStill: () -> Void = {}

    private static var preferred: String {
        let first = Locale.preferredLanguages.first ?? "en"
        if first.hasPrefix("zh-Hant") { return "zh-Hant" }
        return ["zh", "ja"].first { first.hasPrefix($0) } ?? "en"
    }

    static func words(_ language: String) -> (meeting: String, end: String, still: String) {
        switch language {
        case "zh": return ("会议进行中", "结束并保存", "继续录")
        case "zh-Hant": return ("會議進行中", "結束並儲存", "繼續錄")
        case "ja": return ("会議中", "終了して保存", "録音を続ける")
        default: return ("Meeting in progress", "End and save", "Keep recording")
        }
    }

    func speak(_ language: String) {
        self.language = language
        item?.menu = menu()
    }

    func question() {
        asked = true
        item?.menu = menu()
    }

    private func menu() -> NSMenu {
        let words = Self.words(language)
        let menu = NSMenu()
        menu.autoenablesItems = false
        let title = menu.addItem(withTitle: "\(Orca.appName) · \(words.meeting)", action: nil, keyEquivalent: "")
        title.isEnabled = false
        menu.addItem(.separator())
        if asked {
            menu.addItem(withTitle: words.still, action: #selector(still), keyEquivalent: "").target = self
        }
        menu.addItem(withTitle: words.end, action: #selector(end), keyEquivalent: "").target = self
        return menu
    }

    @objc private func end() { onEnd() }

    @objc private func still() {
        asked = false
        item?.menu = menu()
        onStill()
    }

    func show(_ on: Bool) {
        guard on else {
            item.map { NSStatusBar.system.removeStatusItem($0) }
            item = nil
            asked = false
            return
        }
        guard item == nil else { return }
        let made = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        made.button?.image = NSImage(systemSymbolName: "record.circle.fill", accessibilityDescription: Orca.appName)
        made.button?.toolTip = Orca.appName
        made.behavior = []  // not one the person can drag out of the menu bar by mistake
        made.menu = menu()
        item = made
    }
}
