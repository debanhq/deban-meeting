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
import time
import unittest

from swift_check import HELPER_LEAVES, run_check

ROOT = pathlib.Path(__file__).resolve().parents[1]

CHECK = r"""
import Foundation

final class Run: AudioRun {
    let hasMicrophone: Bool
    let tapped: Bool
    var deliver: ((SoundBlock) -> Void)?
    var from = Date()                          // nothing arrives before this
    private(set) var closed = false
    var still: () -> Bool = { false }          // whether its devices read as they did when it was built
    func stillAsBuilt() -> Bool { still() }
    var deaf = false            // nothing of the computer's sound arrives, the probe's tone included
    var deafToOthers = false    // the probe's tone arrives, other programs' sound does not
    var swapped = false         // the two streams were taken one for the other
    var frames = 0, toned = 0   // how far the made-up waves have gone
    var toneGain: Float = 0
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
    var probeTakes = 0.0                      // how long listening for the probe lasts
    var answer: DispatchSemaphore?            // the question on screen: opening waits for this
    var failures: [AudioFailure] = []         // the next openings fail with these
    var noMicrophone = false
    var frozen = false                        // nothing arrives any more
    var noSystem = false                      // the joined device brings the microphone's stream only
    var dead = false                          // the joined device opens and never calls back
    var noMicrophoneAlone = false             // the microphone cannot be opened by itself either
    var both = 0, alone = 0
    var openTakes = 0.0, warmUp = 0.0          // how long an opening lasts, and until its first block
    var changesAtOpen = 0                      // this many openings are met by a change notice
    var changeAtAlone = false                  // and so is the first opening of the microphone alone
    var noticeAfterOpen: Double?               // every opening is followed by a notice this much later
    var reportsOnly = false                    // notices come, and nothing about the devices is different
    var playingElsewhere = false               // another program is sending sound out
    var livesFor: Double?                      // a run delivers only this long after it has begun to
    var toneLeaks = true                       // the probe's tone arrives in the computer's channel, as on the real Mac
    var voiceLevel: Float = 0                  // another program's speech: a 440 Hz wave, on top of systemLevel
    var deafRuns = 0, deafToOthersRuns = 0     // the first tapped runs are broken in these ways
    var swappedRuns = 0                        // the first tapped runs take one stream for the other
    var noCoexist = false                      // a second tap cannot be opened while one stands
    var otherPeak: Float?                      // what a tap of the playing programs alone hears; nil: not to be had
    var otherLooks = 0, probePeakNow: Float = 0
    var helperCounts = false                   // the probe's helper is taken for a program that is playing
    var rumble: Float = 0                      // the desk shaking the microphone at the probe's own pitch
    private var sounding = false
    var probePeak: Float { lock.lock(); defer { lock.unlock() }; return probePeakNow }
    func othersPlaying() -> Bool { lock.lock(); defer { lock.unlock() }; return playingElsewhere || (helperCounts && sounding) }
    func otherLevel() -> Float? {
        lock.lock(); otherLooks += 1; let peak = otherPeak; lock.unlock()
        Thread.sleep(forTimeInterval: 0.2)
        return peak
    }

    /// One block of the computer's channel as this run receives it.
    private func computerBlock(_ run: Run) -> [Float] {
        lock.lock(); defer { lock.unlock() }
        if run.deaf { return [Float](repeating: 0, count: 480) }
        let level = run.deafToOthers ? 0 : systemLevel, voice = run.deafToOthers ? 0 : voiceLevel
        let tone = sounding && toneLeaks
        return (0..<480).map { i in
            var x = i % 48 < 24 ? level : -level          // sound has no steady part: a 1 kHz square wave
            if voice != 0 { x += voice * Float(sin(2 * Double.pi * 440 * Double(run.frames + i) / 48_000)) }
            // In and out over 50 ms, as the helper does it.
            run.toneGain = max(0, min(1, run.toneGain + (tone ? 1 : -1) / 2400))
            if run.toneGain > 0 {
                run.toned += 1
                x += 0.01 * run.toneGain * Float(sin(2 * Double.pi * 15 * Double(run.toned) / 48_000))
            } else {
                run.toned = 0
            }
            return x
        }
    }

    init() {
        Thread.detachNewThread { [weak self] in
            while let self {
                Thread.sleep(forTimeInterval: 0.01)
                self.lock.lock()
                let now = Date()
                let open = self.runs.filter { run in !run.closed && now >= run.from && !(run.tapped && self.dead)
                    && self.livesFor.map { now.timeIntervalSince(run.from) < $0 } ?? true }, quiet = self.frozen
                self.lock.unlock()
                if quiet { continue }
                for run in open {
                    let shake = self.rumble, level = self.microphoneLevel
                    let mic = !run.hasMicrophone ? [] : shake == 0 ? [Float](repeating: level, count: 480) : (0..<480).map { i in
                        level + shake * Float(sin(2 * Double.pi * 15 * Double(run.frames + i) / 48_000))
                    }
                    let computer = run.tapped && !self.noSystem ? self.computerBlock(run) : []
                    run.frames += 480
                    run.deliver?(run.swapped ? SoundBlock(microphone: computer, system: mic, rate: 48_000)
                                             : SoundBlock(microphone: mic, system: computer, rate: 48_000))
                }
            }
        }
    }

    func openBoth(microphone: Bool, deliver: @escaping (SoundBlock) -> Void) throws -> AudioRun {
        lock.lock(); let later = noticeAfterOpen; lock.unlock()
        if let later { DispatchQueue.global().asyncAfter(deadline: .now() + later) { self.changed?() } }
        lock.lock(); both += 1; let wait = answer, takes = openTakes, notice = changesAtOpen > 0
        if notice { changesAtOpen -= 1 }
        lock.unlock()
        if takes > 0 { Thread.sleep(forTimeInterval: 0.01); if notice { changed?() }; Thread.sleep(forTimeInterval: takes) }
        if let wait { wait.wait(); wait.signal() }
        lock.lock(); defer { lock.unlock() }
        if !failures.isEmpty { throw failures.removeFirst() }
        if noCoexist && runs.contains(where: { $0.tapped && !$0.closed }) { throw AudioFailure(call: "second tap", status: -1, refused: false) }
        let run = Run(true, microphone && !noMicrophone, deliver)
        if deafRuns > 0 { deafRuns -= 1; run.deaf = true }
        if deafToOthersRuns > 0 { deafToOthersRuns -= 1; run.deafToOthers = true }
        if swappedRuns > 0 { swappedRuns -= 1; run.swapped = true }
        run.from = Date().addingTimeInterval(warmUp)
        run.still = { [unowned self] in self.lock.lock(); defer { self.lock.unlock() }; return self.reportsOnly }
        runs.append(run)
        frozen = false
        return run
    }

    func openMicrophone(deliver: @escaping (SoundBlock) -> Void) throws -> AudioRun {
        lock.lock(); let notice = changeAtAlone; changeAtAlone = false; lock.unlock()
        if notice { DispatchQueue.global().asyncAfter(deadline: .now() + 0.01) { self.changed?() } }
        lock.lock(); defer { lock.unlock() }
        alone += 1
        if noMicrophoneAlone { throw AudioFailure(call: "default input", status: 0, refused: false) }
        let run = Run(false, true, deliver)
        runs.append(run)
        return run
    }

    func probe() -> ProbeResult {
        lock.lock(); probes += 1; let result = probeAnswer, takes = probeTakes
        sounding = result == .heard          // not allowed: nothing of it arrives anywhere; no tap: nothing is played
        probePeakNow = result == .heard ? 0.01 : 0; lock.unlock()
        Thread.sleep(forTimeInterval: max(takes, 0.15))
        lock.lock(); sounding = false; lock.unlock()
        return result
    }

    var open: Int { lock.lock(); defer { lock.unlock() }; return runs.filter { !$0.closed }.count }
}

final class Trial {
    let computer = Computer()
    let lock = NSLock()
    var words: [String] = [], system = 0, microphone = 0, loud = 0
    var gaps = 0                               // noted on the record only: counted apart from what is said
    var capture: TapCapture!
    var notes: [String] = []                   // measurements, for the log alone
    var events: [String] = []                  // both, in the order the service gets them; a note as "note:..."
    var paused = false
    var stall = 0.0                            // the next piece sent on is this long in going: a late reader
    var pausedSound = [0, 0], keptSound = [0, 0]   // samples of the computer's and the microphone's, by loudness
    var audible = 0, voiced = 0                // of the computer's samples sent on: above the service's floor, and loud
    var steady = 0, foreign = 0                // the microphone's steady level sent on as the computer's; the other way
    var lastMic: Date?, micGap = 0.0           // the longest wait between two pieces of the microphone's sound

    var confirmed = 0, had = 0
    init(microphone wanted: Bool = true, unanswered: Bool = false,
         tune: (inout TapCapture.Timing) -> Void = { _ in }, _ setUp: (Computer) -> Void = { _ in }) {
        var timing = TapCapture.Timing()
        timing.waiting = 0.2; timing.firstCheck = 0.3; timing.again = 0.6; timing.stall = 0.5
        timing.tick = 0.02; timing.retryMax = 0.2; timing.slow = 2; timing.firstData = 0.4; timing.deaf = 0.4
        timing.giveUp = 3; timing.stuckAfter = 1.5
        // Shortened like the rest; the early grace is off except where it is looked at.
        timing.settle = 0.05; timing.settleMax = 0.3; timing.grace = 0
        timing.gap = 0.5; timing.spacing = 0.3; timing.look = 0.05; timing.tail = 0.1
        timing.together = 0; timing.quieted = 0.3
        timing.verifyZeros = 0.6; timing.verifyAgain = 0.6; timing.rebuildSpacing = 0.8; timing.handover = 0.5
        tune(&timing)
        setUp(computer)
        capture = TapCapture(hardware: computer, timing: timing, unanswered: { [weak self] in unanswered && self?.confirmed == 0 },
                             answered: { [weak self] in self?.confirmed += 1 },
                             heard: { [weak self] in self?.had += 1 },
                             paused: { [weak self] in
                                 guard let self else { return false }
                                 self.lock.lock(); defer { self.lock.unlock() }; return self.paused })
        capture.start(microphone: wanted, send: { [self] tag, samples in
            lock.lock(); let late = stall; stall = 0; lock.unlock()
            if late > 0 { Thread.sleep(forTimeInterval: late) }
            lock.lock(); defer { lock.unlock() }
            let which = tag == TapCapture.system ? 0 : 1
            pausedSound[which] += samples.filter { abs($0) > 0.8 }.count
            keptSound[which] += samples.filter { abs($0) > 0.4 && abs($0) < 0.6 }.count
            if tag == TapCapture.system {
                system += samples.count
                audible += samples.filter { abs($0) > 0.002 }.count
                if samples.contains(where: { abs($0) > 0.05 }) { voiced += 1 }
                if samples.contains(where: { abs($0) > 0.01 }) { loud += 1 }
                if 2 * samples.filter({ $0 > 0.25 }).count > samples.count { steady += 1 }
            }
            if tag == TapCapture.microphone {
                microphone += samples.count
                if samples.contains(where: { $0 < -0.05 }) { foreign += 1 }  // the made-up microphone never goes below zero
                let now = Date()
                if let lastMic { micGap = max(micGap, now.timeIntervalSince(lastMic)) }
                lastMic = now
            }
        }, say: { [self] word in
            lock.lock(); defer { lock.unlock() }
            events.append(word.rawValue)
            if word == .computerGap { gaps += 1 } else { words.append(word.rawValue) }
        }, note: { [self] line in
            lock.lock(); defer { lock.unlock() }
            notes.append(line)
            events.append("note:" + line)
        })
    }

    func after(_ seconds: Double) -> [String: Any] {
        Thread.sleep(forTimeInterval: seconds)
        lock.lock(); defer { lock.unlock() }
        return ["words": words, "gaps": gaps, "system": system, "microphone": microphone, "loud": loud,
                "probes": computer.probes, "both": computer.both, "alone": computer.alone, "open": computer.open,
                "notes": notes, "audible": audible, "voiced": voiced, "micGap": micGap, "looks": computer.otherLooks,
                "steady": steady, "foreign": foreign, "pausedSound": pausedSound, "keptSound": keptSound]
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

// Paused and gone on with over and over, both ways loud while paused. What arrives while paused is
// never kept to be sent, also when the one sending is late; what comes after is.
func pausing(_ trial: Trial, _ spans: [(Double, Double)], late: Double = 0) -> Double {
    func set(_ level: Float) { trial.computer.systemLevel = level; trial.computer.microphoneLevel = level }
    func mark(_ on: Bool) { trial.lock.lock(); trial.paused = on; trial.lock.unlock() }
    var running = 0.0
    for (held, going) in spans {
        if late > 0 { trial.lock.lock(); trial.stall = late; trial.lock.unlock() }
        Thread.sleep(forTimeInterval: 0.05)
        mark(true); set(0.9)
        Thread.sleep(forTimeInterval: held)
        set(0.5); Thread.sleep(forTimeInterval: 0.05); mark(false)   // the level first: no block of 0.9 after
        // A block taken in the middle of the pause and read only now.
        trial.computer.lock.lock(); let run = trial.computer.runs.last { !$0.closed }; trial.computer.lock.unlock()
        let loud = [Float](repeating: 0.9, count: 480)
        run?.deliver?(SoundBlock(microphone: loud, system: loud, rate: 48_000, age: 0.05 + held / 2))
        Thread.sleep(forTimeInterval: going)
        running += going
    }
    return running
}
for (name, spans, late) in [("pauses", [(0.5, 0.6), (0.05, 0.3), (0.03, 0.03), (0.03, 0.4), (0.8, 0.6), (0.2, 0.5)], 0.0),
                            ("pausesReadLate", [(0.6, 2.5)], 2.0)] {
    t = Trial()
    t.computer.systemLevel = 0.5; t.computer.microphoneLevel = 0.5
    _ = t.after(0.8)
    // How fast the made-up computer gives its sound, which is not quite the clock's pace.
    t.lock.lock(); t.keptSound = [0, 0]; t.lock.unlock()
    Thread.sleep(forTimeInterval: 1.0)
    t.lock.lock(); let pace = t.keptSound; t.keptSound = [0, 0]; t.lock.unlock()
    let running = pausing(t, spans, late: late)
    var last = t.after(0.3)
    last["running"] = running + 0.3
    last["pace"] = pace
    out[name] = [last, t.end()]
}

// The gate on its own: a time no system would give in earnest does not hold back what follows.
do {
    var on = true
    let gate = PauseGate { on }
    _ = gate.holds(0)
    on = false
    Thread.sleep(forTimeInterval: 0.1)
    out["gate"] = [gate.holds(0.5), gate.holds(0.01), gate.holds(1_000_000), gate.holds(.nan), gate.holds(0.01, 0.5)]
}

// A quiet computer is checked with the tone and noted; paused, the loudness is left out.
let quietComputer: (Computer) -> Void = { $0.systemLevel = 0; $0.probeAnswer = .heard }
t = Trial(quietComputer)
out["checked"] = [t.after(1.4), t.end()]
t = Trial(quietComputer)
t.lock.lock(); t.paused = true; t.lock.unlock()
out["pausedChecks"] = [t.after(1.4), t.end()]

t = Trial { $0.systemLevel = 0; $0.probeAnswer = .silent }
out["denied"] = [t.after(1.0), t.end()]

t = Trial { $0.systemLevel = 0; $0.probeAnswer = .heard }
during = t.after(0.7)
t.computer.probeAnswer = .silent                          // withdrawn during a silence already looked into
out["quiet"] = [during, t.after(1.4), t.end()]

var question = DispatchSemaphore(value: 0)
t = Trial(unanswered: true) { $0.answer = question }
var during = t.after(0.7)
question.signal()
out["waiting"] = [during, t.after(0.8), t.end()]

question = DispatchSemaphore(value: 0)
t = Trial(unanswered: true) { $0.answer = question }
out["stoppedWhileAsked"] = [t.after(0.5), t.end()]
question.signal()
out["answeredAfterStop"] = [t.after(0.3)]

let broke = AudioFailure(call: "AudioHardwareCreateProcessTap", status: -1, refused: false)
t = Trial { $0.failures = [broke, broke] }
out["broke"] = [t.after(1.5), t.end()]

t = Trial { $0.failures = [AudioFailure(call: "x", status: 560492391, refused: true)]; $0.systemLevel = 0; $0.probeAnswer = .silent }
out["refused"] = [t.after(1.2), t.end()]

question = DispatchSemaphore(value: 0)
t = Trial(unanswered: true) { $0.answer = question; $0.failures = [broke] }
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

// The first real run, 2026-12-27: a change notice met each of the first three openings (they
// took about 50 ms, the first block came some 100 ms later) and the microphone-only one.
let asShipped = TapCapture.Timing()
func shipped(_ timing: inout TapCapture.Timing) {
    timing.settle = asShipped.settle; timing.settleMax = asShipped.settleMax; timing.grace = asShipped.grace
    timing.gap = asShipped.gap; timing.free = asShipped.free; timing.spacing = asShipped.spacing
}
t = Trial(tune: shipped) { $0.openTakes = 0.05; $0.warmUp = 0.1; $0.changesAtOpen = 3; $0.changeAtAlone = true }
out["replay"] = [t.after(1.5), t.end()]

// Several notices close together are one change: one new run.
t = Trial(tune: { $0.settle = 0.2; $0.settleMax = 2 })
_ = t.after(0.5)
for _ in 0..<5 { t.computer.changed?(); _ = t.after(0.05) }
out["noticesTogether"] = [t.after(0.6), t.end()]

// Notices that never stop: still built again, but not for each of them, and the sound goes on.
func keepNoticing(_ t: Trial, for seconds: Double) {
    let until = Date().addingTimeInterval(seconds)
    while Date() < until { t.computer.changed?(); Thread.sleep(forTimeInterval: 0.05) }
}
t = Trial(tune: { $0.settle = 0.2; $0.settleMax = 0.6 })
during = t.after(0.4)
keepNoticing(t, for: 2.0)
out["noticesForEver"] = [during, t.after(0.05), t.end()]
// The same with nothing ever arriving from the computer: said, and in the end as stuck.
t = Trial(tune: { $0.settle = 0.2; $0.settleMax = 0.4; $0.firstData = 1.5; $0.stall = 1.5; $0.grace = 0.5 }) { $0.noSystem = true }
keepNoticing(t, for: 3.0)
out["noticesForEverWithoutData"] = [t.after(0.05), t.end()]

// Early in a meeting a short break is not said: an opening that fails, a run that brings nothing.
t = Trial(tune: { $0.grace = 3 }) { $0.failures = [broke, broke] }
out["earlyFault"] = [t.after(1.5), t.end()]
t = Trial(tune: { $0.grace = 3 }) { $0.noSystem = true }
_ = t.after(0.6)
t.computer.lock.lock(); t.computer.noSystem = false; t.computer.lock.unlock()
out["earlyNothing"] = [t.after(1.2), t.end()]
// What is really not there from the start is still said, only later; a refusal is not held back.
t = Trial(tune: { $0.grace = 1.0 }) { $0.noSystem = true }
during = t.after(0.8)
out["absentFromStart"] = [during, t.after(3.5), t.end()]
t = Trial(tune: { $0.grace = 5 }) { $0.failures = [AudioFailure(call: "x", status: 560492391, refused: true)]; $0.systemLevel = 0; $0.probeAnswer = .silent }
out["earlyRefusal"] = [t.after(0.5), t.end()]

// The headset is pulled out in the middle: the run stops bringing anything and a notice comes.
func unplug(_ t: Trial, computerGone: Bool) {
    t.computer.lock.lock(); t.computer.frozen = true; t.computer.noSystem = computerGone; t.computer.lock.unlock()
    t.computer.changed?()
}
t = Trial(tune: { $0.grace = 0.3; $0.stall = 3 })
during = t.after(0.8)
unplug(t, computerGone: false)
out["unplugged"] = [during, t.after(0.6), t.end()]
t = Trial(tune: { $0.grace = 0.3; $0.stall = 3 })
during = t.after(0.8)
unplug(t, computerGone: true)
out["unpluggedAndNothing"] = [during, t.after(1.5), t.end()]

// Reports that leave every device as it was ask for nothing.
t = Trial { $0.reportsOnly = true }
_ = t.after(0.4)
keepNoticing(t, for: 1.0)
out["reportsOnly"] = [t.after(0.3), t.end()]
// The devices really differ after every opening, for ever: ever further apart, then said.
func flapping(_ timing: inout TapCapture.Timing) { timing.spacing = 0.1; timing.retryMax = 1.6; timing.stall = 2; timing.firstData = 2 }
t = Trial(tune: flapping) { $0.noticeAfterOpen = 0.02 }
during = t.after(1.0)
out["flapping"] = [during, t.after(2.0), t.end()]
// The same, but each run brings the computer's sound only for a moment.
t = Trial(tune: flapping) { $0.noticeAfterOpen = 0.1; $0.warmUp = 0.02; $0.livesFor = 0.04 }
out["flappingAndLittle"] = [t.after(3.0), t.end()]
// It settles: the notice comes down, and the next change is acted on at once again.
t = Trial(tune: { $0.spacing = 0.1; $0.retryMax = 0.4; $0.calm = 1.0; $0.stall = 2; $0.firstData = 2 }) {
    $0.noticeAfterOpen = 0.1; $0.warmUp = 0.02; $0.livesFor = 0.04 }
during = t.after(1.6)
t.computer.lock.lock(); t.computer.noticeAfterOpen = nil; t.computer.livesFor = nil
t.computer.runs.last?.from = Date(); t.computer.lock.unlock()
let settled = t.after(1.8)
t.computer.changed?()
out["flappingEnds"] = [during, settled, t.after(0.25), t.end()]
// Every opening fails and reports a change: the wait is not cut short each time.
t = Trial { $0.failures = [AudioFailure](repeating: broke, count: 500); $0.noticeAfterOpen = 0.02 }
out["failingAndNoticing"] = [t.after(1.5), t.end()]

// What is not there is noted by the samples, whether or not anything is said.
t = Trial(tune: { $0.grace = 3 }) { $0.failures = [broke, broke, broke, broke] }
out["earlyLoss"] = [t.after(1.6), t.end()]
t = Trial(tune: { $0.grace = 3 }) { $0.noSystem = true }
out["endedEarlyWithNothing"] = [t.after(1.0), t.end()]
t = Trial { $0.openTakes = 0.1; $0.warmUp = 0.1 }
during = t.after(0.6)
t.computer.changed?()
out["shortReopen"] = [during, t.after(0.8), t.end()]

// Others are playing and only zeros arrive, permission there: said once, nothing else done.
func quietly(_ timing: inout TapCapture.Timing) { timing.silent = 1.0 }
t = Trial(tune: quietly) { $0.systemLevel = 0; $0.probeAnswer = .heard; $0.playingElsewhere = true
                           $0.toneLeaks = true; $0.probeTakes = 0.1 }
during = t.after(0.6)
let warned = t.after(1.0)
let afterMore = t.after(1.6)                               // probes keep hearing their own tone
t.computer.lock.lock(); t.computer.systemLevel = 0.1; t.computer.lock.unlock()
let back = t.after(0.4)
t.computer.lock.lock(); t.computer.systemLevel = 0; t.computer.lock.unlock()
out["playingButZeros"] = [during, warned, afterMore, back, t.after(2.0), t.end()]
// The other program stops: the warning goes by itself, and is not given again.
// Longer to be sure they stopped than the probe's own time can add to a wait.
t = Trial(tune: { quietly(&$0); $0.quieted = 1.0 }) { $0.systemLevel = 0; $0.probeAnswer = .heard; $0.playingElsewhere = true }
let shown = t.after(1.6)
t.computer.lock.lock(); t.computer.playingElsewhere = false; t.computer.lock.unlock()
let soon = t.after(0.2), gone = t.after(2.0)
t.computer.lock.lock(); t.computer.playingElsewhere = true; t.computer.lock.unlock()
out["theyStop"] = [shown, soon, gone, t.after(2.0), t.end()]

// Three headsets one after another, each pulled out and put in: two changes each time.
t = Trial(tune: { $0.together = 0.5; $0.spacing = 5; $0.retryMax = 5 }) { _ in }
_ = t.after(0.4)
for _ in 0..<3 {
    t.computer.changed?(); _ = t.after(0.3)
    t.computer.changed?(); _ = t.after(0.8)
}
out["threeSwaps"] = [t.after(0.2), t.end()]

// A gap that goes on is said again, and so is the next one: what is said during a pause is not kept.
t = Trial { $0.noSystem = true; $0.probeAnswer = .heard }
let firstGap = t.after(1.0), longer = t.after(1.2)
t.computer.lock.lock(); t.computer.noSystem = false; t.computer.lock.unlock()
_ = t.after(1.5)
let whole = t.after(0.1), still = t.after(1.0)
t.computer.lock.lock(); t.computer.noSystem = true; t.computer.lock.unlock()
out["gaps"] = [firstGap, longer, whole, still, t.after(1.5), t.end()]

t = Trial(tune: quietly) { $0.systemLevel = 0; $0.probeAnswer = .heard }      // nobody playing: a meeting not yet spoken in
out["nobodyPlaying"] = [t.after(2.0), t.end()]
t = Trial(tune: quietly) { $0.systemLevel = 0; $0.probeAnswer = .heard }      // a player that starts and stops
for _ in 0..<4 {
    t.computer.lock.lock(); t.computer.playingElsewhere = true; t.computer.lock.unlock(); _ = t.after(0.6)
    t.computer.lock.lock(); t.computer.playingElsewhere = false; t.computer.lock.unlock(); _ = t.after(0.2)
}
out["startsAndStops"] = [t.after(0.1), t.end()]
t = Trial(tune: quietly) { $0.playingElsewhere = true }                        // playing, and it arrives
out["playingAndHeard"] = [t.after(2.0), t.end()]
t = Trial(tune: quietly) { $0.systemLevel = 0; $0.probeAnswer = .silent; $0.playingElsewhere = true }
out["playingNotAllowed"] = [t.after(2.0), t.end()]

out["unchanged"] = [unchanged([1, 48_000], [1, 48_000]), unchanged([1, 48_000], [2, 48_000]), unchanged([1, 48_000], [1, 24_000]),
                    unchanged([1, 48_000], [1, nil]), unchanged([1, nil], [1, nil]), unchanged([1], [1, 1])]

out["streams"] = [
    "channelsForMono": tapChannels(besides: [1]), "channelsForStereo": tapChannels(besides: [2]),
    "channelsForThree": tapChannels(besides: [3]),
    "tapLast": tapStream(device: [1, 2], tap: 2, microphone: [1]) ?? -1,
    "tapFirst": tapStream(device: [2, 1], tap: 2, microphone: [1]) ?? -1,
    "monoTapFirst": tapStream(device: [1, 3], tap: 1, microphone: [3]) ?? -1,
    "alike": tapStream(device: [1, 1], tap: 1, microphone: [1]) ?? -1,
    "noneMatches": tapStream(device: [1, 1], tap: 2, microphone: [1]) ?? -1,
    "streamMissing": tapStream(device: [1], tap: 2, microphone: [1]) ?? -1]

// Not back after several tries over some seconds: said as that, so that screen recording
// can be offered. Refused again and again stays a refusal.
let refusal = AudioFailure(call: "x", status: 560492391, refused: true)
t = Trial { $0.failures = [AudioFailure](repeating: broke, count: 14) }
during = t.after(1.0)
out["stuck"] = [during, t.after(1.4), t.after(2.5), t.end()]
t = Trial { $0.failures = [AudioFailure](repeating: refusal, count: 14); $0.systemLevel = 0; $0.probeAnswer = .silent }
out["refusedOverAndOver"] = [t.after(2.4), t.end()]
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
t = Trial { $0.failures = [AudioFailure](repeating: broke, count: 14); $0.microphoneLevel = 0 }
out["zeroWhileRetrying"] = [t.after(1.2), t.end()]

// Both notices up (no computer sound, no microphone) while a slow probe is under way:
// whichever comes back is passed on and said at once, not when the probe is done.
func untilProbe(_ t: Trial, after count: Int) {
    while true {
        t.computer.lock.lock(); let n = t.computer.probes; t.computer.lock.unlock()
        if n > count { return }
        Thread.sleep(forTimeInterval: 0.01)
    }
}
t = Trial { $0.systemLevel = 0; $0.probeAnswer = .silent; $0.microphoneLevel = 0; $0.probeTakes = 1.5 }
untilProbe(t, after: 1)                                           // the microphone is known to be dead by now
var both = t.after(0.1)
t.computer.microphoneLevel = 0.2
out["microphoneBackWhileProbing"] = [both, t.after(0.3), t.end()]
t = Trial { $0.systemLevel = 0; $0.probeAnswer = .silent; $0.probeTakes = 1.5 }
untilProbe(t, after: 1)                                           // the first has said "denied"; the next is under way
both = t.after(0.1)
t.computer.systemLevel = 0.1
out["computerBackWhileProbing"] = [both, t.after(0.3), t.after(1.6), t.end()]

// The devices change while the probe listens: that silence is no refusal.
t = Trial { $0.systemLevel = 0; $0.probeAnswer = .silent; $0.probeTakes = 0.5 }
untilProbe(t, after: 0)
t.computer.changed?()
t.computer.probeAnswer = .heard                                   // the next one, on the settled devices
_ = t.after(0.5)
out["changedWhileProbing"] = [t.after(1.2), t.end()]
t = Trial { $0.systemLevel = 0; $0.probeAnswer = .silent; $0.probeTakes = 0.3 }
untilProbe(t, after: 0)
t.computer.changed?()
out["changedThenStillSilent"] = [t.after(1.6), t.end()]          // and a real refusal is still found
t = Trial { $0.systemLevel = 0; $0.probeAnswer = .silent; $0.probeTakes = 0.2 }
for n in 0..<5 { untilProbe(t, after: n); t.computer.changed?() } // every probe sets off a change
out["changedEveryTime"] = [t.after(0.5), t.end()]

// Three silences thrown away, then sound: the count starts again.
t = Trial { $0.systemLevel = 0; $0.probeAnswer = .silent; $0.probeTakes = 0.3 }
for n in 0..<3 { untilProbe(t, after: n); t.computer.changed?() }
_ = t.after(0.5)                                                  // built again after the third
t.computer.systemLevel = 0.1
_ = t.after(0.15)
t.computer.systemLevel = 0
untilProbe(t, after: 3)
t.computer.changed?()
t.computer.probeAnswer = .heard
out["countStartsAgain"] = [t.after(1.2), t.end()]

// The microphone notice after a switch to screen recording: only real sound takes it down.
let notice = MicrophoneNotice()
func takes(_ samples: [Float]) -> Bool { samples.withUnsafeBufferPointer { notice.takesDown($0) } }
var taken: [Bool] = [takes([0.1])]                                // nothing is up
notice.said(.microphoneMissing)
notice.said(.screenChosen)                                        // a switch leaves it up
taken += [takes([]), takes([0, 0, -0.0]), notice.isUp, takes([0, 0.001]), notice.isUp, takes([0.1])]
notice.said(.microphoneMissing)
notice.said(.microphoneOK)
taken.append(takes([0.1]))
notice.said(.microphoneMissing)
notice.reset()                                                    // a new meeting
taken.append(takes([0.1]))
out["notice"] = taken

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
            (work / "main.swift").write_text(HELPER_LEAVES + CHECK, encoding="utf-8")
            # The helper's tone and its detection live beside the device calls; only that part is taken.
            tone = (ROOT / "native/mac/SystemAudioHAL.swift").read_text(encoding="utf-8")
            (work / "tone.swift").write_text("import AVFoundation\nimport Foundation\n" + tone[tone.index("/// The small helper that makes"):],
                                             encoding="utf-8")
            build = subprocess.run(["swiftc", "-O", str(ROOT / "native/mac/SystemAudio.swift"), str(work / "tone.swift"),
                                    str(work / "main.swift"), "-o", str(work / "check")],
                                   capture_output=True, text=True, timeout=600)
            assert build.returncode == 0, build.stderr[-3000:]
            code, output, errors = run_check(work / "check", timeout=300)
            assert code == 0, output[-2000:] + errors[-2000:]
            cls.out = json.loads(output.strip().splitlines()[-1])

    def test_allowed_both_channels_arrive_at_16_kHz_and_nothing_is_said(self):
        first, last = self.out["allowed"]
        self.assertEqual(first["words"], [])
        self.assertGreater(first["system"], 10_000)
        self.assertLess(abs(first["system"] - first["microphone"]), 400)
        self.assertEqual(last["open"], 0)

    def test_nothing_that_arrives_while_paused_is_sent_however_late_it_is_read(self):
        for name in ("pauses", "pausesReadLate"):
            seen = self.out[name][0]
            self.assertEqual(seen["pausedSound"], [0, 0], name)
            # And what was said from the moment of going on is all there, both ways.
            for kept, pace in zip(seen["keptSound"], seen["pace"]):
                self.assertGreater(kept, (seen["running"] - 0.3) * pace, (name, seen))

    def test_an_absurd_age_of_a_block_does_not_hold_back_what_follows_a_pause(self):
        self.assertEqual(self.out["gate"], [True, False, False, False, True])

    def test_while_paused_the_checks_note_no_loudness(self):
        checked, paused = self.out["checked"][0]["notes"], self.out["pausedChecks"][0]["notes"]
        self.assertTrue([line for line in checked if "_peak=" in line], checked)
        self.assertTrue([line for line in paused if line.startswith("check=tone")], paused)
        self.assertEqual([line for line in paused if "peak" in line], [])

    def test_not_allowed_only_the_microphone_is_recorded_and_it_is_said_never_the_screen(self):
        first, last = self.out["denied"]
        self.assertEqual(first["words"], ["computer-denied"])
        self.assertGreater(first["microphone"], 10_000)

    def test_silence_that_is_only_silence_says_nothing_and_is_looked_into_again(self):
        first, later, _ = self.out["quiet"]
        self.assertEqual(first["words"], [])
        self.assertGreaterEqual(first["probes"], 1)
        self.assertEqual(later["words"], ["computer-denied"])

    def test_while_macos_asks_the_microphone_is_recorded_and_the_window_is_told(self):
        during, after, last = self.out["waiting"]
        self.assertEqual(during["words"], ["computer-waiting"])
        self.assertGreater(during["microphone"], 3_000)
        self.assertEqual(during["system"], 0)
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

    def test_a_fault_is_tried_again_with_the_microphone_meanwhile(self):
        first, last = self.out["broke"]
        self.assertEqual(first["words"], ["computer-lost", "computer-ok"])   # tried again until it works
        self.assertGreaterEqual(first["alone"], 1)
        self.assertEqual(last["open"], 0)

    def test_only_a_fault_that_stays_is_said_as_stuck(self):
        early, later, back, _ = self.out["stuck"]
        self.assertEqual(early["words"], ["computer-lost"])                     # still just reconnecting
        self.assertEqual(later["words"], ["computer-lost", "computer-stuck"])
        self.assertEqual(back["words"], ["computer-lost", "computer-stuck", "computer-ok"])
        self.assertEqual(self.out["refusedOverAndOver"][0]["words"], ["computer-denied"])

    def test_a_refusal_or_an_unanswered_question_is_not_taken_for_a_fault(self):
        first, _ = self.out["refused"]
        self.assertEqual(first["words"][0], "computer-denied")
        first, _ = self.out["failedAfterAsking"]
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

    def test_the_change_notices_of_the_first_real_run_say_nothing_is_missing(self):
        first, last = self.out["replay"]
        self.assertEqual(first["words"], [])
        self.assertEqual(first["alone"], 0)          # never fell back to the microphone alone
        self.assertLessEqual(first["both"], 4)       # no more openings than notices, plus the first
        self.assertGreater(last["loud"], 0)

    def test_notices_close_together_make_one_new_run(self):
        first, _ = self.out["noticesTogether"]
        self.assertEqual((first["words"], first["both"]), ([], 2))

    def test_notices_that_never_stop_do_not_stop_the_recording_or_rebuild_it_each_time(self):
        before, first, _ = self.out["noticesForEver"]
        self.assertEqual(first["words"], [])
        self.assertTrue(3 <= first["both"] <= 7, first["both"])     # 40 notices in the two seconds
        self.assertGreater(first["loud"], before["loud"] + 50)
        silent, _ = self.out["noticesForEverWithoutData"]
        self.assertEqual(silent["words"][:1], ["computer-lost"], silent["words"])

    def test_a_short_break_at_the_start_of_a_meeting_is_not_said(self):
        for name in ("earlyFault", "earlyNothing"):
            first, _ = self.out[name]
            self.assertEqual(first["words"], [], name)
            self.assertGreater(first["loud"], 0, name)

    def test_sound_really_not_there_from_the_start_is_still_said(self):
        early, late, _ = self.out["absentFromStart"]
        self.assertEqual(early["words"], [])
        self.assertEqual(late["words"][:1], ["computer-lost"], late["words"])
        self.assertGreater(late["microphone"], 16_000)
        refused, _ = self.out["earlyRefusal"]
        self.assertEqual(refused["words"][:1], ["computer-denied"], refused["words"])

    def test_a_headset_pulled_out_in_a_meeting_is_built_again(self):
        before, after, _ = self.out["unplugged"]
        self.assertEqual((before["both"], after["both"], after["words"]), (1, 2, []))
        self.assertGreater(after["loud"], before["loud"] + 10)
        _, gone, _ = self.out["unpluggedAndNothing"]
        self.assertIn("computer-lost", gone["words"])

    def test_a_report_that_changes_nothing_builds_nothing_again(self):
        first, _ = self.out["reportsOnly"]
        self.assertEqual((first["both"], first["words"], first["gaps"]), (1, [], 0))
        self.assertEqual(self.out["unchanged"], [True, False, False, False, False, False])

    def test_devices_that_keep_changing_are_followed_ever_more_slowly(self):
        early, later, _ = self.out["flapping"]
        self.assertEqual(later["words"], [])                       # the sound is arriving: nothing is lost
        self.assertLessEqual(later["both"], 10, later["both"])     # about fifty without the growing wait
        self.assertLessEqual(later["both"] - early["both"], 2)
        self.assertGreater(later["loud"], early["loud"] + 60)

    def test_it_is_said_only_when_the_sound_is_in_fact_not_arriving(self):
        first, _ = self.out["flappingAndLittle"]
        self.assertEqual(first["words"], ["computer-stuck"])
        self.assertNotIn("screen-chosen", first["words"])

    def test_three_headsets_in_a_row_are_each_followed_at_once_and_nothing_is_said(self):
        first, _ = self.out["threeSwaps"]
        self.assertEqual((first["both"], first["words"], first["gaps"]), (7, [], 0))

    def test_a_gap_that_goes_on_or_comes_again_is_said_again(self):
        first, longer, whole, still, again, _ = self.out["gaps"]
        self.assertGreaterEqual(first["gaps"], 1)
        self.assertGreater(longer["gaps"], first["gaps"])          # still missing: said again
        self.assertEqual(still["gaps"], whole["gaps"])             # back: nothing more
        self.assertGreater(again["gaps"], still["gaps"])           # and the next one is not swallowed

    def test_the_warning_goes_by_itself_when_the_other_program_stops(self):
        shown, soon, gone, later, _ = self.out["theyStop"]
        self.assertEqual(shown["words"], ["computer-silent"])
        self.assertEqual(soon["words"], ["computer-silent"])       # not at the first pause between two sounds
        self.assertEqual(gone["words"], ["computer-silent", "computer-ok"])
        self.assertEqual(later["words"], ["computer-silent", "computer-ok"])

    def test_once_they_settle_the_notice_goes_and_a_change_is_followed_at_once(self):
        during, settled, after, _ = self.out["flappingEnds"]
        self.assertEqual(during["words"], ["computer-stuck"])
        self.assertEqual(settled["words"], ["computer-stuck", "computer-ok"])
        self.assertEqual(after["both"], settled["both"] + 1)       # within a quarter of a second

    def test_openings_that_fail_and_report_changes_are_not_tried_without_pause(self):
        first, _ = self.out["failingAndNoticing"]
        self.assertLessEqual(first["both"], 16, first["both"])

    def test_sound_missing_early_is_on_the_record_though_nothing_is_said(self):
        for name in ("earlyLoss", "endedEarlyWithNothing"):
            first, last = self.out[name]
            self.assertEqual(first["words"], [], name)
            self.assertGreaterEqual(first["gaps"], 1, name)
        self.assertEqual(self.out["allowed"][1]["gaps"], 0)

    def test_a_reopening_of_a_fraction_of_a_second_is_not_a_gap(self):
        during, after, _ = self.out["shortReopen"]
        self.assertEqual((during["gaps"], after["gaps"], after["both"]), (0, 0, 2))
        self.assertEqual(self.out["replay"][0]["gaps"], 0)         # the shipped threshold, the real run's notices

    def test_others_playing_and_only_zeros_is_said_once_and_nothing_else_happens(self):
        during, warned, more, back, again, _ = self.out["playingButZeros"]
        self.assertEqual(during["words"], [])                      # not before it has lasted
        self.assertEqual(warned["words"], ["computer-silent"])
        self.assertGreaterEqual(more["probes"], warned["probes"] + 1)
        self.assertEqual(more["words"], ["computer-silent"])       # the probe's own tone does not take it down
        self.assertEqual(back["words"], ["computer-silent", "computer-ok"])
        self.assertEqual(again["words"], ["computer-silent", "computer-ok"])     # once in a meeting
        self.assertEqual((again["both"], again["gaps"]), (1, 0))   # nothing built again, nothing marked

    def test_nothing_is_said_when_nobody_plays_or_not_for_long_or_it_is_heard(self):
        for name in ("nobodyPlaying", "startsAndStops", "playingAndHeard"):
            self.assertEqual(self.out[name][0]["words"], [], name)
        self.assertEqual(self.out["playingNotAllowed"][0]["words"], ["computer-denied"])

    def test_which_stream_is_the_computers_is_read_from_the_device_not_assumed(self):
        streams = self.out["streams"]
        self.assertEqual([streams[k] for k in ("channelsForMono", "channelsForStereo", "channelsForThree")], [2, 1, 1])
        self.assertEqual([streams[k] for k in ("tapLast", "tapFirst", "monoTapFirst")], [1, 0, 0])
        self.assertEqual([streams[k] for k in ("alike", "noneMatches", "streamMissing")], [-1, -1, -1])

    def test_hearing_the_computer_is_remembered_once(self):
        self.assertEqual(self.out["had"], 1)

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
        self.assertEqual(self.out["zeroWhileRetrying"][0]["words"], ["computer-lost", "mic-missing"])

    def test_when_the_microphone_cannot_be_had_either_that_is_said_too(self):
        first, _ = self.out["nothingLeft"]
        self.assertEqual(first["words"], ["computer-lost", "mic-missing"])

    def test_what_comes_back_during_a_probe_is_passed_on_and_said_at_once(self):
        # The window says nothing is being recorded while both notices are up.
        before, soon, _ = self.out["microphoneBackWhileProbing"]
        self.assertEqual(before["words"], ["computer-denied", "mic-missing"])
        self.assertEqual(soon["words"], ["computer-denied", "mic-missing", "mic-ok"])   # 0.3 s on, mid-probe
        self.assertGreater(soon["microphone"], before["microphone"] + 1_000)
        before, soon, later, last = self.out["computerBackWhileProbing"]
        self.assertEqual(before["words"], ["computer-denied"])
        self.assertEqual(soon["words"], ["computer-denied", "computer-ok"])
        self.assertGreater(soon["loud"], 0)
        self.assertEqual(later["words"], ["computer-denied", "computer-ok"])  # the older answer does not undo it
        self.assertLess(last["stopSeconds"], 1.0)

    def test_after_a_switch_the_microphone_notice_stays_until_real_sound_arrives(self):
        self.assertEqual(self.out["notice"], [False, False, False, True, True, False, False, False, False])

    def test_a_silence_heard_while_the_devices_changed_is_thrown_away(self):
        first, _ = self.out["changedWhileProbing"]
        self.assertEqual(first["words"], [])
        self.assertGreaterEqual(first["probes"], 2)          # asked again once the devices had settled
        first, _ = self.out["changedThenStillSilent"]
        self.assertEqual(first["words"], ["computer-denied"])
        first, _ = self.out["changedEveryTime"]
        self.assertIn("computer-denied", first["words"])     # not thrown away for ever
        self.assertEqual(self.out["countStartsAgain"][0]["words"], [])   # sound in between: counted afresh

    def test_an_hour_through_the_converter_stays_in_step(self):
        hour = self.out["hour"]
        self.assertEqual(hour["first"], hour["second"])
        self.assertLess(abs(hour["first"] - hour["expected"]), 1_600)     # under a tenth of a second in an hour

    def test_the_probe_listens_for_its_own_tone_only(self):
        self.assertEqual(self.out["probeTone"], [True, False, False, False])



# The device layer as it is, over a made-up Core Audio: every system function it calls is taken by
# one declared here, so nothing on this computer is opened, asked or played.
# Writes who it is, says it is ready, and goes on for half a minute whatever it is asked.
STAND_IN = """#!/bin/sh
trap '' TERM
folder=$(dirname "$0")
echo $$ >> "$folder/pids"
echo "${DEBAN_PROBE_HELPER:-unmarked}" >> "$folder/marks"
echo ready
n=0
while [ $n -lt 30 ]; do sleep 1; n=$((n+1)); done
"""


CORE_AUDIO = r"""
import AppKit
import CoreAudio
import Foundation

