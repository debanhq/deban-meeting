import AVFoundation
import CoreAudio
import Foundation

/// The computer's sound through the "system audio only" permission, with the
/// microphone, and what is done when it is not there: not allowed, not answered,
/// broken, or a device came or went. Nothing here touches the computer; that is
/// SystemAudioHAL.swift, behind `AudioHardware`, so that a check can stand in for it.

/// What of a meeting's sound is missing, as the service is told.
enum SoundWord: String {
    case computerWaiting = "computer-waiting"  // macOS is still asking
    case computerDenied = "computer-denied"
    case computerUnsure = "computer-unsure"    // silent, and whether it is allowed cannot be told
    case computerLost = "computer-lost"        // it broke and is not back yet
    case computerStuck = "computer-stuck"      // tried again and again, and still not back
    case computerGap = "computer-gap"          // some of it is not on the record; nothing to say on screen
    case computerReconnecting = "computer-reconnecting"   // our capture receives nothing of what is there: built again
    case computerStillSilent = "computer-still-silent"   // and still nothing after that
    case computerSilent = "computer-silent"    // others are playing and only zeros arrive: may not be recorded
    case computerOK = "computer-ok"
    case microphoneMissing = "mic-missing"
    case microphoneOK = "mic-ok"               // it is back
    case screenChosen = "screen-chosen"        // the person asked for screen recording
}

enum ProbeResult { case heard, silent, unavailable }

/// Whether the window has been told the microphone is missing. Screen recording says
/// nothing about it, so after a switch to it the notice comes down only when that way
/// really receives the microphone: zeros are not sound, and without any it stays.
final class MicrophoneNotice {
    private let lock = NSLock()
    private var up = false

    var isUp: Bool { lock.lock(); defer { lock.unlock() }; return up }

    /// A new meeting starts with nothing said.
    func reset() { lock.lock(); up = false; lock.unlock() }

    func said(_ word: SoundWord) {
        lock.lock(); defer { lock.unlock() }
        if word == .microphoneMissing { up = true }
        if word == .microphoneOK { up = false }
    }

    /// True once: these samples are what takes the notice down.
    func takesDown(_ samples: UnsafeBufferPointer<Float>) -> Bool {
        lock.lock(); defer { lock.unlock() }
        guard up, samples.contains(where: { $0 != 0 }) else { return false }
        up = false
        return true
    }
}

/// What arrived at once, each channel mono. Empty where a channel is not being taken.
struct SoundBlock {
    let microphone: [Float]
    let system: [Float]
    let rate: Double
    var age = 0.0  // seconds since its first sample was taken; 0 where the system does not say
}

/// Keeps out of what is sent on anything taken while the meeting was paused, however late it
/// is read: by when its first sample was taken, against when the pause was last seen.
final class PauseGate {
    private let paused: () -> Bool
    private let lock = NSLock()
    private var seen = -Double.infinity  // when the pause was last seen, on the host's clock
    private let timer = DispatchSource.makeTimerSource(queue: DispatchQueue(label: "ai.deban.pause"))

    init(_ paused: @escaping () -> Bool) {
        self.paused = paused
        timer.schedule(deadline: .now(), repeating: .milliseconds(10))  // also while nothing is read
        timer.setEventHandler { [weak self] in _ = self?.holds(0) }
        timer.resume()
    }

    deinit { timer.cancel() }

    /// Whether a piece whose first sample was taken `age` seconds ago, `length` seconds long,
    /// has any of a pause in it. An age no system would give in earnest is not gone by: it
    /// would hold back everything after a pause.
    func holds(_ age: Double, _ length: Double = 0) -> Bool {
        let age = max(age < 10 ? age : 0, length)
        let now = ProcessInfo.processInfo.systemUptime, held = paused()
        lock.lock(); defer { lock.unlock() }
        if held { seen = now }
        return held || now - age <= seen + 0.02  // it may have gone on just after that look
    }
}

struct AudioFailure: Error {
    let call: String
    let status: Int32
    let refused: Bool  // the system said no, as opposed to something not working
}

protocol AudioRun: AnyObject {
    var hasMicrophone: Bool { get }
    /// What the device reported, and how its streams were told apart.
    var facts: [String: Any] { get }
    /// Whether all it was built on, read again, is as it was then.
    func stillAsBuilt() -> Bool
    func close()
}

extension AudioRun {
    var facts: [String: Any] { [:] }
    func stillAsBuilt() -> Bool { false }  // cannot be told: taken as changed
}

/// What was read when a run was built, and again: the same, and all of it still readable.
func unchanged(_ then: [Double?], _ now: [Double?]) -> Bool {
    then.count == now.count && zip(then, now).allSatisfy { $0 != nil && $0 == $1 }
}

// MARK: which stream is which
// The joined device hands the microphone's and the tap's sound over as a list.
// Their order is not assumed: taking one for the other would go unnoticed.

/// The tap is made with a number of channels that none of the microphone's streams
/// has, so that the channel counts the device reports tell them apart.
func tapChannels(besides microphone: [Int]) -> Int {
    microphone.contains(1) && !microphone.contains(2) ? 2 : 1
}

/// Which input stream of the joined device is the computer's sound, from the channel
/// counts it reports. Nil: they do not say.
func tapStream(device: [Int], tap: Int, microphone: [Int]) -> Int? {
    guard device.count == microphone.count + 1 else { return nil }
    if microphone.isEmpty { return 0 }
    let found = device.indices.filter { device[$0] == tap }
    return found.count == 1 ? found[0] : nil
}

/// Which input stream of the joined device is the computer's sound, the rest of the list
/// being the microphone's own streams in their order, and each stream saying what kind it
/// is. Nil: it cannot be told from these, or they say different things.
func identifyTap(device: [Int], terminals: [UInt32], tap: Int, microphone: [Int]) -> Int? {
    guard device.count == microphone.count + 1 else { return nil }
    if microphone.isEmpty { return 0 }
    let fits = device.indices.filter { i in
        device[i] == tap && device.indices.filter { $0 != i }.map { device[$0] } == microphone
    }
    let microphones = [kAudioStreamTerminalTypeMicrophone, kAudioStreamTerminalTypeHeadsetMicrophone,
                       kAudioStreamTerminalTypeReceiverMicrophone]
    if terminals.count == device.count {
        let other = terminals.indices.filter { !microphones.contains(terminals[$0]) }
        if other.count == 1 { return fits.contains(other[0]) ? other[0] : nil }  // the one that is not a microphone
    }
    return fits.count == 1 ? fits[0] : nil
}

