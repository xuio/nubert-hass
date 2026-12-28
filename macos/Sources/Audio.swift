import Accelerate
import AppKit
import CoreAudio
import Foundation
import Synchronization

enum Audio {
  static let system = AudioObjectID(kAudioObjectSystemObject)
  static func numbers(
    _ id: AudioObjectID, _ key: AudioObjectPropertySelector,
    _ scope: AudioObjectPropertyScope = kAudioObjectPropertyScopeGlobal
  ) -> [UInt32] {
    var address = AudioObjectPropertyAddress(mSelector: key, mScope: scope, mElement: 0)
    var size: UInt32 = 0
    guard AudioObjectGetPropertyDataSize(id, &address, 0, nil, &size) == 0, size > 0 else {
      return []
    }
    var values = [UInt32](repeating: 0, count: Int(size) / 4)
    guard AudioObjectGetPropertyData(id, &address, 0, nil, &size, &values) == 0 else { return [] }
    return Array(values.prefix(Int(size) / 4))
  }
  static func string(_ id: AudioObjectID, _ key: AudioObjectPropertySelector) -> String? {
    var address = AudioObjectPropertyAddress(
      mSelector: key, mScope: kAudioObjectPropertyScopeGlobal, mElement: 0)
    var str: Unmanaged<CFString>?
    var size = UInt32(MemoryLayout.size(ofValue: str))
    guard AudioObjectGetPropertyData(id, &address, 0, nil, &size, &str) == 0 else { return nil }
    return str?.takeRetainedValue() as String?
  }
}

// Reduce each Core Audio buffer immediately. No PCM leaves the I/O callback.
final class Peaks: Sendable {
  private let bits = Atomic<UInt32>(0)
  private let frames = Atomic<Int>(0)
  func ingest(_ input: UnsafePointer<AudioBufferList>) {
    var maximum: Float = 0
    for buffer in UnsafeMutableAudioBufferListPointer(UnsafeMutablePointer(mutating: input)) {
      guard let data = buffer.mData, buffer.mDataByteSize >= 4 else { continue }
      var value: Float = 0
      vDSP_maxmgv(
        data.assumingMemoryBound(to: Float.self), 1, &value,
        vDSP_Length(buffer.mDataByteSize / 4))
      if value.isFinite { maximum = max(maximum, value) }
    }
    bits.max(maximum.bitPattern, ordering: .relaxed)
    frames.wrappingAdd(1, ordering: .relaxed)
  }
  func read() -> (peak: Float, buffers: Int) {
    (
      Float(bitPattern: bits.exchange(0, ordering: .relaxed)),
      frames.exchange(0, ordering: .relaxed)
    )
  }
}

final class Meter {
  private var tap: AudioObjectID = 0
  private var aggregate: AudioObjectID = 0
  private var proc: AudioDeviceIOProcID?
  let peaks = Peaks()
  init(_ description: CATapDescription) throws {
    description.name = "Nubert Desk"
    description.isPrivate = true
    description.muteBehavior = .unmuted
    func check(_ status: OSStatus) throws {
      if status != noErr { throw NSError(domain: NSOSStatusErrorDomain, code: Int(status)) }
    }
    do {
      try check(AudioHardwareCreateProcessTap(description, &tap))
      let config: [String: Any] = [
        kAudioAggregateDeviceNameKey: "Nubert Desk Meter",
        kAudioAggregateDeviceUIDKey: UUID().uuidString,
        kAudioAggregateDeviceIsPrivateKey: true,
        kAudioAggregateDeviceTapAutoStartKey: true,
        kAudioAggregateDeviceTapListKey: [
          [
            kAudioSubTapUIDKey: description.uuid.uuidString,
            kAudioSubTapDriftCompensationKey: true,
          ]
        ],
      ]
      try check(AudioHardwareCreateAggregateDevice(config as CFDictionary, &aggregate))
      try check(
        AudioDeviceCreateIOProcIDWithBlock(&proc, aggregate, nil) { [peaks] _, input, _, _, _ in
          peaks.ingest(input)
        })
      try check(AudioDeviceStart(aggregate, proc))
    } catch {
      stop()
      throw error
    }
  }
  private func stop() {
    if let proc {
      AudioDeviceStop(aggregate, proc)
      AudioDeviceDestroyIOProcID(aggregate, proc)
      self.proc = nil
    }
    if aggregate != 0 {
      AudioHardwareDestroyAggregateDevice(aggregate)
      aggregate = 0
    }
    if tap != 0 {
      AudioHardwareDestroyProcessTap(tap)
      tap = 0
    }
  }
  deinit { stop() }
}

final class OutputMonitor {
  private struct Key: Hashable {
    let device: AudioObjectID
    let uid: String
    let stream: Int
    let excluded: [AudioObjectID]
  }
  private var meters = [Key: Meter]()
  private var settings = MixerSettings()
  private var stamp: Date?
  private var modelURL = FileManager.default.homeDirectoryForCurrentUser
    .appendingPathComponent("Library/Application Support/SoundSource/Models.v2.plist")
  private(set) var warning: String?
  private(set) var audioCount = 0
  private(set) var mutedCount = 0
  private(set) var usesSoundSource = false
  private(set) var excludedCount = 0
  private var muted = Set<AudioObjectID>()
  private var usb = Set<String>()
  private var lastUSB: TimeInterval = -100
  private var identities = [AudioObjectID: String]()
  private var ports = [AudioObjectID: String]()
  private(set) var defaultPort: String?
  var connectedPorts: [String] { ports.values.sorted() }
  var mutedPorts: Set<String> { Set(muted.compactMap { ports[$0] }) }
  private var processCache = [AudioObjectID: (pid_t, String, String)]()
  private var lastChecked: TimeInterval = -1
  private var previousPeak: Float = 0
  private var failedAt = [Key: TimeInterval]()