func debanLog(_ message: String) {}

final class Made {
    static let lock = NSRecursiveLock()
    static var rates: [AudioObjectID: Float64] = [10: 48_000, 11: 48_000, 200: 48_000]
    static var defaultOutput: AudioObjectID = 10, defaultInput: AudioObjectID = 11
    static var running: [AudioObjectID: UInt32] = [20: 1, 21: 0]
    static var pids: [AudioObjectID: pid_t] = [20: getpid(), 21: 1]
    static var listeners: [String: (AudioObjectID, AudioObjectPropertyListenerProc, UnsafeMutableRawPointer?)] = [:]
    static var block: AudioDeviceIOBlock?
    static var started = false
    static var rateAfterStart: Float64?   // the microphone goes into call mode while the device starts
    static var startTakes = 0.0           // starting a device hangs this long
    static var micStreams: [UInt32] = [1] // the microphone's input streams, by their channels
    static var tapChannels: UInt32 = 2    // as the tap was asked for
    static var tapFirst = false           // the tap's stream ahead of the microphone's
    static var contrary = false           // the streams' own kinds say one thing and their channels another
    static var layout: [UInt32] { locked { tapFirst ? [tapChannels] + micStreams : micStreams + [tapChannels] } }
    static func locked<T>(_ work: () -> T) -> T { lock.lock(); defer { lock.unlock() }; return work() }
}

