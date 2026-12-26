"""The two-permission way of taking the computer's sound: what it does when the
permission is missing, not answered or withdrawn, when devices come and go, and
when something breaks. native/mac/SystemAudio.swift is compiled with a made-up
computer; no audio device is opened, nothing is asked and nothing is heard."""
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]

CHECK = r"""
import Foundation

final class Run: AudioRun {
    let hasMicrophone: Bool
    let tapped: Bool
    var deliver: ((SoundBlock) -> Void)?
    private(set) var closed = false
    init(_ tapped: Bool, _ microphone: Bool, _ deliver: @escaping (SoundBlock) -> Void) {
        self.tapped = tapped; self.hasMicrophone = microphone; self.deliver = deliver
    }
    func close() { closed = true; deliver = nil }
}

/// A computer whose answers the check sets; blocks arrive every 10 ms while a run is open.
final class Computer: AudioHardware {
    var changed: (() -> Void)?
    let lock = NSLock()
    var runs: [Run] = []
    var systemLevel: Float = 0.1, microphoneLevel: Float = 0.2
    var probeAnswer = ProbeResult.heard
    var probes = 0
    var answer: DispatchSemaphore?            // the question on screen: opening waits for this
    var failures: [AudioFailure] = []         // the next openings fail with these
    var noMicrophone = false
    var frozen = false                        // nothing arrives any more
    var noSystem = false                      // the joined device brings the microphone's stream only
    var dead = false                          // the joined device opens and never calls back
    var noMicrophoneAlone = false             // the microphone cannot be opened by itself either
    var both = 0, alone = 0

    init() {
        Thread.detachNewThread { [weak self] in
            while let self {
                Thread.sleep(forTimeInterval: 0.01)
                self.lock.lock()
                let open = self.runs.filter { !$0.closed && !($0.tapped && self.dead) }, quiet = self.frozen
                self.lock.unlock()
                if quiet { continue }
                for run in open {
                    run.deliver?(SoundBlock(microphone: run.hasMicrophone ? [Float](repeating: self.microphoneLevel, count: 480) : [],
                                            system: run.tapped && !self.noSystem ? [Float](repeating: self.systemLevel, count: 480) : [], rate: 48_000))
                }
            }
        }
    }

    func openBoth(microphone: Bool, deliver: @escaping (SoundBlock) -> Void) throws -> AudioRun {
        lock.lock(); both += 1; let wait = answer; lock.unlock()
        if let wait { wait.wait(); wait.signal() }
        lock.lock(); defer { lock.unlock() }
        if !failures.isEmpty { throw failures.removeFirst() }
        let run = Run(true, microphone && !noMicrophone, deliver)
        runs.append(run)
        frozen = false
        return run
    }

    func openMicrophone(deliver: @escaping (SoundBlock) -> Void) throws -> AudioRun {
        lock.lock(); defer { lock.unlock() }
        alone += 1
        if noMicrophoneAlone { throw AudioFailure(call: "default input", status: 0, refused: false) }
        let run = Run(false, true, deliver)
        runs.append(run)
        return run
    }

    func probe() -> ProbeResult {
        lock.lock(); probes += 1; let result = probeAnswer; lock.unlock()
        return result
    }

    var open: Int { lock.lock(); defer { lock.unlock() }; return runs.filter { !$0.closed }.count }
}

final class Trial {
    let computer = Computer()
    let lock = NSLock()
    var words: [String] = [], system = 0, microphone = 0, loud = 0, switched = 0
    var capture: TapCapture!

    var confirmed = 0, had = 0
    init(screenAllowed: Bool = false, microphone wanted: Bool = true, unanswered: Bool = true,
         wasMissing: Bool = false, _ setUp: (Computer) -> Void = { _ in }) {
        var timing = TapCapture.Timing()
        timing.waiting = 0.2; timing.firstCheck = 0.3; timing.again = 0.6; timing.stall = 0.5
        timing.tick = 0.02; timing.retryMax = 0.2; timing.switchWithin = 5; timing.slow = 2; timing.firstData = 0.4; timing.deaf = 0.4
        setUp(computer)
        capture = TapCapture(hardware: computer, screenAllowed: { screenAllowed }, timing: timing, unanswered: { unanswered },
                             answered: { [weak self] in self?.confirmed += 1 },
                             heard: { [weak self] in self?.had += 1 }, microphoneWasMissing: wasMissing)
        capture.start(microphone: wanted, send: { [self] tag, samples in
            lock.lock(); defer { lock.unlock() }
            if tag == TapCapture.system { system += samples.count; if samples.contains(where: { abs($0) > 0.01 }) { loud += 1 } }
            if tag == TapCapture.microphone { microphone += samples.count }
        }, say: { [self] word in lock.lock(); words.append(word.rawValue); lock.unlock() },
        screenInstead: { [self] in lock.lock(); switched += 1; lock.unlock() })
    }

    func after(_ seconds: Double) -> [String: Any] {
        Thread.sleep(forTimeInterval: seconds)
        lock.lock(); defer { lock.unlock() }
        return ["words": words, "system": system, "microphone": microphone, "loud": loud, "switched": switched,
                "probes": computer.probes, "both": computer.both, "alone": computer.alone, "open": computer.open]
    }

    func end() -> [String: Any] {
        let began = Date()
        capture.stop()
        var last = after(0.1)
        last["stopSeconds"] = Date().timeIntervalSince(began)
        return last
    }
}

var out: [String: Any] = [:]

var t = Trial()
out["allowed"] = [t.after(1.0), t.end()]

t = Trial(screenAllowed: true) { $0.systemLevel = 0; $0.probeAnswer = .silent }
out["denied"] = [t.after(1.0), t.end()]

t = Trial { $0.systemLevel = 0; $0.probeAnswer = .heard }
during = t.after(0.7)
t.computer.probeAnswer = .silent                          // withdrawn during a silence already looked into
out["quiet"] = [during, t.after(1.4), t.end()]

var question = DispatchSemaphore(value: 0)
t = Trial(screenAllowed: true) { $0.answer = question }
var during = t.after(0.7)
question.signal()
out["waiting"] = [during, t.after(0.8), t.end()]

question = DispatchSemaphore(value: 0)
t = Trial { $0.answer = question }
out["stoppedWhileAsked"] = [t.after(0.5), t.end()]
question.signal()
out["answeredAfterStop"] = [t.after(0.3)]

let broke = AudioFailure(call: "AudioHardwareCreateProcessTap", status: -1, refused: false)
t = Trial(screenAllowed: true) { $0.failures = [broke] }
out["brokeWithScreen"] = [t.after(0.6), t.end()]

t = Trial { $0.failures = [broke, broke] }
out["brokeWithoutScreen"] = [t.after(1.5), t.end()]

t = Trial(screenAllowed: true) { $0.failures = [AudioFailure(call: "x", status: 560492391, refused: true)]; $0.systemLevel = 0; $0.probeAnswer = .silent }
out["refused"] = [t.after(1.2), t.end()]

question = DispatchSemaphore(value: 0)
t = Trial(screenAllowed: true) { $0.answer = question; $0.failures = [broke] }
_ = t.after(0.5)
question.signal()
out["failedAfterAsking"] = [t.after(0.8), t.end()]

t = Trial { $0.systemLevel = 0; $0.probeAnswer = .unavailable }
during = t.after(0.7)
t.computer.systemLevel = 0.1
out["unsureThenSound"] = [during, t.after(0.5), t.end()]

t = Trial()
during = t.after(0.5)
t.computer.changed?()                                     // another output, a headset, a wake from sleep
out["changed"] = [during, t.after(0.6), t.end()]

t = Trial()
during = t.after(0.5)
t.computer.lock.lock(); t.computer.frozen = true; t.computer.lock.unlock()
out["stalled"] = [during, t.after(1.2), t.end()]

t = Trial()
during = t.after(1.0)
t.computer.systemLevel = 0; t.computer.probeAnswer = .silent   // withdrawn while the meeting runs
out["withdrawn"] = [during, t.after(1.8), t.end()]

t = Trial { $0.noMicrophone = true }
out["noMicrophone"] = [t.after(0.8), t.end()]

question = DispatchSemaphore(value: 0)
t = Trial(unanswered: false) { $0.answer = question }          // asked before: a device that is slow to open
during = t.after(0.8)
question.signal()
out["slowStart"] = [during, t.after(0.8), t.end()]
out["confirmed"] = t.confirmed

// A joined device that gives nothing of the computer's sound, while the probe (which
// listens through a device of its own) would say all is well.
t = Trial { $0.noSystem = true }
during = t.after(1.2)
t.computer.lock.lock(); t.computer.noSystem = false; t.computer.lock.unlock()
out["noSystemStream"] = [during, t.after(1.2), t.end()]
t = Trial { $0.dead = true }
out["deadDevice"] = [t.after(1.6), t.end()]
t = Trial { $0.noSystem = true }
for _ in 0..<6 { _ = t.after(0.15); t.computer.changed?() }       // built again before the wait is over
out["changingWithoutData"] = [t.after(0.1), t.end()]

out["streams"] = [
    "channelsForMono": tapChannels(besides: [1]), "channelsForStereo": tapChannels(besides: [2]),
    "channelsForThree": tapChannels(besides: [3]),
    "tapLast": tapStream(device: [1, 2], tap: 2, microphone: [1]) ?? -1,
    "tapFirst": tapStream(device: [2, 1], tap: 2, microphone: [1]) ?? -1,
    "monoTapFirst": tapStream(device: [1, 3], tap: 1, microphone: [3]) ?? -1,
    "alike": tapStream(device: [1, 1], tap: 1, microphone: [1]) ?? -1,
    "noneMatches": tapStream(device: [1, 1], tap: 2, microphone: [1]) ?? -1,
    "streamMissing": tapStream(device: [1], tap: 2, microphone: [1]) ?? -1,
    "toneFirst": streamWithTone([0.01, 0.0001]) ?? -1, "toneLast": streamWithTone([0.0001, 0.01]) ?? -1,
    "toneInBoth": streamWithTone([0.01, 0.009]) ?? -1, "toneInNeither": streamWithTone([0.0001, 0.0002]) ?? -1]

// Screen recording is never a way round a permission that is in doubt: every way the
// review found, and what an earlier meeting left.
let refusal = AudioFailure(call: "x", status: 560492391, refused: true)
t = Trial(screenAllowed: true) { $0.systemLevel = 0; $0.probeAnswer = .silent }
_ = t.after(0.7)
t.computer.lock.lock(); t.computer.failures = [broke]; t.computer.lock.unlock()
t.computer.changed?()                                            // another device, and the reopening fails
out["deniedThenBroke"] = [t.after(0.8), t.end()]
t = Trial(screenAllowed: true) { $0.failures = [refusal, broke] }
out["refusedThenBroke"] = [t.after(0.9), t.end()]
question = DispatchSemaphore(value: 0)
t = Trial(screenAllowed: true) { $0.answer = question; $0.failures = [broke, broke] }
_ = t.after(0.5)
question.signal()
out["askedThenBrokeTwice"] = [t.after(1.2), t.end()]
t = Trial(screenAllowed: true) { $0.systemLevel = 0; $0.probeAnswer = .unavailable }
_ = t.after(0.7)
t.computer.lock.lock(); t.computer.failures = [broke]; t.computer.lock.unlock()
t.computer.changed?()
out["unsureThenBroke"] = [t.after(0.8), t.end()]
t = Trial(screenAllowed: screenMayStandIn(granted: true, heard: false, doubted: false)) { $0.failures = [broke] }
out["refusedLastTime"] = [t.after(0.6), t.end()]
t = Trial(screenAllowed: screenMayStandIn(granted: true, heard: nil, doubted: true)) { $0.failures = [broke] }
out["doubtedLastTime"] = [t.after(0.6), t.end()]
out["standIn"] = [screenMayStandIn(granted: true, heard: nil, doubted: false),
                  screenMayStandIn(granted: true, heard: true, doubted: false),
                  screenMayStandIn(granted: false, heard: true, doubted: false),
                  screenMayStandIn(granted: true, heard: false, doubted: false),
                  screenMayStandIn(granted: true, heard: true, doubted: true)]
out["doubt"] = [SoundWord.computerWaiting, .computerDenied, .computerUnsure, .computerOK, .computerLost, .microphoneMissing]
    .map { doubtLeft(by: $0).map { $0 ? "doubted" : "cleared" } ?? "same" }
t = Trial()
out["knownToBeHad"] = [t.after(1.5)]
out["had"] = t.had
_ = t.end()

// The microphone: only zeros, back again, gone with the other, or back after a meeting's restart.
t = Trial { $0.microphoneLevel = 0 }
during = t.after(1.0)
t.computer.microphoneLevel = 0.2
out["zeroMicrophone"] = [during, t.after(0.4), t.end()]
t = Trial()
_ = t.after(0.8)
t.computer.microphoneLevel = 0                                   // muted at the headset, after it has worked
out["mutedLater"] = [t.after(1.0), t.end()]
t = Trial { $0.noMicrophone = true }
during = t.after(0.6)
t.computer.noMicrophone = false
t.computer.changed?()
out["microphoneBack"] = [during, t.after(0.6), t.end()]
t = Trial { $0.failures = [broke, broke, broke, broke, broke, broke]; $0.noMicrophoneAlone = true }
out["nothingLeft"] = [t.after(0.6), t.end()]
t = Trial(wasMissing: true)
out["backAfterRestart"] = [t.after(0.6), t.end()]

// Before a meeting: the questions, one after the other, and how long it waits.
func ask(_ computer: Computer?, mic: ((@escaping () -> Void) -> Void)?, limit: Double) -> [String: Any] {
    let began = Date()
    let answered = awaitAnswers(microphone: mic, computer: computer, limit: limit)
    let took = Date().timeIntervalSince(began)
    Thread.sleep(forTimeInterval: 0.2)
    return ["answered": answered, "took": took, "opened": computer?.both ?? 0, "open": computer?.open ?? 0]
}
func later(_ seconds: Double) -> ((@escaping () -> Void) -> Void) {
    { done in DispatchQueue.global().asyncAfter(deadline: .now() + seconds) { done() } }
}
var before: [String: Any] = [:]
before["nothingToAsk"] = ask(nil, mic: nil, limit: 2)
var c = Computer()
before["both"] = ask(c, mic: later(0.3), limit: 3)
c = Computer()
var asked = DispatchSemaphore(value: 0)
c.answer = asked
DispatchQueue.global().asyncAfter(deadline: .now() + 0.4) { asked.signal() }
before["answeredInTime"] = ask(c, mic: nil, limit: 3)
c = Computer()
asked = DispatchSemaphore(value: 0)
c.answer = asked
before["nobodyAnswers"] = ask(c, mic: nil, limit: 0.6)
asked.signal()                                                  // answered after the meeting has begun
Thread.sleep(forTimeInterval: 0.3)
before["closedLate"] = c.open
c = Computer()
before["microphoneNeverAnswered"] = ask(c, mic: { _ in }, limit: 0.6)
c = Computer()
c.failures = [AudioFailure(call: "x", status: 1, refused: true)]
before["refused"] = ask(c, mic: nil, limit: 2)
c = Computer()
c.failures = [AudioFailure(call: "x", status: 1, refused: false)]
before["broke"] = ask(c, mic: nil, limit: 2)
out["before"] = before

// An hour of blocks through the converter: what comes out stays in step with what went in.
let a = Resampler(), b = Resampler()
var inside = 0, first = 0, second = 0
let block = (0..<512).map { Float(sin(Double($0) * 0.05)) * 0.3 }
while inside < 48_000 * 3600 {
    inside += block.count
    first += a.convert(block, from: 48_000).count
    second += b.convert(block, from: 48_000).count
}
out["hour"] = ["expected": inside / 3, "first": first, "second": second]

out["probeTone"] = {
    let rate = 48_000.0
    func tone(_ frequency: Double, _ level: Float) -> [Float] { (0..<19_200).map { level * Float(sin(2 * Double.pi * frequency * Double($0) / rate)) } }
    let nothing = [Float](repeating: 0, count: 19_200)
    return [ProbeTone.heard(before: nothing, during: tone(15, 0.01), rate: rate),
            ProbeTone.heard(before: nothing, during: nothing, rate: rate),
            ProbeTone.heard(before: nothing, during: tone(440, 0.05), rate: rate),
            ProbeTone.heard(before: tone(15, 0.01), during: tone(15, 0.01), rate: rate)]
}()

print(String(data: try! JSONSerialization.data(withJSONObject: out), encoding: .utf8)!)
"""


