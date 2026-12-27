import AVFoundation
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

/// When the counts do not say: the one stream that holds the probe's tone.
func streamWithTone(_ strengths: [Double]) -> Int? {
    let found = strengths.indices.filter { i in
        strengths[i] > 0.002 && strengths.indices.allSatisfy { $0 == i || strengths[i] > 4 * strengths[$0] }
    }
    return found.count == 1 ? found[0] : nil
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
}

extension AudioHardware {
    func othersPlaying() -> Bool { false }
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

    init(hardware: AudioHardware, timing: Timing = Timing(), unanswered: @escaping () -> Bool = { true },
         answered: @escaping () -> Void = {}, heard: @escaping () -> Void = {}) {
        self.heard = heard
        self.hardware = hardware
        self.timing = timing
        self.unanswered = unanswered
        self.answered = answered
    }

    /// Only the computer's sound, or less: recording the screen instead is never
    /// decided here. That is the person's press, and nothing else's.
    func start(microphone: Bool, send: @escaping (UInt8, [Float]) -> Void, say: @escaping (SoundWord) -> Void) {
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
        lock.lock(); defer { lock.unlock() }
        guard token == accepted else { return }
        arrived = Date()
        rate = block.rate
        mine.append(contentsOf: block.microphone)
        theirs.append(contentsOf: block.system)
        if block.microphone.contains(where: { $0 != 0 }) { micSound = true; micEverSound = true }
        if !block.system.isEmpty {
            arrivedFromComputer = true
            if arrived.timeIntervalSince(came) > timing.gap { gapped = true }
            came = arrived
            if block.rate > 0 { received += Double(block.system.count) / block.rate }
        }
        if block.system.contains(where: { $0 != 0 }) {
            sound = arrived
            if !probing && probed.map({ arrived.timeIntervalSince($0) >= timing.tail }) ?? true { real = arrived }
        }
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

    private func tell(_ word: SoundWord, _ say: (SoundWord) -> Void) {
        if word == told { return }
        if word == .computerOK && told == nil { return }  // nothing was missing
        // Not while the devices keep changing; and the warning about silence only goes for
        // sound that is not the probe's own.
        if word == .computerOK && restless { return }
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
        lock.lock(); probing = true; lock.unlock()
        defer { lock.lock(); probing = false; probed = Date(); lock.unlock() }
        DispatchQueue.global(qos: .userInitiated).async { [hardware] in
            answer = hardware.probe()
            done.signal()
        }
        while done.wait(timeout: .now() + timing.tick) != .success {
            if isStopped { return nil }
            drain(send, say)
            if microphoneHasSound { tellMicrophone(missing: false, say) }
            if computerHasSound() {
                computerHad()
                tell(.computerOK, say)
            }
        }
        return answer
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
    private func lookForSilence(_ say: (SoundWord) -> Void) {
        let now = Date()
        if now.timeIntervalSince(looked) >= timing.look {
            looked = now
            let others = hardware.othersPlaying()
            playing = others ? (playing ?? now) : nil
            quietSince = others ? nil : (quietSince ?? now)
        }
        // They have stopped: there is nothing left that might not be getting recorded.
        if told == .computerSilent, let quietSince, now.timeIntervalSince(quietSince) >= timing.quieted {
            told = .computerOK
            say(.computerOK)
        }
        guard silentSince == nil, told == nil || told == .computerOK, let playing else { return }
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
        while !isStopped {
            lock.lock(); rebuild = false; noticed = nil; sound = nil; lock.unlock()
            let token = newToken()
            let opening = Opening { [self] in try hardware.openBoth(microphone: microphone) { [weak self] in self?.take($0, token) } }
            let asked = Date()
            var spare: Opening?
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
            spare?.abandon()

            guard case .success(let run) = result! else {
                var refused = false
                if case .failure(let error) = result!, let failure = error as? AudioFailure { refused = failure.refused }
                miss()
                if refused { tell(.computerDenied, say) } else if !early() { tell(gone(), say) }
                rest(misses, microphone, send, say)
                continue
            }
            if isStopped { run.close(); return }
            answered()
            lock.lock(); arrivedFromComputer = false; micSound = false; lock.unlock()
            accept(token)
            let openedAt = Date()
            var dead = false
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
                } else if microphone && run.hasMicrophone && Date().timeIntervalSince(openedAt) >= timing.deaf {
                    tellMicrophone(missing: true, say)
                }
                if got { lookForSilence(say) }
                let now = Date()
                if let heard, now.timeIntervalSince(heard) < timing.again {
                    computerHad()
                    voided = 0  // it is heard: what was thrown away before counts for nothing now
                    tell(.computerOK, say)
                } else if now >= check && got, let answer = probeMeanwhile(send, say) {
                    let result = computerHasSound() ? .heard : answer  // sound that came meanwhile settles it
                    lock.lock(); let noticedMeanwhile = rebuild; lock.unlock()
                    let moved = noticedMeanwhile && !run.stillAsBuilt()
                    // Devices changed while it listened: a silence then says nothing about the
                    // permission, and the next run asks again. Not for ever, should listening
                    // itself ever set the change off.
                    if result != .heard && moved && voided < 3 { voided += 1; break }
                    voided = 0
                    switch result {
                    case .heard:
                        computerHad()
                        tell(.computerOK, say)
                    case .silent: tell(.computerDenied, say)
                    case .unavailable: tell(.computerUnsure, say)
                    }
                    check = Date().addingTimeInterval(timing.again)
                    lock.lock(); arrived = Date(); lock.unlock()  // the probe's own time is not a stall
                }
            }
            drain(send, say)
            run.close()
            lock.lock(); let got = arrivedFromComputer; lock.unlock()
            if got { misses = 0; continue }
            if isStopped { return }
            miss()
            // Rebuilt again and again for changes, never with data: that is said as well.
            if dead || misses >= timing.giveUp {
                if !early() { tell(gone(), say) }
                rest(misses, microphone, send, say)
            }
        }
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