func AudioObjectGetPropertyDataSize(_ object: AudioObjectID, _ address: UnsafePointer<AudioObjectPropertyAddress>,
                                    _ qualifierSize: UInt32, _ qualifier: UnsafeRawPointer?, _ size: UnsafeMutablePointer<UInt32>) -> OSStatus {
    switch address.pointee.mSelector {
    case kAudioHardwarePropertyProcessObjectList: size.pointee = UInt32(2 * MemoryLayout<AudioObjectID>.size)
    case kAudioDevicePropertyStreams:
        let count = object == 11 ? Made.micStreams.count : object == 200 ? Made.layout.count : 0
        size.pointee = UInt32(count * MemoryLayout<AudioStreamID>.size)
    case kAudioDevicePropertyStreamConfiguration:
        let streams = object == 200 ? Made.layout.count : object == 11 ? Made.micStreams.count : 1
        size.pointee = UInt32(MemoryLayout<AudioBufferList>.size + (streams - 1) * MemoryLayout<AudioBuffer>.size)
    default: return -1
    }
    return noErr
}

func AudioObjectGetPropertyData(_ object: AudioObjectID, _ address: UnsafePointer<AudioObjectPropertyAddress>, _ qualifierSize: UInt32,
                                _ qualifier: UnsafeRawPointer?, _ size: UnsafeMutablePointer<UInt32>, _ data: UnsafeMutableRawPointer) -> OSStatus {
    Made.lock.lock(); defer { Made.lock.unlock() }
    func put<T>(_ value: T) -> OSStatus { data.storeBytes(of: value, as: T.self); return noErr }
    switch address.pointee.mSelector {
    case kAudioHardwarePropertyDefaultOutputDevice: return put(Made.defaultOutput)
    case kAudioHardwarePropertyDefaultInputDevice: return put(Made.defaultInput)
    case kAudioHardwarePropertyTranslatePIDToProcessObject: return put(AudioObjectID(20))
    case kAudioHardwarePropertyProcessObjectList:
        data.storeBytes(of: AudioObjectID(20), as: AudioObjectID.self)
        data.storeBytes(of: AudioObjectID(21), toByteOffset: MemoryLayout<AudioObjectID>.size, as: AudioObjectID.self)
        return noErr
    case kAudioProcessPropertyPID: return put(Made.pids[object] ?? 0)
    case kAudioProcessPropertyIsRunningOutput: return put(Made.running[object] ?? 0)
    case kAudioDevicePropertyDeviceUID:
        data.storeBytes(of: Unmanaged.passRetained("made-\(object)" as CFString), as: Unmanaged<CFString>.self)
        return noErr
    case kAudioDevicePropertyDeviceIsAlive: return put(UInt32(1))
    case kAudioDevicePropertyNominalSampleRate: return put(Made.rates[object] ?? 48_000)
    case kAudioTapPropertyFormat:
        var format = AudioStreamBasicDescription()
        format.mSampleRate = 48_000; format.mChannelsPerFrame = Made.tapChannels
        return put(format)
    case kAudioDevicePropertyStreamConfiguration:
        let list = UnsafeMutableAudioBufferListPointer(data.assumingMemoryBound(to: AudioBufferList.self))
        let channels: [UInt32] = object == 200 ? Made.layout : object == 11 ? Made.micStreams : [1]
        data.assumingMemoryBound(to: AudioBufferList.self).pointee.mNumberBuffers = UInt32(channels.count)
        for (at, n) in channels.enumerated() { list[at] = AudioBuffer(mNumberChannels: n, mDataByteSize: 0, mData: nil) }
        return noErr
    case kAudioDevicePropertyStreams:
        let count = object == 11 ? Made.micStreams.count : object == 200 ? Made.layout.count : 0
        for i in 0..<count { data.storeBytes(of: AudioStreamID(object * 10 + UInt32(i)), toByteOffset: i * 4, as: AudioStreamID.self) }
        return noErr
    case kAudioStreamPropertyTerminalType:
        let index = Int(object % 10), mine = (Made.tapFirst ? index != 0 : index < Made.micStreams.count) != Made.contrary
        return put(mine ? UInt32(kAudioStreamTerminalTypeMicrophone) : UInt32(0))
    default: return -1
    }
}

