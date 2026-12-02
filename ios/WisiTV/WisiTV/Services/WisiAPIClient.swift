import Foundation
import Network

enum WisiAPIError: LocalizedError, Sendable {
    case invalidBaseURL
    case authRequired
    case conflict(String, alternatives: [TimerAlternative])
    case serverError(Int, String)
    case networkFailure(String)

    var errorDescription: String? {
        switch self {
        case .invalidBaseURL:
            return "Ungültige Server-Adresse."
        case .authRequired:
            return "Anmeldung erforderlich (Passwort in Einstellungen eingeben)."
        case .conflict(let msg, _):
            return msg
        case .serverError(_, let msg):
            return msg
        case .networkFailure(let msg):
            return "Netzwerkfehler: \(msg)"
        }
    }
}

private final class LocalTrustDelegate: NSObject, URLSessionDelegate, @unchecked Sendable {
    private let lock = NSLock()
    private var allowUntrustedHost: String?

    func configure(allowUntrustedHost: String?) {
        lock.lock()
        self.allowUntrustedHost = allowUntrustedHost
        lock.unlock()
    }

    func urlSession(
        _ session: URLSession,
        didReceive challenge: URLAuthenticationChallenge,
        completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void
    ) {
        lock.lock()
        let allowedHost = allowUntrustedHost
        lock.unlock()

        if challenge.protectionSpace.authenticationMethod == NSURLAuthenticationMethodServerTrust,
           let trust = challenge.protectionSpace.serverTrust,
           let allowedHost,
           challenge.protectionSpace.host.caseInsensitiveCompare(allowedHost) == .orderedSame {
            completionHandler(.useCredential, URLCredential(trust: trust))
            return
        }
        completionHandler(.performDefaultHandling, nil)
    }
}

@MainActor
final class WisiAPIClient {
    private let trustDelegate = LocalTrustDelegate()
    private lazy var session: URLSession = {
        let config = URLSessionConfiguration.default
        config.timeoutIntervalForRequest = 10
        config.timeoutIntervalForResource = 30
        config.httpCookieAcceptPolicy = .always
        config.httpShouldSetCookies = true
        return URLSession(configuration: config, delegate: trustDelegate, delegateQueue: nil)
    }()

    private let decoder: JSONDecoder = JSONDecoder()

    var endpoint = ServerEndpoint(
        host: "wisi-tv.local",
        port: 8888,
        useHTTPS: false,
        displayName: "WISI Server"
    )
    var allowUntrustedLocalHTTPS = true {
        didSet { syncTrustDelegate() }
    }

    init() {
        syncTrustDelegate()
    }

    func updateEndpoint(_ next: ServerEndpoint) {
        self.endpoint = next
        syncTrustDelegate()
    }

    private func syncTrustDelegate() {
        if endpoint.useHTTPS && allowUntrustedLocalHTTPS {
            trustDelegate.configure(allowUntrustedHost: endpoint.host)
        } else {
            trustDelegate.configure(allowUntrustedHost: nil)
        }
    }

    private func makeURL(path: String, queryItems: [URLQueryItem] = []) throws -> URL {
        guard let base = endpoint.baseURL,
              var components = URLComponents(url: base, resolvingAgainstBaseURL: false) else {
            throw WisiAPIError.invalidBaseURL
        }
        components.path = path.hasPrefix("/") ? path : "/\(path)"
        if !queryItems.isEmpty {
            components.queryItems = queryItems
        }
        guard let url = components.url else {
            throw WisiAPIError.invalidBaseURL
        }
        return url
    }

    private func request<T: Decodable>(
        method: String = "GET",
        path: String,
        queryItems: [URLQueryItem] = [],
        jsonBody: [String: Any]? = nil,
        timeout: TimeInterval = 10
    ) async throws -> T {
        let url = try makeURL(path: path, queryItems: queryItems)
        var req = URLRequest(url: url, timeoutInterval: timeout)
        req.httpMethod = method
        if let jsonBody {
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
            req.httpBody = try JSONSerialization.data(withJSONObject: jsonBody)
        }
        let (data, response): (Data, URLResponse)
        do {
            (data, response) = try await session.data(for: req)
        } catch {
            throw WisiAPIError.networkFailure(error.localizedDescription)
        }
        guard let http = response as? HTTPURLResponse else {
            throw WisiAPIError.networkFailure("Ungültige Serverantwort.")
        }
        if http.statusCode == 401 {
            throw WisiAPIError.authRequired
        }
        if http.statusCode == 409,
           let timerResp = try? decoder.decode(TimerCreateResponse.self, from: data) {
            throw WisiAPIError.conflict(timerResp.message, alternatives: timerResp.alternatives ?? [])
        }
        if http.statusCode >= 400 {
            if let basic = try? decoder.decode(BasicAPIResponse.self, from: data),
               let msg = basic.message, !msg.isEmpty {
                throw WisiAPIError.serverError(http.statusCode, msg)
            }
            let text = String(data: data, encoding: .utf8) ?? "HTTP \(http.statusCode)"
            throw WisiAPIError.serverError(http.statusCode, text)
        }
        return try decoder.decode(T.self, from: data)
    }

