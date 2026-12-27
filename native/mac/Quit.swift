import AppKit
import WebKit

/// Quitting waits for the service to write what it holds only in memory. Quit from
/// the menu, ⌘Q, logging out, restarting and shutting down all come this way.
///
/// The app keeps a pipe open to the service. A line on it asks the service to save
/// and exit; the pipe closing, when the app is gone by any other road, does the same.
/// The service is never killed. When speech is still to be written down, the person
/// says whether to wait for it; "now" on the pipe says not to.
final class QuitAfterSaving: NSObject {
    private let service: Process
    private let line = Pipe()
    private let statusKey: String  // reads only what decides the question
    private var quitting = false
    private var answered = false
    /// A service that never finishes must not hold up logging out for ever: this long
    /// without anything more getting written and the app leaves it to finish alone.
    static let patience: TimeInterval = 300
    /// After "quit now", how long the recording is waited for before the app leaves.
    static let lastWait: TimeInterval = 30
    private var panel: NSPanel?
    private var label: NSTextField?
    private var button: NSButton?
    private var words: [String] = []
    private var left = -1
    private var progressed = Date()
    private var hurried = false
    private var port: UInt16 = 0

    // What is put to the user. A check can answer these itself.
    // The answer is the number of the button, in the order given.
    var confirm: (_ title: String, _ message: String, _ buttons: [String], _ answer: @escaping (Int) -> Void) -> Void = QuitAfterSaving.ask
    var reply: (Bool) -> Void = { NSApp.reply(toApplicationShouldTerminate: $0) }

    // Still working: the question, what happens if you quit, quit, cancel. Then: saving,
    // and what is added to the question when another meeting is running. Then, when
    // speech is still to be written down (%d stretches of it): what happens either way,
    // wait, quit now, what is shown while waiting, and the button shown with it.
    static let wording = [
        "en": ["The meeting is still being processed", "If you quit now, the recording and transcript are kept. The summary will be made the next time Deban opens.", "Quit", "Cancel", "Saving the recording…", "The meeting now in progress will also end.",
               "Pieces of speech not written down yet: %d. Wait, and Deban quits when they are in the transcript. Quit now, and they are not; what is already written and the recording are kept. The summary will be made the next time Deban opens.",
               "Finish, Then Quit", "Quit Now", "Pieces of speech not written down yet: %d. Deban quits when they are done.", "Quit Now (What Is Left Is Lost)"],
        "ja": ["会議の処理がまだ終わっていません", "今終了しても、録音と文字起こしは保存されます。要約は次に Deban を開いたときに作成します。", "終了", "キャンセル", "録音を保存しています…", "現在進行中の会議も終了します。",
               "まだ書き起こしていない音声が %d 件あります。「処理してから終了」を選ぶと、文字起こしに入れてから終了します。「今すぐ終了」を選ぶと、この分は文字起こしに入りません。書き起こし済みの内容と録音は保存されます。要約は次に Deban を開いたときに作成します。",
               "処理してから終了", "今すぐ終了", "まだ書き起こしていない音声が %d 件あります。終わると Deban は終了します。", "今すぐ終了する（残りは失われます）"],
        "zh": ["会议还在整理", "现在退出，录音和转写会保留；总结在下次打开 Deban 时补做。", "退出", "取消", "正在保存录音…", "正在开的这场会也会结束。",
               "还有 %d 段话没写下来。选“等处理完再退出”，写进转写后退出；选“现在退出”，这些话不会出现在转写里，已经写下来的内容和录音会保留。总结在下次打开 Deban 时补做。",
               "等处理完再退出", "现在退出", "还剩 %d 段话没写下来，处理完 Deban 就退出。", "现在退出（丢掉没写下来的部分）"],
        "zh-Hant": ["會議還在整理", "現在結束，錄音和逐字稿會保留；摘要在下次開啟 Deban 時補做。", "結束", "取消", "正在儲存錄音…", "正在開的這場會議也會結束。",
               "還有 %d 段話沒有寫下來。選「處理完再結束」，寫進逐字稿後結束；選「現在結束」，這些話不會出現在逐字稿裡，已經寫下來的內容和錄音會保留。摘要在下次開啟 Deban 時補做。",
               "處理完再結束", "現在結束", "還剩 %d 段話沒有寫下來，處理完 Deban 就會結束。", "現在結束（沒寫下來的部分會遺失）"],
    ]

    /// Call before the process starts: it gives the service its end of the pipe.
    init(service: Process, environment: inout [String: String], statusKey: String) {
        self.statusKey = statusKey
        self.service = service
        super.init()
        service.standardInput = line
        environment["MC_PARENT_PIPE"] = "1"
        _ = fcntl(line.fileHandleForWriting.fileDescriptor, F_SETNOSIGPIPE, 1)
    }

    /// Call once the process has started: the lines it reads before anything else.
    /// The pipe stays open afterwards.
    func send(_ lines: [String]) throws {
        try line.fileHandleForWriting.write(contentsOf: Data(lines.map { $0 + "\n" }.joined().utf8))
    }