@unittest.skipUnless(sys.platform == "darwin" and shutil.which("swiftc"), "needs macOS and Swift")
class MacSystemAudioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as temporary:
            work = pathlib.Path(temporary)
            (work / "main.swift").write_text(CHECK, encoding="utf-8")
            # The helper's tone and its detection live beside the device calls; only that part is taken.
            tone = (ROOT / "native/mac/SystemAudioHAL.swift").read_text(encoding="utf-8")
            (work / "tone.swift").write_text("import AVFoundation\nimport Foundation\n" + tone[tone.index("/// The small helper that makes"):],
                                             encoding="utf-8")
            build = subprocess.run(["swiftc", "-O", str(ROOT / "native/mac/SystemAudio.swift"), str(work / "tone.swift"),
                                    str(work / "main.swift"), "-o", str(work / "check")],
                                   capture_output=True, text=True, timeout=600)
            assert build.returncode == 0, build.stderr[-3000:]
            run = subprocess.run([str(work / "check")], capture_output=True, text=True, timeout=300)
            assert run.returncode == 0, run.stdout[-2000:] + run.stderr[-2000:]
            cls.out = json.loads(run.stdout.strip().splitlines()[-1])

    def test_allowed_both_channels_arrive_at_16_kHz_and_nothing_is_said(self):
        first, last = self.out["allowed"]
        self.assertEqual(first["words"], [])
        self.assertGreater(first["system"], 10_000)
        self.assertLess(abs(first["system"] - first["microphone"]), 400)
        self.assertEqual(last["open"], 0)

    def test_not_allowed_only_the_microphone_is_recorded_and_it_is_said_never_the_screen(self):
        first, last = self.out["denied"]
        self.assertEqual(first["words"], ["computer-denied"])
        self.assertEqual(first["switched"], 0)              # screen recording is allowed, and is not used
        self.assertGreater(first["microphone"], 10_000)
        self.assertEqual(last["switched"], 0)

    def test_silence_that_is_only_silence_says_nothing_and_is_looked_into_again(self):
        first, later, _ = self.out["quiet"]
        self.assertEqual(first["words"], [])
        self.assertGreaterEqual(first["probes"], 1)
        self.assertEqual(later["words"], ["computer-denied"])

    def test_while_macos_asks_the_microphone_is_recorded_and_the_window_is_told(self):
        during, after, last = self.out["waiting"]
        self.assertEqual(during["words"], ["computer-waiting"])
        self.assertGreater(during["microphone"], 3_000)
        self.assertEqual([during["system"], during["switched"]], [0, 0])
        self.assertEqual(after["words"], ["computer-waiting", "computer-ok"])
        self.assertGreater(after["system"], 3_000)
        self.assertEqual(after["open"], 1)                   # the microphone's own run has gone
        self.assertEqual(last["open"], 0)

    def test_a_slow_start_after_the_answer_is_not_taken_for_the_question(self):
        during, after, _ = self.out["slowStart"]
        self.assertEqual(during["words"], [])                # no question, nothing marked as missing
        self.assertGreater(during["microphone"], 3_000)      # and the microphone does not wait
        self.assertEqual(after["words"], [])
        self.assertEqual(self.out["confirmed"], 1)

    def test_before_a_meeting_the_questions_are_answered_first_or_waited_for_a_while(self):
        before = self.out["before"]
        self.assertEqual([before["nothingToAsk"]["answered"], before["nothingToAsk"]["opened"]], [True, 0])
        for name, answered in (("both", True), ("answeredInTime", True), ("refused", True), ("broke", False),
                               ("nobodyAnswers", False)):
            self.assertEqual([before[name]["answered"], before[name]["open"]], [answered, 0], name)  # nothing left recording
        self.assertGreaterEqual(before["both"]["took"], 0.3)
        self.assertGreaterEqual(before["answeredInTime"]["took"], 0.4)
        self.assertAlmostEqual(before["nobodyAnswers"]["took"], 0.6, delta=0.25)
        self.assertEqual(before["closedLate"], 0)
        # One limit for both: no time left, the second is not even asked before the meeting.
        self.assertAlmostEqual(before["microphoneNeverAnswered"]["took"], 0.6, delta=0.25)
        self.assertEqual(before["microphoneNeverAnswered"]["opened"], 0)

    def test_ending_the_meeting_does_not_wait_for_the_answer(self):
        _, last = self.out["stoppedWhileAsked"]
        self.assertLess(last["stopSeconds"], 1.0)
        self.assertEqual(self.out["answeredAfterStop"][0]["open"], 0)    # what opens later is closed

    def test_a_fault_goes_to_screen_recording_only_where_that_was_already_allowed(self):
        first, _ = self.out["brokeWithScreen"]
        self.assertEqual([first["words"], first["switched"]], [["screen-instead"], 1])
        first, last = self.out["brokeWithoutScreen"]
        self.assertEqual(first["words"], ["computer-lost", "computer-ok"])   # tried again until it works
        self.assertEqual(first["switched"], 0)
        self.assertGreaterEqual(first["alone"], 1)           # the microphone meanwhile
        self.assertEqual(last["open"], 0)

    def test_a_refusal_or_an_unanswered_question_is_not_taken_for_a_fault(self):
        first, _ = self.out["refused"]
        self.assertEqual([first["words"][0], first["switched"]], ["computer-denied", 0])
        first, _ = self.out["failedAfterAsking"]
        self.assertEqual(first["switched"], 0)
        self.assertIn("computer-lost", first["words"])

    def test_when_it_cannot_be_told_that_is_what_is_said_until_sound_comes(self):
        during, after, _ = self.out["unsureThenSound"]
        self.assertEqual(during["words"], ["computer-unsure"])
        self.assertEqual(after["words"], ["computer-unsure", "computer-ok"])

    def test_a_change_of_devices_or_a_stop_of_the_stream_is_built_again(self):
        for name in ("changed", "stalled"):
            during, after, last = self.out[name]
            self.assertEqual(after["both"], during["both"] + 1, name)
            self.assertGreater(after["system"], during["system"] + 3_000, name)
            self.assertEqual([after["open"], after["words"], last["open"]], [1, [], 0], name)

    def test_a_permission_withdrawn_in_a_meeting_is_found_out(self):
        during, after, _ = self.out["withdrawn"]
        self.assertEqual([during["words"], after["words"]], [[], ["computer-denied"]])

    def test_no_microphone_is_said_and_the_computer_is_still_recorded(self):
        first, _ = self.out["noMicrophone"]
        self.assertEqual(first["words"], ["mic-missing"])
        self.assertGreater(first["system"], 5_000)
        self.assertEqual(first["microphone"], 0)

    def test_a_device_without_the_computers_stream_is_said_not_passed_over(self):
        during, after, last = self.out["noSystemStream"]
        self.assertEqual(during["words"], ["computer-lost"])
        self.assertEqual(during["probes"], 0)                # its answer would be about another device
        self.assertGreater(during["microphone"], 5_000)
        self.assertEqual(after["words"], ["computer-lost", "computer-ok"])
        self.assertEqual(last["open"], 0)

    def test_a_device_that_brings_nothing_or_keeps_being_rebuilt_without_data_is_said(self):
        for name in ("deadDevice", "changingWithoutData"):
            first, last = self.out[name]
            self.assertEqual(first["words"], ["computer-lost"], name)
            self.assertGreaterEqual(first["alone"], 1, name)
            self.assertEqual(last["open"], 0, name)

    def test_which_stream_is_the_computers_is_read_from_the_device_not_assumed(self):
        streams = self.out["streams"]
        self.assertEqual([streams[k] for k in ("channelsForMono", "channelsForStereo", "channelsForThree")], [2, 1, 1])
        self.assertEqual([streams[k] for k in ("tapLast", "tapFirst", "monoTapFirst")], [1, 0, 0])
        self.assertEqual([streams[k] for k in ("alike", "noneMatches", "streamMissing")], [-1, -1, -1])
        self.assertEqual([streams[k] for k in ("toneFirst", "toneLast", "toneInBoth", "toneInNeither")], [0, 1, -1, -1])

    def test_screen_recording_never_goes_round_a_permission_in_doubt(self):
        for name in ("deniedThenBroke", "refusedThenBroke", "askedThenBrokeTwice", "unsureThenBroke",
                     "refusedLastTime", "doubtedLastTime"):
            first, last = self.out[name]
            self.assertEqual([first["switched"], last["switched"]], [0, 0], name)
            self.assertNotIn("screen-instead", last["words"], name)
        self.assertEqual(self.out["standIn"], [True, True, False, False, False])
        self.assertEqual(self.out["doubt"], ["doubted", "doubted", "doubted", "cleared", "same", "same"])
        self.assertEqual(self.out["had"], 1)                  # once, and it clears what was remembered

    def test_a_microphone_that_gives_only_zeros_is_said_until_it_gives_sound(self):
        during, after, _ = self.out["zeroMicrophone"]
        self.assertEqual(during["words"], ["mic-missing"])
        self.assertEqual(after["words"], ["mic-missing", "mic-ok"])
        first, _ = self.out["mutedLater"]
        self.assertEqual(first["words"], [])                   # muted on purpose after working: not a fault

    def test_a_microphone_that_comes_back_takes_its_notice_with_it(self):
        during, after, _ = self.out["microphoneBack"]
        self.assertEqual(during["words"], ["mic-missing"])
        self.assertEqual(after["words"], ["mic-missing", "mic-ok"])
        self.assertEqual(self.out["backAfterRestart"][0]["words"], ["mic-ok"])

    def test_when_the_microphone_cannot_be_had_either_that_is_said_too(self):
        first, _ = self.out["nothingLeft"]
        self.assertEqual(first["words"], ["computer-lost", "mic-missing"])

    def test_an_hour_through_the_converter_stays_in_step(self):
        hour = self.out["hour"]
        self.assertEqual(hour["first"], hour["second"])
        self.assertLess(abs(hour["first"] - hour["expected"]), 1_600)     # under a tenth of a second in an hour

    def test_the_probe_listens_for_its_own_tone_only(self):
        self.assertEqual(self.out["probeTone"], [True, False, False, False])


if __name__ == "__main__":
    unittest.main()
