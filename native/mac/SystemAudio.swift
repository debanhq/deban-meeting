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
    case screenInstead = "screen-instead"      // this way broke: recorded through screen recording
    case screenChosen = "screen-chosen"        // the person asked for screen recording
}

enum ProbeResult { case heard, silent, unavailable }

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
    func close()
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
    private let computerResampler = Resampler(), microphoneResampler = Resampler()
    private var told: SoundWord?

    init(hardware: AudioHardware, screenAllowed: @escaping () -> Bool, timing: Timing = Timing(),
         unanswered: @escaping () -> Bool = { true }, answered: @escaping () -> Void = {}) {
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
        if word == told { return }
        if word == .computerOK && told == nil { return }  // nothing was missing
        told = word
        say(word)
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
        while !isStopped {
            lock.lock(); rebuild = false; sound = nil; lock.unlock()
            let token = newToken()
            let opening = Opening { [self] in try hardware.openBoth(microphone: microphone) { [weak self] in self?.take($0, token) } }
            let asked = Date()
            var spare: Opening?
            var result = opening.wait(timing.tick)
            while result == nil {
                if isStopped { opening.abandon(); spare?.abandon(); return }
                let so = Date().timeIntervalSince(asked)
                if so >= timing.waiting && spare == nil { spare = alone(microphone) }  // the microphone does not wait
                if so >= (unanswered() ? timing.waiting : timing.slow) { tell(.computerWaiting, say) }
                drain(send)
                result = opening.wait(timing.tick)
            }
            drain(send)
            spare?.abandon()

            guard case .success(let run) = result! else {
                var refused = false
                if case .failure(let error) = result!, let failure = error as? AudioFailure { refused = failure.refused }
                // Not for a refusal: recording the screen instead would go round the person's answer.
                if !refused && told != .computerWaiting && screenAllowed() && Date().timeIntervalSince(began) < timing.switchWithin {
                    say(.screenInstead)
                    screenInstead()
                    return
                }
                tell(refused ? .computerDenied : .computerLost, say)
                failures += 1
                let meanwhile = alone(microphone)
                let until = Date().addingTimeInterval(min(timing.retryMax, pow(2, Double(failures - 1))))
                while !isStopped && Date() < until {
                    if wake.wait(timeout: .now() + timing.tick) == .success { break }
                    drain(send)
                }
                drain(send)
                meanwhile?.abandon()
                continue
            }
            if isStopped { run.close(); return }
            answered()
            failures = 0
            accept(token)
            if microphone && !run.hasMicrophone { say(.microphoneMissing) }
            var check = Date().addingTimeInterval(timing.firstCheck)
            while !isStopped {
                _ = wake.wait(timeout: .now() + timing.tick)
                drain(send)
                lock.lock()
                let again = rebuild, quiet = Date().timeIntervalSince(arrived), heard = sound
                lock.unlock()
                if again || quiet >= timing.stall { break }
                let now = Date()
                if let heard, now.timeIntervalSince(heard) < timing.again {
                    tell(.computerOK, say)
                } else if now >= check {
                    switch hardware.probe() {
                    case .heard: tell(.computerOK, say)
                    case .silent: tell(.computerDenied, say)
                    case .unavailable: tell(.computerUnsure, say)
                    }
                    check = Date().addingTimeInterval(timing.again)
                    lock.lock(); arrived = Date(); lock.unlock()  // the probe's own time is not a stall
                }
            }
            drain(send)
            run.close()
        }
    }
}