    func shouldTerminate(port: UInt16) -> NSApplication.TerminateReply {
        if quitting { return .terminateLater }
        guard service.isRunning else { return .terminateNow }
        quitting = true
        self.port = port
        status { [weak self] archiving, inMeeting, language, unfinished in
            guard let self else { return }
            let words = Self.wording[FilePanels.language(language)]!
            self.words = words
            let also = inMeeting ? "\n" + words[5] : ""
            let cancel = { self.quitting = false; self.reply(false) }
            if let unfinished, unfinished > 0 {
                self.confirm(words[0], String(format: words[6], unfinished) + also, [words[7], words[8], words[3]]) { choice in
                    if choice == 0 { self.save(now: false) } else if choice == 1 { self.save(now: true) } else { cancel() }
                }
            } else if archiving {
                self.confirm(words[0], words[1] + also, [words[2], words[3]]) { choice in
                    if choice == 0 { self.save(now: false) } else { cancel() }
                }
            } else {
                self.save(now: false)
            }
        }
        return .terminateLater
    }

    private func status(_ answer: @escaping (_ archiving: Bool, _ inMeeting: Bool, _ language: String, _ unfinished: Int?) -> Void) {
        var request = URLRequest(url: URL(string: "http://127.0.0.1:\(port)/api/shell/status")!)
        request.timeoutInterval = 2
        request.setValue("Deban-Shell \(statusKey)", forHTTPHeaderField: "Authorization")
        URLSession.shared.dataTask(with: request) { data, _, _ in
            let fields = data.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] } ?? [:]
            let chosen = fields["ui_lang"] as? String
            let language = (chosen?.isEmpty == false ? chosen : nil) ?? Locale.preferredLanguages.first ?? "en"
            let archiving = !((fields["archiving"] as? [Any]) ?? []).isEmpty
            let inMeeting = ["recording", "paused"].contains(fields["state"] as? String ?? "")
            let unfinished = (fields["unfinished"] as? NSNumber)?.intValue
            Self.onMain { answer(archiving, inMeeting, language, unfinished) }
        }.resume()
    }

    private func tell(_ word: String) {
        try? line.fileHandleForWriting.write(contentsOf: Data((word + "\n").utf8))
    }

    private func save(now: Bool) {
        progressed = Date()
        // Only said when there is something to wait for.
        Self.after(0.7) { [weak self] in
            guard let self, self.service.isRunning, !self.answered else { return }
            self.show(self.words[4])
            self.follow()
        }
        if now { hurry() } else { tell("quit") }
        DispatchQueue.global(qos: .userInitiated).async { [service, weak self] in
            service.waitUntilExit()
            Self.onMain { self?.leave() }
        }
    }

    @objc private func hurry() {
        if hurried { return }
        hurried = true
        button?.isHidden = true
        label?.stringValue = words[4]
        tell("now")
        Self.after(Self.lastWait) { [weak self] in self?.leave() }
    }

    /// Once a second while waiting: what is left, and whether it is still going down.
    private func follow() {
        if answered || hurried { return }
        status { [weak self] _, _, _, unfinished in
            guard let self, !self.answered, !self.hurried else { return }
            if let unfinished, unfinished != self.left {
                self.left = unfinished
                self.progressed = Date()
                self.label?.stringValue = unfinished > 0 ? String(format: self.words[9], unfinished) : self.words[4]
                self.button?.isHidden = unfinished == 0
            }
            if Date().timeIntervalSince(self.progressed) > Self.patience { self.leave() }
            Self.after(1) { [weak self] in self?.follow() }
        }
    }

    private func leave() {
        if answered { return }
        answered = true
        reply(true)
    }

    // Not the main dispatch queue: a quit asked for from a block on that queue would
    // wait for blocks that cannot run until it returns.
    static func onMain(_ block: @escaping () -> Void) {
        CFRunLoopPerformBlock(CFRunLoopGetMain(), CFRunLoopMode.commonModes.rawValue, block)
        CFRunLoopWakeUp(CFRunLoopGetMain())
    }

    private static func after(_ seconds: TimeInterval, _ block: @escaping () -> Void) {
        onMain { RunLoop.main.add(Timer(timeInterval: seconds, repeats: false) { _ in block() }, forMode: .common) }
    }

    private func show(_ text: String) {
        let panel = NSPanel(contentRect: NSRect(x: 0, y: 0, width: 380, height: 150), styleMask: [.titled],
                            backing: .buffered, defer: false)
        panel.title = "Deban"
        let spinner = NSProgressIndicator(frame: NSRect(x: 24, y: 93, width: 24, height: 24))
        spinner.style = .spinning
        spinner.startAnimation(nil)
        let label = NSTextField(wrappingLabelWithString: text)
        label.frame = NSRect(x: 60, y: 62, width: 300, height: 68)
        let button = NSButton(title: words[10], target: self, action: #selector(hurry))
        button.frame = NSRect(x: 60, y: 16, width: 300, height: 30)
        button.isHidden = true
        panel.contentView?.addSubview(spinner)
        panel.contentView?.addSubview(label)
        panel.contentView?.addSubview(button)
        panel.center()
        panel.level = .floating
        panel.makeKeyAndOrderFront(nil)
        self.panel = panel
        self.label = label
        self.button = button
    }

    static func ask(_ title: String, _ message: String, _ buttons: [String], _ answer: @escaping (Int) -> Void) {
        let alert = NSAlert()
        alert.messageText = title
        alert.informativeText = message
        for button in buttons { alert.addButton(withTitle: button) }
        NSApp.activate(ignoringOtherApps: true)
        answer(alert.runModal().rawValue - NSApplication.ModalResponse.alertFirstButtonReturn.rawValue)
    }
}
