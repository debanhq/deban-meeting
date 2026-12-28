import AppKit
import WebKit

/// Quitting waits for the service to write what it holds only in memory. Quit from
/// the menu, ⌘Q, logging out, restarting and shutting down all come this way.
///
/// The app keeps a pipe open to the service. A line on it asks the service to save
/// and exit; the pipe closing, when the app is gone by any other road, does the same.
/// The service is never killed. When speech is still to be written down, the person
/// says whether to wait for it; "now" on the pipe says not to. The app does not give
/// up on unwritten speech by itself: when nothing moves for long, it asks again. No
/// answer about what is unwritten counts as "not known", never as "nothing".
final class QuitAfterSaving: NSObject {
    private let service: Process
    private let line = Pipe()
    private let statusKey: String  // reads only what decides the question
    private var quitting = false
    var underway: Bool { quitting }
    private var answered = false
    /// This long without anything more getting written, and the person is asked again;
    /// with nothing unwritten, the app leaves the service to finish alone.
    var patience: TimeInterval = 300
    /// After "quit now", how long the recording is waited for before the app leaves.
    var lastWait: TimeInterval = 30
    var showsPanel = true  // a check, which shows nothing, turns it off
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

    // 0 still working, 1 what happens if you quit, 2 quit, 3 cancel, 4 saving, 5 added
    // when another meeting is running. When speech is still to be written down (%d
    // stretches of it): 6 what happens either way, 7 wait, 8 quit now; while waiting:
    // 9 what is shown, 10 the button with it. 11 asked when the service did not answer.
    // Asked again when nothing moves: 12 with a count, 13 without, 14 keep waiting.
    // 15 said when a recording of an ended meeting is still only in memory.
    /// The name the system shows for this app, for {app} below.
    static let appName = Bundle.main.object(forInfoDictionaryKey: "CFBundleDisplayName") as? String ?? "Deban Meeting"

