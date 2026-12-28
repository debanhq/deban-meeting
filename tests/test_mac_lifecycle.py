"""When the Mac app leaves on the service's word, what it tells the service, the
notification about a meeting left running, and that each build keeps to its own
names. native/mac/Orca.swift is compiled with a few lines that ask it; nothing is
shown, posted or sent to a running Deban."""
import json
import os
import pathlib
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import flavor  # noqa: E402

CHECK = """
import AppKit
import WebKit

// A window that only notes what is done to it: nothing is put on the screen.
final class Probe: NSWindow {
    var up = false, putAway = 0
    override var isVisible: Bool { up }
    override var isMiniaturized: Bool { false }
    override func makeKeyAndOrderFront(_ sender: Any?) { up = true }
    override func orderFrontRegardless() { up = true }
    override func orderOut(_ sender: Any?) { if up { putAway += 1 }; up = false }
}
_ = NSApplication.shared
NSApp.setActivationPolicy(.prohibited)

/// Deban started by the plugin with a window in hand: up at launch or not.
func windowed(showing: Bool, _ steps: (Orca, Probe) -> Void) -> [String: Any] {
    let orca = Orca(arguments: ["Deban", "--orca"])
    var left = 0, told: [String] = [], policies: [String] = []
    orca.policy = { policies.append($0 == .regular ? "in" : "out") }
    orca.leave = { left += 1 }
    orca.notify = { _, _ in }
    orca.tell = { told.append($0) }
    let window = Probe(contentRect: NSRect(x: 0, y: 0, width: 10, height: 10), styleMask: [.titled, .closable],
                       backing: .buffered, defer: true)
    window.up = showing
    orca.attach(window, NSView(), showing: showing)
    steps(orca, window)
    RunLoop.main.run(until: Date().addingTimeInterval(0.7))  // putting away settles a moment later
    let before = left
    orca.obey(.gone)  // the plugin has gone quiet and nothing is going on
    return ["leaves": left > before, "told": told, "putAway": window.putAway, "policies": policies]
}
/// As main.swift does when the person closes the window.
func close(_ orca: Orca, _ window: Probe) { orca.windowClosed(); window.orderOut(nil); orca.settle() }

func look(_ arguments: [String], _ steps: (Orca) -> Void) -> [String: Any] {
    let orca = Orca(arguments: arguments)
    var left = 0, notes: [[String]] = [], told: [String] = []
    orca.policy = { _ in }
    orca.leave = { left += 1 }
    orca.notify = { notes.append([$0, $1]) }
    orca.tell = { told.append($0) }
    steps(orca)
    return ["left": left, "told": told, "notes": notes, "byPerson": orca.byPerson]
}
let plugin = ["Deban", "--orca"]
var out: [String: Any] = [:]
// The one-time file the plugin names at the start, handed to the service; nothing from
// an environment Deban happened to be started with.
func handed(_ arguments: [String], _ inherited: String? = nil) -> String {
    var environment: [String: String] = [:]
    environment["MC_ORCA_PAIR"] = inherited
    Orca(arguments: arguments).prepare(service: Process(), environment: &environment)
    return environment["MC_ORCA_PAIR"] ?? ""
}
out["named"] = handed(["Deban", "--orca", "--orca-pair=" + String(repeating: "a", count: 32)])
out["named badly"] = handed(["Deban", "--orca", "--orca-pair=../x"])
out["named, not for the plugin"] = handed(["Deban", "--orca-pair=" + String(repeating: "a", count: 32)])
out["inherited"] = handed(plugin, String(repeating: "b", count: 32))
// The mark in the menu bar and the notification of each start. Both are stood in for: nothing
// is put in the menu bar and nothing is sent. The mark asks for no leave of anyone, so it
// does not wait on the notification being let through.
func marked(_ arguments: [String], _ words: String) -> [String: Any] {
    let orca = Orca(arguments: arguments)
    var marks: [Bool] = [], notes: [[String]] = []
    orca.policy = { _ in }
    orca.showMark = { marks.append($0) }
    orca.notify = { notes.append([$0, $1]) }
    for word in orca.words(in: Data(words.utf8)) { orca.obey(word) }
    orca.serviceGone()
    return ["marks": marks, "notes": notes]
}
for (name, arguments) in [("plugin", plugin), ("person", ["Deban"])] {
    out["marked, " + name] = marked(arguments, "@deban recording\\n@deban began-ja\\n@deban idle\\n@deban recording\\n@deban began-en\\n")
}
// The copy the plugin downloaded: nothing at launch, no Dock, and its questions are notifications.
func quiet(_ steps: (Orca) -> Void) -> [String: Any] {
    let orca = Orca(arguments: plugin)
    var notes: [[String]] = [], policies: [String] = [], asked = 0
    orca.keptByPlugin = true
    orca.policy = { policies.append($0 == .regular ? "in" : "out") }
    orca.notify = { notes.append([$0, $1]) }
    orca.tell = { _ in }
    orca.showMark = { _ in }
    orca.questionPending = { asked += 1 }
    let window = Probe(contentRect: NSRect(x: 0, y: 0, width: 10, height: 10), styleMask: [.titled, .closable],
                       backing: .buffered, defer: true)
    let atLaunch = orca.showsWindow(screenAllowed: false, micAsked: false)
    orca.attach(window, NSView(), showing: false)
    steps(orca)
    return ["atLaunch": atLaunch, "onScreen": window.up, "policies": policies, "asked": asked,
            "titles": notes.map { $0[0] }, "windowless": orca.windowless]
}
out["kept, launched"] = quiet { $0.indicate(true); $0.obey(.setupNeeded); $0.indicate(false) }
out["kept, asked"] = quiet { orca in
    orca.faulted = { orca.warn($0) }  // at once: nothing here runs the main queue
    for word in orca.words(in: Data("@deban ask-en\\n@deban fault-away-zh\\n@deban fault-ended-ja\\n@deban fault-held-zh-Hant\\n".utf8)) { orca.obey(word) }
}
// What a window would have said: the mark turns to a warning with a line why, and a
// notification says it once. "mark-" changes the mark alone.
do {
    let orca = Orca(arguments: plugin)
    var warned: [[String]] = [], notes: [String] = []
    orca.showFault = { warned.append([$0 ?? "", $1 ? "aside" : "", $2 ? "open" : ""]) }
    orca.notify = { title, _ in notes.append(title) }
    orca.faulted = { orca.warn($0) }
    _ = orca.words(in: Data("@deban fault-mic-en\\n@deban mark-computer-ja\\n@deban fault-none\\n@deban fault-nonsense-en\\n@deban fault-start-en\\n@deban note-lines-en\\n".utf8))
    out["warned"] = warned
    out["warned notes"] = notes
}
// Every kind in every language, finished, and no two with one title: a notification
// replaces only an earlier one of its own title.
out["faults"] = Orca.faults.keys.sorted().map { code -> [String] in
    ["en", "zh", "zh-Hant", "ja"].flatMap { language -> [String] in
        var titles: [String] = [], bodies: [String] = []
        let orca = Orca(arguments: plugin)
        orca.showFault = { title, _, _ in titles.append(title ?? "") }
        orca.notify = { _, body in bodies.append(body) }
        orca.warn("fault-\(code)-\(language)")
        return titles + bodies.map { _ in "said" } + (titles + bodies).filter { $0.contains("{") }
    }
}
out["note ids"] = ["en", "zh", "zh-Hant", "ja"].allSatisfy { language in
    let titles = Orca.faults.values.compactMap { $0[language]?.title }
        + Orca.began.filter { Orca.language(of: $0.key) == language }.map { $0.value.title }
        + Orca.question.filter { Orca.language(of: $0.key) == language }.map { $0.value.title }
    return Set(titles.map(Orca.noteID)).count == titles.count
}
// The service gone though nobody asked: said by the app itself, which stays to say it.
do {
    let orca = Orca(arguments: plugin)
    var warned: [String] = [], notes = 0
    var opens: [Bool] = []
    orca.showFault = { title, _, open in warned.append(title ?? ""); opens.append(open) }
    orca.notify = { _, _ in notes += 1 }
    orca.policy = { _ in }
    orca.crashed(); orca.crashed()
    out["crashed"] = [orca.dead, warned.count, notes, opens == [true]]
}
// Opened by the person: noted beside the plugin's copy, so that the plugin does not end it.
// A look at a meeting of the plugin's does not make it theirs.
do {
    var noted: [Int] = []
    for recording in [false, true] {
        let orca = Orca(arguments: plugin)
        var count = 0
        orca.policy = { _ in }
        orca.tell = { _ in }
        orca.noteOpened = { count += 1 }
        orca.showMark = { _ in }
        if recording { orca.indicate(true) }
        orca.opened(); orca.opened()
        noted.append(count)
    }
    let theirs = Orca(arguments: plugin)
    var count = 0
    theirs.policy = { _ in }
    theirs.noteOpened = { count += 1 }
    theirs.adopt()
    noted.append(count)
    out["noted opened"] = noted
    out["opened mark"] = Orca.openedMark(bundle: "/Users/u/Library/Application Support/Deban-Orca/app/Deban.app").path
}
// Told to end from outside with something only in memory: it stays and says so, unless the
// computer is being shut down.
do {
    var went: [Bool] = [], notes = 0
    for (holds, off) in [(true, false), (false, false), (true, true)] {
        let orca = Orca(arguments: plugin)
        orca.showFault = { _, _, _ in }
        orca.notify = { _, _ in notes += 1 }
        var gone = false
        orca.toldToEnd(holds: holds, poweringOff: off) { gone = true }
        went.append(gone)
    }
    out["told to end"] = went
    out["told to end notes"] = notes
}
// The mark's menu. No item is put in the menu bar: the check gives none.
do {
    let mark = RecordingMark()
    mark.make = { nil }
    mark.speak("en")
    var pressed: [String] = []
    mark.onSeen = { pressed.append("seen") }
    func lines() -> [String] { mark.menu().items.map { $0.isSeparatorItem ? "-" : $0.title } }
    var menus: [[String]] = []
    mark.show(true); menus.append(lines())
    mark.onOpen = { pressed.append("open") }
    mark.warn("Your microphone is not being recorded", putAside: false); menus.append(lines())
    mark.show(false); menus.append(lines())
    mark.warn("A recording could not be saved", putAside: true); menus.append(lines())
    if let item = mark.menu().items.last, let action = item.action { _ = (item.target as? NSObject)?.perform(action) }
    mark.warn(nil, putAside: false); menus.append(lines())
    mark.warn("Could not start", putAside: false, open: true); menus.append(lines())
    if let item = mark.menu().items.last, let action = item.action { _ = (item.target as? NSObject)?.perform(action) }
    mark.speak("zh"); menus.append(lines())
    out["mark menus"] = menus
    out["mark pressed"] = pressed
}
// Paused: another shape, another first line, and "Resume". Ending forgets the pause.
do {
    var seen: [[String]] = [], pressed: [String] = []
    for language in ["en", "zh", "zh-Hant", "ja"] {
        let mark = RecordingMark()
        mark.make = { nil }
        mark.speak(language)
        mark.onResume = { pressed.append("resume") }
        func look() -> [String] { [mark.symbol] + mark.menu().items.filter { !$0.isSeparatorItem }.map { $0.title } }
        mark.show(true); seen.append(look())
        mark.question()                       // "keep recording?" does not stand beside a pause
        mark.pause(true); seen.append(look())
        let going = mark.menu().items.first { $0.title == RecordingMark.words(language).resume }!
        _ = (going.target as? NSObject)?.perform(going.action!)
        mark.pause(false); seen.append(look())
        mark.pause(true); mark.show(false); mark.show(true); seen.append(look())
        mark.pause(true); mark.warn("Something is wrong", putAside: false); seen.append(look())
    }
    out["paused menus"] = seen
    out["paused pressed"] = pressed
    let orca = Orca(arguments: plugin)
    var told: [String] = []
    orca.policy = { _ in }
    orca.showMark = { told.append($0 ? "mark" : "no mark") }
    orca.markPaused = { told.append($0 ? "paused" : "running") }
    var held: [Bool] = []
    orca.holdSound = { held.append($0) }
    for word in orca.words(in: Data("@deban recording\\n@deban paused\\n@deban recording\\n@deban idle\\n".utf8)) { orca.obey(word) }
    out["paused words"] = told
    out["held"] = held                                  // as each word is read, not waiting for the screen
    var dropped: [[String]] = []
    for language in ["en", "zh", "zh-Hant", "ja"] {
        let mark = RecordingMark()
        mark.make = { nil }
        mark.speak(language)
        func look() -> [String] { [mark.symbol] + mark.menu().items.filter { !$0.isSeparatorItem }.map { $0.title } }
        mark.show(true); mark.textOnly(true); dropped.append(look())
        mark.pause(true); dropped.append(look())
        mark.pause(false); dropped.append(look())
        mark.show(false); mark.show(true); dropped.append(look())
    }
    out["sound stopped"] = dropped
    var heard: [String] = []
    let third = Orca(arguments: plugin)
    third.policy = { _ in }
    third.showMark = { heard.append($0 ? "mark" : "no mark") }
    third.markPaused = { heard.append($0 ? "paused" : "running") }
    third.markTextOnly = { heard.append($0 ? "text only" : "sound too") }
    for word in third.words(in: Data("@deban textonly\\n@deban paused\\n@deban recording\\n".utf8)) { third.obey(word) }
    out["sound stopped words"] = heard
    var spoken: [String] = []
    let other = Orca(arguments: plugin)
    other.markLanguage = { spoken.append($0) }
    other.faulted = { other.warn($0) }
    _ = other.words(in: Data("@deban speak-ja\\n@deban speak-zh-Hant\\n@deban speak-en\\n".utf8))
    out["spoken"] = spoken
}
out["kept, opened"] = quiet { $0.opened() }
out["where kept"] = ["Library/Application Support/Deban-Orca/app/Deban.app",
                     "Library/Application Support/Deban-Orca-Trial/app/Deban Trial.app",
                     "Applications/Deban.app", "Library/Application Support/Deban-Orca/Deban.app",
                     "Library/Application Support/Other/app/Deban.app"]
    .map { Orca.keptByThePlugin(bundle: "/Users/u/" + $0, home: "/Users/u") }
out["menu"] = ["en", "zh", "zh-Hant", "ja"].map { language -> [String] in
    let words = RecordingMark.words(language)
    return [words.meeting, words.end, words.still, words.paused, words.resume, words.textOnly]
}
// Asking about sound is the app's to do: the words only reach whatever it gave. A check gives
// its own, which asks macOS nothing.
do {
    let orca = Orca(arguments: plugin)
    var heard: [String] = []
    orca.policy = { _ in }
    orca.soundWord = { heard.append($0.rawValue) }
    for word in orca.words(in: Data("@deban sound-check\\n@deban sound-ask-microphone\\n@deban sound-ask-computer\\n@deban sound-open-microphone\\n@deban sound-open-computer\\n".utf8)) { orca.obey(word) }
    out["sound words"] = heard
}
out["gone"] = look(plugin) { $0.obey(.gone) }
out["gone, window up"] = look(plugin) { $0.hasWindow = { true }; $0.obey(.gone) }
out["gone, opened once"] = look(plugin) { $0.opened(); $0.obey(.gone) }
out["gone, the person's app"] = look(["Deban"]) { $0.obey(.gone) }
out["gone, peeked while recording"] = look(plugin) { $0.indicate(true); $0.opened(); $0.indicate(false); $0.obey(.gone) }
out["quit"] = look(plugin) { $0.obey(.quit) }
out["quit, window Deban brought up"] = look(plugin) { $0.hasWindow = { true }; $0.obey(.quit) }
out["quit, opened"] = look(plugin) { $0.opened(); $0.obey(.quit) }
out["quit, the person's app"] = look(["Deban"]) { $0.obey(.quit) }
out["opened, the person's app"] = look(["Deban"]) { $0.opened() }
out["asked"] = look(plugin) { orca in
    for word in orca.words(in: Data("@deban ask-en\\n@deban ask-zh\\n@deban ask-zh-Hant\\n@deban ask-ja\\n".utf8)) { orca.obey(word) }
}
out["off"] = look(plugin) { orca in
    for word in orca.words(in: Data("@deban ask-en-off\\n@deban ask-zh-off\\n@deban ask-zh-Hant-off\\n@deban ask-ja-off\\n".utf8)) { orca.obey(word) }
}
out["words"] = Orca(arguments: plugin).words(in: Data("@deban gone\\n@deban quit\\n".utf8)).map { $0.rawValue }

var windows: [String: Any] = [:]
windows["first use, left on screen"] = windowed(showing: true) { _, _ in }
windows["first use, finished"] = windowed(showing: true) { orca, _ in orca.obey(.setupDone) }
windows["first use, closed"] = windowed(showing: true) { close($0, $1) }
windows["first use, a card still up"] = windowed(showing: true) { orca, _ in orca.obey(.show); orca.obey(.setupDone) }
windows["first use, card answered then finished"] = windowed(showing: true) { orca, _ in
    orca.obey(.show); orca.obey(.setupDone); orca.obey(.hide); orca.obey(.setupDone)
}
windows["first use, icon clicked"] = windowed(showing: true) { orca, _ in orca.opened(); orca.obey(.setupDone) }
windows["a question answered"] = windowed(showing: false) { orca, _ in orca.obey(.show); orca.obey(.hide) }
windows["a question closed"] = windowed(showing: false) { orca, window in orca.obey(.show); close(orca, window) }
windows["peeked while recording, then closed"] = windowed(showing: false) { orca, window in
    orca.indicate(true)
    orca.opened(); window.up = true  // the Dock icon
    close(orca, window)
    orca.indicate(false)
}
windows["their own meeting begun in the window, then closed"] = windowed(showing: true) { orca, window in
    orca.indicate(true); orca.obey(.theirs); orca.obey(.setupDone); orca.obey(.hide); close(orca, window); orca.indicate(false)
}
out["theirs"] = Orca(arguments: plugin).words(in: Data("@deban theirs\\n".utf8)).map { $0.rawValue }
windows["opened from the Finder, then closed"] = windowed(showing: false) { orca, window in
    orca.opened(); window.up = true
    close(orca, window)
}
out["windows"] = windows

// A window that came by itself, and the service saying nothing is wanted in it any more.
func away(showing: Bool, pointer: Bool = false, _ steps: (Orca, Probe) -> Void) -> Int {
    let orca = Orca(arguments: plugin)
    orca.policy = { _ in }
    orca.leave = {}
    orca.pointerOn = { pointer }
    let window = Probe(contentRect: NSRect(x: -20000, y: -20000, width: 10, height: 10), styleMask: [.titled, .closable],
                       backing: .buffered, defer: false)
    window.up = showing
    orca.attach(window, NSView(), showing: showing)
    steps(orca, window)
    RunLoop.main.run(until: Date().addingTimeInterval(0.7))
    return window.putAway
}
/// The event as the app gets it, through its own queue's door.
func click(_ window: NSWindow) {
    let event = NSEvent.mouseEvent(with: .leftMouseDown, location: NSPoint(x: 5, y: 5), modifierFlags: [], timestamp: 0,
                                   windowNumber: window.windowNumber, context: nil, eventNumber: 0, clickCount: 1,
                                   pressure: 1)!
    NSApp.sendEvent(event)
}
out["away"] = [
    "came by itself": away(showing: false) { orca, _ in orca.obey(.show); orca.obey(.putaway) },
    "clicked in": away(showing: false) { orca, window in orca.obey(.show); click(window); orca.obey(.putaway) },
    "typed or scrolled in": away(showing: false) { orca, window in orca.obey(.show); orca.noted(window); orca.obey(.putaway) },
    "something else clicked": away(showing: false) { orca, _ in orca.obey(.show); orca.noted(nil); orca.obey(.putaway) },
    "the pointer on it": away(showing: false, pointer: true) { orca, _ in orca.obey(.show); orca.obey(.putaway) },
    "was open already": away(showing: false) { orca, window in
        orca.indicate(true); orca.opened(); window.up = true; orca.obey(.show); orca.obey(.putaway)
    },
    "first use": away(showing: true) { orca, _ in orca.obey(.show); orca.obey(.putaway) },
    "never up": away(showing: false) { orca, _ in orca.obey(.putaway) },
    "used before, brought up again": away(showing: false) { orca, window in
        orca.obey(.show); orca.noted(window); orca.obey(.hide); orca.obey(.show); orca.obey(.putaway)
    },
]
/// The same, looked at later: `steps` may move the pointer or time on.
func looked(_ steps: (Orca, Probe) -> Void, then: (Orca) -> Void = { _ in }, wait: Double = 0.7) -> Int {
    let orca = Orca(arguments: plugin)
    orca.policy = { _ in }
    orca.leave = {}
    let window = Probe(contentRect: NSRect(x: -20000, y: -20000, width: 10, height: 10), styleMask: [.titled, .closable],
                       backing: .buffered, defer: false)
    orca.attach(window, NSView(), showing: false)
    orca.frontWindow = { _ in window.windowNumber }  // the pointer on it, until a step says otherwise
    steps(orca, window)
    RunLoop.main.run(until: Date().addingTimeInterval(0.2))
    then(orca)
    RunLoop.main.run(until: Date().addingTimeInterval(wait))
    return window.putAway
}
func switchedTo(_ orca: Orca, after: TimeInterval) {
    orca.now = { Date().addingTimeInterval(after) }
    NotificationCenter.default.post(name: NSApplication.didBecomeActiveNotification, object: NSApp)
}
out["looked"] = [
    "covered by another window": looked { orca, _ in orca.frontWindow = { _ in 0 }; orca.obey(.show); orca.obey(.putaway) },
    "pointed at": looked { orca, _ in orca.obey(.show); orca.obey(.putaway) },
    "pointed at, then not": looked({ orca, _ in orca.obey(.show); orca.obey(.putaway) },
                                   then: { orca in orca.frontWindow = { _ in 0 } }, wait: Orca.lookAgain + 0.7),
    "wanted again meanwhile": looked({ orca, _ in orca.obey(.show); orca.obey(.putaway) },
                                     then: { orca in orca.obey(.show); orca.frontWindow = { _ in 0 } }, wait: Orca.lookAgain + 0.7),
    "coming up by its own asking": looked { orca, _ in
        orca.frontWindow = { _ in 0 }; orca.obey(.show); switchedTo(orca, after: 0); orca.obey(.putaway)
    },
    "switched to by the person": looked { orca, _ in
        orca.frontWindow = { _ in 0 }; orca.obey(.show); switchedTo(orca, after: 20); orca.obey(.putaway)
    },
]
if ProcessInfo.processInfo.environment["CFFIXED_USER_HOME"] != nil {  // only ever in the test's own home
    let support = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
    try? FileManager.default.removeItem(at: support.appendingPathComponent(Orca.supportFolder).appendingPathComponent("setup-done"))
}
let later = Orca(arguments: plugin)
let atFirst = later.showsWindow(screenAllowed: true, micAsked: false)
later.policy = { _ in }
later.setupDone()  // first use finished, the microphone left for later
let next = Orca(arguments: plugin)
out["later"] = [atFirst, next.showsWindow(screenAllowed: true, micAsked: false),
                next.showsWindow(screenAllowed: false, micAsked: true),
                Orca(arguments: ["Deban"]).showsWindow(screenAllowed: true, micAsked: false)]
/// What the service says when it has no first use on record.
func needed(marked: Bool) -> [Bool] {
    var mark = marked
    let orca = Orca(arguments: plugin)
    orca.policy = { _ in }
    orca.setUpBefore = { mark }
    orca.forgetSetUp = { mark = false }
    orca.noteSetUp = { mark = true }
    orca.hidden = { false }
    let window = Probe(contentRect: NSRect(x: -20000, y: -20000, width: 10, height: 10), styleMask: [.titled, .closable],
                       backing: .buffered, defer: false)
    let shows = orca.showsWindow(screenAllowed: true, micAsked: false)
    window.up = shows  // as main.swift does
    orca.attach(window, NSView(), showing: shows)
    orca.obey(.setupNeeded)
    RunLoop.main.run(until: Date().addingTimeInterval(0.3))
    return [window.up, mark, orca.settingUp]
}
out["needed"] = ["data cleared since": needed(marked: true), "never finished": needed(marked: false)]
out["needed word"] = Orca(arguments: plugin).words(in: Data("@deban setup-needed\\n".utf8)).map { $0.rawValue }
/// The window came for a permission that the person still has to give.
func lacking(screen: Bool) -> Int {
    let orca = Orca(arguments: plugin)
    orca.policy = { _ in }
    orca.noteSetUp = {}
    orca.setUpBefore = { false }
    let window = Probe(contentRect: NSRect(x: 0, y: 0, width: 10, height: 10), styleMask: [.titled, .closable],
                       backing: .buffered, defer: true)
    let shows = orca.showsWindow(screenAllowed: screen, micAsked: false)
    window.up = shows
    orca.attach(window, NSView(), showing: shows)
    orca.setupDone()
    return window.putAway
}
out["lacking"] = [lacking(screen: false), lacking(screen: true)]
out["putaway word"] = Orca(arguments: plugin).words(in: Data("@deban putaway\\n".utf8)).map { $0.rawValue }

// Come for the plugin, the window is small and on the side away from the pointer.
let screen = NSRect(x: 0, y: 0, width: 1512, height: 944), narrow = NSRect(x: 1512, y: 40, width: 1100, height: 660)
out["aside"] = [Orca.aside(screen, pointer: NSPoint(x: 1400, y: 500)), Orca.aside(screen, pointer: NSPoint(x: 100, y: 500)),
                Orca.aside(narrow, pointer: NSPoint(x: 2500, y: 100))].map { [$0.minX, $0.minY, $0.width, $0.height] }
func placing(_ arguments: [String], showing: Bool, _ steps: (Orca, Probe) -> Void) -> Int {
    let orca = Orca(arguments: arguments)
    var placed = 0
    orca.policy = { _ in }
    orca.leave = {}
    orca.tell = { _ in }
    orca.hidden = { false }
    orca.unhide = {}
    orca.placeAside = { _ in placed += 1 }
    let window = Probe(contentRect: NSRect(x: 0, y: 0, width: 10, height: 10), styleMask: [.titled, .closable],
                       backing: .buffered, defer: true)
    window.up = showing
    orca.attach(window, NSView(), showing: showing)
    steps(orca, window)
    return placed
}
out["placed"] = [
    "asked": placing(plugin, showing: false) { orca, _ in orca.obey(.show) },
    "asked again while up": placing(plugin, showing: false) { orca, _ in orca.obey(.show); orca.obey(.show) },
    "up at launch for the plugin": placing(plugin, showing: true) { orca, _ in orca.obey(.show) },
    "the person's app": placing(["Deban"], showing: false) { orca, _ in orca.obey(.show) },
    "made the person's": placing(plugin, showing: false) { orca, _ in orca.adopt(); orca.obey(.show) },
]
// The plugin opens Deban hidden, and that takes hold after what launching asked for.
func hiddenAtLaunch(_ steps: (Orca, Probe) -> Void) -> [String: Any] {
    let orca = Orca(arguments: plugin)
    var appHidden = true, launched = false
    orca.policy = { _ in }
    orca.leave = {}
    orca.hidden = { appHidden }
    orca.unhide = { if launched { appHidden = false } }  // during launch it comes to nothing
    let window = Probe(contentRect: NSRect(x: 0, y: 0, width: 10, height: 10), styleMask: [.titled, .closable],
                       backing: .buffered, defer: true)
    orca.attach(window, NSView(), showing: true)
    window.up = true  // main.swift orders it front, which shows nothing while the app is hidden
    launched = true
    steps(orca, window)
    RunLoop.main.run(until: Date().addingTimeInterval(Orca.looks.last! + 0.7))
    return ["onScreen": window.up && !appHidden, "putAway": window.putAway]
}
out["hidden at launch"] = [
    "left alone": hiddenAtLaunch { _, _ in },
    "a card answered before it came up": hiddenAtLaunch { orca, _ in orca.obey(.show); orca.obey(.hide) },
    "a card answered after it came up": hiddenAtLaunch { orca, _ in
        RunLoop.main.run(until: Date().addingTimeInterval(0.3)); orca.obey(.show); orca.obey(.hide)
    },
    "closed at once": hiddenAtLaunch { orca, window in close(orca, window) },
]

// Opened before the service was running: said once it is.
let early = Orca(arguments: plugin)
early.policy = { _ in }
var heard: [String] = []
early.opened()
early.tell = { heard.append($0) }
out["early"] = heard
out["names"] = [Orca.asked.rawValue, Orca.supportFolder]
print(String(data: try! JSONSerialization.data(withJSONObject: out), encoding: .utf8)!)
"""


