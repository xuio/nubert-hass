import Foundation

struct Snapshot: Decodable {
  let version: Int
  let available: Bool
  let connected: Bool?
  let on: Bool?
  let volume: Int?
  let mute: Bool?
  let sources: [String]?
  let source: String?
  let loudness: Bool?
  let phase: Bool?
  let auto_power: Bool?
  let bass: Double?
  let mid_high: Double?
  let balance: Double?
  let remaining: Int
}

final class Bridge: NSObject, URLSessionTaskDelegate, @unchecked Sendable {
  private lazy var session: URLSession = {
    let config = URLSessionConfiguration.ephemeral
    config.timeoutIntervalForRequest = 60
    config.timeoutIntervalForResource = 85
    config.httpShouldSetCookies = false
    return URLSession(configuration: config, delegate: self, delegateQueue: nil)
  }()
  private var endpoint: URL? {
    guard let base = UserDefaults.standard.string(forKey: "serverURL"),
      let url = URL(string: base), url.scheme == "https", url.host != nil,
      url.user == nil, url.password == nil, url.query == nil, url.fragment == nil
    else { return nil }
    return url.appendingPathComponent("api/webhook/nubert_desk_v1")
  }
  private let file = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(
    "Library/Application Support/Nubert Desk/key")
  func urlSession(
    _ session: URLSession, task: URLSessionTask,
    willPerformHTTPRedirection response: HTTPURLResponse, newRequest request: URLRequest,
    completionHandler: @escaping (URLRequest?) -> Void
  ) { completionHandler(nil) }
  func send(
    _ zone: String, _ action: String, _ value: Any?, completion: @escaping (Snapshot?) -> Void
  ) {
    guard let endpoint,
      let key = try? String(contentsOf: file, encoding: .utf8).trimmingCharacters(
        in: .whitespacesAndNewlines), key.count >= 32
    else {
      completion(nil)
      return
    }
    var req = URLRequest(url: endpoint)
    req.httpMethod = "POST"
    req.setValue(key, forHTTPHeaderField: "X-Nubert-Key")
    req.setValue("application/json", forHTTPHeaderField: "Content-Type")
    var data: [String: Any] = ["zone": zone, "action": action]
    data["value"] = value
    req.httpBody = try? JSONSerialization.data(withJSONObject: data)
    session.dataTask(with: req) { data, resp, _ in
      var snapshot: Snapshot?
      if let data, (resp as? HTTPURLResponse)?.statusCode == 200 {
        snapshot = try? JSONDecoder().decode(Snapshot.self, from: data)
      }
      let result = snapshot?.version == 1 ? snapshot : nil
      DispatchQueue.main.async { completion(result) }
    }.resume()
  }
}
