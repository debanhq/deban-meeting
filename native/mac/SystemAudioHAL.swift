import AppKit
import AVFoundation
import CoreAudio
import Foundation

/// Core Audio listeners that can be taken away again. A block listener removed from Swift
/// reports success and stays, so a run being torn down heard its own device go and asked
/// to be built again, and the next one likewise. These are plain function pointers, and
/// what they call is looked up by number: nothing is called once removed.
final class Listeners {
    private static let lock = NSLock()
    private static var calls: [Int: () -> Void] = [:]
    private static var last = 0
    private static let queue = DispatchQueue(label: "ai.deban.audio-listeners")
    private static let heard: AudioObjectPropertyListenerProc = { _, _, _, client in
        let number = Int(bitPattern: client)
        Listeners.queue.async {
            Listeners.lock.lock(); let call = Listeners.calls[number]; Listeners.lock.unlock()
            call?()
        }
        return noErr
    }
    private var held: [(AudioObjectID, AudioObjectPropertyAddress, Int)] = []

    func add(_ object: AudioObjectID, _ selector: AudioObjectPropertySelector, _ call: @escaping () -> Void) {
        var address = AudioObjectPropertyAddress(mSelector: selector, mScope: kAudioObjectPropertyScopeGlobal,
                                                 mElement: kAudioObjectPropertyElementMain)
        Self.lock.lock()
        Self.last += 1
        let number = Self.last
        Self.calls[number] = call
        Self.lock.unlock()
        if AudioObjectAddPropertyListener(object, &address, Self.heard, UnsafeMutableRawPointer(bitPattern: number)) == noErr {
            held.append((object, address, number))
        }
    }

    func removeAll() {
        for (object, address, number) in held {
            var address = address
            AudioObjectRemovePropertyListener(object, &address, Self.heard, UnsafeMutableRawPointer(bitPattern: number))
            Self.lock.lock(); Self.calls[number] = nil; Self.lock.unlock()
        }
        held = []
    }

    deinit { removeAll() }
}

/// The Core Audio side of SystemAudio.swift: a tap of everything the computer
/// plays except this app, joined with the microphone in a device only this
/// process can see. No default device and no system setting is changed.
final class SystemAudioHardware: AudioHardware {
    var changed: (() -> Void)?
    private let watches = Listeners()
    private var woke: NSObjectProtocol?
    private var wakes = 0  // a run built before the Mac last woke is never taken as unchanged

    init() {
        for selector in [kAudioHardwarePropertyDefaultOutputDevice, kAudioHardwarePropertyDefaultInputDevice] {
            watches.add(AudioObjectID(kAudioObjectSystemObject), selector) { [weak self] in self?.changed?() }
        }
        woke = NSWorkspace.shared.notificationCenter.addObserver(forName: NSWorkspace.didWakeNotification, object: nil,
                                                                 queue: nil) { [weak self] _ in
            self?.wakes += 1
            self?.changed?()
        }
    }

    deinit {
        if let woke { NSWorkspace.shared.notificationCenter.removeObserver(woke) }
    }

    // MARK: reading the system, none of which asks for anything

    static func address(_ selector: AudioObjectPropertySelector,
                        _ scope: AudioObjectPropertyScope = kAudioObjectPropertyScopeGlobal) -> AudioObjectPropertyAddress {
        AudioObjectPropertyAddress(mSelector: selector, mScope: scope, mElement: kAudioObjectPropertyElementMain)
    }

    static func read<T>(_ object: AudioObjectID, _ selector: AudioObjectPropertySelector, _ value: inout T,
                        _ scope: AudioObjectPropertyScope = kAudioObjectPropertyScopeGlobal) -> OSStatus {
        var address = address(selector, scope)
        var size = UInt32(MemoryLayout<T>.size)
        return withUnsafeMutablePointer(to: &value) { AudioObjectGetPropertyData(object, &address, 0, nil, &size, $0) }
    }