    // MARK: - Auth

    func fetchAuthStatus() async throws -> AuthStatusResponse {
        try await request(path: "/api/auth/status", timeout: 3)
    }

    func login(password: String) async throws -> BasicAPIResponse {
        try await request(method: "POST", path: "/api/auth/login", jsonBody: ["password": password])
    }

    func fetchStreamToken() async throws -> String {
        let resp: StreamTokenResponse = try await request(path: "/api/auth/stream-token")
        return resp.token
    }

    // MARK: - Core TV Endpoints

    func fetchStatus() async throws -> ServerStatus {
        try await request(path: "/api/status", timeout: 5)
    }

    func fetchChannels() async throws -> [ChannelItem] {
        let resp: ChannelsResponse = try await request(path: "/api/channels", timeout: 15)
        return resp.channels
    }

    func refreshChannels() async throws -> BasicAPIResponse {
        try await request(method: "POST", path: "/api/channels/refresh", timeout: 25)
    }

    func toggleFavorite(progIdx: Int) async throws -> FavoriteToggleResponse {
        try await request(method: "POST", path: "/api/favorites/toggle", jsonBody: ["prog_idx": progIdx])
    }

    func stopStream(force: Bool = false) async throws -> BasicAPIResponse {
        let query = force ? [URLQueryItem(name: "force", value: "1")] : []
        return try await request(method: "POST", path: "/api/stream/stop", queryItems: query)
    }

    func connectDongle(ip: String? = nil) async throws -> BasicAPIResponse {
        let body: [String: Any]? = ip.map { ["ip": $0] }
        return try await request(method: "POST", path: "/api/connect", jsonBody: body, timeout: 15)
    }

    func disconnectDongle() async throws -> BasicAPIResponse {
        try await request(method: "POST", path: "/api/disconnect")
    }

    // MARK: - EPG

    func fetchEPG() async throws -> [String: [EpgEventItem]] {
        let resp: EpgResponse = try await request(path: "/api/epg", timeout: 15)
        return resp.epg
    }

    func refreshEPG(limit: Int = 40) async throws -> BasicAPIResponse {
        try await request(method: "POST", path: "/api/epg/refresh", jsonBody: ["limit": limit], timeout: 30)
    }

    func fetchEPGDetail(progIdx: Int, eventId: Int) async throws -> String {
        let query = [
            URLQueryItem(name: "prog_idx", value: String(progIdx)),
            URLQueryItem(name: "event_id", value: String(eventId)),
        ]
        let resp: EpgDetailResponse = try await request(path: "/api/epg/detail", queryItems: query, timeout: 10)
        return resp.description
    }

    // MARK: - Recordings & Timers

    func startRecording(progIdx: Int? = nil) async throws -> BasicAPIResponse {
        let body: [String: Any] = progIdx.map { ["prog_idx": $0] } ?? [:]
        return try await request(method: "POST", path: "/api/record/start", jsonBody: body)
    }

    func stopRecording() async throws -> BasicAPIResponse {
        try await request(method: "POST", path: "/api/record/stop")
    }

    func saveTimeshift() async throws -> BasicAPIResponse {
        try await request(method: "POST", path: "/api/timeshift/save")
    }

    func fetchRecordings() async throws -> [RecordingItem] {
        let resp: RecordingsResponse = try await request(path: "/api/recordings")
        return resp.recordings
    }

    private func safePathSegment(_ raw: String) -> String {
        raw.replacingOccurrences(of: "/", with: "")
    }

    func deleteRecording(filename: String) async throws -> BasicAPIResponse {
        try await request(method: "DELETE", path: "/api/recordings/\(safePathSegment(filename))")
    }

    func fetchTimers() async throws -> [TimerItem] {
        let resp: TimersResponse = try await request(path: "/api/timers")
        return resp.timers
    }

    func createTimer(
        progIdx: Int,
        title: String,
        startTime: TimeInterval,
        durationMinutes: Int,
        repeatMode: String = "once"
    ) async throws -> TimerCreateResponse {
        let body: [String: Any] = [
            "prog_idx": progIdx,
            "title": title,
            "start_time": startTime,
            "duration_minutes": durationMinutes,
            "repeat": repeatMode,
        ]
        return try await request(method: "POST", path: "/api/timers", jsonBody: body)
    }

    func deleteTimer(timerId: String) async throws -> BasicAPIResponse {
        try await request(method: "DELETE", path: "/api/timers/\(safePathSegment(timerId))")
    }

    // MARK: - Power & Wake-on-LAN

    func fetchPowerStatus() async throws -> PowerStatus {
        let resp: PowerStatusResponse = try await request(path: "/api/power/status")
        return resp.power
    }

