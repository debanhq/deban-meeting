import AppKit
import AVFoundation
import CoreAudio
import Foundation

/// The Core Audio side of SystemAudio.swift: a tap of everything the computer
/// plays except this app, joined with the microphone in a device only this
/// process can see. No default device and no system setting is changed.
final class SystemAudioHardware: AudioHardware {
    var changed: (() -> Void)?
    private let queue = DispatchQueue(label: "ai.deban.audio-devices")
    private var watches: [(AudioObjectPropertyAddress, AudioObjectPropertyListenerBlock)] = []
    private var woke: NSObjectProtocol?

    init() {
        for selector in [kAudioHardwarePropertyDefaultOutputDevice, kAudioHardwarePropertyDefaultInputDevice] {
            var address = Self.address(selector)
            let block: AudioObjectPropertyListenerBlock = { [weak self] _, _ in self?.changed?() }
            if AudioObjectAddPropertyListenerBlock(AudioObjectID(kAudioObjectSystemObject), &address, queue, block) == noErr {
                watches.append((address, block))
            }
        }
        woke = NSWorkspace.shared.notificationCenter.addObserver(forName: NSWorkspace.didWakeNotification, object: nil,
                                                                 queue: nil) { [weak self] _ in self?.changed?() }
    }

    deinit {
        for (address, block) in watches {
            var address = address
            AudioObjectRemovePropertyListenerBlock(AudioObjectID(kAudioObjectSystemObject), &address, queue, block)
        }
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
        let tap = CATapDescription(monoGlobalTapButExcludeProcesses: own == kAudioObjectUnknown ? [] : [own])
        let input = microphone ? Self.device(kAudioHardwarePropertyDefaultInputDevice).flatMap { $0.inputStreams > 0 ? $0 : nil } : nil
        return try Run(tap: tap, input: input, deliver: deliver) { [weak self] in self?.changed?() }
    }

    func openMicrophone(deliver: @escaping (SoundBlock) -> Void) throws -> AudioRun {
        guard let input = Self.device(kAudioHardwarePropertyDefaultInputDevice), input.inputStreams > 0 else {
            throw AudioFailure(call: "default input", status: 0, refused: false)
        }
        return try Run(tap: nil, input: input, deliver: deliver) { [weak self] in self?.changed?() }
    }

    /// The way the trial showed to tell "not allowed" from "nothing is playing": a
    /// helper makes a sound and a second tap, of that helper alone and muting it,
    /// listens for it. The sound is 15 Hz, quiet and faded in and out, so that it
    /// cannot be heard even where the muting does not take. Nothing is played
    /// unless the muting tap stands.
    func probe() -> ProbeResult {
        guard let program = Bundle.main.executableURL else { return .unavailable }
        let helper = Process(), words = Pipe(), answers = Pipe()
        helper.executableURL = program
        helper.arguments = [ProbeTone.flag]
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
        defer {
            try? words.fileHandleForWriting.close()
            answers.fileHandleForReading.readabilityHandler = nil
            if helper.isRunning { helper.terminate() }
        }
        guard ready.wait(timeout: .now() + 3) == .success, playing else { return .unavailable }
        let object = Self.processObject(helper.processIdentifier)
        guard object != kAudioObjectUnknown else { return .unavailable }
        let only = CATapDescription(monoMixdownOfProcesses: [object])
        only.muteBehavior = .muted
        let lock = NSLock()
        var samples: [Float] = []
        var rate = 48_000.0
        guard let run = try? Run(tap: only, input: nil, deliver: { block in
            lock.lock(); samples.append(contentsOf: block.system); rate = block.rate; lock.unlock()
        }, changed: nil) else { return .unavailable }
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
        return ProbeTone.heard(before: before, during: during, rate: rate) ? .heard : .silent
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
        private var watches: [(AudioObjectID, AudioObjectPropertyAddress, AudioObjectPropertyListenerBlock)] = []
        private let lock = NSLock()

        init(tap description: CATapDescription?, input: Device?, deliver: @escaping (SoundBlock) -> Void,
             changed: (() -> Void)?) throws {
            hasMicrophone = input != nil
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
                var rate = Float64(48_000)
                _ = SystemAudioHardware.read(device, kAudioDevicePropertyNominalSampleRate, &rate)
                let microphoneStreams = input?.inputStreams ?? 0
                let tapped = description != nil
                // Creating this is what makes macOS ask; it returns when the person has answered.
                try check("AudioDeviceCreateIOProcIDWithBlock",
                          AudioDeviceCreateIOProcIDWithBlock(&proc, device, nil) { _, buffers, _, _, _ in
                    let list = UnsafeMutableAudioBufferListPointer(UnsafeMutablePointer(mutating: buffers))
                    // The sub-device's streams come first, the tap's last.
                    let system = tapped && list.count > microphoneStreams ? Self.mono(list[list.count - 1]) : []
                    let microphone = microphoneStreams > 0 && list.count > 0 ? Self.mono(list[0]) : []
                    deliver(SoundBlock(microphone: microphone, system: system, rate: rate))
                })
                try check("AudioDeviceStart", AudioDeviceStart(device, proc))
                if let changed {
                    watch(device, kAudioDevicePropertyDeviceIsAlive, changed)
                    watch(device, kAudioDevicePropertyNominalSampleRate, changed)
                    if tapped { watch(tap, kAudioTapPropertyFormat, changed) }
                    if let input, tapped { watch(input.id, kAudioDevicePropertyDeviceIsAlive, changed) }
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

        private func watch(_ object: AudioObjectID, _ selector: AudioObjectPropertySelector, _ changed: @escaping () -> Void) {
            var address = SystemAudioHardware.address(selector)
            let block: AudioObjectPropertyListenerBlock = { _, _ in changed() }
            if AudioObjectAddPropertyListenerBlock(object, &address, queue, block) == noErr {
                watches.append((object, address, block))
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
            for (object, address, block) in watches {
                var address = address
                AudioObjectRemovePropertyListenerBlock(object, &address, queue, block)
            }
            watches = []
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
    static let frequency = 15.0  // below what anyone hears
    static let level: Float = 0.01

    /// How strong the probe's frequency is in a piece of sound.
    static func strength(_ samples: [Float], rate: Double) -> Double {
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

    static func heard(before: [Float], during: [Float], rate: Double) -> Bool {
        let on = strength(during, rate: rate), off = strength(before, rate: rate)
        return on > 0.002 && on > 8 * off
    }

    static func run() -> Never {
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
                phase += 2 * Double.pi * frequency / rate
                if phase > 2 * Double.pi { phase -= 2 * Double.pi }
                for buffer in buffers { buffer.mData!.assumingMemoryBound(to: Float32.self)[frame] = value }
            }
            return noErr
        }
        engine.attach(source)
        engine.connect(source, to: engine.mainMixerNode, format: format)
        do { try engine.start() } catch { exit(1) }
        // Ends by itself whatever happens to the one that started it.
        DispatchQueue.global().asyncAfter(deadline: .now() + 10) { exit(0) }
        print("ready")
        while let line = readLine() {
            if line == "on" { wanted = level } else if line == "off" { wanted = 0 }
        }
        engine.stop()
        exit(0)
    }
}