    static func processObject(_ pid: pid_t) -> AudioObjectID {
        var pid = pid
        var object = AudioObjectID(kAudioObjectUnknown)
        var size = UInt32(MemoryLayout<AudioObjectID>.size)
        var address = address(kAudioHardwarePropertyTranslatePIDToProcessObject)
        _ = AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &address,
                                       UInt32(MemoryLayout<pid_t>.size), &pid, &size, &object)
        return object
    }

    struct Device {
        let id: AudioObjectID
        let uid: String
        let inputStreams: Int
    }

    static func device(_ selector: AudioObjectPropertySelector) -> Device? {
        var id = AudioObjectID(kAudioObjectUnknown)
        guard read(AudioObjectID(kAudioObjectSystemObject), selector, &id) == noErr, id != kAudioObjectUnknown else { return nil }
        var uid: Unmanaged<CFString>?
        guard read(id, kAudioDevicePropertyDeviceUID, &uid) == noErr, let name = uid?.takeRetainedValue() else { return nil }
        var address = address(kAudioDevicePropertyStreams, kAudioObjectPropertyScopeInput)
        var size: UInt32 = 0
        _ = AudioObjectGetPropertyDataSize(id, &address, 0, nil, &size)
        return Device(id: id, uid: name as String, inputStreams: Int(size) / MemoryLayout<AudioStreamID>.size)
    }

    // MARK: runs

    func openBoth(microphone: Bool, deliver: @escaping (SoundBlock) -> Void) throws -> AudioRun {
        let own = Self.processObject(getpid())
        let others = own == kAudioObjectUnknown ? [] : [own]
        let input = microphone ? Self.device(kAudioHardwarePropertyDefaultInputDevice).flatMap { $0.inputStreams > 0 ? $0 : nil } : nil
        let streams = input.map { Self.channels($0.id) } ?? []
        let tap = tapChannels(besides: streams) == 2 ? CATapDescription(stereoGlobalTapButExcludeProcesses: others)
            : CATapDescription(monoGlobalTapButExcludeProcesses: others)
        let run = try Run(tap: tap, input: input, microphone: streams, deliver: deliver,
                          wakes: { [weak self] in self?.wakes ?? -1 }) { [weak self] in self?.changed?() }
        if !run.ordered {
            // The device does not say which stream is which: listen for the probe's tone.
            run.listen()
            let result = probe()
            guard let found = streamWithTone(run.strengths()) else {
                debanLog("Deban system audio: the streams cannot be told apart \(run.facts)")
                run.close()
                throw AudioFailure(call: "stream order", status: 0, refused: result == .silent)
            }
            run.use(found, by: "tone")
        }
        debanLog("Deban system audio: opened \(run.facts)")
        return run
    }

    func openMicrophone(deliver: @escaping (SoundBlock) -> Void) throws -> AudioRun {
        guard let input = Self.device(kAudioHardwarePropertyDefaultInputDevice), input.inputStreams > 0 else {
            throw AudioFailure(call: "default input", status: 0, refused: false)
        }
        return try Run(tap: nil, input: input, microphone: [], deliver: deliver,
                       wakes: { [weak self] in self?.wakes ?? -1 }) { [weak self] in self?.changed?() }
    }

    /// Any program but this one and its probe's helper with an output running. None of
    /// this asks for anything. An output running may still be playing silence.
    func othersPlaying() -> Bool { !playing().isEmpty }

    private func playing() -> [AudioObjectID] {
        let system = AudioObjectID(kAudioObjectSystemObject)
        var address = Self.address(kAudioHardwarePropertyProcessObjectList)
        var size: UInt32 = 0
        guard AudioObjectGetPropertyDataSize(system, &address, 0, nil, &size) == noErr, size > 0 else { return [] }
        var objects = [AudioObjectID](repeating: 0, count: Int(size) / MemoryLayout<AudioObjectID>.size)
        guard AudioObjectGetPropertyData(system, &address, 0, nil, &size, &objects) == noErr else { return [] }
        let own = getpid(), helpers = ProbeTone.helpers
        return objects.filter { object in
            var pid = pid_t(0)
            var running: UInt32 = 0
            return Self.read(object, kAudioProcessPropertyPID, &pid) == noErr && pid != own && !helpers.contains(pid)
                && Self.read(object, kAudioProcessPropertyIsRunningOutput, &running) == noErr && running != 0
        }
    }

    /// A second tap, of the programs that are playing and of nothing else, not muting
    /// them: how loud they are, against the tap of the whole computer. Only the loudest
    /// value is kept, and the tap goes at once.
    func otherLevel() -> Float? {
        let objects = playing()
        guard !objects.isEmpty else { return nil }
        let lock = NSLock()
        var loudest: Float = 0, got = false
        guard let run = try? Run(tap: CATapDescription(monoMixdownOfProcesses: objects), input: nil, microphone: [], deliver: { block in
            lock.lock(); defer { lock.unlock() }
            for sample in block.system { loudest = max(loudest, abs(sample)) }
            if !block.system.isEmpty { got = true }
        }, wakes: { 0 }, changed: nil) else { return nil }
        Thread.sleep(forTimeInterval: 0.6)
        run.close()
        lock.lock(); defer { lock.unlock() }
        return got ? loudest : nil
    }

    /// The way the trial showed to tell "not allowed" from "nothing is playing": a
    /// helper makes a sound and a second tap, of that helper alone and muting it,
    /// listens for it. The sound is 15 Hz, quiet and faded in and out, so that it
    /// cannot be heard even where the muting does not take. Nothing is played
    /// unless the muting tap stands.
    func probe() -> ProbeResult { probe(frequency: ProbeTone.frequency) }

    /// What is started as the helper: this app again. A check puts a stand-in here.
    static var helperProgram: () -> URL? = { Bundle.main.executableURL }
    private static let helperTurn = DispatchSemaphore(value: 1)  // one helper at a time, whoever asks
    static var helperLimit = 8.0                                 // and none lives longer than this
    private(set) var probePeak: Float = 0

    /// Gone before this returns: asked to end, and if that does not do it, made to.
    private static func end(_ helper: Process) {
        if helper.isRunning { helper.terminate() }
        let until = Date().addingTimeInterval(1)
        while helper.isRunning && Date() < until { Thread.sleep(forTimeInterval: 0.01) }
        if helper.isRunning { kill(helper.processIdentifier, SIGKILL) }
        helper.waitUntilExit()
    }

    /// The product listens at 15 Hz only. The first real test also tries the pitch of
    /// the trial, muted as ever, once the permission is known to be there.
    func probe(frequency: Double) -> ProbeResult {
        // A helper only plays and never starts another, however it came to be here.
        guard !ProbeTone.isHelper(arguments: CommandLine.arguments, environment: ProcessInfo.processInfo.environment),
              let program = Self.helperProgram() else { return .unavailable }
        guard Self.helperTurn.wait(timeout: .now() + Self.helperLimit + 2) == .success else { return .unavailable }
        defer { Self.helperTurn.signal() }
        probePeak = 0
        let helper = Process(), words = Pipe(), answers = Pipe()
        helper.executableURL = program
        helper.arguments = [ProbeTone.flag, String(Int(frequency))]
        helper.environment = ProcessInfo.processInfo.environment.merging([ProbeTone.mark: "1"]) { $1 }
        _ = fcntl(words.fileHandleForWriting.fileDescriptor, F_SETNOSIGPIPE, 1)  // it may be gone already
        helper.standardInput = words
        helper.standardOutput = answers
        let ready = DispatchSemaphore(value: 0)
        var playing = false
        answers.fileHandleForReading.readabilityHandler = { handle in
            let data = handle.availableData
            if data.isEmpty { handle.readabilityHandler = nil; return }
            if String(data: data, encoding: .utf8)?.contains("ready") == true { playing = true; ready.signal() }
        }
        do { try helper.run() } catch { return .unavailable }
        let pid = helper.processIdentifier
        ProbeTone.helpers.insert(pid)
        let limit = DispatchWorkItem { if helper.isRunning { kill(pid, SIGKILL) } }
        DispatchQueue.global().asyncAfter(deadline: .now() + Self.helperLimit, execute: limit)
        defer {
            try? words.fileHandleForWriting.close()
            answers.fileHandleForReading.readabilityHandler = nil
            Self.end(helper)
            limit.cancel()
            ProbeTone.helpers.remove(pid)
        }
        guard ready.wait(timeout: .now() + 3) == .success, playing else { return .unavailable }
        let object = Self.processObject(helper.processIdentifier)
        guard object != kAudioObjectUnknown else { return .unavailable }
        let only = CATapDescription(monoMixdownOfProcesses: [object])
        only.muteBehavior = .muted
        let lock = NSLock()
        var samples: [Float] = []
        var rate = 48_000.0
        guard let run = try? Run(tap: only, input: nil, microphone: [], deliver: { block in
            lock.lock(); samples.append(contentsOf: block.system); rate = block.rate; lock.unlock()
        }, wakes: { 0 }, changed: nil) else { return .unavailable }
        defer { run.close() }
        func take(_ seconds: Double) -> [Float] {
            lock.lock(); let from = samples.count; lock.unlock()
            Thread.sleep(forTimeInterval: seconds)
            lock.lock(); defer { lock.unlock() }
            return Array(samples.dropFirst(from))
        }
        Thread.sleep(forTimeInterval: 0.2)
        let before = take(0.4)
        try? words.fileHandleForWriting.write(contentsOf: Data("on\n".utf8))
        Thread.sleep(forTimeInterval: 0.2)
        let during = take(0.4)
        try? words.fileHandleForWriting.write(contentsOf: Data("off\n".utf8))
        Thread.sleep(forTimeInterval: 0.1)
        if during.isEmpty { return .unavailable }
        probePeak = during.reduce(0) { max($0, abs($1)) }
        return ProbeTone.heard(before: before, during: during, rate: rate, frequency: frequency) ? .heard : .silent
    }

    /// What kind each input stream says it is: a microphone's, or something else.
    static func terminals(_ device: AudioObjectID) -> [UInt32] {
        var address = address(kAudioDevicePropertyStreams, kAudioObjectPropertyScopeInput)
        var size: UInt32 = 0
        guard AudioObjectGetPropertyDataSize(device, &address, 0, nil, &size) == noErr, size > 0 else { return [] }
        var streams = [AudioStreamID](repeating: 0, count: Int(size) / MemoryLayout<AudioStreamID>.size)
        guard AudioObjectGetPropertyData(device, &address, 0, nil, &size, &streams) == noErr else { return [] }
        return streams.map { stream in
            var kind: UInt32 = 0
            return read(stream, kAudioStreamPropertyTerminalType, &kind) == noErr ? kind : 0
        }
    }

    static func channels(_ device: AudioObjectID) -> [Int] {
        var address = address(kAudioDevicePropertyStreamConfiguration, kAudioObjectPropertyScopeInput)
        var size: UInt32 = 0
        guard AudioObjectGetPropertyDataSize(device, &address, 0, nil, &size) == noErr, size > 0 else { return [] }
        let raw = UnsafeMutableRawPointer.allocate(byteCount: Int(size), alignment: MemoryLayout<AudioBufferList>.alignment)
        defer { raw.deallocate() }
        guard AudioObjectGetPropertyData(device, &address, 0, nil, &size, raw) == noErr else { return [] }
        return UnsafeMutableAudioBufferListPointer(raw.assumingMemoryBound(to: AudioBufferList.self)).map { Int($0.mNumberChannels) }
    }

    /// Which stream is the computer's sound, once that is known. Until then what
    /// arrives is only listened to for the probe's tone.
    private final class Order {
        private let lock = NSLock()
        private var tap: Int?
        private var streams = 0
        private var kept: [[Float]] = []
        private var listening = false

        func set(_ index: Int, of count: Int) { lock.lock(); tap = index; streams = count; listening = false; kept = []; lock.unlock() }
        func listen() { lock.lock(); listening = true; kept = []; lock.unlock() }

        var index: Int? { lock.lock(); defer { lock.unlock() }; return tap }

        /// The other one is the computer's sound: only where there are just the two.
        func swap() -> Bool {
            lock.lock(); defer { lock.unlock() }
            guard let now = tap, streams == 2 else { return false }
            tap = 1 - now
            return true
        }

        func split(_ list: UnsafeMutableAudioBufferListPointer) -> (microphone: [Float], system: [Float]) {
            lock.lock(); defer { lock.unlock() }
            if let tap, list.count == streams {
                return (streams > 1 ? Run.mono(list[tap == 0 ? 1 : 0]) : [], Run.mono(list[tap]))
            }
            if listening {
                if kept.count != list.count { kept = [[Float]](repeating: [], count: list.count) }
                for i in 0..<list.count where kept[i].count < 480_000 { kept[i] += Run.mono(list[i]) }
            }
            return ([], [])  // nothing is passed on that might be the other channel
        }

        /// For each stream, the strongest the probe's tone was in any fifth of a second.
        func strengths(rate: Double) -> [Double] {
            lock.lock(); defer { lock.unlock() }
            let size = max(1, Int(rate / 5))
            return kept.map { samples in
                stride(from: 0, to: max(0, samples.count - size + 1), by: size)
                    .map { ProbeTone.strength(Array(samples[$0..<$0 + size]), rate: rate) }.max() ?? 0
            }
        }
    }

    /// One tap (or none) and one input (or none). With both they sit in a private
    /// aggregate device on the input's clock, the tap drift-compensated to it.
    private final class Run: AudioRun {
        let hasMicrophone: Bool
        private var tap = AudioObjectID(kAudioObjectUnknown)
        private var aggregate = AudioObjectID(kAudioObjectUnknown)
        private var device = AudioObjectID(kAudioObjectUnknown)
        private var proc: AudioDeviceIOProcID?
        private let queue = DispatchQueue(label: "ai.deban.audio-run")
        private let watches = Listeners()
        private let lock = NSLock()
        private let order = Order()
        private var rate = Float64(48_000)
        private(set) var facts: [String: Any] = [:]

        var ordered: Bool { facts["identifiedBy"] != nil }
        private var wakes: () -> Int = { 0 }
        private var built: [Double?] = []  // what this run was in fact built with, in the order of standing()
        private var taken: AudioObjectID?  // the microphone this run was built with

        /// The default devices, whether what is used is still there, its rate, and the tap's form.
        func standing() -> [Double?] {
            func number(_ object: AudioObjectID, _ selector: AudioObjectPropertySelector) -> Double? {
                var value: UInt32 = 0
                return SystemAudioHardware.read(object, selector, &value) == noErr ? Double(value) : nil
            }
            func rateOf(_ object: AudioObjectID) -> Double? {
                var value = Float64(0)
                return SystemAudioHardware.read(object, kAudioDevicePropertyNominalSampleRate, &value) == noErr ? value : nil
            }
            let system = AudioObjectID(kAudioObjectSystemObject)
            var now = [number(system, kAudioHardwarePropertyDefaultOutputDevice),
                       number(system, kAudioHardwarePropertyDefaultInputDevice),
                       number(device, kAudioDevicePropertyDeviceIsAlive), rateOf(device), Double(wakes())]
            if let taken { now += [number(taken, kAudioDevicePropertyDeviceIsAlive), rateOf(taken)] }
            if tap != kAudioObjectUnknown {
                var format = AudioStreamBasicDescription()
                let read = SystemAudioHardware.read(tap, kAudioTapPropertyFormat, &format) == noErr
                now += [read ? format.mSampleRate : nil, read ? Double(format.mChannelsPerFrame) : nil]
            }
            return now
        }

        func stillAsBuilt() -> Bool { unchanged(built, standing()) }
        func swapStreams() -> Bool { order.swap() }
        func listen() { order.listen() }
        func strengths() -> [Double] { order.strengths(rate: rate) }
        func use(_ tapIndex: Int, by: String) {
            let streams = (facts["streams"] as? [Int])?.count ?? 0
            order.set(tapIndex, of: streams > 0 ? streams : 2)
            facts["tapStream"] = tapIndex
            facts["identifiedBy"] = by
        }

        init(tap description: CATapDescription?, input: Device?, microphone streams: [Int],
             deliver: @escaping (SoundBlock) -> Void, wakes: @escaping () -> Int, changed: (() -> Void)?) throws {
            hasMicrophone = input != nil
            taken = input?.id
            self.wakes = wakes
            func number(_ selector: AudioObjectPropertySelector) -> Double? {
                var value: UInt32 = 0
                return SystemAudioHardware.read(AudioObjectID(kAudioObjectSystemObject), selector, &value) == noErr ? Double(value) : nil
            }
            // Read before anything is built: a change while it is being built must show.
            let defaults = [number(kAudioHardwarePropertyDefaultOutputDevice), number(kAudioHardwarePropertyDefaultInputDevice)]
            let woken = wakes()
            var inputRate: Double?
            var tapForm: [Double?] = [nil, nil]
            do {
                if let description {
                    description.isPrivate = true
                    try check("AudioHardwareCreateProcessTap", AudioHardwareCreateProcessTap(description, &tap))
                    var composition: [String: Any] = [
                        kAudioAggregateDeviceUIDKey: "ai.deban.capture.\(UUID().uuidString)",
                        kAudioAggregateDeviceNameKey: "Deban capture",
                        kAudioAggregateDeviceIsPrivateKey: true,
                        kAudioAggregateDeviceIsStackedKey: false,
                        kAudioAggregateDeviceTapListKey: [[kAudioSubTapUIDKey: description.uuid.uuidString,
                                                           kAudioSubTapDriftCompensationKey: true]],
                    ]
                    // The clock: the microphone, else the default output if it has no microphone of its own.
                    let clock = input ?? SystemAudioHardware.device(kAudioHardwarePropertyDefaultOutputDevice)
                        .flatMap { $0.inputStreams == 0 ? $0 : nil }
                    if let clock {
                        composition[kAudioAggregateDeviceMainSubDeviceKey] = clock.uid
                        composition[kAudioAggregateDeviceSubDeviceListKey] = [[kAudioSubDeviceUIDKey: clock.uid]]
                    }
                    try check("AudioHardwareCreateAggregateDevice",
                              AudioHardwareCreateAggregateDevice(composition as CFDictionary, &aggregate))
                    device = aggregate
                } else if let input {
                    device = input.id
                }
                _ = SystemAudioHardware.read(device, kAudioDevicePropertyNominalSampleRate, &rate)
                let tapped = description != nil
                facts["rate"] = rate
                if tapped {
                    let layout = SystemAudioHardware.channels(device)
                    var format = AudioStreamBasicDescription()
                    if SystemAudioHardware.read(tap, kAudioTapPropertyFormat, &format) == noErr {
                        tapForm = [format.mSampleRate, Double(format.mChannelsPerFrame)]
                    }
                    let terminals = SystemAudioHardware.terminals(device)
                    facts["terminals"] = terminals.map { Int($0) }
                    facts["microphoneStreams"] = streams
                    facts["streams"] = layout
                    facts["tapChannels"] = Int(format.mChannelsPerFrame)
                    facts["tapRate"] = format.mSampleRate
                    if input == nil {
                        order.set(max(0, layout.count - 1), of: max(1, layout.count))  // there is only the tap
                        facts["identifiedBy"] = "only-stream"
                    } else if let found = identifyTap(device: layout, terminals: terminals, tap: Int(format.mChannelsPerFrame),
                                                      microphone: streams) {
                        order.set(found, of: layout.count)
                        facts["tapStream"] = found
                        facts["identifiedBy"] = "channels"
                    }
                } else {
                    facts["identifiedBy"] = "microphone-only"
                }
                if let input {
                    var value = Float64(0)
                    if SystemAudioHardware.read(input.id, kAudioDevicePropertyNominalSampleRate, &value) == noErr { inputRate = value }
                }
                built = defaults + [1, rate, Double(woken)] + (taken == nil ? [] : [1, inputRate]) + (tapped ? tapForm : [])
                let order = self.order, rate = self.rate
                // Creating this is what makes macOS ask; it returns when the person has answered.
                try check("AudioDeviceCreateIOProcIDWithBlock",
                          AudioDeviceCreateIOProcIDWithBlock(&proc, device, nil) { _, buffers, _, _, _ in
                    let list = UnsafeMutableAudioBufferListPointer(UnsafeMutablePointer(mutating: buffers))
                    let sound = tapped ? order.split(list) : (microphone: list.count > 0 ? Self.mono(list[0]) : [], system: [])
                    deliver(SoundBlock(microphone: sound.microphone, system: sound.system, rate: rate))
                })
                try check("AudioDeviceStart", AudioDeviceStart(device, proc))
                if let changed {
                    watches.add(device, kAudioDevicePropertyDeviceIsAlive, changed)
                    watches.add(device, kAudioDevicePropertyNominalSampleRate, changed)
                    if tapped { watches.add(tap, kAudioTapPropertyFormat, changed) }
                    if let input, tapped {
                        watches.add(input.id, kAudioDevicePropertyDeviceIsAlive, changed)
                        watches.add(input.id, kAudioDevicePropertyNominalSampleRate, changed)  // a headset going into call mode
                    }
                    // What changed while it was being built came before anyone listened.
                    if !stillAsBuilt() { changed() }
                }
            } catch {
                close()
                throw error
            }
        }

        private func check(_ call: String, _ status: OSStatus) throws {
            if status != noErr {
                debanLog("Deban system audio: \(call) returned \(status)")
                throw AudioFailure(call: call, status: status, refused: status == kAudioDevicePermissionsError)
            }
        }

        static func mono(_ buffer: AudioBuffer) -> [Float] {
            guard let data = buffer.mData else { return [] }
            let channels = max(1, Int(buffer.mNumberChannels))
            let frames = Int(buffer.mDataByteSize) / 4 / channels
            let values = data.assumingMemoryBound(to: Float32.self)
            if channels == 1 { return Array(UnsafeBufferPointer(start: values, count: frames)) }
            var out = [Float](repeating: 0, count: frames)
            for frame in 0..<frames {
                var sum: Float = 0
                for channel in 0..<channels { sum += values[frame * channels + channel] }
                out[frame] = sum / Float(channels)
            }
            return out
        }

        func close() {
            lock.lock(); defer { lock.unlock() }
            watches.removeAll()
            if let proc {
                _ = AudioDeviceStop(device, proc)
                _ = AudioDeviceDestroyIOProcID(device, proc)
                self.proc = nil
            }
            if aggregate != kAudioObjectUnknown { _ = AudioHardwareDestroyAggregateDevice(aggregate) }
            if tap != kAudioObjectUnknown { _ = AudioHardwareDestroyProcessTap(tap) }
            aggregate = AudioObjectID(kAudioObjectUnknown)
            tap = AudioObjectID(kAudioObjectUnknown)
        }

        deinit { close() }
    }
}