private func key(_ object: AudioObjectID, _ address: UnsafePointer<AudioObjectPropertyAddress>, _ client: UnsafeMutableRawPointer?) -> String {
    "\(object) \(address.pointee.mSelector) \(Int(bitPattern: client))"
}
func AudioObjectAddPropertyListener(_ object: AudioObjectID, _ address: UnsafePointer<AudioObjectPropertyAddress>,
                                    _ listener: AudioObjectPropertyListenerProc, _ client: UnsafeMutableRawPointer?) -> OSStatus {
    Made.locked { Made.listeners[key(object, address, client)] = (object, listener, client) }
    return noErr
}
func AudioObjectRemovePropertyListener(_ object: AudioObjectID, _ address: UnsafePointer<AudioObjectPropertyAddress>,
                                       _ listener: AudioObjectPropertyListenerProc, _ client: UnsafeMutableRawPointer?) -> OSStatus {
    Made.locked { Made.listeners[key(object, address, client)] = nil }
    return noErr
}
func AudioHardwareCreateProcessTap(_ description: CATapDescription!, _ tap: UnsafeMutablePointer<AudioObjectID>!) -> OSStatus {
    Made.locked { Made.tapChannels = description.isMono ? 1 : 2 }
    tap.pointee = 100; return noErr
}
func AudioHardwareDestroyProcessTap(_ tap: AudioObjectID) -> OSStatus { noErr }
func AudioHardwareCreateAggregateDevice(_ description: CFDictionary, _ device: UnsafeMutablePointer<AudioObjectID>) -> OSStatus {
    Made.locked { Made.rates[200] = Made.rates[11]! }
    device.pointee = 200; return noErr
}
func AudioHardwareDestroyAggregateDevice(_ device: AudioObjectID) -> OSStatus { noErr }
func AudioDeviceCreateIOProcIDWithBlock(_ proc: UnsafeMutablePointer<AudioDeviceIOProcID?>, _ device: AudioObjectID,
                                        _ queue: DispatchQueue?, _ block: @escaping AudioDeviceIOBlock) -> OSStatus {
    Made.locked { Made.block = block }
    proc.pointee = { _, _, _, _, _, _, _ in noErr }
    return noErr
}
func AudioDeviceDestroyIOProcID(_ device: AudioObjectID, _ proc: AudioDeviceIOProcID) -> OSStatus { noErr }
func AudioDeviceStart(_ device: AudioObjectID, _ proc: AudioDeviceIOProcID?) -> OSStatus {
    Thread.sleep(forTimeInterval: Made.locked { Made.startTakes })
    Made.locked {
        Made.started = true
        if let rate = Made.rateAfterStart { Made.rateAfterStart = nil; Made.rates[11] = rate; Made.rates[200] = rate }
    }
    return noErr
}
func AudioDeviceStop(_ device: AudioObjectID, _ proc: AudioDeviceIOProcID?) -> OSStatus { Made.locked { Made.started = false }; return noErr }

