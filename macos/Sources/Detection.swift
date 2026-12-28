import Foundation

struct Activity {
  // At 100 ms per sample, reject single spikes. A quieter signal can sustain playback.
  private var consecutive = 0
  private(set) var lastSound: TimeInterval?
  mutating func update(peak: Float, now: TimeInterval) -> Bool {
    let playing = lastSound.map { now - $0 < 1.5 } ?? false
    let threshold: Float = playing ? 0.0000631 : 0.0002512  // -84 / -72 dBFS
    consecutive = peak >= threshold ? min(2, consecutive + 1) : 0
    if consecutive == 2 || (playing && consecutive > 0) { lastSound = now }
    return lastSound.map { now - $0 < 1.5 } ?? false
  }
}

struct MixerSettings: Equatable {
  var mutedIDs = Set<String>()
  var mutedNames = Set<String>()
  var effectsMuted = false
  init() {}
  init(data: Data) throws {
    let plist = try PropertyListSerialization.propertyList(from: data, format: nil)
    guard let models = (plist as? [String: Any])?["models"] as? [[String: Any]] else {
      throw CocoaError(.propertyListReadCorrupt)
    }
    for item in models {
      let mute = item["mute"] as? Bool == true || (item["volume"] as? NSNumber)?.doubleValue == 0
      guard mute else { continue }
      switch item["type"] as? String {
      case "SSFXDeviceModelSource": effectsMuted = true
      case "SSAppModelSource":
        if let id = (item["appReference"] as? [String: Any])?["bundleid"] as? String, !id.isEmpty {
          mutedIDs.insert(id.lowercased())
        }
        if let name = item["name"] as? String { mutedNames.insert(name.lowercased()) }
      default: break
      }
    }
  }
  func excludes(bundle: String, name: String) -> Bool {
    let id = bundle.lowercased()
    if id == "com.rogueamoeba.arkaudiod" || id == "com.xuio.nubertdesk" { return true }
    if effectsMuted
      && (id == "com.apple.systemsoundserver" || name.lowercased() == "systemsoundserver")
    {
      return true
    }
    return mutedIDs.contains(where: { id == $0 || id.hasPrefix($0 + ".") })
      || mutedNames.contains(name.lowercased())
  }
}

// With duplicate serials Core Audio uses a location suffix for all but one device.
// Infer the remaining port only when the correspondence is unambiguous.
func matchPorts(_ devices: [UInt32: String], locations: Set<String>) -> [UInt32: String] {
  var result = [UInt32: String]()
  var remaining = locations
  for (device, uid) in devices {
    guard let suffix = uid.split(separator: ":").dropLast().last else { continue }
    let port = String(suffix).lowercased()
    if remaining.remove(port) != nil { result[device] = port }
  }
  let rest = Set(devices.keys).subtracting(result.keys)
  if rest.count == 1, remaining.count == 1, let id = rest.first {
    result[id] = remaining.first
  }
  return result
}