    func suspendServer(force: Bool = false) async throws -> BasicAPIResponse {
        let query = force ? [URLQueryItem(name: "force", value: "1")] : []
        return try await request(method: "POST", path: "/api/power/suspend", queryItems: query)
    }

    func sendWakeOnLAN(macAddress: String, host: String, tcpWakePort: Int) async -> (Bool, String) {
        guard let packet = Self.buildMagicPacket(macAddress: macAddress) else {
            return (false, "Ungültige MAC-Adresse: \(macAddress)")
        }
        let targetHost = NWEndpoint.Host(host)
        // Unicast-UDP an Server-IP (funktioniert auf iOS ohne spezielles Multicast-Entitlement;
        // der Server konfiguriert dafür "wol ug" via setup/lib/power.sh).
        var udpSucceeded = false
        for portVal in [UInt16(9), UInt16(7)] {
            if let nwPort = NWEndpoint.Port(rawValue: portVal) {
                let sent = await sendSingleUDPPacket(packet, to: targetHost, port: nwPort)
                if sent { udpSucceeded = true }
            }
        }
        if let tcpPort = NWEndpoint.Port(rawValue: UInt16(clamping: tcpWakePort)), tcpPort.rawValue > 0 {
            let conn = NWConnection(host: targetHost, port: tcpPort, using: .tcp)
            conn.start(queue: .global(qos: .utility))
            try? await Task.sleep(nanoseconds: 300_000_000)
            conn.cancel()
        }
        if udpSucceeded {
            return (true, "Wake-on-LAN-Signal an \(host) (\(macAddress)) gesendet.")
        }
        return (false, "WoL-Paket konnte nicht gesendet werden (im Heim-WLAN prüfen).")
    }

    private func sendSingleUDPPacket(_ data: Data, to host: NWEndpoint.Host, port: NWEndpoint.Port) async -> Bool {
        await withCheckedContinuation { continuation in
            let conn = NWConnection(host: host, port: port, using: .udp)
            let stateBox = SendStateBox()
            conn.stateUpdateHandler = { state in
                switch state {
                case .ready:
                    conn.send(content: data, completion: .contentProcessed { err in
                        conn.cancel()
                        if stateBox.markCompleted() {
                            continuation.resume(returning: err == nil)
                        }
                    })
                case .failed, .cancelled:
                    if stateBox.markCompleted() {
                        continuation.resume(returning: false)
                    }
                default:
                    break
                }
            }
            conn.start(queue: .global(qos: .utility))
            DispatchQueue.global(qos: .utility).asyncAfter(deadline: .now() + 1.5) {
                conn.cancel()
                if stateBox.markCompleted() {
                    continuation.resume(returning: false)
                }
            }
        }
    }

    static func buildMagicPacket(macAddress: String) -> Data? {
        let hexOnly = macAddress.filter { $0.isHexDigit }
        guard hexOnly.count == 12 else { return nil }
        var macBytes = [UInt8]()
        var idx = hexOnly.startIndex
        for _ in 0..<6 {
            let nextIdx = hexOnly.index(idx, offsetBy: 2)
            guard let byte = UInt8(hexOnly[idx..<nextIdx], radix: 16) else { return nil }
            macBytes.append(byte)
            idx = nextIdx
        }
        var data = Data(repeating: 0xFF, count: 6)
        for _ in 0..<16 {
            data.append(contentsOf: macBytes)
        }
        return data
    }

    // MARK: - Media URLs

    func liveHLSURL(
        progIdx: Int,
        format: StreamFormat,
        audioIndex: Int,
        streamToken: String
    ) -> URL? {
        var items = [
            URLQueryItem(name: "fmt", value: format.rawValue),
            URLQueryItem(name: "audio", value: String(audioIndex)),
        ]
        if !streamToken.isEmpty {
            items.append(URLQueryItem(name: "st", value: streamToken))
        }
        return try? makeURL(path: "/api/hls/\(progIdx)/index.m3u8", queryItems: items)
    }

    func recordingPlaybackURL(item: RecordingItem, streamToken: String) -> URL? {
        let safe = safePathSegment(item.filename)
        let items = streamToken.isEmpty ? [] : [URLQueryItem(name: "st", value: streamToken)]
        if item.isMp4 {
            return try? makeURL(path: "/api/recordings/\(safe)", queryItems: items)
        }
        return try? makeURL(path: "/api/recordings/hls/\(safe)/index.m3u8", queryItems: items)
    }

    func recordingThumbnailURL(filename: String, streamToken: String) -> URL? {
        let safe = safePathSegment(filename)
        let items = streamToken.isEmpty ? [] : [URLQueryItem(name: "st", value: streamToken)]
        return try? makeURL(path: "/api/recordings/thumb/\(safe)", queryItems: items)
    }
}

private final class SendStateBox: @unchecked Sendable {
    private let lock = NSLock()
    private var completed = false

    func markCompleted() -> Bool {
        lock.lock()
        defer { lock.unlock() }
        if completed { return false }
        completed = true
        return true
    }
}