protocol AudioHardware: AnyObject {
    /// Called when what a run was built on may no longer be there.
    var changed: (() -> Void)? { get set }
    /// The computer's sound and the microphone, one clock. Waits while macOS asks.
    func openBoth(microphone: Bool, deliver: @escaping (SoundBlock) -> Void) throws -> AudioRun
    /// The microphone alone, for while the other is not to be had.
    func openMicrophone(deliver: @escaping (SoundBlock) -> Void) throws -> AudioRun
    /// Whether a sound nobody can hear, made by a helper of this app, comes back.
    func probe() -> ProbeResult
    /// Whether some other program is sending sound out. Reading this asks for nothing.
    func othersPlaying() -> Bool
    /// The loudest the last probe's own tap received, 0 to 1.
    var probePeak: Float { get }
    /// The loudest in a short listen to the programs that are playing, through a tap of
    /// them alone, nothing kept. Nil: it could not be had.
    func otherLevel() -> Float?
}

extension AudioHardware {
    func othersPlaying() -> Bool { false }
    var probePeak: Float { 0 }
    func otherLevel() -> Float? { nil }
}

/// One channel brought to 16 kHz, the filter's state kept from block to block.
final class Resampler {
    static let rate = 16_000.0
    private var converter: AVAudioConverter?
    private var from = 0.0

    func convert(_ samples: [Float], from source: Double) -> [Float] {
        guard !samples.isEmpty, source > 0 else { return [] }
        if source == Self.rate { return samples }
        let input = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: source, channels: 1, interleaved: false)!
        let output = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: Self.rate, channels: 1, interleaved: false)!
        if converter == nil || from != source {
            converter = AVAudioConverter(from: input, to: output)
            from = source
        }
        guard let converter,
              let given = AVAudioPCMBuffer(pcmFormat: input, frameCapacity: AVAudioFrameCount(samples.count)),
              let made = AVAudioPCMBuffer(pcmFormat: output,
                                          frameCapacity: AVAudioFrameCount(Double(samples.count) * Self.rate / source) + 64)
        else { return [] }
        given.frameLength = AVAudioFrameCount(samples.count)
        samples.withUnsafeBufferPointer { given.floatChannelData![0].update(from: $0.baseAddress!, count: samples.count) }
        var handed = false
        var problem: NSError?
        converter.convert(to: made, error: &problem) { _, status in
            if handed { status.pointee = .noDataNow; return nil }
            handed = true
            status.pointee = .haveData
            return given
        }
        if problem != nil { return [] }
        return Array(UnsafeBufferPointer(start: made.floatChannelData![0], count: Int(made.frameLength)))
    }
}

/// The probe's tone taken out of the computer's sound while it may be sounding there: a
/// fourth-order high-pass at 60 Hz. The tone is 15 Hz and is left under a thousandth;
/// speech, from 85 Hz up, passes as it was. It runs all the time, so that switching to
/// what it gives makes no step in the sound.
final class ToneCut {
    static let corner = 60.0
    static let floor: Float = 0.001  // what is left of the tone, and anything as faint: nothing
    private var rate = 0.0
    private var sections: [(b0: Double, b1: Double, b2: Double, a1: Double, a2: Double)] = []
    private var state = [Double](repeating: 0, count: 4)

    /// What comes next is another capture's sound: nothing of the last one is carried into it.
    func reset() { state = [0, 0, 0, 0] }

    func filter(_ samples: [Float], rate new: Double) -> [Float] {
        guard new > 0 else { return samples }
        if new != rate {
            rate = new
            state = [0, 0, 0, 0]
            let w = 2 * Double.pi * Self.corner / rate
            sections = [0.54119610, 1.30656296].map { q in
                let alpha = sin(w) / (2 * q), a0 = 1 + alpha, b = (1 + cos(w)) / 2
                return (b / a0, -2 * b / a0, b / a0, -2 * cos(w) / a0, (1 - alpha) / a0)
            }
        }
        var out = samples
        for (n, c) in sections.enumerated() {
            var z1 = state[2 * n], z2 = state[2 * n + 1]
            for i in out.indices {
                let x = Double(out[i])
                let y = c.b0 * x + z1
                z1 = c.b1 * x - c.a1 * y + z2
                z2 = c.b2 * x - c.a2 * y
                out[i] = Float(y)
            }
            state[2 * n] = z1
            state[2 * n + 1] = z2
        }
        return out
    }
}

/// How strong the probe's tone is at its strongest, in pieces of a fifth of a second.
func toneStrength(_ samples: [Float], rate: Double) -> Double {
    let size = Int(rate / 5), step = max(1, size / 4)
    guard size > 100, samples.count >= size else { return 0 }
    return stride(from: 0, through: samples.count - size, by: step)
        .map { ProbeTone.strength(Array(samples[$0..<$0 + size]), rate: rate) }.max() ?? 0
}

/// The result of a call that may wait for the person: taken when it comes, or,
/// if nobody wants it any more, closed.
private final class Opening {
    private let lock = NSLock()
    private let came = DispatchSemaphore(value: 0)
    private var result: Result<AudioRun, Error>?
    private var abandoned = false

    init(_ call: @escaping () throws -> AudioRun) {
        DispatchQueue.global(qos: .userInitiated).async {
            let result = Result { try call() }
            self.lock.lock()
            let unwanted = self.abandoned
            if !unwanted { self.result = result }
            self.lock.unlock()
            if unwanted { if case .success(let run) = result { run.close() } }
            self.came.signal()
        }
    }

    func wait(_ seconds: Double) -> Result<AudioRun, Error>? {
        if came.wait(timeout: .now() + seconds) == .success { came.signal() }
        lock.lock(); defer { lock.unlock() }
        return result
    }

    func abandon() {
        lock.lock()
        abandoned = true
        let held = result
        result = nil
        lock.unlock()
        if case .success(let run)? = held { run.close() }
    }
}

/// Before a meeting begins: puts the questions macOS has not had answered, one after
/// the other, and waits for the answers, `limit` seconds at most for both. Nothing
/// is recorded. What is still unanswered then counts as not allowed, and the meeting
/// records what is. True: the computer's sound has been answered (or nothing to ask).
func awaitAnswers(microphone: ((@escaping () -> Void) -> Void)?, computer: AudioHardware?, limit: Double) -> Bool {
    let until = Date().addingTimeInterval(limit)
    if let microphone {
        let answered = DispatchSemaphore(value: 0)
        microphone { answered.signal() }
        _ = answered.wait(timeout: .now() + max(0, until.timeIntervalSinceNow))
    }
    guard let computer else { return true }
    if until.timeIntervalSinceNow <= 0 { return false }
    let opening = Opening { try computer.openBoth(microphone: false) { _ in } }
    let result = opening.wait(max(0, until.timeIntervalSinceNow))
    opening.abandon()  // closes it, now or when it comes
    switch result {
    case .success: return true
    case .failure(let error): return (error as? AudioFailure)?.refused ?? false
    case nil: return false
    }
}

