import AppKit
import ServiceManagement

final class Command: NSMenuItem {
  var callback: (() -> Void)?
  @objc func run() { callback?() }
  convenience init(_ title: String, checked: Bool = false, _ action: (() -> Void)? = nil) {
    self.init(title: title, action: nil, keyEquivalent: "")
    callback = action
    if action != nil {
      self.action = #selector(run)
      target = self
    }
    state = checked ? .on : .off
    isEnabled = action != nil
  }
}
extension NSMenu {
  func add(_ text: String, _ checked: Bool = false, _ fn: (() -> Void)? = nil) {
    addItem(Command(text, checked: checked, fn))
  }
  func section(_ text: String, symbol: String? = nil) -> NSMenu {
    let item = NSMenuItem(title: text, action: nil, keyEquivalent: "")
    if let symbol { item.image = NSImage(systemSymbolName: symbol, accessibilityDescription: nil) }
    let child = NSMenu(title: text)
    item.submenu = child
    addItem(item)
    return child
  }
  func rule() { addItem(.separator()) }
}

final class Controller: NSObject, NSApplicationDelegate, NSMenuDelegate {
  let output = OutputMonitor()
  let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
  let menu = NSMenu()
  let prefs = UserDefaults.standard
  let bridge = Bridge()
  lazy var zones = [
    Zone("desk", "Desk", bridge), Zone("sub", "Desk Sub", bridge), Zone("wohnz", "Wohnz", bridge),
  ]
  var delay: Int { prefs.integer(forKey: "idleSeconds") }
  var detector = [String: Activity]()
  var timer: Timer?
  var previousIcon = ""
  var loginError = false
  var swapped: Bool {
    get { prefs.bool(forKey: "swapOutputs") }
    set {
      prefs.set(newValue, forKey: "swapOutputs")
      detector.removeAll()
    }
  }
  var ports: [String] {
    let found = output.connectedPorts
    if found.count == 2 {
      if prefs.stringArray(forKey: "knownPorts") != found { prefs.set(found, forKey: "knownPorts") }
      return found
    }
    return prefs.stringArray(forKey: "knownPorts") ?? ["120000", "130000"]
  }
  func port(_ zone: Zone) -> String { ports[(zone.id == "wohnz") != swapped ? 1 : 0] }
  func applicationDidFinishLaunching(_ notification: Notification) {
    prefs.register(defaults: ["idleSeconds": 120])
    menu.delegate = self
    item.menu = menu
    let center = NSWorkspace.shared.notificationCenter
    center.addObserver(
      self, selector: #selector(reset), name: NSWorkspace.didWakeNotification, object: nil)
    center.addObserver(
      self, selector: #selector(reset), name: NSWorkspace.willSleepNotification, object: nil)
    if CommandLine.arguments.contains("--login")
      && [.notRegistered, .notFound].contains(SMAppService.mainApp.status)
    {
      do { try SMAppService.mainApp.register() } catch {
        loginError = true
        NSLog("Login registration failed: %@", error.localizedDescription)
      }
    }
    let timer = Timer(timeInterval: 0.1, repeats: true) { [weak self] _ in self?.tick() }
    timer.tolerance = 0.015
    self.timer = timer
    RunLoop.main.add(timer, forMode: .common)
    tick()
    if CommandLine.arguments.contains("--diagnostics") {
      DispatchQueue.main.asyncAfter(deadline: .now() + 3) { [self] in
        menuNeedsUpdate(menu)
        let info = menu.items.map { item in
          item.title + " " + (item.submenu?.items.map { $0.title }.joined(separator: " | ") ?? "")
        }.joined(separator: "\n")
        let login = SMAppService.mainApp.status == .enabled
        FileHandle.standardOutput.write(
          Data(
            ("Open at login = \(login) (\(SMAppService.mainApp.status.rawValue))\n" + info + "\n")
              .utf8))
      }
    }
  }
  @objc func reset() {
    output.clear()
    detector.removeAll()
    for z in zones {
      z.check = 0
      z.due = 0
    }
  }
  func applicationWillTerminate(_ notification: Notification) {
    timer?.invalidate()
    output.clear()
  }
  func tick() {
    let now = ProcessInfo.processInfo.systemUptime
    let peaks = output.sample(now: now)
    var playing = Set<String>()
    for key in ports {
      if detector[key, default: Activity()].update(peak: peaks[key] ?? 0, now: now) {
        playing.insert(key)
      }
    }
    for z in zones { z.update(active: playing.contains(port(z)), delay: delay) }
    let any = zones.contains { $0.signal }
    let icon =
      output.warning != nil
      ? "exclamationmark.triangle"
      : any
        ? "speaker.wave.3.fill"
        : zones.contains { $0.state?.on == true } ? "speaker.wave.1" : "speaker"
    if previousIcon != icon {
      item.button?.image = NSImage(systemSymbolName: icon, accessibilityDescription: "Nubert Desk")
      previousIcon = icon
    }
    let tip = zones.map { $0.name + " · " + summary($0) }.joined(separator: "\n")
    if item.button?.toolTip != tip { item.button?.toolTip = tip }
  }
  func summary(_ z: Zone) -> String {
    if !z.pending.isEmpty && z.pending != "status" {
      return z.pending == "playing" ? "Waking…" : "Updating…"
    }
    guard let state = z.state else { return "Connecting…" }
    guard state.available else { return "Unavailable" }
    if state.connected != true { return "Reconnecting…" }
    if state.on != true { return "Standby" }
    if state.mute == true { return "Muted" }
    return state.volume.map { "\($0) dB" } ?? "On"
  }
  func menuNeedsUpdate(_ menu: NSMenu) {
    menu.removeAllItems()
    menu.addItem(NSMenuItem.sectionHeader(title: "Nubert Desk"))
    for z in zones {
      let child = menu.section(
        z.name + "    " + summary(z),
        symbol: z.id == "sub" ? "hifispeaker" : z.signal ? "speaker.wave.3.fill" : "hifispeaker.2")
      settings(child, z)
    }
    menu.rule()
    if let warning = output.warning { menu.add(warning) }
    let routing = menu.section("Output assignment", symbol: "cable.connector")
    for z in [zones[0], zones[2]] {
      let key = port(z)
      let status =
        !output.connectedPorts.contains(key)
        ? "Disconnected" : output.mutedPorts.contains(key) ? "Muted" : z.signal ? "Playing" : "Idle"
      routing.add(
        "\(z.name) · USB \(key) · \(status)" + (output.defaultPort == key ? " · Default" : ""))
    }
    routing.rule()
    routing.add("Swap Desk and Wohnz") { [weak self] in self?.swapped.toggle() }
    routing.add("Restart audio detection") { [weak self] in self?.reset() }
    routing.add(output.usesSoundSource ? "SoundSource mix applied" : "System output levels")
    let idle = menu.section("Standby after \(duration(delay))", symbol: "timer")
    for seconds in [15, 30, 60, 120, 300, 600, 900, 1800] {
      idle.add(duration(seconds), delay == seconds) { [weak self] in
        self?.prefs.set(seconds, forKey: "idleSeconds")
      }
    }
    menu.add("Automatic power", zones.contains { $0.enabled }) { [weak self] in
      guard let self else { return }
      let enable = !zones.contains { $0.enabled }
      for z in zones { z.enabled = enable }
    }
    menu.rule()
    let login = SMAppService.mainApp.status
    if loginError || login == .requiresApproval { menu.add("Check Login Items in System Settings") }
    menu.add("Open at Login", login == .enabled) { [weak self] in
      do {
        if login == .enabled {
          try SMAppService.mainApp.unregister()
        } else if login == .requiresApproval {
          SMAppService.openSystemSettingsLoginItems()
        } else {
          try SMAppService.mainApp.register()
        }
        self?.loginError = false
      } catch { self?.loginError = true }
    }
    menu.add("Quit Nubert Desk") { NSApp.terminate(nil) }
  }
  func duration(_ seconds: Int) -> String {
    if seconds < 60 { return "\(seconds) seconds" }
    return seconds == 60 ? "1 minute" : "\(seconds/60) minutes"
  }
  func settings(_ m: NSMenu, _ z: Zone) {
    m.add(z.id == "sub" ? "Follow Desk audio" : "Automatic power", z.enabled) { z.enabled.toggle() }
    if let err = z.error { m.add(err) }
    if !z.pending.isEmpty && z.pending != "status" {
      m.add("Waiting for speaker…")
      return
    }
    if let s = z.state, s.available, let on = s.on {
      m.add(on ? "Enter standby" : "Power on") { z.manual("power", !on) }
      if s.remaining > 0 && !z.signal { m.add("Standby in about \(s.remaining) seconds") }
      m.rule()
      if let volume = s.volume {
        let v = m.section("Volume · \(volume) dB")
        let limits = z.id == "sub" ? -15...6 : -100...0
        for step in [3, 1, -1, -3] where limits.contains(volume + step) {
          v.add((step > 0 ? "+" : "") + "\(step) dB    →    \(volume+step) dB") {
            z.manual("volume", volume + step)
          }
        }
      }
      if let mute = s.mute { m.add("Mute", mute) { z.manual("mute", !mute) } }
      if let sources = s.sources {
        let input = m.section("Input · " + (s.source ?? "Unknown"))
        for source in sources {
          input.add(source, source == s.source) { z.manual("source", source) }
        }
      }
      m.rule()
      for (label, key, number) in [
        ("Bass", "bass", s.bass), ("Mid/high", "mid_high", s.mid_high),
        ("Balance", "balance", s.balance),
      ] {
        guard let value = number else { continue }
        let options = m.section("\(label) · \(String(format:"%g", value)) dB")
        for step in [1.0, 0.5, -0.5, -1.0] where abs(value + step) <= 10 {
          options.add(String(format: "%+.1f dB    →    %g dB", step, value + step)) {
            z.manual(key, value + step)
          }
        }
        options.rule()
        options.add("Reset to 0 dB") { z.manual(key, 0) }
      }
      if let loud = s.loudness { m.add("Loudness", loud) { z.manual("loudness", !loud) } }
      if let phase = s.phase { m.add("Invert phase (180°)", phase) { z.manual("phase", !phase) } }
      if let auto = s.auto_power {
        m.add("Built-in auto power", auto) { z.manual("auto_power", !auto) }
      }
    }
    m.rule()
    m.add("Refresh from speaker") { z.send("refresh") }
  }
}
let app = NSApplication.shared
let controller = Controller()
app.delegate = controller
app.run()
