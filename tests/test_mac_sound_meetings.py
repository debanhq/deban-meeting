"""The Mac app's own capture, one meeting after another, with a made-up computer:
nothing but the person's press leads to screen recording, and what one meeting
found is not carried into the next. native/mac/NativeAudio.swift runs as it is;
the audio devices, the permission answers and the screen stream are stood in for,
so that no device is opened, nothing is asked and no preference is written."""
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

from swift_check import HELPER_LEAVES, run_check
from test_mac_system_audio import CHECK as AUDIO_CHECK

ROOT = pathlib.Path(__file__).resolve().parents[1]
COMPUTER = AUDIO_CHECK[:AUDIO_CHECK.index("final class Trial {")]

HARNESS = r"""
/// Preferences kept in memory only.
final class Memory: UserDefaults {
    private var kept: [String: Any] = [:]
    private let guarding = NSLock()
    override func object(forKey key: String) -> Any? { guarding.lock(); defer { guarding.unlock() }; return kept[key] }
    override func string(forKey key: String) -> String? { object(forKey: key) as? String }
    override func bool(forKey key: String) -> Bool { object(forKey: key) as? Bool ?? false }
    override func set(_ value: Any?, forKey key: String) { guarding.lock(); kept[key] = value; guarding.unlock() }
    override func set(_ value: Bool, forKey key: String) { set(value as Any, forKey: key) }
    override func removeObject(forKey key: String) { set(nil as Any?, forKey: key) }
}

/// The service's end of the pipe for one meeting: keeps the words about missing sound.
/// As app/audio/mac.py does, it takes the end of the pipe for the end of the capture,
/// and a second "ready" for a capture that started again: the meeting is over then.
final class Meeting {
    private let lock = NSLock()
    private var found: [String] = []
    private var measured: [String] = []
    private var over = false, ran = false, gone = false, readies = 0
    private var arrived = 0  // samples of either channel
    func taken() -> Int { lock.lock(); defer { arrived = 0; lock.unlock() }; return arrived }
    private let ended = DispatchSemaphore(value: 0)

    init(_ path: String) {
        let fd = Darwin.open(path, O_RDONLY | O_NONBLOCK)
        precondition(fd >= 0)
        Thread.detachNewThread { [self] in
            var buffer: [UInt8] = [], chunk = [UInt8](repeating: 0, count: 65536)
            while true {
                lock.lock(); let stop = over; lock.unlock()
                if stop { break }
                let n = Darwin.read(fd, &chunk, chunk.count)
                if n == 0 && ran { lock.lock(); gone = true; lock.unlock(); break }
                if n <= 0 { usleep(5000); continue }
                ran = true
                buffer += chunk[0..<n]
                while buffer.count >= 9 {
                    let length = Int(buffer[5]) | Int(buffer[6]) << 8 | Int(buffer[7]) << 16 | Int(buffer[8]) << 24
                    if buffer.count < 9 + length { break }
                    if buffer[0] == UInt8(ascii: "R") {
                        lock.lock(); readies += 1; if readies > 1 { gone = true }; lock.unlock()
                    }
                    if buffer[0] == UInt8(ascii: "S") || buffer[0] == UInt8(ascii: "M") {
                        lock.lock(); arrived += length / 4; lock.unlock()
                    }
                    if buffer[0] == UInt8(ascii: "N") {
                        let word = String(decoding: buffer[9..<9 + length], as: UTF8.self)
                        lock.lock(); if word.hasPrefix("check:") { measured.append(word) } else { found.append(word) }; lock.unlock()
                    }
                    buffer.removeFirst(9 + length)
                }
            }
            Darwin.close(fd)
            ended.signal()
        }
    }

    var words: [String] { lock.lock(); defer { lock.unlock() }; return found }
    var cutOff: Bool { lock.lock(); defer { lock.unlock() }; return gone }  // ended by itself, as "interrupted"
    var checks: [String] { lock.lock(); defer { lock.unlock() }; return measured }
    func end() { lock.lock(); over = true; lock.unlock(); ended.wait() }
}

let folder = URL(fileURLWithPath: CommandLine.arguments[1])
var screenTries = 0
let screenLock = NSLock()
var tries: Int { screenLock.lock(); defer { screenLock.unlock() }; return screenTries }

func app(_ name: String, _ computer: Computer) -> (NativeAudioCapture, String) {
    let path = folder.appendingPathComponent(name).path
    precondition(mkfifo(path, 0o600) == 0)
    let capture = NativeAudioCapture(fifo: URL(fileURLWithPath: path))
    var timing = TapCapture.Timing()
    timing.waiting = 0.2; timing.firstCheck = 0.3; timing.again = 0.6; timing.stall = 0.4; timing.slow = 0.5
    timing.tick = 0.02; timing.retryMax = 0.15; timing.firstData = 0.3; timing.deaf = 0.4
    timing.giveUp = 3; timing.stuckAfter = 0.5
    timing.settle = 0.05; timing.settleMax = 0.3; timing.grace = 0.1
    timing.tail = 0.1; timing.verifyZeros = 0.6; timing.rebuildSpacing = 0.8; timing.handover = 0.5
    capture.soundTiming = timing
    capture.soundHardware = { computer }
    capture.microphoneStatus = { .authorized }
    capture.screenStandIn = { _ in screenLock.lock(); screenTries += 1; screenLock.unlock() }
    capture.screenGranted = { true }
    return (capture, path)
}

var out: [String: Any] = [:]
NativeAudioCapture.settings = Memory()
let broke = AudioFailure(call: "AudioHardwareCreateProcessTap", status: -1, refused: false)
let refusal = AudioFailure(call: "x", status: 560492391, refused: true)
let many = 40

// Two meetings in one run of the app, the microphone no better in the second.
for (name, set) in [("noMicrophone", { (c: Computer) in c.noMicrophone = true }),
                    ("zeroMicrophone", { (c: Computer) in c.microphoneLevel = 0 })] {
    let computer = Computer()
    set(computer)
    let (capture, path) = app(name, computer)
    capture.start()
    var heard: [[String]] = []
    for _ in 0..<2 {
        let meeting = Meeting(path)
        Thread.sleep(forTimeInterval: 1.2)
        heard.append(meeting.words)
        meeting.end()
        Thread.sleep(forTimeInterval: 2.5)  // the app notices the meeting has gone
    }
    out[name] = heard
    capture.stop()
}

// Everything that can go wrong, with nothing pressed: screen recording is never begun.
// Each case: how the computer is at the start, and what happens half a second in.
typealias Change = (Computer) -> Void
func held(_ c: Computer, _ change: () -> Void) { c.lock.lock(); change(); c.lock.unlock() }
let starts: [(String, Change)] = [
    ("fine", { _ in }),
    ("brokeOnce", { $0.failures = [broke] }),
    ("brokeAlways", { $0.failures = Array(repeating: broke, count: many) }),
    ("refusedOnce", { $0.failures = [refusal] }),
    ("refusedAlways", { $0.failures = Array(repeating: refusal, count: many) }),
    ("refusedThenBroke", { $0.failures = [refusal] + Array(repeating: broke, count: many) }),
    ("allZeros", { $0.systemLevel = 0; $0.probeAnswer = .silent }),
    ("unsure", { $0.systemLevel = 0; $0.probeAnswer = .unavailable }),
    ("dead", { $0.dead = true }),
    ("noComputerStream", { $0.noSystem = true }),
    ("nothingAtAll", { $0.failures = Array(repeating: broke, count: many); $0.noMicrophoneAlone = true }),
]
let changes: [(String, Change)] = [
    ("nothing", { _ in }),
    ("deviceChanges", { $0.changed?() }),
    ("thenBreaks", { c in held(c) { c.failures = Array(repeating: broke, count: many) }; c.changed?() }),
    ("thenRefused", { c in held(c) { c.failures = Array(repeating: refusal, count: many) }; c.changed?() }),
    ("stopsArriving", { c in held(c) { c.frozen = true } }),
]
var cases: [String: [String]] = [:]
let group = DispatchGroup(), results = NSLock()
for (start, set) in starts {
    for (change, later) in changes {
        let computer = Computer()
        set(computer)
        let (capture, path) = app("\(start)-\(change)", computer)
        capture.start()
        let meeting = Meeting(path)
        DispatchQueue.global().async(group: group) {
            Thread.sleep(forTimeInterval: 0.5)
            later(computer)
            Thread.sleep(forTimeInterval: 1.0)
            results.lock(); cases["\(start)-\(change)"] = meeting.words; results.unlock()
            capture.stop()
            meeting.end()
        }
    }
}
// A question left on the screen, and one answered with a fault behind it.
for answered in [false, true] {
    let computer = Computer(), question = DispatchSemaphore(value: 0)
    computer.answer = question
    computer.failures = Array(repeating: broke, count: many)
    let (capture, path) = app("asked-\(answered)", computer)
    capture.start()
    let meeting = Meeting(path)
    DispatchQueue.global().async(group: group) {
        Thread.sleep(forTimeInterval: 0.5)
        if answered { question.signal() }
        Thread.sleep(forTimeInterval: 1.0)
        results.lock(); cases["asked-\(answered)"] = meeting.words; results.unlock()
        capture.stop()
        meeting.end()
    }
}
group.wait()
out["cases"] = cases
out["screenTriesUnpressed"] = tries

// A way of recording chosen between meetings holds from the very next one, both ways.
do {
    NativeAudioCapture.settings = Memory()
    let computer = Computer()
    let (capture, path) = app("chosen", computer)
    var ways: [String] = []
    func one() {
        let taps = computer.both, screens = tries
        let meeting = Meeting(path)
        Thread.sleep(forTimeInterval: 1.0)
        meeting.end()
        ways.append((computer.both > taps ? "tap" : "") + (tries > screens ? "screen" : ""))
        Thread.sleep(forTimeInterval: 3.5)  // the app notices the meeting has gone
    }
    capture.start()
    one()
    capture.useScreenRecording()                      // chosen with no meeting running
    one()
    NativeAudioCapture.settings.removeObject(forKey: NativeAudioCapture.switchKey)   // "the new way" in Settings
    one()
    one()
    out["chosen"] = ways
    capture.stop()
}
// The new way chosen while screen recording still waits for its permission.
do {
    NativeAudioCapture.settings = Memory()
    NativeAudioCapture.settings.set("screen", forKey: NativeAudioCapture.switchKey)
    let computer = Computer()
    let (capture, path) = app("waiting-for-permission", computer)
    capture.screenGranted = { false }
    let screens = tries
    capture.start()
    let meeting = Meeting(path)
    Thread.sleep(forTimeInterval: 1.5)
    let before = [computer.both, tries - screens]
    NativeAudioCapture.settings.removeObject(forKey: NativeAudioCapture.switchKey)
    Thread.sleep(forTimeInterval: 2.0)
    out["leftTheWait"] = [before == [0, 0], computer.both > 0, tries - screens == 0]
    capture.stop()
    meeting.end()
    NativeAudioCapture.settings = Memory()
}

// A meeting that gives up while screen recording waits for its permission: whatever ends
// the wait afterwards, the permission back or the new way chosen, nothing is captured
// until there is a meeting again.
for ending in ["granted", "chosenAway"] {
    NativeAudioCapture.settings = Memory()
    NativeAudioCapture.settings.set("screen", forKey: NativeAudioCapture.switchKey)
    let computer = Computer()
    let (capture, path) = app("gave-up-\(ending)", computer)
    let allowing = NSLock()
    var allowed = true
    capture.screenGranted = { allowing.lock(); defer { allowing.unlock() }; return allowed }
    func allow(_ value: Bool) { allowing.lock(); allowed = value; allowing.unlock() }
    let screens = tries
    capture.start()
    Thread.sleep(forTimeInterval: 0.5)                 // waiting for a meeting, the permission there
    allow(false)
    let meeting = Meeting(path)
    Thread.sleep(forTimeInterval: 0.8)                 // it comes, and waits for the permission
    meeting.end()                                      // and gives up
    Thread.sleep(forTimeInterval: 0.2)
    if ending == "granted" { allow(true) } else { NativeAudioCapture.settings.removeObject(forKey: NativeAudioCapture.switchKey) }
    Thread.sleep(forTimeInterval: 2.5)
    let without = [tries - screens, computer.both + computer.alone]
    let next = Meeting(path)
    Thread.sleep(forTimeInterval: 1.5)
    let with = ending == "granted" ? tries - screens > 0 : computer.both > 0
    out["gaveUp-\(ending)"] = [without == [0, 0], with]
    capture.stop()
    next.end()
    NativeAudioCapture.settings = Memory()
}

// The person's press, and only that, leads there.
let computer = Computer()
computer.failures = Array(repeating: broke, count: many)
let (capture, path) = app("pressed", computer)
capture.start()
let meeting = Meeting(path)
let base = tries
Thread.sleep(forTimeInterval: 1.0)
let before = tries
capture.useScreenRecording()
Thread.sleep(forTimeInterval: 1.0)
out["pressed"] = [before - base, tries - before > 0, meeting.words]
capture.stop()
meeting.end()

// A capture that receives nothing: the app passes on what is said and what was measured,
// and builds nothing again while the meeting is paused (the service leaves a mark by the pipe).
do {
    NativeAudioCapture.settings = Memory()
    NativeAudioCapture.settings.set(true, forKey: NativeAudioCapture.askedKey)
    let computer = Computer()
    computer.deafRuns = 1
    computer.systemLevel = 0
    let (capture, path) = app("deaf", computer)
    precondition(FileManager.default.createFile(atPath: path + ".paused", contents: nil))
    capture.start()
    let meeting = Meeting(path)
    Thread.sleep(forTimeInterval: 1.5)
    computer.lock.lock(); let during = computer.both; computer.lock.unlock()
    try! FileManager.default.removeItem(atPath: path + ".paused")
    Thread.sleep(forTimeInterval: 2.0)
    computer.lock.lock(); let after = computer.both; computer.lock.unlock()
    out["deaf"] = ["during": during, "after": after, "words": meeting.words, "checks": meeting.checks]
    meeting.end()
    capture.stop()
}

// The microphone's question answered only after the meeting has begun without it.
do {
    NativeAudioCapture.settings = Memory()
    NativeAudioCapture.settings.set(true, forKey: NativeAudioCapture.askedKey)
    let computer = Computer()
    let (capture, path) = app("microphone-late", computer)
    let asking = NSLock()
    var status = AVAuthorizationStatus.notDetermined
    capture.microphoneStatus = { asking.lock(); defer { asking.unlock() }; return status }
    capture.start()
    let meeting = Meeting(path)
    Thread.sleep(forTimeInterval: 1.0)
    let before = meeting.words
    asking.lock(); status = .authorized; asking.unlock()
    Thread.sleep(forTimeInterval: 4.0)
    computer.lock.lock(); let recording = computer.runs.contains { !$0.closed && $0.hasMicrophone }; computer.lock.unlock()
    out["microphoneLate"] = ["before": before, "after": meeting.words, "recording": recording, "cutOff": meeting.cutOff]
    meeting.end()
    capture.stop()
}

// Both questions still on the screen when the meeting begins: the microphone's answered
// first, the computer's sound a good while later, as the two boxes come.
do {
    NativeAudioCapture.settings = Memory()
    let computer = Computer(), question = DispatchSemaphore(value: 0)
    computer.answer = question
    let (capture, path) = app("both-late", computer)
    let asking = NSLock()
    var status = AVAuthorizationStatus.notDetermined
    capture.microphoneStatus = { asking.lock(); defer { asking.unlock() }; return status }
    capture.start()
    let meeting = Meeting(path)
    Thread.sleep(forTimeInterval: 1.5)
    asking.lock(); status = .authorized; asking.unlock()
    Thread.sleep(forTimeInterval: 4.0)
    question.signal()
    Thread.sleep(forTimeInterval: 2.0)
    out["bothLate"] = ["words": meeting.words, "cutOff": meeting.cutOff]
    meeting.end()
    capture.stop()
    NativeAudioCapture.settings = Memory()
}

// The computer's sound not allowed and the microphone's box answered late: the meeting goes
// on, and what it was told does not stand in the way of telling the next one.
do {
    NativeAudioCapture.settings = Memory()
    NativeAudioCapture.settings.set(true, forKey: NativeAudioCapture.askedKey)
    let computer = Computer()
    computer.systemLevel = 0
    computer.probeAnswer = .silent
    let (capture, path) = app("late-then-next", computer)
    let asking = NSLock()
    var status = AVAuthorizationStatus.notDetermined
    capture.microphoneStatus = { asking.lock(); defer { asking.unlock() }; return status }
    capture.start()
    let first = Meeting(path)
    Thread.sleep(forTimeInterval: 1.5)
    asking.lock(); status = .authorized; asking.unlock()
    Thread.sleep(forTimeInterval: 4.0)
    let one: [String: Any] = ["words": first.words, "cutOff": first.cutOff]
    first.end()
    Thread.sleep(forTimeInterval: 2.5)
    let second = Meeting(path)
    Thread.sleep(forTimeInterval: 2.0)
    out["lateThenNext"] = [one, ["words": second.words, "cutOff": second.cutOff]]
    second.end()
    capture.stop()
    NativeAudioCapture.settings = Memory()
}

// Told by the service's word that the meeting is paused, with no mark beside the pipe.
do {
    NativeAudioCapture.settings = Memory()
    let computer = Computer()
    let (capture, path) = app("held", computer)
    capture.start()
    let meeting = Meeting(path)
    Thread.sleep(forTimeInterval: 0.8)
    var seen: [Int] = []
    for on in [false, true, false] {
        capture.hold(on)
        Thread.sleep(forTimeInterval: 0.3)
        _ = meeting.taken()
        Thread.sleep(forTimeInterval: 0.5)
        seen.append(meeting.taken())
    }
    out["held"] = seen
    capture.stop()
    meeting.end()
}

print(String(data: try! JSONSerialization.data(withJSONObject: out), encoding: .utf8)!)
"""


