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
    /// Another start has the lock: an app that stayed only to say its service died leaves.
    static let replaced = Notification.Name("\(Bundle.main.bundleIdentifier ?? "app.deban.desktop").replaced-dead")
    /// Where this build keeps the lock that lets one of it run.
    static let supportFolder = Bundle.main.object(forInfoDictionaryKey: "DebanSupportFolder") as? String ?? "Deban-Desktop"
    /// Anything on this computer can post that notification: passed on this often at most.
    static let every: TimeInterval = 5
    /// The service's words, as app/shell.py writes them after "@deban ".
    enum Word: String {
        case show, hide, keep, recording, textonly, paused, idle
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
        // The plugin's page about recording sound: say again whether it may, ask, or open the settings.
        case soundCheck = "sound-check", soundAskMicrophone = "sound-ask-microphone", soundAskComputer = "sound-ask-computer"
        case soundOpenMicrophone = "sound-open-microphone", soundOpenComputer = "sound-open-computer"
    }

    /// What went wrong, said where no window does: the mark in the menu bar turns to a warning
    /// with the title as its line, and a quiet notification says it once. The service names one
    /// (app/lifecycle.py), and "crash" is the app's own, for when the service is gone.
    static let faults: [String: [String: (title: String, body: String)]] = [
        "start": [
            "en": ("{app} could not start", "Open the Orca panel to see why and try again."),
            "zh": ("{app} 启动失败", "打开 Orca 面板看原因，可以在那里重试。"),
            "zh-Hant": ("{app} 啟動失敗", "打開 Orca 面板看原因，可以在那裡重試。"),
            "ja": ("{app} を起動できませんでした", "Orca のパネルで原因を確認し、もう一度お試しください。"),
        ],
        "mic": [
            "en": ("Your microphone is not being recorded", "What you say is not being captured. See the Orca panel."),
            "zh": ("没录到麦克风", "您自己说的话没有录进来。请看 Orca 面板。"),
            "zh-Hant": ("沒錄到麥克風", "您自己說的話沒有錄進來。請看 Orca 面板。"),
            "ja": ("マイクの音声が録音できていません", "ご自身の発言が取り込まれていません。Orca のパネルを確認してください。"),
        ],
        "computer": [
            "en": ("The computer’s sound is not being recorded", "What others say may be missing. See the Orca panel."),
            "zh": ("没录到电脑声音", "别人说的话可能没有录进来。请看 Orca 面板。"),
            "zh-Hant": ("沒錄到電腦聲音", "別人說的話可能沒有錄進來。請看 Orca 面板。"),
            "ja": ("コンピューターの音声が録音できていません", "相手の発言が欠けている可能性があります。Orca のパネルを確認してください。"),
        ],
        "room": [
            "en": ("Not recording: the disk is nearly full", "The transcript goes on. Free up disk space."),
            "zh": ("磁盘快满了，没有在录音", "文字还在记。请腾出磁盘空间。"),
            "zh-Hant": ("磁碟快滿了，沒有在錄音", "逐字稿還在記。請騰出磁碟空間。"),
            "ja": ("ディスクの空きがないため、録音していません", "文字起こしは続いています。ディスクの空き容量を増やしてください。"),
        ],
        "still": [
            "en": ("Is the meeting still going?", "Click {app}'s icon in the menu bar to answer."),
            "zh": ("会议还在开吗？", "点菜单栏里 {app} 的图标回答。"),
            "zh-Hant": ("會議還在開嗎？", "按選單列裡 {app} 的圖示回答。"),
            "ja": ("会議はまだ続いていますか？", "メニューバーの {app} のアイコンから答えてください。"),
        ],
        "held": [
            "en": ("A recording is still waiting to be written", "Free up disk space, and don't shut down until it is written."),
            "zh": ("有录音还没写出来", "请腾出磁盘空间，写好之前不要关机。"),
            "zh-Hant": ("有錄音還沒寫出來", "請騰出磁碟空間，寫好之前不要關機。"),
            "ja": ("まだ書き出せていない録音があります", "ディスクの空き容量を増やし、書き出しが終わるまでシステム終了しないでください。"),
        ],
        "lines": [
            "en": ("The transcript can’t be written to disk", "{app} keeps trying. Check the disk space."),
            "zh": ("文字写不进磁盘", "{app} 正在重试。请检查磁盘空间。"),
            "zh-Hant": ("逐字稿寫不進磁碟", "{app} 正在重試。請檢查磁碟空間。"),
            "ja": ("文字起こしを書き込めません", "{app} が再試行しています。ディスクの空き容量を確認してください。"),
        ],
        "lost": [
            "en": ("A recording could not be saved", "See that meeting in the Orca panel."),
            "zh": ("有一场录音没能保存", "请在 Orca 面板里看那场会议。"),
            "zh-Hant": ("有一場錄音沒能儲存", "請在 Orca 面板裡看那場會議。"),
            "ja": ("保存できなかった録音があります", "Orca のパネルでその会議を確認してください。"),
        ],
        "cut": [
            "en": ("The meeting ended: no sound was coming in", "{app} ended it. What was recorded before that is kept."),
            "zh": ("收不到声音，会议已结束", "{app} 结束了这场会议。结束前记下的内容还在。"),
            "zh-Hant": ("收不到聲音，會議已結束", "{app} 結束了這場會議。結束前記下的內容還在。"),
            "ja": ("音声が届かなくなったため、会議を終了しました", "{app} が会議を終了しました。それまでに記録した内容は残っています。"),
        ],
        "ended": [
            "en": ("The meeting was ended and saved", "Nobody answered, so {app} ended it. You can find it in the Orca panel."),
            "zh": ("会议已自动结束并保存", "没有人回答，所以 {app} 结束了这场会议。可以在 Orca 面板里看。"),
            "zh-Hant": ("會議已自動結束並儲存", "沒有人回答，所以 {app} 結束了這場會議。可以在 Orca 面板裡看。"),
            "ja": ("会議を自動で終了して保存しました", "応答がなかったため、{app} が会議を終了しました。Orca のパネルで確認できます。"),
        ],
        "away": [
            "en": ("The Orca plugin disconnected, the meeting goes on", "Use {app}'s icon in the menu bar to end and save it."),
            "zh": ("Orca 插件断开了，会议还在进行", "点菜单栏里 {app} 的图标，可以结束并保存。"),
            "zh-Hant": ("Orca 外掛程式斷線了，會議還在進行", "按選單列裡 {app} 的圖示，可以結束並儲存。"),
            "ja": ("Orca プラグインとの接続が切れました。会議は続いています", "メニューバーの {app} のアイコンから、終了して保存できます。"),
        ],
        "crash": [
            "en": ("{app} stopped unexpectedly", "Restart the recorder from the Orca panel."),
            "zh": ("{app} 意外停止了", "请在 Orca 面板里重新启动录音程序。"),
            "zh-Hant": ("{app} 意外停止了", "請在 Orca 面板裡重新啟動錄音程式。"),
            "ja": ("{app} が予期せず停止しました", "Orca のパネルから録音プログラムを再起動してください。"),
        ],
    ]
    /// Over and done with: "OK" in the menu puts these aside.
    static let putAside: Set<String> = ["ended", "cut", "lost", "away", "crash"]
    /// Beside these the menu offers to open Deban: its window has what mends them, and it
    /// comes only on that click.
    static let opens: Set<String> = ["start", "crash"]
    /// Each kind of notification under its own name: a later one does not take its place.
    static func noteID(_ title: String) -> String { "deban-" + title }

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
        .beganEnglish: ("Recording started", "{app} is recording. Its icon is in the menu bar while it does."),
        .beganChinese: ("开始录音了", "{app} 正在录音。录音时菜单栏会有它的图标。"),
        .beganTraditional: ("開始錄音了", "{app} 正在錄音。錄音時選單列會有它的圖示。"),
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
    private(set) var byPerson = false {    // opened from the Dock or the app: never left on its own
        didSet { if byPerson && !oldValue { noteOpened() } }
    }
    // From the run loop, not the main queue: see QuitAfterSaving.onMain. A check looks instead.
    var leave: () -> Void = { NSApp.perform(#selector(NSApplication.terminate(_:)), with: nil, afterDelay: 0) }
    lazy var notify: (_ title: String, _ body: String) -> Void = { [weak self] title, body in self?.post(title, body) }

    /// Beside the plugin's copy: which run of it the person has opened. The plugin does not end
    /// that one, also when it cannot ask it (worker/deban/install.mjs).
    static func openedMark(bundle: String) -> URL {
        URL(fileURLWithPath: bundle).deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("opened-by-person")
    }
    lazy var noteOpened: () -> Void = { [weak self] in
        guard let self, self.keptByPlugin else { return }
        try? "\(getpid())".write(to: Orca.openedMark(bundle: Bundle.main.bundlePath), atomically: true, encoding: .utf8)
    }
    /// At a start, by the one that holds the lock: what was noted was about an earlier run.
    func forgetOpened() {
        if keptByPlugin { try? FileManager.default.removeItem(at: Orca.openedMark(bundle: Bundle.main.bundlePath)) }
    }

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
                // Here, where it is read, and not when the screen gets to it.
                if [.recording, .textonly, .paused, .idle].contains(word) { holdSound(word == .paused) }
                found.append(word)
            } else if let text, ["fault-", "mark-", "note-", "speak-"].contains(where: { text.hasPrefix("@deban " + $0) }) {
                faulted(String(text.dropFirst(7)))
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
        case .recording: showMark(true); markPaused(false); markTextOnly(false); indicate(true)
        case .textonly: showMark(true); markPaused(false); markTextOnly(true); indicate(true)
        case .paused: showMark(true); markPaused(true); indicate(true)
        case .idle: showMark(false); indicate(false)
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
            center.add(UNNotificationRequest(identifier: Orca.noteID(title), content: content, trigger: nil))
        }
    }

    /// The mark in the menu bar. The app gives the real one; a check looks instead, and puts
    /// nothing on the screen.
    var showMark: (Bool) -> Void = { _ in }
    /// Whether the capture is to send nothing: the meeting is paused. The mark beside the pipe
    /// says so too, but cannot be made on a full disk.
    var holdSound: (Bool) -> Void = { _ in }
    var markPaused: (Bool) -> Void = { _ in }
    var markTextOnly: (Bool) -> Void = { _ in }  // the sound has stopped for lack of room, the text goes on
    var markLanguage: (String) -> Void = { _ in }
    var soundWord: (Word) -> Void = { _ in }  // the app's to answer: only it asks macOS anything
    var questionPending: () -> Void = {}  // "keep recording" is offered in the mark's menu
    /// The mark's warning: the line for its menu, nil when nothing is wrong; whether "OK"
    /// there puts it aside; and whether the menu offers to open Deban.
    var showFault: (_ title: String?, _ putAside: Bool, _ open: Bool) -> Void = { _, _, _ in }
    /// A "fault-...", "mark-..." or "note-..." line, read off the service's output. A check takes
    /// it at once.
    lazy var faulted: (String) -> Void = { [weak self] line in DispatchQueue.main.async { self?.warn(line) } }
    private(set) var dead = false  // the service is gone, and this app stays only to say so

    /// "fault-<code>-<language>": on the mark and in a notification. "mark-...": said already,
    /// on the mark alone. "note-...": in a notification alone, the mark saying something more
    /// pressing, or nothing lasting being wrong. "fault-none": nothing is wrong any more.
    func warn(_ line: String) {
        // "speak-<language>": the language changed with a meeting going.
        if line.hasPrefix("speak-") { markLanguage(String(line.dropFirst(6))); return }
        let parts = line.split(separator: "-", maxSplits: 2).map(String.init)
        if parts.count == 2 && parts[1] == "none" { showFault(nil, false, false); return }
        guard parts.count == 3, let words = Self.faults[parts[1]]?[parts[2]] else { return }
        let title = words.title.replacingOccurrences(of: "{app}", with: Self.appName)
        if parts[0] != "note" {
            markLanguage(parts[2])
            showFault(title, Self.putAside.contains(parts[1]), Self.opens.contains(parts[1]))
        }
        if parts[0] != "mark" { notify(title, words.body.replacingOccurrences(of: "{app}", with: Self.appName)) }
    }

    /// Told to end from outside (a SIGTERM: the plugin ending a recorder that answers nothing,
    /// or anything else). With something only in memory it stays and says so; a computer
    /// being shut down is not held up.
    func toldToEnd(holds: Bool, poweringOff: Bool, _ go: () -> Void) {
        if holds && !poweringOff { warn("fault-held-" + RecordingMark.preferred) } else { go() }
    }

    /// The service ended though nobody asked it to, in a copy with no window to say so in.
    func crashed() {
        guard !dead else { return }
        dead = true
        warn("fault-crash-" + RecordingMark.preferred)
    }

    /// The service has ended, however it ended: nothing is being recorded any more.
    func serviceGone() {
        showMark(false)
        showFault(nil, false, false)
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
        if background && showing {
            placeAside(window)
            comeForSetUp()
        }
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

    /// Where the window goes when it comes for the plugin: small, and on the side away from
    /// the pointer, which is at the panel the person has just clicked in. The panel shows
    /// the four digits this window asks to be compared with.
    static func aside(_ visible: NSRect, pointer: NSPoint) -> NSRect {
        let width = min(680, (visible.width / 2).rounded(.down)), height = min(720, visible.height)
        return NSRect(x: pointer.x >= visible.midX ? visible.minX : visible.maxX - width,
                      y: (visible.midY - height / 2).rounded(.down), width: width, height: height)
    }
    lazy var placeAside: (NSWindow) -> Void = { [weak self] window in
        let pointer = NSEvent.mouseLocation
        guard let screen = NSScreen.screens.first(where: { $0.frame.contains(pointer) }) ?? window.screen ?? NSScreen.main
        else { return }
        if self?.ownPlace == nil { self?.ownPlace = window.frame }
        window.setFrame(Orca.aside(screen.visibleFrame, pointer: pointer), display: true)
    }
    private var ownPlace: NSRect?  // where the window was before it was put aside

    private func ask(_ wanted: Bool) {
        guard let window else { return }
        asking = wanted
        if wanted {
            // Not one the person has on the screen, or has made theirs.
            if background && !byPerson && (!window.isVisible || hidden()) { placeAside(window) }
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
        // Opened from the Dock or the app, it is the window it would have been.
        if let ownPlace, let window, !window.isVisible { window.setFrame(ownPlace, display: false) }
        ownPlace = nil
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
/// nobody's leave, and nothing a connected app can send takes it down. Paused, it has
/// another shape and says so, and its menu goes on with the meeting. The menu ends the
/// meeting and saves it, and answers "is it still going". Where no window says what went
/// wrong it turns into a warning with a line why, also with nothing recording.
final class RecordingMark: NSObject {
    private var item: NSStatusItem?
    private var language = RecordingMark.preferred
    private var asked = false
    private var recording = false, paused = false, soundStopped = false
    private var fault: (title: String, putAside: Bool, open: Bool)?
    var onEnd: () -> Void = {}
    var onResume: () -> Void = {}
    var onStill: () -> Void = {}
    var onSeen: () -> Void = {}
    var onOpen: () -> Void = {}
    /// The item in the menu bar. A check gives none, and reads the menu.
    var make: () -> NSStatusItem? = { NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength) }

    static var preferred: String {
        let first = Locale.preferredLanguages.first ?? "en"
        if first.hasPrefix("zh-Hant") { return "zh-Hant" }
        return ["zh", "ja"].first { first.hasPrefix($0) } ?? "en"
    }

    // "Paused" and "Resume" are the window's own words for them (ui/src/i18n.js). The last,
    // for no sound kept, stopped or never begun, goes by the "room" warning's words.
    static func words(_ language: String) -> (meeting: String, end: String, still: String, seen: String, open: String,
                                              paused: String, resume: String, textOnly: String) {
        let app = Orca.appName
        switch language {
        case "zh": return ("会议进行中", "结束并保存", "继续录", "知道了", "打开 \(app)", "已暂停", "继续", "没有在录音，文字还在记")
        case "zh-Hant": return ("會議進行中", "結束並儲存", "繼續錄", "知道了", "打開 \(app)", "已暫停", "繼續", "沒有在錄音，逐字稿還在記")
        case "ja": return ("会議中", "終了して保存", "録音を続ける", "閉じる", "\(app) を開く", "一時停止中", "再開", "録音していません。文字起こしは続いています")
        default: return ("Meeting in progress", "End and save", "Keep recording", "OK", "Open \(app)", "Paused", "Resume", "Not recording, the transcript goes on")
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

    func menu() -> NSMenu {
        let words = Self.words(language)
        let menu = NSMenu()
        menu.autoenablesItems = false
        let now = paused ? words.paused : soundStopped ? words.textOnly : words.meeting
        let title = menu.addItem(withTitle: recording ? "\(Orca.appName) · \(now)" : Orca.appName,
                                 action: nil, keyEquivalent: "")
        title.isEnabled = false
        if let fault { menu.addItem(withTitle: fault.title, action: nil, keyEquivalent: "").isEnabled = false }
        menu.addItem(.separator())
        if recording && paused {
            menu.addItem(withTitle: words.resume, action: #selector(goOn), keyEquivalent: "").target = self
        }
        if recording && asked {
            menu.addItem(withTitle: words.still, action: #selector(still), keyEquivalent: "").target = self
        }
        if recording {
            menu.addItem(withTitle: words.end, action: #selector(end), keyEquivalent: "").target = self
        }
        if fault?.open == true {
            menu.addItem(withTitle: words.open, action: #selector(openApp), keyEquivalent: "").target = self
        }
        if fault?.putAside == true {
            menu.addItem(withTitle: words.seen, action: #selector(seen), keyEquivalent: "").target = self
        }
        return menu
    }

    @objc private func end() { onEnd() }

    @objc private func goOn() { onResume() }

    @objc private func still() {
        asked = false
        item?.menu = menu()
        onStill()
    }

    @objc private func seen() { onSeen() }

    @objc private func openApp() { onOpen() }

    func show(_ on: Bool) {
        recording = on
        if !on { asked = false; paused = false; soundStopped = false }
        refresh()
    }

    func pause(_ on: Bool) {
        paused = on
        if on { asked = false }  // nothing is piling up: "keep recording" is not asked of a pause
        refresh()
    }

    func textOnly(_ on: Bool) {
        soundStopped = on
        refresh()
    }

    /// The shape in the menu bar, so that a pause and a warning are told apart without colour.
    var symbol: String {
        fault != nil || (soundStopped && !paused) ? "exclamationmark.triangle.fill"
            : paused ? "pause.circle.fill" : "record.circle.fill"
    }

    func warn(_ title: String?, putAside: Bool, open: Bool = false) {
        fault = title.map { ($0, putAside, open) }
        refresh()
    }

    private func refresh() {
        guard recording || fault != nil else {
            item.map { NSStatusBar.system.removeStatusItem($0) }
            item = nil
            return
        }
        if item == nil {
            item = make()
            item?.behavior = []  // not one the person can drag out of the menu bar by mistake
        }
        let held = paused ? "\(Orca.appName): \(Self.words(language).paused)"
            : soundStopped ? "\(Orca.appName): \(Self.words(language).textOnly)" : Orca.appName
        item?.button?.image = NSImage(systemSymbolName: symbol, accessibilityDescription: held)
        item?.button?.toolTip = fault.map { "\(Orca.appName): \($0.title)" } ?? held
        item?.menu = menu()
    }
}