/// The small helper that makes the probe's sound, run as `Deban --probe-tone`.
/// It only plays: it never touches an input.
enum ProbeTone {
    static let flag = "--probe-tone"
    /// The helpers this app has running: they are not programs that are playing.
    static var helpers: Set<pid_t> {
        get { guarding.lock(); defer { guarding.unlock() }; return running }
        set { guarding.lock(); running = newValue; guarding.unlock() }
    }
    private static let guarding = NSLock()
    private static var running = Set<pid_t>()
    static let mark = "DEBAN_PROBE_HELPER"  // in a helper's environment

    /// Whether this process is a helper: it never starts another.
    static func isHelper(arguments: [String], environment: [String: String]) -> Bool {
        arguments.contains(flag) || environment[mark] != nil
    }
    static let frequency = 15.0  // below what anyone hears
    static let level: Float = 0.01

    /// How strong the probe's frequency is in a piece of sound.
    static func strength(_ samples: [Float], rate: Double, frequency: Double = ProbeTone.frequency) -> Double {
        guard samples.count > 100, rate > 0 else { return 0 }
        let w = 2 * Double.pi * frequency / rate, c = 2 * cos(w)
        var a = 0.0, b = 0.0
        for x in samples {
            let next = Double(x) + c * a - b
            b = a
            a = next
        }
        return 2 * (max(0, a * a + b * b - c * a * b)).squareRoot() / Double(samples.count)
    }