/// One try, for the first-use guide: asks macOS if it has not been asked, then looks
/// whether the computer's sound arrives. Nil: it could not be told.
func computerSoundAllowed(_ hardware: AudioHardware) -> Bool? {
    do {
        let run = try hardware.openBoth(microphone: false) { _ in }
        defer { run.close() }
        switch hardware.probe() {
        case .heard: return true
        case .silent: return false
        case .unavailable: return nil
        }
    } catch let failure as AudioFailure {
        return failure.refused ? false : nil
    } catch {
        return nil
    }
}

/// Two switches of the internal builds that are run by hand, to see on a real Mac that a
/// capture receiving nothing is found. Never compiled into what anybody is given.
enum Bench {
#if INTERNAL_BENCH
    /// The first this many captures of a meeting give only zeros for the computer's sound.
    static var breakTaps: Int { UserDefaults.standard.integer(forKey: "DebanBenchBreakTap") }
    /// Nothing is built again for receiving nothing or for a permission just given.
    static var noRebuild: Bool { UserDefaults.standard.bool(forKey: "DebanBenchNoRebuild") }
#else
    static let breakTaps = 0, noRebuild = false
#endif
}

/// What a capture had told the service, for the one that takes its place in the same meeting.
struct SoundSaid {
    var computer: SoundWord?
    var microphoneMissing = false
}

final class TapCapture {
    struct Timing {
        var waiting = 1.0        // no answer from the system for this long: the person is being asked
        var slow = 10.0          // the same, when they have answered before: something else is asking
        var firstCheck = 2.0     // silence this long after opening: is it allowed?
        var again = 30.0         // and again while the silence lasts
        var stall = 2.0          // nothing at all arriving: build it again
        var firstData = 3.0      // none of the computer's samples, not even zeros, this long after opening: broken
        var deaf = 5.0           // a microphone that has given nothing but zeros this long since opening
        var tick = 0.1
        var settle = 0.3         // devices changed: build again once no further notice has come for this long,
        var settleMax = 2.0      // and after this long however many keep coming
        var grace = 5.0          // this early in a meeting a short break in the computer's sound is not said
        var retryMax = 30.0
        var free = 3             // built again for changed devices this often at once,
        var spacing = 1.0        // then only after this long, doubled each time up to retryMax,
        var restlessAfter = 6    // and after this many the computer's sound is said not to be had
        var calm = 60.0          // until none was needed for this long
        var gap = 1.5            // none of the computer's samples for this long: noted on the record
        var silent = 60.0        // others playing and nothing but zeros for this long: said, once
        var quieted = 5.0        // and nobody playing any more for this long: the warning is taken down
        var together = 3.0       // two changes this close are one (a device going and another coming)
        var enough = 0.6         // as much of the computer's sound as this share of the time: not lost
        var look = 1.0           // how often the other programs are looked at
        var tail = 0.5           // the probe's own tone may still arrive this long after it
        var giveUp = 3           // this many tries in a row without the computer's sound, and
        var stuckAfter = 5.0     // this long since the first: screen recording is offered, never taken
        var verifyZeros = 5.0    // nothing but zeros this long while others play: listen to them alone,
        var verifyAgain = 15.0   // and not again before this long has passed
        var rebuildLimit = 2     // built again for a capture that receives nothing, this often in a meeting,
        var rebuildSpacing = 10.0  // and not sooner than this after the last time
        var handover = 1.0       // the longest the old one is kept for the new one to deliver
    }

    static let system = UInt8(ascii: "S"), microphone = UInt8(ascii: "M")

    private let hardware: AudioHardware
    private let timing: Timing
    private let unanswered: () -> Bool    // whether macOS has yet to have its question answered
    private let answered: () -> Void
    private let heard: () -> Void         // the computer's sound is known to be had: the permission is given
    private var known = false
    private var micMissing = false        // what was last said about the microphone
    private var micSound = false          // it has given something other than zeros since this run opened
    private var micEverSound = false      // or at any time in this meeting
    private var began = Date()
    private let lock = NSLock()
    private let wake = DispatchSemaphore(value: 0)
    private let ended = DispatchSemaphore(value: 0)
    private var started = false
    private var stopped = false
    private var rebuild = false
    private var noticed: (first: Date, last: Date)?  // the change notices not yet acted on
    private var accepted = 0              // blocks of any other run are dropped
    private var tokens = 0
    private var mine: [Float] = [], theirs: [Float] = [], rate = 0.0
    private var arrived = Date()
    private var sound: Date?              // when the computer's channel last was not all zero
    private var arrivedFromComputer = false  // any sample of it since this run opened
    private var came = Date()             // when a sample of it last arrived at all
    private var gapped = false, gapSaid = Date.distantPast
    private var received = 0.0            // seconds of the computer's sound that have arrived
    private var spell = (began: Date.distantPast, had: 0.0), paired = false  // the changes being followed
    private var quietSince: Date?         // since when nobody else has been sending sound out
    private var real: Date?               // when it last was not all zero with the probe not sounding
    private var probing = false, probed: Date?
    private var silentSince: Date?        // when "computer-silent" was said
    private var playing: Date?, looked = Date.distantPast  // since when others have been sending sound out
    private var turns = 0                 // times built again for changed devices without a calm spell
    private var turned = Date.distantPast
    private var restless = false          // said, because the devices would not stop changing
    private let computerResampler = Resampler(), microphoneResampler = Resampler()
    private var told: SoundWord?
    // A capture that opens without an error may still receive nothing of the computer's
    // sound (2026-12-28). It is looked for two ways and built again, a few times at most.
    private let toneCut = ToneCut()
    private var takingOver: Int?          // the run that is accepted from its first block on
    private var mainPeak: Float = 0       // the loudest of the computer's channel while listening elsewhere
    private var listening = false         // to the programs that are playing, through a tap of their own
    private var toneMicrophone: [Float] = [], toneComputer: [Float] = []  // while the probe sounds
    private var rebuilt = 0               // times built again for receiving nothing, in this meeting
    private var rebuiltAt = Date.distantPast
    private var due: String?              // why it is to be built again
    private var owed = false              // what became of the last rebuild is still to be noted
    private var brokenBy: String?, brokenAt: Date?
    private var regranted = false, freshened = false
    private var lookedAt = Date.distantPast
    private var filtered = 0              // the run whose sound the tone filter holds
    private var saidOthers: Bool?         // what was last noted about other programs playing
    private var opened = 0                // captures of the computer's sound in this meeting (internal switches)
    private var zeroed: Set<Int> = []     // the runs that are made to receive nothing (internal switches)
    private var heardWhileListening = 0   // of the computer's samples, so that no silence is judged from none
    private var confirmed: Set<String> = []  // device layouts whose two streams the tone has been looked for in
    private var doubted = false           // a capture looked to have its two streams the wrong way round
    private var held = false              // and nothing of this one is passed on until its own check says otherwise
    private var confirmedSaid: Bool?      // what the service was last told about the computer's sound arriving
    private var unhadAt = Date.distantPast  // when it was last said not to be had: only what comes after counts
    private var unheardOthers = false     // nothing here while others play, and they cannot be listened to
    private let paused: () -> Bool
    private let gate: PauseGate
    private var note: (String) -> Void = { _ in }

