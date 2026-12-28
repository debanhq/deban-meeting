"""A capture that opens without an error and receives nothing: found out with the
probe's tone or by listening to the programs that are playing, built again, and
said where that does not help. native/mac/SystemAudio.swift runs with the made-up
computer of test_mac_system_audio; no device is opened, nothing is asked and
nothing is heard."""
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
COMPUTER = AUDIO_CHECK[:AUDIO_CHECK.index("var out: [String: Any] = [:]")]

SCENARIOS = r"""
var out: [String: Any] = [:]

func set(_ t: Trial, _ change: (Computer) -> Void) { t.computer.lock.lock(); change(t.computer); t.computer.lock.unlock() }
func pause(_ t: Trial, _ on: Bool) { t.lock.lock(); t.paused = on; t.lock.unlock() }
func untilProbe(_ t: Trial, after count: Int) {
    let until = Date().addingTimeInterval(5)
    while Date() < until {
        t.computer.lock.lock(); let n = t.computer.probes; t.computer.lock.unlock()
        if n > count { return }
        Thread.sleep(forTimeInterval: 0.01)
    }
}

// Nobody speaks: the only sound is the probe's tone, which the capture receives.
var t = Trial { $0.systemLevel = 0 }
out["onlyTheTone"] = [t.after(2.5), t.end()]

// Broken once: the tone does not arrive, built again, fine from then on.
t = Trial { $0.systemLevel = 0; $0.deafRuns = 1 }
var first = t.after(1.3)
set(t) { $0.playingElsewhere = true; $0.voiceLevel = 0.2 }
out["brokenOnce"] = [first, t.after(0.6), t.end()]

// Broken for good: built again twice, not more, and said.
t = Trial { $0.systemLevel = 0; $0.deafRuns = 99 }
first = t.after(1.0)
let second = t.after(3.0)
out["brokenForGood"] = [first, second, t.after(2.0), t.end()]

// Healthy, and the first word comes long after the start.
t = Trial { $0.systemLevel = 0 }
_ = t.after(1.5)
set(t) { $0.playingElsewhere = true; $0.voiceLevel = 0.2 }
out["speaksLate"] = [t.after(1.5), t.end()]

// The tone arrives and another program's sound does not.
t = Trial { $0.systemLevel = 0; $0.deafToOthersRuns = 1; $0.otherPeak = 0.2 }
_ = t.after(1.0)
set(t) { $0.playingElsewhere = true; $0.voiceLevel = 0.2 }
out["othersNotReceived"] = [t.after(2.5), t.end()]

t = Trial { $0.systemLevel = 0; $0.deafToOthersRuns = 99; $0.otherPeak = 0.2; $0.playingElsewhere = true; $0.voiceLevel = 0.2 }
first = t.after(4.5)
out["othersNeverReceived"] = [first, t.end()]

// A muted video: it is "playing", and listening to it alone finds nothing.
func quietly(_ timing: inout TapCapture.Timing) { timing.silent = 1.0 }
t = Trial(tune: quietly) { $0.systemLevel = 0; $0.otherPeak = 0; $0.playingElsewhere = true }
out["mutedVideo"] = [t.after(3.0), t.end()]
// The same where it cannot be listened to alone: only "may not be recorded", nothing built again.
t = Trial(tune: quietly) { $0.systemLevel = 0; $0.playingElsewhere = true }
out["cannotListen"] = [t.after(3.0), t.end()]

// Nothing is built again while the meeting is paused.
t = Trial { $0.systemLevel = 0; $0.deafRuns = 1 }
pause(t, true)
first = t.after(2.0)
pause(t, false)
out["paused"] = [first, t.after(1.5), t.end()]

// Just allowed: what was opened while macOS asked is not kept.
let question = DispatchSemaphore(value: 0)
t = Trial(unanswered: true) { $0.answer = question }
first = t.after(0.6)
question.signal()
out["justAllowed"] = [first, t.after(1.0), t.end()]
t = Trial(unanswered: true)
out["allowedAtOnce"] = [t.after(1.0), t.end()]
t = Trial()
out["allowedBefore"] = [t.after(1.0), t.end()]

// Refused, then allowed in System Settings while the meeting runs.
t = Trial { $0.systemLevel = 0; $0.probeAnswer = .silent; $0.deafRuns = 1 }
first = t.after(1.0)
set(t) { $0.probeAnswer = .heard }
out["allowedLater"] = [first, t.after(2.0), t.end()]

// Built again twice while the person is speaking: the microphone goes on.
t = Trial { $0.systemLevel = 0; $0.deafRuns = 2; $0.openTakes = 0.3 }
out["speakingThroughIt"] = [t.after(4.0), t.end()]
t = Trial { $0.systemLevel = 0; $0.openTakes = 0.3 }             // the same, with nothing wrong
out["speakingAllWell"] = [t.after(4.0), t.end()]
// A second tap cannot be had while the first stands.
t = Trial { $0.systemLevel = 0; $0.deafRuns = 1; $0.noCoexist = true; $0.openTakes = 0.2 }
out["oneAtATime"] = [t.after(2.5), t.end()]

// The probe's helper is not a program that is playing.
t = Trial(tune: { $0.silent = 0.5; $0.verifyZeros = 0.1 }) { $0.systemLevel = 0; $0.helperCounts = true; $0.probeTakes = 0.4; $0.otherPeak = 0.2 }
out["helperNotCounted"] = [t.after(2.0), t.end()]

// Another program speaks while the probe listens: passed on, only the tone is taken out.
t = Trial { $0.systemLevel = 0; $0.probeTakes = 1.5 }
untilProbe(t, after: 0)
set(t) { $0.voiceLevel = 0.2 }
out["speechDuringProbe"] = [t.after(0.5), t.end()]

// The device's own word about which stream is which is wrong: never turned round. Said,
// built again, and nothing of either stream is passed on until the tone is where it belongs.
func wrongWayRound(_ runs: Int) -> Trial {
    Trial { $0.systemLevel = 0; $0.voiceLevel = 0.2; $0.microphoneLevel = 0.3; $0.swappedRuns = runs; $0.probeTakes = 0.4 }
}
t = wrongWayRound(1)
first = t.after(3.0)
out["swappedOnce"] = [first, t.after(1.5), t.end()]
t = wrongWayRound(99)
let soon = t.after(2.0)
first = t.after(3.0)
let longer = t.after(2.0)
set(t) { $0.swappedRuns = 0 }
t.computer.changed?()                       // another device
out["swappedAlways"] = [soon, first, longer, t.after(2.0), t.end()]

// A capture that has received sound and then no longer the tone, with nobody playing: not
// judged by the tone alone. Once others play and nothing arrives, listening to them finds it.
t = Trial { $0.systemLevel = 0.1 }
_ = t.after(1.0)
set(t) { $0.systemLevel = 0; $0.runs.last { $0.tapped }?.deaf = true }
first = t.after(2.5)
set(t) { $0.playingElsewhere = true; $0.otherPeak = 0.2 }
out["provenThenQuiet"] = [first, t.after(2.0), t.end()]

// Nothing of the computer's sound arrives, and the desk shakes the microphone at the tone's pitch.
t = Trial { $0.systemLevel = 0; $0.deafRuns = 99; $0.rumble = 0.008; $0.probeTakes = 0.4 }
out["rumble"] = [t.after(5.0), t.end()]

// The question answered long after everything has stopped waiting quickly.
let late = DispatchSemaphore(value: 0)
t = Trial(unanswered: true) { $0.answer = late; $0.systemLevel = 0.1 }
first = t.after(3.0)
late.signal()
out["answeredVeryLate"] = [first, t.after(1.5), t.end()]

// Others play and cannot be listened to, and nothing arrives: whether the computer's sound
// is had cannot be told until some of it does, however often the probe's own tone arrives.
t = Trial(tune: quietly) { $0.systemLevel = 0 }
let heardTone = t.after(1.0)
set(t) { $0.playingElsewhere = true; $0.otherPeak = nil }
let unheard = t.after(2.5)
set(t) { $0.systemLevel = 0.1 }
out["cannotListenYet"] = [heardTone, unheard, t.after(1.0), t.end()]

// Which stream is the computer's sound, for each shape of microphone and each order.
var shapes: [[String: Any]] = []
for mic in [[1], [2], [3], [1, 2], [1, 1], [2, 2]] {
    let tap = tapChannels(besides: mic)
    let kinds = mic.map { _ in kAudioStreamTerminalTypeMicrophone }
    shapes.append(["mic": mic, "tap": tap, "last": identifyTap(device: mic + [tap], terminals: kinds + [0], tap: tap, microphone: mic) ?? -1,
                   "first": identifyTap(device: [tap] + mic, terminals: [0] + kinds, tap: tap, microphone: mic) ?? -1])
}
out["shapes"] = shapes
out["spacing"] = TapCapture.Timing().rebuildSpacing
let micr = kAudioStreamTerminalTypeMicrophone
out["byKind"] = [
    identifyTap(device: [1, 1], terminals: [micr, 0], tap: 1, microphone: [1]) ?? -1,
    identifyTap(device: [1, 1], terminals: [0, micr], tap: 1, microphone: [1]) ?? -1,
    identifyTap(device: [1, 1], terminals: [micr, micr], tap: 1, microphone: [1]) ?? -1,
    identifyTap(device: [1, 1], terminals: [], tap: 1, microphone: [1]) ?? -1,
    // The counts say one thing and the streams' own kinds another: not decided by either.
    identifyTap(device: [1, 2], terminals: [0, micr], tap: 2, microphone: [1]) ?? -1,
    // The rest of the list is not the microphone's: not to be told from the counts.
    identifyTap(device: [2, 2], terminals: [], tap: 2, microphone: [1]) ?? -1]

print(String(data: try! JSONSerialization.data(withJSONObject: out), encoding: .utf8)!)
"""