@unittest.skipUnless(sys.platform == "darwin" and shutil.which("swiftc"), "needs macOS and Swift")
class MacSoundMeetingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as temporary:
            work = pathlib.Path(temporary)
            computer = COMPUTER.replace("import Foundation\n", "import AVFoundation\nimport Darwin\nimport Foundation\n", 1)
            (work / "main.swift").write_text(HELPER_LEAVES + computer + HARNESS, encoding="utf-8")
            build = subprocess.run(["swiftc", "-O", "-target", "arm64-apple-macos15.0" if __import__("platform").machine() == "arm64"
                                    else "x86_64-apple-macos15.0",
                                    *(str(ROOT / "native/mac" / name) for name in
                                      ("NativeAudio.swift", "SystemAudio.swift", "SystemAudioHAL.swift")),
                                    str(work / "main.swift"), "-o", str(work / "check")],
                                   capture_output=True, text=True, timeout=600)
            assert build.returncode == 0, build.stderr[-3000:]
            pipes = work / "pipes"
            pipes.mkdir()
            code, output, errors = run_check(work / "check", pipes, timeout=300)
            assert code == 0, output[-2000:] + errors[-2000:]
            cls.out = json.loads(output.strip().splitlines()[-1])

    def test_a_capture_that_receives_nothing_is_built_again_once_the_pause_is_over(self):
        deaf = self.out["deaf"]
        self.assertEqual((deaf["during"], deaf["after"]), (1, 2))
        self.assertEqual(deaf["words"], ["computer-reconnecting", "computer-ok"])
        self.assertTrue(any(line.startswith("check: check=tone probe=heard") for line in deaf["checks"]), deaf["checks"])
        self.assertTrue(any(line.startswith("check: rebuild n=1") for line in deaf["checks"]), deaf["checks"])

    def test_a_microphone_allowed_after_the_meeting_began_is_recorded_and_the_notice_goes(self):
        late = self.out["microphoneLate"]
        said = lambda words: [word for word in words if word != "computer-gap"]
        self.assertEqual(said(late["before"]), ["mic-missing"])
        self.assertFalse(late["cutOff"])                     # the meeting goes on, in the same pipe
        self.assertTrue(late["recording"])
        self.assertEqual(said(late["after"]), ["mic-missing", "mic-ok"])

    def test_notices_put_up_before_the_late_answers_both_go(self):
        self.assertFalse(self.out["bothLate"]["cutOff"])
        words = [word for word in self.out["bothLate"]["words"] if word != "computer-gap"]  # that one is for the record only
        self.assertEqual(sorted(words[:2]), ["computer-waiting", "mic-missing"], words)
        self.assertEqual(sorted(words[2:]), ["computer-ok", "mic-ok"], words)

    def test_the_next_meeting_is_told_what_the_last_one_was(self):
        first, second = self.out["lateThenNext"]
        self.assertFalse(first["cutOff"], first)
        self.assertIn("computer-denied", first["words"])
        self.assertIn("mic-ok", first["words"])
        self.assertIn("computer-denied", second["words"], second)

    def test_told_of_a_pause_without_the_mark_nothing_is_sent_on(self):
        going, held, again = self.out["held"]
        self.assertGreater(going, 1000)
        self.assertEqual(held, 0)
        self.assertGreater(again, 1000)

    def test_without_the_persons_press_nothing_leads_to_screen_recording(self):
        cases = self.out["cases"]
        self.assertEqual(len(cases), 57)
        self.assertEqual(self.out["screenTriesUnpressed"], 0)
        self.assertEqual([name for name, words in cases.items() if any(w.startswith("screen-") for w in words)], [])
        # The cases really did go wrong.
        self.assertIn("computer-stuck", cases["brokeAlways-nothing"])
        self.assertIn("computer-denied", cases["refusedAlways-nothing"])
        self.assertIn("computer-lost", cases["dead-nothing"])

    def test_the_persons_press_does(self):
        before, began, words = self.out["pressed"]
        self.assertEqual([before, began], [0, True])
        self.assertEqual(words[-1], "screen-chosen")

    def test_a_way_chosen_between_meetings_holds_from_the_next_one(self):
        self.assertEqual(self.out["chosen"], ["tap", "screen", "tap", "tap"])
        self.assertEqual(self.out["leftTheWait"], [True, True, True])

    def test_nothing_is_captured_for_a_meeting_that_has_gone(self):
        for ending in ("granted", "chosenAway"):
            self.assertEqual(self.out[f"gaveUp-{ending}"], [True, True], ending)  # nothing, then the next one is served

    def test_a_second_meeting_is_told_about_its_microphone_again(self):
        for name in ("noMicrophone", "zeroMicrophone"):
            first, second = self.out[name]
            self.assertIn("mic-missing", first, name)
            self.assertIn("mic-missing", second, name)


if __name__ == "__main__":
    unittest.main()