# What each build's stand-in is called: a test's identifier and name, told from Deban at a glance.
STAND_INS = {"release": ("test.check.lifecycle.release", "Check App"),
             "trial": ("test.check.lifecycle.trial", "Check App Trial")}
LSREGISTER = "/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"


def forget(folder):
    """Should the system have noted the stand-in when it ran, it is taken off its list."""
    subprocess.run([LSREGISTER, "-u", str(folder)], capture_output=True, timeout=60)


@unittest.skipUnless(sys.platform == "darwin" and shutil.which("swiftc"), "needs macOS and Swift")
class MacLifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        work = pathlib.Path(cls.folder.name)
        (work / "main.swift").write_text(CHECK, encoding="utf-8")
        build = subprocess.run(["swiftc", str(ROOT / "native/mac/Orca.swift"), str(work / "main.swift"), "-o",
                                str(work / "check")], capture_output=True, text=True, timeout=600)
        assert build.returncode == 0, build.stderr[-3000:]
        cls.work = work
        cls.results = {}
        for which in ("release", "trial"):   # the same program inside each build's Info.plist
            identifier, name = STAND_INS[which]
            contents = work / which / "Check" / "Contents"          # no ".app", and nothing of Deban's name
            (contents / "MacOS").mkdir(parents=True)
            program = contents / "MacOS" / "Check"
            shutil.copy(work / "check", program)
            shutil.copy(ROOT / "native/mac/Info.plist", contents / "Info.plist")
            flavor.plist(which, contents / "Info.plist")
            info = plistlib.loads((contents / "Info.plist").read_bytes())
            info.update({"CFBundleIdentifier": identifier, "CFBundleName": name, "CFBundleDisplayName": name,
                         "CFBundleExecutable": "Check"})
            (contents / "Info.plist").write_bytes(plistlib.dumps(info))
            run = subprocess.run([str(program)], capture_output=True, text=True, timeout=120,
                                 env={**os.environ, "CFFIXED_USER_HOME": str(work), "HOME": str(work)})
            assert run.returncode == 0, run.stdout[-2000:] + run.stderr[-2000:]
            cls.results[which] = json.loads(run.stdout.strip().splitlines()[-1])

    @classmethod
    def tearDownClass(cls):
        for which in STAND_INS:
            forget(pathlib.Path(cls.folder.name) / which / "Check")
        cls.folder.cleanup()

    def test_it_leaves_only_what_the_person_has_not_made_theirs(self):
        out = self.results["release"]
        left = {name: out[name]["left"] for name in out if name.startswith(("gone", "quit"))}
        self.assertEqual(left, {
            "gone": 1, "gone, window up": 0, "gone, opened once": 0, "gone, the person's app": 0,
            "gone, peeked while recording": 1,
            "quit": 1, "quit, window Deban brought up": 1, "quit, opened": 0, "quit, the person's app": 0,
        })
        self.assertEqual(out["words"], ["gone", "quit"])

    def test_windows_deban_opens_for_the_plugin_do_not_make_it_the_persons(self):
        windows = self.results["release"]["windows"]
        self.assertEqual({name: seen["leaves"] for name, seen in windows.items()}, {
            "first use, left on screen": False,   # it is still on screen
            "first use, finished": True, "first use, closed": True,
            "first use, a card still up": False, "first use, card answered then finished": True,
            "first use, icon clicked": False,     # the Dock is the person opening it
            "a question answered": True, "a question closed": True,
            "peeked while recording, then closed": True,
            "opened from the Finder, then closed": False,
            "their own meeting begun in the window, then closed": False,
        })
        theirs = windows["their own meeting begun in the window, then closed"]
        self.assertEqual((theirs["putAway"], theirs["policies"][-1], theirs["told"]), (1, "in", []))
        self.assertEqual(self.results["release"]["theirs"], ["theirs"])
        self.assertEqual(windows["first use, finished"]["putAway"], 1)
        self.assertEqual(windows["first use, finished"]["policies"][-1], "out")
        self.assertEqual(windows["first use, a card still up"]["putAway"], 0)
        self.assertEqual(windows["peeked while recording, then closed"]["told"], [])
        self.assertEqual(windows["peeked while recording, then closed"]["policies"][-1], "out")
        self.assertEqual(windows["first use, icon clicked"]["told"], ["person"])
        shell = (ROOT / "native/mac/main.swift").read_text(encoding="utf-8")
        self.assertIn('if action == "onboardingDone" { orca.setupDone() }', shell)    # the blind build
        self.assertIn('onboardingActive = false\n            orca.setupDone()', shell)  # the others

    def test_every_recording_has_a_mark_in_the_menu_bar_and_a_notification_at_its_start(self):
        for who in ("plugin", "person"):
            out = self.results["release"]["marked, " + who]
            self.assertEqual(out["marks"], [True, False, True, False], who)  # off again with the service gone
            self.assertEqual([title for title, _ in out["notes"]], ["録音を開始しました", "Recording started"], who)
            self.assertTrue(all("{app}" not in body and "Check App" in body for _, body in out["notes"]), who)
        shell = (ROOT / "native/mac/main.swift").read_text(encoding="utf-8")
        self.assertIn("orca.showMark = ", shell)       # the real one is given by the app alone
        self.assertIn("orca.serviceGone()", shell)

    def test_the_window_that_comes_for_the_plugin_leaves_its_panel_to_be_read(self):
        out = self.results["release"]
        self.assertEqual(out["aside"], [[0, 112, 680, 720], [832, 112, 680, 720], [1512, 40, 550, 660]])
        self.assertEqual(out["placed"], {"asked": 1, "asked again while up": 1, "up at launch for the plugin": 1,
                                         "the person's app": 0, "made the person's": 0})

    def test_a_paused_meeting_looks_paused_in_the_menu_bar(self):
        out = self.results["release"]
        menus = out["paused menus"]
        words = (("Meeting in progress", "Paused", "Resume", "End and save", "Keep recording"),
                 ("会议进行中", "已暂停", "继续", "结束并保存", "继续录"),
                 ("會議進行中", "已暫停", "繼續", "結束並儲存", "繼續錄"),
                 ("会議中", "一時停止中", "再開", "終了して保存", "録音を続ける"))
        for number, (meeting, paused, resume, end, still) in enumerate(words):
            running, held, again, fresh, wrong = menus[number * 5:number * 5 + 5]
            self.assertEqual([running[0], again[0], fresh[0]], ["record.circle.fill"] * 3)
            self.assertEqual(held[0], "pause.circle.fill")          # told apart by its shape
            self.assertTrue(running[1].endswith("· " + meeting), running)
            self.assertTrue(held[1].endswith("· " + paused), held)
            self.assertEqual(held[2:], [resume, end])              # no "keep recording" beside it
            self.assertTrue(again[1].endswith(meeting) and resume not in again, again)
            self.assertTrue(fresh[1].endswith(meeting), fresh)
            self.assertEqual(wrong[0], "exclamationmark.triangle.fill")
            self.assertTrue(wrong[1].endswith(paused) and resume in wrong, wrong)
        self.assertEqual(out["paused pressed"], ["resume"] * 4)
        self.assertEqual(out["spoken"], ["ja", "zh-Hant", "en"])

    def test_with_the_sound_stopped_the_menu_bar_warns_and_says_the_text_goes_on(self):
        out = self.results["release"]
        menus = out["sound stopped"]
        lines = (("Not recording, the transcript goes on", "Paused", "Meeting in progress"),
                 ("没有在录音，文字还在记", "已暂停", "会议进行中"),
                 ("沒有在錄音，逐字稿還在記", "已暫停", "會議進行中"),
                 ("録音していません。文字起こしは続いています", "一時停止中", "会議中"))
        for number, (stopped, paused, meeting) in enumerate(lines):
            text, held, again, fresh = menus[number * 4:number * 4 + 4]
            self.assertEqual([text[0], again[0]], ["exclamationmark.triangle.fill"] * 2)
            self.assertTrue(text[1].endswith("· " + stopped) and again[1].endswith("· " + stopped), text)
            self.assertEqual((held[0], held[1].split("· ")[1]), ("pause.circle.fill", paused))
            self.assertEqual((fresh[0], fresh[1].split("· ")[1]), ("record.circle.fill", meeting))
        self.assertEqual(out["sound stopped words"], ["mark", "running", "text only", "mark", "paused",
                                                      "mark", "running", "sound too"])
        self.assertEqual(out["paused words"], ["mark", "running", "mark", "paused", "mark", "running", "no mark"])
        self.assertEqual(out["held"], [False, True, False, False])
        shell = (ROOT / "native/mac/main.swift").read_text(encoding="utf-8")
        self.assertIn("orca.markPaused = ", shell)
        self.assertIn('recordingMark.onResume = { [weak orca] in orca?.tell?("resume") }', shell)

    def test_the_copy_the_plugin_downloaded_shows_nothing_of_its_own(self):
        out = self.results["release"]
        self.assertEqual(out["where kept"], [True, True, False, False, False])
        launched = out["kept, launched"]
        self.assertEqual((launched["atLaunch"], launched["onScreen"], "in" in launched["policies"]), (False, False, False))
        asked = out["kept, asked"]
        self.assertEqual((asked["onScreen"], asked["asked"], len(asked["titles"])), (False, 1, 4))
        self.assertTrue(out["kept, launched"]["windowless"])
        self.assertFalse(out["kept, opened"]["windowless"])   # opened by the person: an ordinary app
        self.assertEqual([len(set(row)) for row in out["menu"]], [6, 6, 6, 6])
        shell = (ROOT / "native/mac/main.swift").read_text(encoding="utf-8")
        self.assertIn("if orca.windowless {", shell)   # no alert box either

    def test_what_went_wrong_is_in_the_menu_bar_and_in_a_notification_of_its_own(self):
        out = self.results["release"]
        self.assertEqual(out["warned"][:3], [["Your microphone is not being recorded", "", ""],
                                             ["コンピューターの音声が録音できていません", "", ""], ["", "", ""]])
        self.assertEqual(out["warned"][3][1:], ["", "open"])
        self.assertEqual(out["warned notes"][0], "Your microphone is not being recorded")  # "mark-" says nothing again
        self.assertEqual(out["warned notes"][2:], ["The transcript can’t be written to disk"])  # "note-": no mark
        self.assertEqual((len(out["warned notes"]), len(out["warned"])), (3, 4))
        self.assertEqual(len(out["faults"]), 12)
        said = (ROOT / "native/mac/Orca.swift").read_text(encoding="utf-8")
        for gone in ("一直有", "stays in the menu bar", "recording program"):
            self.assertNotIn(gone, said)
        for row in out["faults"]:
            self.assertEqual(len(row), 8, row)            # a line and a notification in each language
            self.assertEqual(row[1::2], ["said"] * 4, row)
        self.assertTrue(out["note ids"])
        self.assertEqual(out["crashed"], [True, 1, 1, True])
        menus = out["mark menus"]
        self.assertEqual([menu[1:] for menu in menus[:2]],
                         [["-", "End and save"], ["Your microphone is not being recorded", "-", "End and save"]])
        self.assertEqual([menu[1:] for menu in menus[2:5]],
                         [["Your microphone is not being recorded", "-"], ["A recording could not be saved", "-", "OK"], ["-"]])
        opening = [menu[-1] for menu in menus[5:]]
        self.assertEqual([opening[0].split(" ")[0], opening[1].split(" ")[0]], ["Open", "打开"])
        self.assertTrue(all("Check App" in line for line in opening), opening)
        self.assertEqual(out["mark pressed"], ["seen", "open"])
        shell = (ROOT / "native/mac/main.swift").read_text(encoding="utf-8")
        for line in ("orca.showFault = ", "recordingMark.onSeen = ", "recordingMark.onOpen = ", "orca.crashed()"):
            self.assertIn(line, shell)

    def test_a_person_opening_the_plugins_copy_is_noted_for_the_plugin(self):
        out = self.results["release"]
        self.assertEqual(out["noted opened"], [1, 0, 1])
        self.assertEqual(out["opened mark"], "/Users/u/Library/Application Support/Deban-Orca/opened-by-person")
        shell = (ROOT / "native/mac/main.swift").read_text(encoding="utf-8")
        self.assertIn("orca.forgetOpened()", shell)   # at a start, once it holds the lock

    def test_told_to_end_it_does_not_leave_what_is_only_in_memory(self):
        out = self.results["release"]
        self.assertEqual((out["told to end"], out["told to end notes"]), ([False, True, True], 1))
        shell = (ROOT / "native/mac/main.swift").read_text(encoding="utf-8")
        for line in ("signal(SIGTERM, { _ in })", "heldInMemory(port:", "willPowerOffNotification", "orca.toldToEnd("):
            self.assertIn(line, shell)

    def test_the_panels_clicks_about_sound_reach_the_app_and_only_the_app_asks_macos(self):
        self.assertEqual(self.results["release"]["sound words"], ["sound-check", "sound-ask-microphone", "sound-ask-computer",
                                                                  "sound-open-microphone", "sound-open-computer"])
        orca = (ROOT / "native/mac/Orca.swift").read_text(encoding="utf-8")
        for call in ("authorizationStatus", "requestAccess(for", "CGPreflightScreenCaptureAccess", "SystemAudioHardware"):
            self.assertNotIn(call, orca)  # what a check compiles asks macOS nothing
        shell = (ROOT / "native/mac/main.swift").read_text(encoding="utf-8")
        self.assertIn("orca.soundWord = ", shell)

    def test_the_one_time_file_named_at_the_start_reaches_the_service(self):
        out = self.results["release"]
        self.assertEqual((out["named"], out["named badly"], out["named, not for the plugin"], out["inherited"]),
                         ("a" * 32, "", "", ""))

    def test_the_window_of_first_use_comes_although_the_app_was_opened_hidden(self):
        out = self.results["release"]["hidden at launch"]
        for name in ("left alone", "a card answered before it came up", "a card answered after it came up"):
            self.assertEqual(out[name], {"onScreen": True, "putAway": 0}, name)
        self.assertFalse(out["closed at once"]["onScreen"])   # closed by the person: not brought back

    def test_a_window_that_came_by_itself_goes_again_unless_the_person_has_it(self):
        out = self.results["release"]
        self.assertEqual(out["away"], {
            "came by itself": 1, "clicked in": 0, "typed or scrolled in": 0, "something else clicked": 1,
            "the pointer on it": 0, "was open already": 0, "first use": 0, "never up": 0,
            "used before, brought up again": 2,   # once by the answer, once by itself
        })
        self.assertEqual(out["putaway word"], ["putaway"])

    def test_covered_is_not_pointed_at_and_what_cannot_go_yet_is_looked_at_again(self):
        self.assertEqual(self.results["release"]["looked"], {
            "covered by another window": 1, "pointed at": 0, "pointed at, then not": 1, "wanted again meanwhile": 0,
            "coming up by its own asking": 1, "switched to by the person": 0,
        })

    def test_left_for_later_in_first_use_the_microphone_brings_no_window_at_launch(self):
        self.assertEqual(self.results["release"]["later"], [True, False, True, True])
        mark = self.work / "Library/Application Support/Deban-Desktop/setup-done"
        self.assertTrue(mark.is_file())          # in the test's own home

    def test_first_use_comes_again_after_the_data_has_been_cleared(self):
        out = self.results["release"]
        self.assertEqual(out["needed word"], ["setup-needed"])
        # on screen, the mark still there, first use in hand
        self.assertEqual(out["needed"], {"data cleared since": [True, False, True], "never finished": [True, False, True]})

    def test_a_window_that_came_for_a_missing_permission_stays(self):
        self.assertEqual(self.results["release"]["lacking"], [0, 1])

    def test_the_service_is_told_the_person_opened_it(self):
        out = self.results["release"]
        self.assertEqual(out["gone, opened once"]["told"], ["person"])
        self.assertEqual(out["opened, the person's app"]["told"], [])
        self.assertEqual(out["early"], ["person"])

    def test_the_notification_says_everything_so_far_is_kept(self):
        notes = self.results["release"]["asked"]["notes"]
        self.assertEqual(len(notes), 4)
        for (title, body), kept in zip(notes, ("Everything recorded up to then is kept", "停之前录到的都会保存",
                                               "停止前錄到的都會儲存", "終了までに録音した内容はすべて保存されます")):
            self.assertTrue(title)
            self.assertIn(kept, body)

    def test_with_the_recording_off_the_notification_does_not_say_still_recording(self):
        notes = self.results["release"]["off"]["notes"]
        self.assertEqual(len(notes), 4)
        for (title, body), (headed, kept) in zip(notes, (
                ("Recording has stopped", "The transcript up to then is kept"), ("录音已停", "停之前记下的文字都会保存"),
                ("錄音已停", "停止前記下的逐字稿都會儲存"), ("録音は停止し", "終了までの文字起こしはすべて保存されます"))):
            self.assertTrue(title.startswith(headed), title)
            self.assertIn(kept, body)

    def test_the_notification_names_the_app_as_its_window_does(self):
        for which, (_, name) in STAND_INS.items():
            bodies = [body for _, body in self.results[which]["asked"]["notes"]]
            self.assertEqual(len(bodies), 4)
            for body in bodies:
                self.assertIn(name, body)
                self.assertNotIn("{app}", body)
                if which == "release":
                    self.assertNotIn(STAND_INS["trial"][1], body)
        # The window's name comes from the same place.
        shell = (ROOT / "native/mac/main.swift").read_text(encoding="utf-8")
        self.assertIn('env["MC_APP_NAME"] = Bundle.main.object(forInfoDictionaryKey: "CFBundleDisplayName") as? String ?? ""', shell)

    def test_each_build_keeps_to_its_own_names_and_the_released_one_to_the_old(self):
        self.assertEqual(self.results["release"]["names"], ["test.check.lifecycle.release.open-for-orca", "Deban-Desktop"])
        self.assertEqual(self.results["trial"]["names"],
                         ["test.check.lifecycle.trial.open-for-orca", "Deban-Desktop-Trial2"])
        shell = (ROOT / "native/mac/main.swift").read_text(encoding="utf-8")
        self.assertIn("appendingPathComponent(Orca.supportFolder, isDirectory: true)", shell)
        leaving = (ROOT / "native/mac/Orca.swift").read_text(encoding="utf-8")
        self.assertIn("NSApp.perform(#selector(NSApplication.terminate(_:)), with: nil, afterDelay: 0)", leaving)
        self.assertNotIn('"Deban-Desktop"', shell)


if __name__ == "__main__":
    unittest.main()
