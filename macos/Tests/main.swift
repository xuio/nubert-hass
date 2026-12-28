import Foundation

var detector = Activity()
precondition(!detector.update(peak: 0.1, now: 0.1))
precondition(!detector.update(peak: 0, now: 0.2))
precondition(!detector.update(peak: 0.001, now: 0.3))
precondition(detector.update(peak: 0.001, now: 0.4))
precondition(detector.update(peak: 0.0001, now: 1.8))
precondition(detector.update(peak: 0, now: 2.8))
precondition(!detector.update(peak: 0, now: 3.4))
precondition(!detector.update(peak: 0.0001, now: 4.0))
let mix: [String: Any] = [
  "models": [
    [
      "type": "SSAppModelSource", "mute": true, "name": "Test",
      "appReference": ["bundleid": "org.sample.test"],
    ],
    ["type": "SSAppModelSource", "volume": 0.0, "name": "TestTool"],
    ["type": "SSFXDeviceModelSource", "mute": true],
    ["type": "SSAppModelSource", "volume": 1.0, "name": "Music"],
  ]
]
let data = try PropertyListSerialization.data(fromPropertyList: mix, format: .binary, options: 0)
let settings = try MixerSettings(data: data)
precondition(settings.excludes(bundle: "org.sample.test", name: ""))
precondition(settings.excludes(bundle: "org.sample.test.helper", name: ""))
precondition(settings.excludes(bundle: "", name: "testtool"))
precondition(settings.excludes(bundle: "", name: "SystemSoundServer"))
precondition(!settings.excludes(bundle: "org.sample.test2", name: "Music"))
print("Activity and mixer tests passed")
let ports: Set<String> = ["120000", "130000"]
let before = matchPorts([147: "USB:202110200032:1", 151: "USB:130000:1"], locations: ports)
let after = matchPorts([6: "USB:120000:1", 4: "USB:202110200032:1"], locations: ports)
precondition(before[147] == after[6] && before[151] == after[4] && before[147] == "120000")
precondition(matchPorts([7: "USB:202110200032:1"], locations: ports).isEmpty)
precondition(matchPorts([7: "USB:202110200032:1"], locations: ["130000"])[7] == "130000")
print("USB routing tests passed")
