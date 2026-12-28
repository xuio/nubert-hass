import Foundation

final class Zone {
  let id: String
  let name: String
  let bridge: Bridge
  var state: Snapshot?
  var pending = ""
  var error: String?
  var signal = false
  var hold = false
  var wanted = false
  var quiet = false
  var queued: (String, Any)?
  var retryAt: TimeInterval = 0
  var release = false
  var due: TimeInterval = 0
  var check: TimeInterval = 0
  var lastHeard: TimeInterval = -10000
  var timeout = 120
  var now: TimeInterval { ProcessInfo.processInfo.systemUptime }
  var enabled: Bool {
    get { !UserDefaults.standard.bool(forKey: "disabled." + id) }
    set {
      UserDefaults.standard.set(!newValue, forKey: "disabled." + id)
      hold = false
      if !newValue {
        release = true
        wanted = false
        quiet = false
        due = 0
      } else {
        due = 0
      }
    }
  }
  init(_ id: String, _ name: String, _ bridge: Bridge) {
    self.id = id
    self.name = name
    self.bridge = bridge
  }
  func send(_ action: String, _ value: Any? = nil) {
    guard pending.isEmpty else { return }
    pending = action
    bridge.send(id, action, value) { [weak self] result in
      guard let self else { return }
      pending = ""
      if let result {
        state = result
        if action != "status" { error = nil }
        if action == "release" { release = false }
        if action == "playing" { due = signal ? now + min(8, Double(timeout) / 3) : 0 }
        if action == "quiet" { quiet = false }
      } else {
        if action != "status" { error = "Couldn’t confirm " + action } else { state = nil }
        retryAt = now + 2
      }
      check = now + (result?.available == true ? 10 : 3)
      if let (action, value) = queued {
        queued = nil
        manual(action, value)
      }
    }
  }
  func manual(_ action: String, _ value: Any) {
    if !pending.isEmpty {
      queued = (action, value)
      return
    }
    if action == "power" {
      hold = signal
      quiet = false
      wanted = false
    }
    send(action, value)
  }
  func update(active: Bool, delay: Int) {
    timeout = delay
    if signal && !active && enabled && !hold {
      quiet = true
      wanted = false
    }
    if !active { hold = false } else { quiet = false }
    if active && !signal { due = 0 }
    signal = active
    if enabled && !hold && active {
      lastHeard = now
      wanted = true
    }
    if !pending.isEmpty || now < retryAt { return }
    if release {
      send("release")
      return
    }
    if quiet {
      send("quiet", delay)
      return
    }
    if wanted && now >= due {
      wanted = false
      if now - lastHeard < 2 {
        send("playing", delay)
        return
      }
    }
    if now >= check { send("status") }
  }
}