    static func heard(before: [Float], during: [Float], rate: Double, frequency: Double = ProbeTone.frequency) -> Bool {
        let on = strength(during, rate: rate, frequency: frequency), off = strength(before, rate: rate, frequency: frequency)
        return on > 0.002 && on > 8 * off
    }

    static let lifetime = 10.0

    /// This process ends by itself after that long, whatever it is doing.
    static func endInTime(_ seconds: Double = lifetime) {
        DispatchQueue.global().asyncAfter(deadline: .now() + seconds) { exit(0) }
    }

    static func run() -> Never {
        // Whatever happens to it or to the one that started it: set first, so that
        // nothing that hangs further down gets in the way.
        endInTime()
        // 1870 Hz only when asked by name, by the first real test; its listener mutes it.
        let pitch = CommandLine.arguments.last == "1870" ? 1870.0 : frequency
        setvbuf(stdout, nil, _IONBF, 0)
        let engine = AVAudioEngine()
        let rate = engine.outputNode.outputFormat(forBus: 0).sampleRate
        guard rate > 0, let format = AVAudioFormat(standardFormatWithSampleRate: rate, channels: 2) else { exit(1) }
        var wanted: Float = 0, gain: Float = 0
        var phase = 0.0
        let step = level / Float(rate * 0.05)  // in and out over 50 ms: no click
        let source = AVAudioSourceNode(format: format) { _, _, frames, list -> OSStatus in
            let buffers = UnsafeMutableAudioBufferListPointer(list)
            for frame in 0..<Int(frames) {
                gain += max(-step, min(step, wanted - gain))
                let value = gain * Float(sin(phase))
                phase += 2 * Double.pi * pitch / rate
                if phase > 2 * Double.pi { phase -= 2 * Double.pi }
                for buffer in buffers { buffer.mData!.assumingMemoryBound(to: Float32.self)[frame] = value }
            }
            return noErr
        }
        engine.attach(source)
        engine.connect(source, to: engine.mainMixerNode, format: format)
        do { try engine.start() } catch { exit(1) }
        print("ready")
        while let line = readLine() {
            if line == "on" { wanted = level } else if line == "off" { wanted = 0 }
        }
        engine.stop()
        exit(0)
    }
}