/// The device brings as many frames as its rate says, whatever anybody believes it to be.
Thread.detachNewThread {
    var last = Date()
    while true {
        Thread.sleep(forTimeInterval: 0.01)
        let now = Date(), passed = now.timeIntervalSince(last)
        last = now
        let (block, rate, on) = Made.locked { (Made.block, Made.rates[200]!, Made.started) }
        guard on, let block else { continue }
        let frames = Int(rate * passed)
        // The microphone's streams at 0.2 and the tap's at 0.1, in the order the device reports them.
        let layout = Made.layout, tapAt = Made.locked { Made.tapFirst } ? 0 : layout.count - 1
        let buffers = layout.enumerated().map { at, channels -> UnsafeMutableBufferPointer<Float> in
            let data = UnsafeMutableBufferPointer<Float>.allocate(capacity: max(1, frames * Int(channels)))
            data.initialize(repeating: at == tapAt ? 0.1 : 0.2)
            return data
        }
        let list = AudioBufferList.allocate(maximumBuffers: layout.count)
        for (at, channels) in layout.enumerated() {
            list[at] = AudioBuffer(mNumberChannels: channels, mDataByteSize: UInt32(frames * Int(channels) * 4),
                                   mData: UnsafeMutableRawPointer(buffers[at].baseAddress))
        }
        var stamp = AudioTimeStamp()
        var out = AudioBufferList()
        block(&stamp, list.unsafePointer, &stamp, &out, &stamp)
        free(list.unsafeMutablePointer)
        for data in buffers { data.deallocate() }
    }
}