    init(hardware: AudioHardware, timing: Timing = Timing(), unanswered: @escaping () -> Bool = { true },
         answered: @escaping () -> Void = {}, heard: @escaping () -> Void = {},
         paused: @escaping () -> Bool = { false }) {
        self.paused = paused
        gate = PauseGate(paused)
        self.heard = heard
        self.hardware = hardware
        self.timing = timing
        self.unanswered = unanswered
        self.answered = answered
    }

    /// Only the computer's sound, or less: recording the screen instead is never
    /// decided here. That is the person's press, and nothing else's.
    func start(microphone: Bool, said: SoundSaid = SoundSaid(), send: @escaping (UInt8, [Float]) -> Void,
               say: @escaping (SoundWord) -> Void, note: @escaping (String) -> Void = { _ in }) {
        self.note = note
        // What the service still shows of this meeting is this capture's to take down.
        told = said.computer
        if told == .computerSilent { silentSince = Date() }
        micMissing = said.microphoneMissing
        hardware.changed = { [weak self] in
            guard let self else { return }
            let now = Date()
            self.lock.lock()
            self.rebuild = true
            self.noticed = (self.noticed?.first ?? now, now)
            self.lock.unlock()
            self.wake.signal()
        }
        started = true
        came = Date()
        Thread.detachNewThread { [self] in
            supervise(microphone, send, say)
            ended.signal()
        }
    }

    /// Returns soon, also while a call is waiting for the person's answer.
    func stop() {
        lock.lock(); stopped = true; accepted = 0; lock.unlock()
        wake.signal()
        hardware.changed = nil
        if started { _ = ended.wait(timeout: .now() + 3) }
    }

    private var isStopped: Bool {
        lock.lock(); defer { lock.unlock() }
        return stopped
    }

    private func newToken() -> Int {
        lock.lock(); defer { lock.unlock() }
        tokens += 1
        return tokens
    }

    private func accept(_ token: Int) {
        lock.lock(); defer { lock.unlock() }
        if !stopped { accepted = token; arrived = Date() }
    }

    private func take(_ block: SoundBlock, _ token: Int) {
        // Looked at here, where it is read: what is from a pause is never kept to be sent.
        let length = block.rate > 0 ? Double(max(block.microphone.count, block.system.count)) / block.rate : 0
        let unsent = gate.holds(block.age, length)
        lock.lock(); defer { lock.unlock() }
        if token == takingOver && !stopped && (!block.microphone.isEmpty || !block.system.isEmpty) {
            accepted = token
            takingOver = nil
        }
        guard token == accepted else { return }
        var block = block
        if zeroed.contains(token) { block = SoundBlock(microphone: block.microphone,
                                                       system: [Float](repeating: 0, count: block.system.count),
                                                       rate: block.rate, age: block.age) }
        arrived = Date()
        rate = block.rate
        // Held back: which stream is which is in doubt, and the one could be the other.
        let holding = held && !block.system.isEmpty
        if !unsent { mine.append(contentsOf: holding ? [Float](repeating: 0, count: block.microphone.count) : block.microphone) }
        if !holding && block.microphone.contains(where: { $0 != 0 }) { micSound = true; micEverSound = true }
        // While the probe may be sounding in it, the computer's channel goes on without the tone:
        // what else is there is passed on and counts, the tone does neither.
        var system = block.system, audible = false
        if !system.isEmpty {
            if token != filtered { filtered = token; toneCut.reset() }
            let without = toneCut.filter(system, rate: block.rate)
            if probing || listening {
                mainPeak = max(mainPeak, system.reduce(0) { max($0, abs($1)) })
                heardWhileListening += system.count
            }
            if probing && toneComputer.count < 480_000 {
                toneComputer.append(contentsOf: system)
                toneMicrophone.append(contentsOf: block.microphone)
            }
            if probing || probed.map({ arrived.timeIntervalSince($0) < timing.tail }) ?? false {
                audible = without.contains { abs($0) >= ToneCut.floor }
                system = audible ? without : [Float](repeating: 0, count: system.count)
            } else {
                audible = system.contains { $0 != 0 }
            }
            if holding { audible = false; system = [Float](repeating: 0, count: system.count) }
        }
        if !unsent { theirs.append(contentsOf: system) }
        if !block.system.isEmpty {
            arrivedFromComputer = true
            if arrived.timeIntervalSince(came) > timing.gap { gapped = true }
            came = arrived
            if block.rate > 0 { received += Double(block.system.count) / block.rate }
        }
        if audible { sound = arrived; real = arrived }
    }

    /// Passes on what has arrived, and notes on the record what has not: by the samples,
    /// whatever is or is not being said on screen.
    private func drain(_ send: (UInt8, [Float]) -> Void, _ say: (SoundWord) -> Void) {
        lock.lock()
        let now = Date()
        // Said again while it goes on, and for every new one: one said during a pause is not kept.
        let missed = (gapped || now.timeIntervalSince(came) > timing.gap) && now.timeIntervalSince(gapSaid) >= timing.gap && !stopped
        if missed { gapSaid = now; gapped = false }
        lock.unlock()
        if missed { say(.computerGap) }
        lock.lock()
        let system = theirs, microphone = mine, source = rate
        theirs.removeAll(keepingCapacity: true)
        mine.removeAll(keepingCapacity: true)
        lock.unlock()
        let s = computerResampler.convert(system, from: source), m = microphoneResampler.convert(microphone, from: source)
        if !s.isEmpty { send(Self.system, s) }
        if !m.isEmpty { send(Self.microphone, m) }
    }

    /// Said of the computer's sound when it is not to be had: what was confirmed before no
    /// longer holds. "Cannot tell" is not among them: one answer that could not be had is no
    /// sign that anything broke.
    private static let unhad: Set<SoundWord> = [.computerWaiting, .computerDenied, .computerLost, .computerStuck,
                                                .computerStillSilent, .computerReconnecting]

    private func tell(_ word: SoundWord, _ say: (SoundWord) -> Void) {
        // Also when the word itself was said last time: it may have been confirmed since.
        if Self.unhad.contains(word) { confirm(false); unhadAt = Date() }
        if word == told { return }
        if word == .computerOK && told == nil { return }  // nothing was missing
        // Not while the devices keep changing; and the warning about silence only goes for
        // sound that is not the probe's own.
        if word == .computerOK && restless { return }
        // Not for what has not been shown to be received again.
        if word == .computerOK && brokenAt != nil { return }
        if word == .computerOK && told == .computerSilent {
            lock.lock(); let back = real.map { $0 > silentSince! } ?? false; lock.unlock()
            if !back { return }
        }
        told = word
        say(word)
    }