def build(work, scenarios, *flags):
    """The capture as it is, the made-up computer and `scenarios`, compiled into work/check."""
    (work / "main.swift").write_text(HELPER_LEAVES + "import CoreAudio\n" + COMPUTER + scenarios, encoding="utf-8")
    tone = (ROOT / "native/mac/SystemAudioHAL.swift").read_text(encoding="utf-8")
    (work / "tone.swift").write_text("import AVFoundation\nimport Foundation\n" + tone[tone.index("/// The small helper that makes"):],
                                     encoding="utf-8")
    done = subprocess.run(["swiftc", "-O", *flags, str(ROOT / "native/mac/SystemAudio.swift"), str(work / "tone.swift"),
                           str(work / "main.swift"), "-o", str(work / "check")], capture_output=True, text=True, timeout=600)
    assert done.returncode == 0, done.stderr[-3000:]
    return (work / "check").read_bytes()


@unittest.skipUnless(sys.platform == "darwin" and shutil.which("swiftc"), "needs macOS and Swift")
class MacSoundFaultTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as temporary:
            work = pathlib.Path(temporary)
            cls.binary = build(work, SCENARIOS)
            code, output, errors = run_check(work / "check", timeout=300)
            assert code == 0, output[-2000:] + errors[-2000:]
            cls.out = json.loads(output.strip().splitlines()[-1])

    def notes(self, state, start):
        return [line for line in state["notes"] if line.startswith(start)]

    def test_when_others_play_and_cannot_be_listened_to_nothing_is_confirmed_until_sound_arrives(self):
        before, unheard, after, _ = self.out["cannotListenYet"]
        last = [self.notes(state, "confirmed=")[-1] for state in (before, unheard, after)]
        self.assertEqual(last, ["confirmed=1", "confirmed=0", "confirmed=1"], after["notes"])
        self.assertGreater(unheard["probes"], before["probes"])    # the tone was looked for again, and did not do

    def test_the_probes_tone_is_not_the_computers_sound(self):
        during, last = self.out["onlyTheTone"]
        self.assertGreaterEqual(during["probes"], 1)
        self.assertEqual(during["audible"], 0)          # not on the record, not to recognition
        self.assertGreater(during["system"], 20_000)    # and the time line is whole
        self.assertEqual(during["words"], [])

    def test_a_meeting_in_which_nobody_speaks_is_not_taken_for_a_broken_one(self):
        during, last = self.out["onlyTheTone"]
        self.assertEqual((during["both"], during["words"], during["looks"]), (1, [], 0))
        self.assertIn("broken=0", self.notes(during, "check=tone")[0])

    def test_speech_while_the_probe_listens_is_passed_on(self):
        during, last = self.out["speechDuringProbe"]
        self.assertGreater(during["voiced"], 5)
        self.assertEqual(during["words"], [])

    def test_a_capture_that_does_not_receive_the_tone_is_built_again_at_once(self):
        fixed, spoken, last = self.out["brokenOnce"]
        self.assertEqual(fixed["both"], 2)
        self.assertEqual(fixed["words"], ["computer-reconnecting", "computer-ok"])
        self.assertGreater(spoken["voiced"], 5)
        self.assertEqual((spoken["both"], last["open"]), (2, 0))
        self.assertIn("probe=heard", self.notes(fixed, "check=tone")[0])
        self.assertIn("broken=1", self.notes(fixed, "check=tone")[0])
        self.assertTrue(self.notes(fixed, "rebuild n=1"))
        self.assertTrue(self.notes(fixed, "after_rebuild=ok"))

    def test_built_again_twice_and_no_more_and_then_said(self):
        early, late, later, last = self.out["brokenForGood"]
        self.assertEqual((early["words"], early["both"]), (["computer-reconnecting"], 2))  # the second waits its turn
        self.assertEqual(late["words"], ["computer-reconnecting", "computer-still-silent"])
        self.assertEqual((late["both"], later["both"]), (3, 3))
        self.assertEqual(later["words"], late["words"])
        self.assertLess(later["micGap"], 0.15)
        self.assertEqual(last["open"], 0)
        self.assertTrue(self.notes(later, "after_rebuild=still"))

    def test_somebody_who_first_speaks_long_after_the_start_is_heard_with_nothing_built_again(self):
        state, _ = self.out["speaksLate"]
        self.assertGreater(state["voiced"], 5)
        self.assertEqual((state["both"], state["words"]), (1, []))

    def test_the_tone_arrives_and_another_programs_sound_does_not(self):
        state, _ = self.out["othersNotReceived"]
        self.assertGreaterEqual(state["looks"], 1)
        self.assertEqual(state["both"], 2)
        self.assertEqual(state["words"], ["computer-reconnecting", "computer-ok"])
        self.assertGreater(state["voiced"], 5)
        self.assertIn("broken=1", self.notes(state, "check=others")[0])

    def test_another_programs_sound_never_received(self):
        state, _ = self.out["othersNeverReceived"]
        self.assertEqual(state["words"], ["computer-reconnecting", "computer-still-silent"], state["notes"])
        self.assertEqual(state["both"], 3)
        self.assertGreaterEqual(state["gaps"], 1)       # sound was there and is not on the record

    def test_a_muted_video_is_not_a_fault_and_stays_the_maybe_it_was(self):
        # Listened to alone they give nothing: nothing is built again or marked, and after the
        # usual while it is still said that it may not be recorded.
        state, _ = self.out["mutedVideo"]
        self.assertGreaterEqual(state["looks"], 2)
        self.assertEqual((state["words"], state["both"], state["gaps"]), (["computer-silent"], 1, 0))

    def test_a_microphone_shaken_at_the_tones_pitch_is_not_taken_for_the_computers_stream(self):
        state, _ = self.out["rumble"]
        self.assertEqual(self.notes(state, "streams swapped"), [])
        self.assertEqual((state["voiced"], state["steady"], state["foreign"]), (0, 0, 0))  # never as the other side's
        self.assertEqual(state["words"], ["computer-reconnecting", "computer-still-silent"], state["notes"])

    def test_an_answer_given_very_late_is_still_taken_up(self):
        waiting, after, _ = self.out["answeredVeryLate"]
        self.assertEqual(waiting["words"], ["computer-waiting"])
        self.assertGreater(waiting["microphone"], 30_000)            # recorded all the while
        self.assertEqual(after["words"], ["computer-waiting", "computer-ok"], after["notes"])
        self.assertTrue(self.notes(after, "rebuild reason=granted"))
        self.assertGreater(after["voiced"], 5)

    def test_where_it_cannot_be_listened_to_alone_it_stays_a_maybe(self):
        state, _ = self.out["cannotListen"]
        self.assertEqual((state["words"], state["both"]), (["computer-silent"], 1))

    def test_nothing_is_built_again_during_a_pause(self):
        paused, resumed, _ = self.out["paused"]
        self.assertEqual(paused["both"], 1)
        self.assertEqual(resumed["both"], 2)

    def test_what_was_opened_while_macos_asked_is_not_kept(self):
        asked, after, _ = self.out["justAllowed"]
        self.assertEqual(asked["words"], ["computer-waiting"])
        self.assertEqual((after["both"], after["open"]), (2, 1))
        self.assertLess(after["micGap"], 0.15)
        self.assertTrue(self.notes(after, "rebuild reason=granted"))
        self.assertEqual(self.out["allowedAtOnce"][0]["both"], 2)
        self.assertEqual(self.out["allowedBefore"][0]["both"], 1)

    def test_allowed_in_system_settings_during_a_meeting_the_capture_is_built_again(self):
        refused, allowed, _ = self.out["allowedLater"]
        self.assertEqual(refused["words"], ["computer-denied"])
        self.assertEqual(refused["both"], 1)
        self.assertEqual(allowed["words"][-1], "computer-ok")
        self.assertEqual(allowed["both"], 2)

    def test_the_microphone_goes_on_while_it_is_built_again(self):
        state, _ = self.out["speakingThroughIt"]
        self.assertEqual(state["both"], 3)
        self.assertLess(state["micGap"], 0.15)
        well = self.out["speakingAllWell"][0]["microphone"]
        self.assertGreater(state["microphone"], 0.95 * well)     # nothing left out, against as long with nothing wrong

    def test_where_two_cannot_stand_at_once_the_old_one_goes_first(self):
        state, _ = self.out["oneAtATime"]
        self.assertEqual(state["open"], 1)
        self.assertEqual(state["words"], ["computer-reconnecting", "computer-ok"])
        self.assertLess(state["micGap"], 0.25)

    def test_the_probes_own_helper_is_not_somebody_playing(self):
        state, _ = self.out["helperNotCounted"]
        self.assertEqual((state["looks"], state["words"], state["both"]), (0, [], 1))

    def test_streams_the_wrong_way_round_are_not_turned_round_but_built_again(self):
        first, later, _ = self.out["swappedOnce"]
        self.assertTrue(self.notes(first, "streams look swapped"), first["notes"])
        self.assertEqual(self.notes(later, "streams swapped"), [])
        self.assertEqual(first["words"], ["computer-reconnecting", "computer-ok"], first["notes"])
        self.assertEqual(first["both"], 2)
        # Once it is right again, each side arrives as itself and only as itself.
        self.assertEqual((later["steady"], later["foreign"]), (first["steady"], first["foreign"]))
        self.assertGreater(later["voiced"], first["voiced"])
        self.assertGreater(later["microphone"], first["microphone"])

    def test_where_it_stays_wrong_only_the_microphone_on_its_own_is_recorded(self):
        soon, stopped, longer, changed, _ = self.out["swappedAlways"]
        self.assertEqual(stopped["words"], ["computer-reconnecting", "computer-still-silent"], stopped["notes"])
        self.assertEqual(stopped["both"], 3)
        # From the first doubt on, nothing of one is ever passed on as the other.
        self.assertEqual((longer["steady"], longer["foreign"]), (soon["steady"], soon["foreign"]), longer["notes"])
        self.assertEqual(longer["both"], 3)
        self.assertGreater(longer["microphone"] - stopped["microphone"], 16_000)   # alone, it goes on (the made-up one is slow)
        self.assertEqual(changed["words"][-1], "computer-ok", changed["notes"])    # another device is tried

    def test_a_capture_that_has_received_is_not_judged_by_the_tone_alone(self):
        quiet, playing, _ = self.out["provenThenQuiet"]
        self.assertEqual((quiet["both"], quiet["words"]), (1, []))
        self.assertEqual(playing["both"], 2)
        self.assertEqual(playing["words"][0], "computer-reconnecting")

    def test_the_service_is_told_whether_the_computers_sound_is_confirmed_to_arrive(self):
        # Whose words the microphone's are goes by this: unsure until it is confirmed.
        for name, state, said in (
                ("healthy, nobody playing", "onlyTheTone", [0, 1]), ("healthy, others silent", "mutedVideo", [0, 1]),
                ("cannot listen alone", "cannotListen", [0, 1]), ("broken once", "brokenOnce", [0, 1]),
                ("broken for good", "brokenForGood", [0]), ("others never received", "othersNeverReceived", [0, 1, 0]),
                ("others not received, then mended", "othersNotReceived", [0, 1, 0, 1]),
                ("received, then not", "provenThenQuiet", [0, 1, 0]), ("just allowed", "justAllowed", [0, 1]),
                ("the wrong way round", "swappedOnce", [0, 1]), ("the desk shaking", "rumble", [0])):
            with self.subTest(name):
                noted = self.notes(self.out[state][-1], "confirmed=")
                self.assertEqual(noted[:len(said)], [f"confirmed={value}" for value in said], self.out[state][-1]["notes"])
                if said[-1] == 0:
                    self.assertEqual(len(noted), len(said), self.out[state][-1]["notes"])

    def test_the_second_building_again_comes_soon(self):
        self.assertLessEqual(self.out["spacing"], 10)

    def test_a_meeting_started_in_the_window_waits_for_none_of_the_systems_questions(self):
        main = (ROOT / "native/mac/main.swift").read_text(encoding="utf-8")
        handler = main[main.index('if action == "prepareSound" ||'):main.index('if action == "computer" {')]
        self.assertIn("if throughTap {", handler)
        tap = handler[handler.index("if throughTap {"):]
        tap = tap[:tap.index("return")]
        self.assertIn("requestAccess(for: .audio)", tap)          # the microphone's is put, not waited for
        self.assertNotIn("awaitAnswers", tap)
        self.assertLess(handler.index("if throughTap {"), handler.index("awaitAnswers"))
        native = (ROOT / "native/mac/NativeAudio.swift").read_text(encoding="utf-8")
        self.assertIn('note("confirmed=1")', native)                # screen recording receives, once it has started

    def test_whether_other_programs_are_playing_is_passed_on_when_it_changes(self):
        state, _ = self.out["speaksLate"]
        self.assertEqual(self.notes(state, "others="), ["others=0", "others=1"])

    def test_what_is_given_to_people_holds_nothing_of_the_internal_switches(self):
        self.assertNotIn(b"DebanBench", self.binary)
        self.assertNotIn("-D INTERNAL_BENCH", (ROOT / "scripts/build-macos.sh").read_text(encoding="utf-8"))  # it only refuses it

    def test_the_computers_stream_is_known_for_every_shape_and_order(self):
        for shape in self.out["shapes"]:
            with self.subTest(mic=shape["mic"]):
                self.assertEqual((shape["last"], shape["first"]), (len(shape["mic"]), 0))

    def test_streams_alike_are_told_apart_by_their_own_kind_or_left_to_the_tone(self):
        self.assertEqual(self.out["byKind"], [1, 0, -1, -1, -1, -1])


