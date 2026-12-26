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
    case computerOK = "computer-ok"
    case microphoneMissing = "mic-missing"
    case microphoneOK = "mic-ok"               // it is back
    case screenInstead = "screen-instead"      // this way broke: recorded through screen recording
    case screenChosen = "screen-chosen"        // the person asked for screen recording
}

enum ProbeResult { case heard, silent, unavailable }

/// Screen recording may stand in for a broken start only where nothing, now or in an
/// earlier meeting, has put the system audio permission in doubt: a refusal is not
/// gone round.
func screenMayStandIn(granted: Bool, heard: Bool?, doubted: Bool) -> Bool {
    granted && heard != false && !doubted
}

/// What a word leaves to be remembered about that doubt. Nil: nothing changes.
func doubtLeft(by word: SoundWord) -> Bool? {
    switch word {
    case .computerWaiting, .computerDenied, .computerUnsure: return true
    case .computerOK: return false
    default: return nil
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
    func close()
}

extension AudioRun {
    var facts: [String: Any] { [:] }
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
        var retryMax = 30.0
        var switchWithin = 10.0  // only this early may a broken start go to screen recording
    }

    static let system = UInt8(ascii: "S"), microphone = UInt8(ascii: "M")

    private let hardware: AudioHardware
    private let timing: Timing
    private let screenAllowed: () -> Bool
    private let unanswered: () -> Bool    // whether macOS has yet to have its question answered
    private let answered: () -> Void
    private let heard: () -> Void         // the computer's sound is known to be had: the permission is given
    private var known = false
    private var doubted = false           // this capture has had reason to doubt that permission
    private var micMissing: Bool          // what was last said about the microphone
    private var micSound = false          // it has given something other than zeros since this run opened
    private let lock = NSLock()
    private let wake = DispatchSemaphore(value: 0)
    private let ended = DispatchSemaphore(value: 0)
    private var started = false
    private var stopped = false
    private var rebuild = false
    private var accepted = 0              // blocks of any other run are dropped
    private var tokens = 0
    private var mine: [Float] = [], theirs: [Float] = [], rate = 0.0
    private var arrived = Date()
    private var sound: Date?              // when the computer's channel last was not all zero
    private var arrivedFromComputer = false  // any sample of it since this run opened
    private let computerResampler = Resampler(), microphoneResampler = Resampler()
    private var told: SoundWord?

    init(hardware: AudioHardware, screenAllowed: @escaping () -> Bool, timing: Timing = Timing(),
         unanswered: @escaping () -> Bool = { true }, answered: @escaping () -> Void = {},
         heard: @escaping () -> Void = {}, microphoneWasMissing: Bool = false) {
        self.heard = heard
        micMissing = microphoneWasMissing
        self.hardware = hardware
        self.screenAllowed = screenAllowed
        self.timing = timing
        self.unanswered = unanswered
        self.answered = answered
    }

    func start(microphone: Bool, send: @escaping (UInt8, [Float]) -> Void, say: @escaping (SoundWord) -> Void,
               screenInstead: @escaping () -> Void) {
        hardware.changed = { [weak self] in
            guard let self else { return }
            self.lock.lock(); self.rebuild = true; self.lock.unlock()
            self.wake.signal()
        }
        started = true
        Thread.detachNewThread { [self] in
            supervise(microphone, send, say, screenInstead)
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
        if block.microphone.contains(where: { $0 != 0 }) { micSound = true }
        if !block.system.isEmpty { arrivedFromComputer = true }
        if block.system.contains(where: { $0 != 0 }) { sound = arrived }
    }

    private func drain(_ send: (UInt8, [Float]) -> Void) {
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
        if doubtLeft(by: word) == true { doubted = true }
        if word == told { return }
        if word == .computerOK && told == nil { return }  // nothing was missing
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

    private func computerHad() {
        if !known { known = true; heard() }
    }

    /// The microphone by itself, on the way while the computer's sound cannot be taken.
    private func alone(_ wanted: Bool) -> Opening? {
        guard wanted else { return nil }
        let token = newToken()
        accept(token)
        return Opening { [self] in try hardware.openMicrophone { [weak self] in self?.take($0, token) } }
    }

    private func supervise(_ microphone: Bool, _ send: (UInt8, [Float]) -> Void, _ say: (SoundWord) -> Void,
                           _ screenInstead: () -> Void) {
        let began = Date()
        var failures = 0
        var empties = 0  // runs in a row that brought none of the computer's samples
        while !isStopped {
            lock.lock(); rebuild = false; sound = nil; lock.unlock()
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
                drain(send)
                microphoneMeanwhile(spare, say)
                result = opening.wait(timing.tick)
            }
            drain(send)
            spare?.abandon()

            guard case .success(let run) = result! else {
                var refused = false
                if case .failure(let error) = result!, let failure = error as? AudioFailure { refused = failure.refused }
                // Not for a refusal: recording the screen instead would go round the person's answer.
                if !refused && !doubted && screenAllowed() && Date().timeIntervalSince(began) < timing.switchWithin {
                    say(.screenInstead)
                    screenInstead()
                    return
                }
                tell(refused ? .computerDenied : .computerLost, say)
                failures += 1
                rest(failures, microphone, send, say)
                continue
            }
            if isStopped { run.close(); return }
            answered()
            failures = 0
            lock.lock(); arrivedFromComputer = false; micSound = false; lock.unlock()
            accept(token)
            let openedAt = Date()
            var dead = false
            if microphone && !run.hasMicrophone { tellMicrophone(missing: true, say) }
            var check = Date().addingTimeInterval(timing.firstCheck)
            while !isStopped {
                _ = wake.wait(timeout: .now() + timing.tick)
                drain(send)
                lock.lock()
                let again = rebuild, quiet = Date().timeIntervalSince(arrived), heard = sound, got = arrivedFromComputer
                lock.unlock()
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
                let now = Date()
                if let heard, now.timeIntervalSince(heard) < timing.again {
                    computerHad()
                    tell(.computerOK, say)
                } else if now >= check && got {
                    switch hardware.probe() {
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
            drain(send)
            run.close()
            lock.lock(); let got = arrivedFromComputer; lock.unlock()
            if got { empties = 0; continue }
            if isStopped { return }
            empties += 1
            // Rebuilt again and again for changes, never with data: that is said as well.
            if dead || empties >= 3 {
                tell(.computerLost, say)
                rest(empties, microphone, send, say)
            }
        }
    }

    /// The microphone on its own: if it cannot be had either, that is said too, so
    /// that nobody is told it is still being recorded.
    private func microphoneMeanwhile(_ opening: Opening?, _ say: (SoundWord) -> Void) {
        if microphoneHasSound { tellMicrophone(missing: false, say) }
        if case .failure? = opening?.wait(0) { tellMicrophone(missing: true, say) }
    }

    /// Waits before the next try, the microphone recorded meanwhile.
    private func rest(_ tries: Int, _ microphone: Bool, _ send: (UInt8, [Float]) -> Void, _ say: (SoundWord) -> Void) {
        lock.lock(); micSound = false; lock.unlock()
        let meanwhile = alone(microphone)
        let until = Date().addingTimeInterval(min(timing.retryMax, pow(2, Double(tries - 1))))
        while !isStopped && Date() < until {
            if wake.wait(timeout: .now() + timing.tick) == .success { break }
            drain(send)
            microphoneMeanwhile(meanwhile, say)
        }
        drain(send)
        microphoneMeanwhile(meanwhile, say)
        meanwhile?.abandon()
    }
}