    private func tellMicrophone(missing: Bool, _ say: (SoundWord) -> Void) {
        if missing == micMissing { return }
        micMissing = missing
        say(missing ? .microphoneMissing : .microphoneOK)
    }

    private var microphoneHasSound: Bool {
        lock.lock(); defer { lock.unlock() }
        return micSound
    }

    private func computerHasSound() -> Bool {
        lock.lock(); defer { lock.unlock() }
        return sound.map { Date().timeIntervalSince($0) < timing.again } ?? false
    }

    /// The probe takes a second or more. It runs beside this thread, which goes on
    /// passing the sound on and saying what has come back, so that no notice claims
    /// there is none while there is. Nil: the meeting ended meanwhile.
    private func probeMeanwhile(_ send: (UInt8, [Float]) -> Void, _ say: (SoundWord) -> Void) -> ProbeResult? {
        let done = DispatchSemaphore(value: 0)
        var answer = ProbeResult.unavailable
        lock.lock(); probing = true; mainPeak = 0; heardWhileListening = 0; toneComputer = []; toneMicrophone = []; lock.unlock()
        defer { lock.lock(); probing = false; probed = Date(); lock.unlock() }
        DispatchQueue.global(qos: .userInitiated).async { [hardware] in
            answer = hardware.probe()
            done.signal()
        }
        while done.wait(timeout: .now() + timing.tick) != .success {
            if isStopped { return nil }
            drain(send, say)
            lookAtPlaying(helperMayBe: true)
            if microphoneHasSound { tellMicrophone(missing: false, say) }
            if computerHasSound() {
                computerHad()
                tell(.computerOK, say)
            }
        }
        // The end of the tone may still be on its way.
        let after = Date().addingTimeInterval(timing.tail)
        while Date() < after {
            if isStopped { return nil }
            Thread.sleep(forTimeInterval: timing.tick)
            drain(send, say)
            lookAtPlaying(helperMayBe: true)
        }
        return answer
    }

    // MARK: a capture that receives nothing

    private var realSound: Date? {
        lock.lock(); defer { lock.unlock() }
        return real
    }

    /// Told to the service when it changes: whether the computer's sound is known to be
    /// arriving. Until it is, what the microphone hears may be the other side coming out
    /// of the speakers, and is not put down as the person's.
    private func confirm(_ value: Bool) {
        if value == confirmedSaid { return }
        confirmedSaid = value
        note("confirmed=\(value ? 1 : 0)")
    }

    /// How loud something was, for a line of the log: left out while the meeting is paused,
    /// when nothing of the sound is to be written down.
    private func loudness(_ numbers: String) -> String { paused() ? "" : numbers }

    /// Shown to receive nothing of what is there: said, and built again if any rebuild is left.
    private func broken(_ by: String, _ say: (SoundWord) -> Void) {
        confirm(false)
        if owed { owed = false; note("after_rebuild=still") }
        brokenBy = by
        brokenAt = Date()
        if rebuilt >= timing.rebuildLimit {
            due = nil
            tell(.computerStillSilent, say)
        } else {
            due = by
            tell(.computerReconnecting, say)
        }
    }

    /// Shown to receive after all, by sound itself or by the test that had found it did not.
    private func mended(_ say: (SoundWord) -> Void) {
        if owed { owed = false; note("after_rebuild=ok") }
        brokenBy = nil
        brokenAt = nil
        due = nil
        if told == .computerReconnecting || told == .computerStillSilent { tell(.computerOK, say) }
    }

    /// Listens to the programs that are playing, and to them alone, while the sound goes on.
    /// Nil inside: it could not be had. Nil: the meeting ended meanwhile.
    private func listenToOthers(_ send: (UInt8, [Float]) -> Void, _ say: (SoundWord) -> Void) -> Float?? {
        let done = DispatchSemaphore(value: 0)
        var level: Float?
        lock.lock(); listening = true; mainPeak = 0; heardWhileListening = 0; lock.unlock()
        defer { lock.lock(); listening = false; lock.unlock() }
        DispatchQueue.global(qos: .userInitiated).async { [hardware] in
            level = hardware.otherLevel()
            done.signal()
        }
        while done.wait(timeout: .now() + timing.tick) != .success {
            if isStopped { return nil }
            drain(send, say)
            lookAtPlaying(helperMayBe: false)  // they may stop while being listened to
        }
        drain(send, say)
        return .some(level)
    }

    /// Whether the capture went on bringing samples while something else was listened to: a
    /// tenth of a second at the least. Called with the lock held.
    private func enoughArrived() -> Bool { Double(heardWhileListening) >= rate / 10 }

    /// Others have been playing and nothing has arrived here for a while: whether there is
    /// anything to receive. An output running is not yet sound.
    private func lookAtOthers(_ openedAt: Date, _ send: (UInt8, [Float]) -> Void, _ say: (SoundWord) -> Void) {
        let now = Date()
        guard let playing, now.timeIntervalSince(playing) >= timing.verifyZeros,
              now.timeIntervalSince(max(openedAt, realSound ?? openedAt)) >= timing.verifyZeros,
              now.timeIntervalSince(lookedAt) >= timing.verifyAgain, !paused() else { return }
        lookedAt = now
        guard let answer = listenToOthers(send, say) else { return }
        lock.lock(); let here = mainPeak, since = real.map { $0 >= now } ?? false, arrivedHere = enoughArrived(); lock.unlock()
        guard let level = answer else {
            note("check=others" + loudness(String(format: " other_peak=none main_peak=%.4f", here)))
            // Whether there is anything to receive cannot be told, and nothing arrives: not
            // confirmed until something does. The tone arriving does not show that others do.
            if here == 0 && !since && arrivedHere { unheardOthers = true; unhadAt = Date(); confirm(false) }
            return
        }
        unheardOthers = false  // listened to after all: what follows goes by what was heard
        let dead = level > ToneCut.floor && here == 0 && !since && arrivedHere
        note("check=others" + loudness(String(format: " other_peak=%.4f main_peak=%.4f", level, here))
             + String(format: " broken=%d rebuilds=%d", dead ? 1 : 0, rebuilt))
        if dead {
            say(.computerGap)  // it was there to be had, and is not on the record
            broken("others", say)
        }
    }