BENCH = r"""
var out: [String: Any] = [:]
var t = Trial { $0.systemLevel = 0 }
out["quiet"] = [t.after(3.5), t.end()]
let question = DispatchSemaphore(value: 0)
t = Trial(unanswered: true) { $0.answer = question }
_ = t.after(0.4)
question.signal()
out["granted"] = [t.after(1.0), t.end()]
print(String(data: try! JSONSerialization.data(withJSONObject: out), encoding: .utf8)!)
"""


@unittest.skipUnless(sys.platform == "darwin" and shutil.which("swiftc"), "needs macOS and Swift")
class InternalSwitchTests(unittest.TestCase):
    """The two switches of the internal builds: the first captures of a meeting give only
    zeros, and nothing is built again. Given as launch arguments, so nothing is written."""

    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as temporary:
            work = pathlib.Path(temporary)
            cls.binary = build(work, BENCH, "-D", "INTERNAL_BENCH")
            cls.runs = {}
            for name, args in (("none", []), ("once", ["-DebanBenchBreakTap", "1"]), ("twice", ["-DebanBenchBreakTap", "2"]),
                               ("off", ["-DebanBenchBreakTap", "1", "-DebanBenchNoRebuild", "YES"])):
                code, output, errors = run_check(work / "check", *args, timeout=120)
                assert code == 0, output[-2000:] + errors[-2000:]
                cls.runs[name] = {key: value[0] for key, value in json.loads(output.strip().splitlines()[-1]).items()}

    def seen(self, name, scenario="quiet"):
        state = self.runs[name][scenario]
        return state["words"], state["both"]

    def test_without_the_arguments_an_internal_build_behaves_as_any_other(self):
        self.assertIn(b"DebanBenchBreakTap", self.binary)
        self.assertEqual(self.seen("none"), ([], 1))
        self.assertEqual(self.seen("none", "granted")[1], 2)

    def test_the_first_captures_can_be_made_to_receive_nothing(self):
        self.assertEqual(self.seen("once"), (["computer-reconnecting", "computer-ok"], 2))
        self.assertEqual(self.seen("twice"), (["computer-reconnecting", "computer-ok"], 3))

    def test_building_again_can_be_switched_off(self):
        self.assertEqual(self.seen("off"), (["computer-reconnecting"], 1))
        self.assertEqual(self.seen("off", "granted")[1], 1)


if __name__ == "__main__":
    unittest.main()