var out: [String: Any] = [:]
if CommandLine.arguments.contains("linger") {   // the helper's own way out, with nothing else to end it
    ProbeTone.endInTime(0.5)
    Thread.sleep(forTimeInterval: 30)
    exit(1)
}
SystemAudioHardware.helperProgram = { nil }   // no helper at all, but the stand-in further down
let hardware = SystemAudioHardware()
var changes = 0
hardware.changed = { Made.locked { changes += 1 } }
func count() -> Int { Thread.sleep(forTimeInterval: 0.1); return Made.locked { changes } }
func listening() -> Int { Made.locked { Made.listeners.count } }

var run = try! hardware.openBoth(microphone: true) { _ in }
var opened: [String: Any] = ["changes": count(), "same": run.stillAsBuilt(), "listening": listening()]
Made.locked { Made.defaultOutput = 12 }
opened["otherOutput"] = run.stillAsBuilt()
Made.locked { Made.defaultOutput = 10; Made.rates[11] = 24_000 }
opened["otherRate"] = run.stillAsBuilt()
Made.locked { Made.rates[11] = 48_000 }
opened["back"] = run.stillAsBuilt()
NSWorkspace.shared.notificationCenter.post(name: NSWorkspace.didWakeNotification, object: nil)
opened["woke"] = [run.stillAsBuilt(), count()]
run.close()
opened["afterClose"] = listening()
out["opened"] = opened