    /// A new one opened beside the old, and taken from its first block on: the microphone and
    /// the time line go on. Nil: the two cannot be had at once.
    private func buildBeside(_ microphone: Bool, _ send: (UInt8, [Float]) -> Void, _ say: (SoundWord) -> Void) -> AudioRun? {
        let token = newToken()
        lock.lock(); takingOver = token; lock.unlock()
        breakIfAsked(token)
        let opening = Opening { [self] in try hardware.openBoth(microphone: microphone) { [weak self] in self?.take($0, token) } }
        let until = Date().addingTimeInterval(timing.handover)
        var result = opening.wait(timing.tick)
        while result == nil && Date() < until && !isStopped {
            drain(send, say)
            result = opening.wait(timing.tick)
        }
        guard case .success(let next)? = result, !isStopped else {
            opening.abandon()
            lock.lock(); takingOver = nil; lock.unlock()
            return nil
        }
        awaitTakeOver(token, until, send, say)
        return next
    }

    private func awaitTakeOver(_ token: Int, _ until: Date, _ send: (UInt8, [Float]) -> Void, _ say: (SoundWord) -> Void) {
        lock.lock(); if accepted != token { takingOver = token }; lock.unlock()
        while !isStopped && Date() < until {
            lock.lock(); let waiting = takingOver == token; lock.unlock()
            if !waiting { break }
            Thread.sleep(forTimeInterval: timing.tick)
            drain(send, say)
        }
        drain(send, say)
        lock.lock()
        if takingOver == token && !stopped { accepted = token; arrived = Date(); takingOver = nil }
        lock.unlock()
    }

    /// The microphone by itself taking over, before the old capture is taken down.
    private func aloneTakingOver(_ wanted: Bool, _ send: (UInt8, [Float]) -> Void, _ say: (SoundWord) -> Void) -> Opening? {
        guard wanted else { return nil }
        let token = newToken()
        lock.lock(); takingOver = token; lock.unlock()
        let opening = Opening { [self] in try hardware.openMicrophone { [weak self] in self?.take($0, token) } }
        let until = Date().addingTimeInterval(timing.handover)
        while !isStopped && Date() < until {
            lock.lock(); let waiting = takingOver == token; lock.unlock()
            if !waiting { break }
            if case .failure? = opening.wait(0) { break }
            Thread.sleep(forTimeInterval: timing.tick)
            drain(send, say)
        }
        drain(send, say)
        return opening
    }

    /// Internal builds: whether this capture of the computer's sound is to receive nothing.
    private func breakIfAsked(_ token: Int) {
        lock.lock(); defer { lock.unlock() }
        if opened < Bench.breakTaps { zeroed.insert(token) }
        opened += 1
    }

    /// Nothing of a capture whose two streams may be the wrong way round is passed on,
    /// what it has delivered and is not yet sent included.
    private func hold() {
        confirm(false)
        lock.lock()
        held = true
        sound = nil
        real = nil
        theirs = [Float](repeating: 0, count: theirs.count)
        mine = [Float](repeating: 0, count: mine.count)
        lock.unlock()
    }

    private func computerHad() {
        if !known { known = true; heard() }
    }

    /// Devices changed. At once the first few times; then ever further apart.
    private func mayBuildAgain() -> Bool {
        let now = Date()
        // The second change of one plugging in or out: followed at once and not counted again.
        if turns > 0 && !paired && now.timeIntervalSince(turned) < timing.together {
            paired = true
            turned = now
            return true
        }
        if turns >= timing.free {
            let wait = min(timing.retryMax, timing.spacing * pow(2, Double(min(turns - timing.free, 16))))
            if now.timeIntervalSince(turned) < wait { return false }
        }
        if turns == 0 {
            lock.lock(); spell = (now, received); lock.unlock()
        }
        paired = false
        turns += 1
        turned = now
        return true
    }

    /// Whether the computer's sound has in fact been arriving while the devices kept changing.
    private func arriving() -> Bool {
        lock.lock(); defer { lock.unlock() }
        let so = Date().timeIntervalSince(spell.began)
        return so > 0 && (received - spell.had) / so >= timing.enough
    }

    /// Permission there, stream running, and still nothing while others play: it may not
    /// be getting recorded. Said once; nothing is opened again for it, and nothing marked.
    private func lookAtPlaying(helperMayBe: Bool) {
        let now = Date()
        if now.timeIntervalSince(looked) < timing.look { return }
        looked = now
        let others = hardware.othersPlaying()
        // While the probe may be sounding, only "nobody" can be believed.
        if others && helperMayBe { return }
        playing = others ? (playing ?? now) : nil
        quietSince = others ? nil : (quietSince ?? now)
        if !others { lookedAt = .distantPast }
        if others != saidOthers { saidOthers = others; note("others=\(others ? 1 : 0)") }
    }

    private func lookForSilence(_ say: (SoundWord) -> Void) {
        let now = Date()
        lock.lock(); let sounding = probed.map { now.timeIntervalSince($0) < timing.tail } ?? false; lock.unlock()
        lookAtPlaying(helperMayBe: sounding)
        // Built again for what they were playing, and they have stopped: nothing is left to
        // judge by. Said no longer; found again if they go on and it is still not received.
        if told == .computerReconnecting && brokenBy == "others" && due == nil,
           let quietSince, now.timeIntervalSince(quietSince) >= timing.quieted {
            brokenAt = nil
            brokenBy = nil
            tell(.computerOK, say)
        }
        // They have stopped: there is nothing left that might not be getting recorded.
        if told == .computerSilent, let quietSince, now.timeIntervalSince(quietSince) >= timing.quieted {
            told = .computerOK
            say(.computerOK)
        }
        guard silentSince == nil, told == nil || told == .computerOK, brokenAt == nil, let playing else { return }
        lock.lock(); let last = real ?? began; lock.unlock()
        if now.timeIntervalSince(playing) >= timing.silent && now.timeIntervalSince(last) >= timing.silent {
            silentSince = now
            tell(.computerSilent, say)
        }
    }

    /// The microphone by itself, on the way while the computer's sound cannot be taken.
    private func alone(_ wanted: Bool) -> Opening? {
        guard wanted else { return nil }
        let token = newToken()
        accept(token)
        return Opening { [self] in try hardware.openMicrophone { [weak self] in self?.take($0, token) } }
    }