    static let wording = [
        "en": ["The meeting is still being processed",
               "If you quit now, what is already in the transcript is kept. An unfinished summary will be made the next time {app} opens.",
               "Quit", "Cancel", "Saving…", "The meeting now in progress will also end.",
               "Pieces of speech not written down yet: %d. “Finish, Then Quit” adds them to the transcript before quitting. With “Quit Now”, they will not be in the transcript; what is already written is kept. An unfinished summary will be made the next time {app} opens.",
               "Finish, Then Quit", "Quit Now", "Pieces of speech not written down yet: %d. {app} quits when they are done.", "Quit Now (What Is Left Is Lost)",
               "{app} did not answer, so there may still be speech not written down. “Finish, Then Quit” writes it down before quitting. With “Quit Now”, anything not yet written is lost.",
               "Pieces of speech not written down yet: %d. Nothing has been written for five minutes. Check the disk space. Keep waiting, or quit now and lose them?",
               "{app} has not answered for five minutes and may have speech still to write down. Keep waiting, or quit now and lose it?",
               "Keep Waiting",
               "A recording hasn’t been written yet because there isn’t enough disk space. Quitting tries once more, and what doesn’t fit may be lost. To keep it, free up disk space first."],
        "ja": ["会議の処理がまだ終わっていません",
               "今終了しても、記録済みの文字起こしは残ります。まだ終わっていないまとめは、次に {app} を開いたときに作成します。",
               "終了", "キャンセル", "保存しています…", "現在進行中の会議も終了します。",
               "まだ記録できていない発言が %d 件あります。「処理してから終了」を選ぶと、文字起こしに入れてから終了します。「今すぐ終了」を選ぶと、この分は文字起こしに入りません。記録済みの内容は残ります。まだ終わっていないまとめは、次に {app} を開いたときに作成します。",
               "処理してから終了", "今すぐ終了", "まだ記録できていない発言が %d 件あります。処理が終わると {app} は終了します。", "今すぐ終了する（残りは失われます）",
               "{app} から応答がないため、まだ記録できていない発言があるかどうか分かりません。「処理してから終了」を選ぶと、記録してから終了します。「今すぐ終了」を選ぶと、まだ記録できていない分は失われます。",
               "まだ記録できていない発言が %d 件あります。5 分間まったく進んでいません。ディスクの空き容量を確認してください。このまま待ちますか？今すぐ終了すると、この分は失われます。",
               "{app} から 5 分間応答がありません。まだ記録できていない発言があるかもしれません。このまま待ちますか？今すぐ終了すると、その分は失われます。",
               "このまま待つ",
               "ディスクの空き容量が足りないため、まだ書き出せていない録音があります。終了時にもう一度書き出しを試みますが、入りきらない分は失われる可能性があります。残すには、先に空き容量を増やしてください。"],
        "zh": ["会议还在整理",
               "现在退出，已经写下来的文字记录会保留；没做完的总结，下次打开 {app} 时补做。",
               "退出", "取消", "正在保存…", "正在开的这场会也会结束。",
               "还有 %d 段话没写下来。选“等处理完再退出”，会先写进文字记录再退出；选“现在退出”，这些话不会出现在文字记录里，已经写下来的内容会保留。没做完的总结，下次打开 {app} 时补做。",
               "等处理完再退出", "现在退出", "还剩 %d 段话没写下来，处理完 {app} 就退出。", "现在退出（丢掉没写下来的部分）",
               "{app} 没有回应，不确定是不是还有话没写下来。选“等处理完再退出”，写完后退出；选“现在退出”，还没写下来的话会丢掉。",
               "还有 %d 段话没写下来，已经 5 分钟没有进展。请检查磁盘空间。继续等，还是现在退出、丢掉这些话？",
               "{app} 已经 5 分钟没有回应，可能还有没写下来的话。继续等，还是现在退出、丢掉没写下来的部分？",
               "继续等",
               "磁盘空间不够，还有录音没写出来。现在退出会再试着写一次，写不下的部分可能会丢失。要保住，请先腾出磁盘空间。"],
        "zh-Hant": ["會議還在整理",
               "現在結束，已經寫下來的逐字稿會保留；沒做完的總結，下次開啟 {app} 時補做。",
               "結束", "取消", "正在儲存…", "正在開的這場會議也會結束。",
               "還有 %d 段話沒有寫下來。選「處理完再結束」，會先寫進逐字稿再結束；選「現在結束」，這些話不會出現在逐字稿裡，已經寫下來的內容會保留。沒做完的總結，下次開啟 {app} 時補做。",
               "處理完再結束", "現在結束", "還剩 %d 段話沒有寫下來，處理完 {app} 就會結束。", "現在結束（沒寫下來的部分會遺失）",
               "{app} 沒有回應，不確定是不是還有話沒寫下來。選「處理完再結束」，寫完後結束；選「現在結束」，還沒寫下來的話會遺失。",
               "還有 %d 段話沒有寫下來，已經 5 分鐘沒有進展。請檢查磁碟空間。繼續等，還是現在結束、放棄這些話？",
               "{app} 已經 5 分鐘沒有回應，可能還有沒寫下來的話。繼續等，還是現在結束、放棄沒寫下來的部分？",
               "繼續等",
               "磁碟空間不足，還有錄音沒寫出來。現在結束會再試著寫一次，寫不下的部分可能會遺失。要保住，請先騰出磁碟空間。"],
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

    /// A word to the running service, any word but the one that ends it.
    func pass(_ word: String) {
        guard !quitting, service.isRunning else { return }
        try? line.fileHandleForWriting.write(contentsOf: Data("\(word)\n".utf8))
    }

    func shouldTerminate(port: UInt16) -> NSApplication.TerminateReply {
        if quitting { return .terminateLater }
        guard service.isRunning else { return .terminateNow }
        quitting = true
        self.port = port
        status { [weak self] archiving, inMeeting, language, unfinished, held in
            guard let self else { return }
            let words = Self.wording[FilePanels.language(language)]!.map { $0.replacingOccurrences(of: "{app}", with: Self.appName) }
            self.words = words
            let waiting = held > 0 ? "\n" + words[15] : ""
            let also = waiting + (inMeeting ? "\n" + words[5] : "")
            let cancel = { self.quitting = false; self.reply(false) }
            let unwritten = { (message: String) in
                self.confirm(words[0], message + also, [words[7], words[8], words[3]]) { choice in
                    if choice == 0 { self.save(now: false) } else if choice == 1 { self.save(now: true) } else { cancel() }
                }
            }
            guard let unfinished else { unwritten(words[11]); return }
            if unfinished > 0 {
                unwritten(String(format: words[6], unfinished))
            } else if archiving || held > 0 {
                let message = archiving ? words[1] + also : words[15] + (inMeeting ? "\n" + words[5] : "")
                self.confirm(words[0], message, [words[2], words[3]]) { choice in
                    if choice == 0 { self.save(now: false) } else { cancel() }
                }
            } else {
                self.save(now: false)
            }
        }
        return .terminateLater
    }

    /// Whether the service holds a recording or lines that ending it would lose. Answered on
    /// the connection's own queue, so that it works with the main one stuck. Not known is no.
    func heldInMemory(port: UInt16, _ answer: @escaping (Bool) -> Void) {
        var request = URLRequest(url: URL(string: "http://127.0.0.1:\(port)/api/shell/status")!)
        request.timeoutInterval = 2
        request.setValue("Deban-Shell \(statusKey)", forHTTPHeaderField: "Authorization")
        URLSession.shared.dataTask(with: request) { data, response, _ in
            let ok = (response as? HTTPURLResponse)?.statusCode == 200
            let fields = (ok ? data : nil).flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] } ?? [:]
            answer(fields["only_in_memory"] as? Bool ?? false)
        }.resume()
    }

    /// `unfinished` is nil when it is not known: the service did not answer as it should.
    private func status(_ answer: @escaping (_ archiving: Bool, _ inMeeting: Bool, _ language: String, _ unfinished: Int?, _ held: Int) -> Void) {
        var request = URLRequest(url: URL(string: "http://127.0.0.1:\(port)/api/shell/status")!)
        request.timeoutInterval = 2
        request.setValue("Deban-Shell \(statusKey)", forHTTPHeaderField: "Authorization")
        URLSession.shared.dataTask(with: request) { data, response, error in
            let ok = (response as? HTTPURLResponse)?.statusCode == 200
            let fields = (ok ? data : nil).flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] } ?? [:]
            let chosen = fields["ui_lang"] as? String
            let language = (chosen?.isEmpty == false ? chosen : nil) ?? Locale.preferredLanguages.first ?? "en"
            let archiving = !((fields["archiving"] as? [Any]) ?? []).isEmpty
            let inMeeting = ["recording", "paused"].contains(fields["state"] as? String ?? "")
            // Nothing listening yet: the service is still starting and holds nothing.
            let starting = (error as? URLError)?.code == .cannotConnectToHost
            let unfinished = starting ? 0 : (fields["unfinished"] as? NSNumber)?.intValue
            let held = (fields["held"] as? NSNumber)?.intValue ?? 0
            Self.onMain { answer(archiving, inMeeting, language, unfinished, held) }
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
            if self.showsPanel { self.show(self.words[4]) }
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
        Self.after(lastWait) { [weak self] in self?.leave() }
    }

    /// Once a second while waiting: what is left, and whether it is still going down.
    private func follow() {
        if answered || hurried { return }
        status { [weak self] _, _, _, unfinished, _ in
            guard let self, !self.answered, !self.hurried else { return }
            if let unfinished, unfinished != self.left {
                self.left = unfinished
                self.progressed = Date()
                self.label?.stringValue = unfinished > 0 ? String(format: self.words[9], unfinished) : self.words[4]
                self.button?.isHidden = unfinished == 0
            }
            if Date().timeIntervalSince(self.progressed) > self.patience { self.stalled() } else { self.followSoon() }
        }
    }

    private func followSoon() {
        Self.after(min(1, patience)) { [weak self] in self?.follow() }
    }

    /// Nothing has moved for a long time. Giving up on unwritten speech is for the
    /// person to say; with nothing unwritten, leaving loses nothing.
    private func stalled() {
        if left == 0 { leave(); return }
        let message = left > 0 ? String(format: words[12], left) : words[13]
        confirm(words[0], message, [words[14], words[8]]) { [weak self] choice in
            guard let self, !self.answered else { return }
            if choice == 1 {
                self.hurry()
            } else {
                self.progressed = Date()
                self.followSoon()
            }
        }
    }

    private func leave() {
        if answered { return }
        answered = true
        if NSApp?.modalWindow != nil { NSApp.abortModal() }  // finished while being asked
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
        panel.title = Self.appName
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