out["playing"] = [hardware.othersPlaying()]
Made.locked { Made.running[21] = 1 }
out["playing"] = (out["playing"] as! [Bool]) + [hardware.othersPlaying()]

// The rate changes while the device is being started, and nobody is listening yet.
changes = 0
Made.locked { Made.rateAfterStart = 24_000 }
run = try! hardware.openBoth(microphone: true) { _ in }
out["duringStart"] = ["changes": count(), "same": run.stillAsBuilt()]
run.close()
Made.locked { Made.rates = [10: 48_000, 11: 48_000, 200: 48_000]; Made.rateAfterStart = 24_000 }

Made.locked { Made.rateAfterStart = nil; Made.rates = [10: 48_000, 11: 48_000, 200: 48_000] }

// Both channels sounding at once, whatever the microphone's shape and whichever comes first:
// each arrives as itself and at its own strength.
var shapes: [[String: Any]] = []
for mic in [[1], [2], [3], [1, 2]] as [[UInt32]] {
    for first in [false, true] {
        Made.locked { Made.micStreams = mic; Made.tapFirst = first }
        let guarding = NSLock()
        var heard: (mic: Float, system: Float) = (0, 0), blocks = 0
        let both = try? hardware.openBoth(microphone: true) { block in
            guarding.lock(); defer { guarding.unlock() }
            if let m = block.microphone.first, let s = block.system.first { heard = (m, s); blocks += 1 }
        }
        Thread.sleep(forTimeInterval: 0.1)
        both?.close()
        guarding.lock()
        shapes.append(["mic": mic, "tapFirst": first, "heard": [Double(heard.mic), Double(heard.system)], "some": blocks > 0])
        guarding.unlock()
    }
}
out["shapes"] = shapes
Made.locked { Made.micStreams = [1]; Made.tapFirst = false }

// A helper of this app is not somebody playing; the programs that are can be listened to alone.
Made.locked { Made.running[21] = 1 }
ProbeTone.helpers = [1]
out["helper"] = [hardware.othersPlaying()]
let nothingToListenTo = hardware.otherLevel()
ProbeTone.helpers = []
out["helper"] = (out["helper"] as! [Bool]) + [hardware.othersPlaying(), nothingToListenTo == nil]
out["otherLevel"] = Double(hardware.otherLevel() ?? -1)
Made.locked { Made.running[21] = 0 }

Made.locked { Made.rates = [10: 48_000, 11: 48_000, 200: 48_000]; Made.rateAfterStart = 24_000 }
// The helper, stood in for by a script that says it is ready and then will not end when asked.
let folder = URL(fileURLWithPath: CommandLine.arguments[1])
let stand = folder.appendingPathComponent("helper")
func lines(_ name: String) -> [String] {
    ((try? String(contentsOf: folder.appendingPathComponent(name), encoding: .utf8)) ?? "").split(separator: "\n").map(String.init)
}
func running() -> Int { lines("pids").compactMap { pid_t($0) }.filter { kill($0, 0) == 0 }.count }
SystemAudioHardware.helperProgram = { stand }
let watched = NSLock()
var most = 0, watching = true
func stillWatching() -> Bool { watched.lock(); defer { watched.unlock() }; return watching }
Thread.detachNewThread {
    while stillWatching() {
        let now = running()
        watched.lock(); most = max(most, now); watched.unlock()
        Thread.sleep(forTimeInterval: 0.005)
    }
}
let both = DispatchGroup()
for _ in 0..<2 { DispatchQueue.global().async(group: both) { _ = hardware.probe() } }
_ = both.wait(timeout: .now() + 30)
Thread.sleep(forTimeInterval: 0.3)
watched.lock(); watching = false; watched.unlock()
out["helpers"] = ["started": lines("pids").count, "mostAtOnce": most, "left": running(), "marked": lines("marks")]
// The probe itself is stuck in the system: the helper is ended all the same.
let limit = SystemAudioHardware.helperLimit, known = lines("pids").count
SystemAudioHardware.helperLimit = 0.8
Made.locked { Made.startTakes = 3 }
let stuck = DispatchGroup()
DispatchQueue.global().async(group: stuck) { _ = hardware.probe() }
Thread.sleep(forTimeInterval: 2.0)
out["stuckProbe"] = ["started": lines("pids").count - known, "helperRunning": running(),
                     "probeStillAtIt": stuck.wait(timeout: .now()) == .timedOut]
_ = stuck.wait(timeout: .now() + 20)
Made.locked { Made.startTakes = 0 }
SystemAudioHardware.helperLimit = limit
setenv(ProbeTone.mark, "1", 1)
let startedBefore = lines("pids").count
let answer = hardware.probe()
unsetenv(ProbeTone.mark)
out["fromAHelper"] = ["started": lines("pids").count - startedBefore, "unavailable": answer == .unavailable]
out["isHelper"] = [ProbeTone.isHelper(arguments: ["Deban", ProbeTone.flag, "15"], environment: [:]),
                   ProbeTone.isHelper(arguments: ["Deban"], environment: [ProbeTone.mark: "1"]),
                   ProbeTone.isHelper(arguments: ["Deban", "--orca"], environment: ["PATH": "/bin"])]
// Which stream is the computer's cannot be told: not guessed, by listening or otherwise.
Made.locked { Made.contrary = true }
let heardBefore = lines("pids").count
var unknown: [String: Any] = ["opened": true]
do { try hardware.openBoth(microphone: true) { _ in }.close() } catch let failure as AudioFailure {
    unknown = ["opened": false, "call": failure.call, "refused": failure.refused]
} catch {}
unknown["helpers"] = lines("pids").count - heardBefore
out["unknown"] = unknown
Made.locked { Made.contrary = false }
for pid in lines("pids").compactMap({ pid_t($0) }) { kill(pid, SIGKILL) }   // whatever the answers were
SystemAudioHardware.helperProgram = { nil }

// And as the meeting's capture sees it: the sound must come out as long as it was.
let capture = TapCapture(hardware: SystemAudioHardware())
let guarding = NSLock()
var samples = 0
capture.start(microphone: true, send: { tag, block in if tag == TapCapture.system { guarding.lock(); samples += block.count; guarding.unlock() } },
              say: { _ in })