    private func supervise(_ microphone: Bool, _ send: (UInt8, [Float]) -> Void, _ say: (SoundWord) -> Void) {
        began = Date()
        var misses = 0  // tries in a row that brought none of the computer's samples
        var voided = 0  // probes in a row thrown away because the devices changed under them
        var firstMiss = Date()
        func miss() { if misses == 0 { firstMiss = Date() }; misses += 1 }
        /// Not back after several tries over some seconds: no longer just reconnecting.
        func gone() -> SoundWord {
            misses >= timing.giveUp && Date().timeIntervalSince(firstMiss) >= timing.stuckAfter ? .computerStuck : .computerLost
        }
        /// So early that it may only be the devices settling: tried again before anything is said.
        func early() -> Bool { Date().timeIntervalSince(began) < timing.grace }
        var carried: Opening?  // the microphone on its own, while the capture is taken down and built again
        while !isStopped {
            lock.lock(); rebuild = false; noticed = nil; sound = nil; held = doubted; lock.unlock()
            due = nil  // whatever was to be built again is being built now
            confirm(false)  // a new capture has yet to be seen to receive
            let token = newToken()
            let fresh = unanswered()  // macOS has yet to have its question answered
            breakIfAsked(token)
            let bridging = carried != nil
            let opening = Opening { [self] in try hardware.openBoth(microphone: microphone) { [weak self] in self?.take($0, token) } }
            let asked = Date()
            var spare: Opening? = carried
            carried = nil
            lock.lock(); micSound = false; lock.unlock()
            var result = opening.wait(timing.tick)
            while result == nil {
                if isStopped { opening.abandon(); spare?.abandon(); return }
                let so = Date().timeIntervalSince(asked)
                if so >= timing.waiting && spare == nil { spare = alone(microphone) }  // the microphone does not wait
                if so >= (unanswered() ? timing.waiting : timing.slow) { tell(.computerWaiting, say) }
                drain(send, say)
                microphoneMeanwhile(spare, microphone, say)
                result = opening.wait(timing.tick)
            }
            drain(send, say)

            guard case .success(var run) = result! else {
                spare?.abandon()
                var refused = false
                if case .failure(let error) = result!, let failure = error as? AudioFailure { refused = failure.refused }
                miss()
                if refused { tell(.computerDenied, say) } else if !early() { tell(gone(), say) }
                rest(misses, microphone, send, say)
                continue
            }
            if isStopped { run.close(); spare?.abandon(); return }
            answered()
            if fresh && !freshened && !Bench.noRebuild {
                // Just allowed: what was opened while macOS asked is not used, all of it is built anew.
                freshened = true
                note("rebuild reason=granted")
                run.close()
                carried = spare
                continue
            }
            lock.lock(); arrivedFromComputer = false; micSound = false; lock.unlock()
            if bridging { awaitTakeOver(token, Date().addingTimeInterval(timing.handover), send, say) }
            spare?.abandon()
            accept(token)
            var openedAt = Date()
            var dead = false
            var layout: String { ["streams", "tapStream", "microphoneStreams", "terminals"].map { "\(run.facts[$0] ?? "")" }.joined() }
            var suspected = false    // the tone was found once in the microphone's channel
            var aloneUntil: Date?    // this capture is given up: the microphone on its own until then
            func describe(_ run: AudioRun) {
                let facts = run.facts
                if !facts.isEmpty { note("streams " + facts.keys.sorted().map { "\($0)=\(facts[$0]!)" }.joined(separator: " ")) }
            }
            describe(run)
            if microphone && !run.hasMicrophone { tellMicrophone(missing: true, say) }
            var check = Date().addingTimeInterval(timing.firstCheck)
            while !isStopped {
                _ = wake.wait(timeout: .now() + timing.tick)
                drain(send, say)
                lock.lock()
                // Several notices in a row are one change: looked at when they stop, or after a while.
                let settled = noticed.map { Date().timeIntervalSince($0.last) >= timing.settle
                    || Date().timeIntervalSince($0.first) >= timing.settleMax } ?? false
                let quiet = Date().timeIntervalSince(arrived), heard = sound, got = arrivedFromComputer
                lock.unlock()
                if turns > 0 && Date().timeIntervalSince(turned) >= timing.calm { turns = 0; restless = false }
                var again = false
                if settled {
                    if run.stillAsBuilt() {  // a report that changes nothing
                        lock.lock(); noticed = nil; rebuild = false; lock.unlock()
                    } else {
                        again = mayBuildAgain()
                        if again && turns >= timing.restlessAfter && !arriving() { tell(.computerStuck, say); restless = true }
                    }
                }
                // The probe listens through a device of its own, so it cannot speak for this one.
                if !got && (quiet >= timing.stall || Date().timeIntervalSince(openedAt) >= timing.firstData) {
                    dead = true
                    break
                }
                if again || quiet >= timing.stall { break }
                if microphoneHasSound {
                    tellMicrophone(missing: false, say)
                } else if microphone && run.hasMicrophone && !held && Date().timeIntervalSince(openedAt) >= timing.deaf {
                    tellMicrophone(missing: true, say)
                }
                if got { lookForSilence(say) }
                if got { lookAtOthers(openedAt, send, say) }
                if let brokenAt, let sound = realSound, sound > brokenAt { mended(say) }
                // Sound that has arrived, in a shape of the devices already checked with the tone.
                if playing == nil { unheardOthers = false }  // nobody plays: nothing of theirs can be missed
                if !held, brokenAt == nil, confirmed.contains(layout), let sound = realSound, sound >= openedAt, sound > unhadAt {
                    unheardOthers = false
                    confirm(true)
                }
                let now = Date()
                let arriving = heard.map { now.timeIntervalSince($0) < timing.again } ?? false
                if arriving {
                    computerHad()
                    voided = 0  // it is heard: what was thrown away before counts for nothing now
                    tell(.computerOK, say)
                }
                // The tone is looked for once in each shape the devices have, whether or not the
                // computer is making sound, to see that what the device says about its streams holds.
                if now >= check && got && (!arriving || !confirmed.contains(layout) || held), let answer = probeMeanwhile(send, say) {
                    lock.lock(); let rate = self.rate, there = toneMicrophone, here = toneComputer, peak = mainPeak
                    let arrivedHere = enoughArrived(); lock.unlock()
                    let inMicrophone = toneStrength(there, rate: rate), inComputer = toneStrength(here, rate: rate)
                    // Muted and below hearing, no microphone picks it up. In the microphone's channel,
                    // not in the computer's, and that one not all zero either: the two look the wrong way
                    // round. Which is which is the device's to say, so nothing is turned round: neither is
                    // passed on, and it is built again. (A channel of nothing but zeros is no microphone:
                    // then the capture receives nothing, and the desk shakes the microphone at this pitch.)
                    if answer == .heard && inMicrophone >= 0.005 && inMicrophone <= 0.015 && inComputer < 0.001 && peak > 0 {
                        hold()
                        lock.lock(); arrived = Date(); lock.unlock()
                        if !suspected { suspected = true; check = Date(); continue }
                        note("streams look swapped" + loudness(String(format: " microphone=%.4f computer=%.4f", inMicrophone, inComputer)))
                        say(.computerGap)
                        doubted = true
                        if owed { owed = false; note("after_rebuild=still") }
                        brokenBy = "swapped"
                        brokenAt = Date()
                        due = nil
                        if rebuilt < timing.rebuildLimit && !Bench.noRebuild {
                            rebuilt += 1
                            rebuiltAt = max(Date(), rebuiltAt.addingTimeInterval(timing.rebuildSpacing))
                            owed = true
                            lookedAt = .distantPast
                            aloneUntil = rebuiltAt
                            note("rebuild n=\(rebuilt) how=after reason=swapped")
                            tell(.computerReconnecting, say)
                        } else {
                            aloneUntil = .distantFuture
                            tell(.computerStillSilent, say)
                        }
                        break
                    }
                    suspected = false
                    if held {
                        if answer != .heard {  // it can no longer be told: the microphone on its own
                            aloneUntil = .distantFuture
                            tell(.computerStillSilent, say)
                            break
                        }
                        lock.lock(); held = false; lock.unlock()
                        doubted = false
                    }
                    confirmed.insert(layout)
                    if arriving {
                        check = Date().addingTimeInterval(timing.again)
                        lock.lock(); arrived = Date(); lock.unlock()
                        continue
                    }
                    let toneCame = peak > 0
                    // Sound that came meanwhile settles it, and so does the tone arriving here.
                    let result = computerHasSound() || toneCame ? .heard : answer
                    lock.lock(); let noticedMeanwhile = rebuild; lock.unlock()
                    let moved = noticedMeanwhile && !run.stillAsBuilt()
                    // Devices changed while it listened: a silence then says nothing about the
                    // permission, and the next run asks again. Not for ever, should listening
                    // itself ever set the change off.
                    if result != .heard && moved && voided < 3 { voided += 1; break }
                    voided = 0
                    var allowedNow = false
                    switch result {
                    case .heard:
                        computerHad()
                        // Refused until now: what was built then is not kept.
                        if told == .computerDenied && !regranted { regranted = true; allowedNow = true }
                        tell(.computerOK, say)
                    case .silent: tell(.computerDenied, say)
                    case .unavailable: tell(.computerUnsure, say)
                    }
                    // Heard through the probe's own tap and nothing of it here: this capture receives nothing.
                    // Not for a capture that has already received: on a Mac where the muted tone did
                    // not reach it, a quiet stretch would pass for a fault. Listening to the
                    // programs that play still finds one that stops receiving.
                    let proven = realSound.map { $0 >= openedAt } ?? false
                    let nothing = answer == .heard && !toneCame && !computerHasSound() && arrivedHere && !proven
                    note("check=tone probe=\(answer)" + loudness(String(format: " probe_peak=%.4f main_peak=%.4f", hardware.probePeak, peak))
                         + String(format: " broken=%d rebuilds=%d", nothing && !allowedNow ? 1 : 0, rebuilt))
                    if allowedNow {
                        due = "granted"
                    } else if nothing {
                        if !paused() { broken("tone", say) }
                    } else if toneCame && (brokenBy == "tone" || brokenBy == "swapped") {
                        mended(say)
                    }
                    // The tone arrived, and nothing has shown that other programs' sound does not.
                    if answer == .heard && toneCame && brokenBy != "others" && !unheardOthers { confirm(true) }
                    check = Date().addingTimeInterval(timing.again)
                    lock.lock(); arrived = Date(); lock.unlock()  // the probe's own time is not a stall
                }
                if let why = due, !Bench.noRebuild, !paused(), why == "granted" || Date().timeIntervalSince(rebuiltAt) >= timing.rebuildSpacing {
                    due = nil
                    if why != "granted" {
                        rebuilt += 1
                        rebuiltAt = Date()
                        owed = true
                        lookedAt = .distantPast  // the others are listened to again on the new one
                    }
                    // The first time beside the old one, so that nothing is left out; after that
                    // the old one first, should it be what keeps the new one from receiving.
                    if (why == "granted" || rebuilt == 1), let next = buildBeside(microphone, send, say) {
                        note("rebuild n=\(rebuilt) how=beside reason=\(why)")
                        run.close()
                        run = next
                        confirm(false)
                        describe(run)
                        openedAt = Date()
                        check = openedAt.addingTimeInterval(timing.firstCheck)
                        lock.lock(); sound = nil; arrivedFromComputer = false; arrived = Date(); came = Date(); lock.unlock()
                        continue
                    }
                    note("rebuild n=\(rebuilt) how=after reason=\(why)")
                    carried = aloneTakingOver(microphone, send, say)
                    break
                }
            }
            drain(send, say)
            run.close()
            confirm(false)
            if let aloneUntil {
                microphoneOnly(microphone, until: aloneUntil, send, say)
                continue
            }
            lock.lock(); let got = arrivedFromComputer; lock.unlock()
            if got || carried != nil { misses = 0; continue }
            if isStopped { return }
            miss()
            // Rebuilt again and again for changes, never with data: that is said as well.
            if dead || misses >= timing.giveUp {
                if !early() { tell(gone(), say) }
                rest(misses, microphone, send, say)
            }
        }
        carried?.abandon()
    }