  func clear() {
    meters.removeAll()
    lastChecked = -1
    failedAt.removeAll()
  }
  private func refresh(_ now: TimeInterval) {
    warning = nil
    usesSoundSource = !NSRunningApplication.runningApplications(
      withBundleIdentifier: "com.rogueamoeba.soundsource"
    ).isEmpty
    if usesSoundSource {
      do {
        let date = try modelURL.resourceValues(forKeys: [.contentModificationDateKey])
          .contentModificationDate
        if stamp != date || stamp == nil {
          settings = try MixerSettings(data: Data(contentsOf: modelURL))
          stamp = date
        }
      } catch {
        warning = "Cannot read SoundSource mix"
        meters.removeAll()
        return
      }
    } else {
      settings = MixerSettings()
      stamp = nil
    }
    #if METER_TEST
      if let name = ProcessInfo.processInfo.environment["TEST_MUTED_NAME"] {
        settings.mutedNames.insert(name)
      }
    #endif
    var blocked = [AudioObjectID]()
    var next = [AudioObjectID: (pid_t, String, String)]()
    for p in Audio.numbers(Audio.system, kAudioHardwarePropertyProcessObjectList) {
      let pid = pid_t(bitPattern: Audio.numbers(p, kAudioProcessPropertyPID).first ?? 0)
      if let cached = processCache[p], cached.0 == pid {
        next[p] = cached
      } else {
        let bundle = Audio.string(p, kAudioProcessPropertyBundleID) ?? ""
        var buffer = [CChar](repeating: 0, count: 1024)
        let name =
          pid > 0 && proc_name(pid, &buffer, UInt32(buffer.count)) > 0
          ? String(cString: buffer) : ""
        next[p] = (pid, bundle, name)
      }
      if let (_, bundle, name) = next[p], settings.excludes(bundle: bundle, name: name) {
        blocked.append(p)
      }
    }
    processCache = next
    blocked.sort()
    excludedCount = blocked.count
    muted.removeAll()
    var keys = Set<Key>()
    var devices = [AudioObjectID: String]()
    let scope = kAudioObjectPropertyScopeOutput
    for d in Audio.numbers(Audio.system, kAudioHardwarePropertyDevices) {
      guard Audio.string(d, kAudioObjectPropertyName) == "USB SPDIF Adapter",
        let uid = Audio.string(d, kAudioDevicePropertyDeviceUID),
        Audio.numbers(d, kAudioDevicePropertyDeviceIsAlive).first == 1
      else { continue }
      let streams = Audio.numbers(d, kAudioDevicePropertyStreams, scope)
      guard !streams.isEmpty else { continue }
      devices[d] = uid
      if Audio.numbers(d, kAudioDevicePropertyMute, scope).first == 1
        || Audio.numbers(d, kAudioDevicePropertyVolumeScalar, scope).first == 0
      {
        muted.insert(d)
      }
      for i in streams.indices {
        keys.insert(Key(device: d, uid: uid, stream: i, excluded: blocked))
      }
    }
    if identities != devices || now - lastUSB > 5 {
      usb = usbPorts()
      identities = devices
      lastUSB = now
    }
    ports = matchPorts(devices, locations: usb)
    defaultPort = Audio.numbers(Audio.system, kAudioHardwarePropertyDefaultOutputDevice).first
      .flatMap { ports[$0] }
    if ports.count < devices.count { warning = "Ambiguous USB ports" }
    audioCount = devices.count
    mutedCount = muted.count
    meters = meters.filter { keys.contains($0.key) }
    let missing = keys.filter { meters[$0] == nil }
    failedAt = failedAt.filter { keys.contains($0.key) }
    if !missing.isEmpty {
      for key in missing where now - (failedAt[key] ?? -100) >= 10 {
        do {
          meters[key] = try Meter(
            CATapDescription(
              excludingProcesses: key.excluded, deviceUID: key.uid, stream: UInt(key.stream)))
        } catch {
          failedAt[key] = now
          warning = "Audio tap error (\((error as NSError).code))"
        }
      }
    }
    if meters.isEmpty && warning == nil { warning = "Waiting for audio outputs" }
  }
  func sample(now: TimeInterval) -> [String: Float] {
    if now - lastChecked >= 0.25 {
      refresh(now)
      lastChecked = now
    }
    var peaks = [String: Float]()
    for (key, meter) in meters {
      let reading = meter.peaks.read()
      if let port = ports[key.device], !muted.contains(key.device), reading.peak > 0.00001,
        Audio.numbers(key.device, kAudioDevicePropertyMute, kAudioObjectPropertyScopeOutput).first
          != 1
      {
        peaks[port] = max(peaks[port] ?? 0, reading.peak)
      }
    }
    let current = peaks.values.max() ?? 0
    if current > 0.00025 && previousPeak < 0.00025 {
      // A newly launched muted app may have created its audio process
      // since the periodic check. Re-evaluate the exclusions at onset.
      let before = Set(meters.keys)
      refresh(now)
      lastChecked = now
      if before != Set(meters.keys) { peaks.removeAll() }
    }
    previousPeak = current
    return peaks
  }
}