Thread.sleep(forTimeInterval: 2.0)
guarding.lock(); let before = samples; guarding.unlock()
Thread.sleep(forTimeInterval: 3.0)
guarding.lock(); let after = samples; guarding.unlock()
capture.stop()
out["seconds"] = Double(after - before) / 16_000
print(String(data: try! JSONSerialization.data(withJSONObject: out), encoding: .utf8)!)
"""


@unittest.skipUnless(sys.platform == "darwin" and shutil.which("swiftc"), "needs macOS and Swift")
class MacSystemAudioDeviceTests(unittest.TestCase):
    """SystemAudioHAL.swift itself, with no real Core Audio call in the program."""

    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as temporary:
            work = pathlib.Path(temporary)
            (work / "main.swift").write_text(HELPER_LEAVES + CORE_AUDIO, encoding="utf-8")
            build = subprocess.run(["swiftc", str(ROOT / "native/mac/SystemAudio.swift"), str(ROOT / "native/mac/SystemAudioHAL.swift"),
                                    str(work / "main.swift"), "-o", str(work / "check")], capture_output=True, text=True, timeout=600)
            assert build.returncode == 0, build.stderr[-3000:]
            symbols = subprocess.run(["nm", "-u", str(work / "check")], capture_output=True, text=True, timeout=60).stdout
            cls.real = [line for line in symbols.splitlines() if line.strip().startswith(("_AudioObject", "_AudioHardware", "_AudioDevice"))]
            assert not cls.real, cls.real           # before it is run
            (work / "helper").write_text(STAND_IN, encoding="utf-8")
            (work / "helper").chmod(0o700)
            began = time.monotonic()
            cls.lingered = run_check(work / "check", work, "linger", timeout=30)[0], time.monotonic() - began
            code, output, errors = run_check(work / "check", work, timeout=120)
            assert code == 0, output[-2000:] + errors[-2000:]
            cls.out = json.loads(output.strip().splitlines()[-1])

    def test_a_run_knows_what_it_was_built_with(self):
        opened = self.out["opened"]
        self.assertEqual((opened["changes"], opened["same"]), (0, True))
        self.assertEqual((opened["otherOutput"], opened["otherRate"], opened["back"]), (False, False, True))
        self.assertEqual(opened["woke"], [False, 1])
        self.assertGreater(opened["listening"], opened["afterClose"])
        self.assertEqual(opened["afterClose"], 2)        # the default devices alone

    def test_only_another_programs_output_counts_as_playing(self):
        self.assertEqual(self.out["playing"], [False, True])

    def test_where_the_device_does_not_say_which_stream_is_which_none_is_taken(self):
        self.assertEqual(self.out["unknown"], {"opened": False, "call": "stream order", "refused": False, "helpers": 0})

    def test_both_sounding_each_stream_arrives_as_itself(self):
        for shape in self.out["shapes"]:
            with self.subTest(mic=shape["mic"], tapFirst=shape["tapFirst"]):
                self.assertTrue(shape["some"])
                self.assertAlmostEqual(shape["heard"][0], 0.2, places=3)
                self.assertAlmostEqual(shape["heard"][1], 0.1, places=3)

    def test_the_probes_helper_is_not_somebody_playing(self):
        self.assertEqual(self.out["helper"], [False, True, True])

    def test_at_most_one_helper_at_a_time_and_it_is_ended_when_it_will_not_end_itself(self):
        helpers = self.out["helpers"]
        self.assertEqual((helpers["started"], helpers["mostAtOnce"], helpers["left"]), (2, 1, 0))
        self.assertEqual(helpers["marked"], ["1", "1"])

    def test_the_helper_is_ended_in_time_though_the_probe_is_stuck(self):
        self.assertEqual(self.out["stuckProbe"], {"started": 1, "helperRunning": 0, "probeStillAtIt": True})

    def test_a_helper_ends_by_itself(self):
        code, took = self.lingered
        self.assertEqual(code, 0)
        self.assertLess(took, 10)
        hal = (ROOT / "native/mac/SystemAudioHAL.swift").read_text(encoding="utf-8")
        run = hal[hal.index("    static func run() -> Never {"):]
        self.assertLess(run.index("endInTime()"), run.index("AVAudioEngine()"))  # before anything can hang

    def test_a_helper_never_starts_a_helper(self):
        self.assertEqual(self.out["fromAHelper"], {"started": 0, "unavailable": True})
        self.assertEqual(self.out["isHelper"], [True, True, False])

    def test_the_programs_that_play_can_be_listened_to_alone(self):
        self.assertAlmostEqual(self.out["otherLevel"], 0.1, places=2)

    def test_a_rate_that_changes_while_the_device_starts_is_built_again_and_the_length_holds(self):
        self.assertEqual(self.out["duringStart"], {"changes": 1, "same": False})
        self.assertGreater(self.out["seconds"], 2.6)      # 3 s went by; half of it, built at the old rate
        self.assertLess(self.out["seconds"], 3.4)


LISTENERS = r"""
import CoreAudio
import Foundation

func property<T>(_ object: AudioObjectID, _ selector: AudioObjectPropertySelector, _ value: inout T) {
    var address = AudioObjectPropertyAddress(mSelector: selector, mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
    var size = UInt32(MemoryLayout<T>.size)
    _ = withUnsafeMutablePointer(to: &value) { AudioObjectGetPropertyData(object, &address, 0, nil, &size, $0) }
}
var output = AudioObjectID(kAudioObjectUnknown)
property(AudioObjectID(kAudioObjectSystemObject), kAudioHardwarePropertyDefaultOutputDevice, &output)
var uid: Unmanaged<CFString>?
if output != kAudioObjectUnknown { property(output, kAudioDevicePropertyDeviceUID, &uid) }
var inputs = AudioObjectPropertyAddress(mSelector: kAudioDevicePropertyStreams, mScope: kAudioObjectPropertyScopeInput, mElement: kAudioObjectPropertyElementMain)
var size: UInt32 = 0
if output != kAudioObjectUnknown { _ = AudioObjectGetPropertyDataSize(output, &inputs, 0, nil, &size) }
guard let outputUID = uid?.takeRetainedValue() as String?, size == 0 else { print("none"); exit(0) }

/// Private to this process, the output device only: no input, no tap, nothing started or asked.
func device() -> AudioObjectID {
    var made = AudioObjectID(kAudioObjectUnknown)
    let composition: [String: Any] = [
        kAudioAggregateDeviceUIDKey: "ai.deban.listener-check.\(UUID().uuidString)",
        kAudioAggregateDeviceNameKey: "Deban check", kAudioAggregateDeviceIsPrivateKey: true,
        kAudioAggregateDeviceMainSubDeviceKey: outputUID,
        kAudioAggregateDeviceSubDeviceListKey: [[kAudioSubDeviceUIDKey: outputUID]],
    ]
    precondition(AudioHardwareCreateAggregateDevice(composition as CFDictionary, &made) == noErr)
    return made
}
func callsAfterTheDeviceGoes(removed: Bool) -> Int {
    let lock = NSLock()
    var calls = 0
    let listeners = Listeners()
    let made = device()
    Thread.sleep(forTimeInterval: 0.3)
    listeners.add(made, kAudioDevicePropertyDeviceIsAlive) { lock.lock(); calls += 1; lock.unlock() }
    Thread.sleep(forTimeInterval: 0.3)
    if removed { listeners.removeAll() }
    _ = AudioHardwareDestroyAggregateDevice(made)
    Thread.sleep(forTimeInterval: 0.5)
    lock.lock(); defer { lock.unlock() }
    listeners.removeAll()
    return calls
}
print("\(callsAfterTheDeviceGoes(removed: false)) \(callsAfterTheDeviceGoes(removed: true))")
"""


@unittest.skipUnless(sys.platform == "darwin" and shutil.which("swiftc"), "needs macOS and Swift")
class MacListenerTests(unittest.TestCase):
    """Real Core Audio, on a private device of this check's own with no input in it."""

    def test_a_listener_taken_away_hears_nothing_more(self):
        hal = (ROOT / "native/mac/SystemAudioHAL.swift").read_text(encoding="utf-8")
        part = hal[hal.index("/// Core Audio listeners"):hal.index("/// The Core Audio side")]
        with tempfile.TemporaryDirectory() as temporary:
            work = pathlib.Path(temporary)
            (work / "listeners.swift").write_text("import CoreAudio\nimport Foundation\n" + part, encoding="utf-8")
            (work / "main.swift").write_text(HELPER_LEAVES + LISTENERS, encoding="utf-8")
            build = subprocess.run(["swiftc", str(work / "listeners.swift"), str(work / "main.swift"), "-o", str(work / "check")],
                                   capture_output=True, text=True, timeout=600)
            self.assertEqual(build.returncode, 0, build.stderr[-3000:])
            code, output, errors = run_check(work / "check", timeout=60)
            self.assertEqual(code, 0, errors[-2000:])
        if output.strip() == "none":
            self.skipTest("no output device to build on")
        kept, removed = map(int, output.split())
        self.assertGreaterEqual(kept, 1)      # the check can tell: a listener left there does hear it
        self.assertEqual(removed, 0)

    def test_the_block_listeners_that_do_not_come_off_are_not_used(self):
        hal = (ROOT / "native/mac/SystemAudioHAL.swift").read_text(encoding="utf-8")
        self.assertNotIn("PropertyListenerBlock", hal)


if __name__ == "__main__":
    unittest.main()