    /// The microphone on its own: if it cannot be had either, that is said too, so
    /// that nobody is told it is still being recorded.
    private func microphoneMeanwhile(_ opening: Opening?, _ wanted: Bool, _ say: (SoundWord) -> Void) {
        if microphoneHasSound { tellMicrophone(missing: false, say); return }
        switch opening?.wait(0) {
        case .failure?: tellMicrophone(missing: true, say)
        case .success?:
            lock.lock(); let never = !micEverSound; lock.unlock()
            if wanted && never && Date().timeIntervalSince(began) >= timing.deaf { tellMicrophone(missing: true, say) }
        case nil: break
        }
    }

    /// The microphone by itself, which cannot be taken for anything else, until then or
    /// until the devices change.
    private func microphoneOnly(_ wanted: Bool, until: Date, _ send: (UInt8, [Float]) -> Void, _ say: (SoundWord) -> Void) {
        if Date() >= until { return }
        lock.lock(); micSound = false; rebuild = false; noticed = nil; lock.unlock()
        let meanwhile = alone(wanted)
        while !isStopped && Date() < until {
            if wake.wait(timeout: .now() + timing.tick) == .success {
                lock.lock(); let changed = rebuild; lock.unlock()
                if changed && mayBuildAgain() { break }
            }
            drain(send, say)
            microphoneMeanwhile(meanwhile, wanted, say)
        }
        drain(send, say)
        meanwhile?.abandon()
    }

    /// Waits before the next try, the microphone recorded meanwhile.
    private func rest(_ tries: Int, _ microphone: Bool, _ send: (UInt8, [Float]) -> Void, _ say: (SoundWord) -> Void) {
        lock.lock(); micSound = false; lock.unlock()
        let meanwhile = alone(microphone)
        let until = Date().addingTimeInterval(min(timing.retryMax, pow(2, Double(tries - 1))))
        while !isStopped && Date() < until {
            // A change may be the device coming back: tried at once, unless they keep coming.
            if wake.wait(timeout: .now() + timing.tick) == .success && (isStopped || mayBuildAgain()) { break }
            drain(send, say)
            microphoneMeanwhile(meanwhile, microphone, say)
        }
        drain(send, say)
        microphoneMeanwhile(meanwhile, microphone, say)
        meanwhile?.abandon()
    }
}
