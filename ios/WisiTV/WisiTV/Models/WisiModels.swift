import Foundation

// MARK: - Playback & Connection Modes

enum PlaybackMode: String, CaseIterable, Identifiable, Codable, Sendable {
    case direct = "direct"
    case serverHLS = "server_hls"

    var id: String { rawValue }

    var displayName: String {
        switch self {
        case .direct:
            return "Direkt-Protokoll (Lokal entschlüsselt)"
        case .serverHLS:
            return "Server HLS (AirPlay / PiP)"
        }
    }

    var shortLabel: String {
        switch self {
        case .direct: return "Direkt · Lokal"
        case .serverHLS: return "Server HLS"
        }
    }
}

enum DirectBufferPreset: Int, CaseIterable, Identifiable, Codable, Sendable {
    case lowLatency = 250
    case balanced = 450
    case wifiStable = 900

    var id: Int { rawValue }

    var displayName: String {
        switch self {
        case .lowLatency: return "Schnelles Zappen (250 ms)"
        case .balanced: return "Ausgewogen (450 ms)"
        case .wifiStable: return "WLAN-Stabil (900 ms)"
        }
    }
}

enum StreamFormat: String, CaseIterable, Identifiable, Codable, Sendable {
    case ts = "ts"
    case fmp4 = "fmp4"

    var id: String { rawValue }

    var displayName: String {
        switch self {
        case .ts:
            return "HLS TS (Kompatibel & AirPlay)"
        case .fmp4:
            return "fMP4 / CMAF (HEVC / UHD)"
        }
    }

    var shortLabel: String {
        switch self {
        case .ts: return "HLS TS"
        case .fmp4: return "fMP4"
        }
    }
}

enum ChannelFilter: String, CaseIterable, Identifiable, Sendable {
    case all = "Alle"
    case favorites = "Favoriten"
    case tv = "TV"
    case radio = "Radio"
    case fta = "Frei"

    var id: String { rawValue }
}

struct ServerEndpoint: Identifiable, Hashable, Codable, Sendable {
    var host: String
    var port: Int
    var useHTTPS: Bool
    var displayName: String

    var id: String { "\(useHTTPS ? "https" : "http")://\(host):\(port)" }

    var baseURL: URL? {
        let scheme = useHTTPS ? "https" : "http"
        let trimmed = host.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }
        return URL(string: "\(scheme)://\(trimmed):\(port)")
    }
}

struct DirectTargetEndpoint: Identifiable, Hashable, Codable, Sendable {
    var host: String
    var tcpPort: UInt16
    var udpPort: UInt16
    var displayName: String
    var modelName: String
    var hasCompanionHTTP: Bool

    var id: String { "\(host):\(tcpPort)/\(udpPort)" }
}

// MARK: - Direct Dongle Info & Live Telemetry

struct DirectDongleInfo: Codable, Hashable, Sendable {
    var modelName: String = "WISI OR S2D"
    var tunerType: Int = 26
    var tunerName: String = "DVB-S2"
    var hwVersionStr: String = "-"
    var swVersionStr: String = "-"
    var loaderVersion: Int = 0
    var svnRevision: Int = 0
    var chipId: String = ""
    var serialId: String = ""
    var dongleMac: String = ""
    var dongleIp: String = ""
    var clientIp: String = ""
}

struct DirectStreamStats: Sendable {
    var progIdx: Int = 0
    var blocks: Int = 0
    var pulls: Int = 0
    var bytes: Int64 = 0
    var kbps: Double = 0
    var elapsedSeconds: Double = 0
    var decryptedPackets: Int64 = 0
    var encryptedPackets: Int64 = 0
    var clearPackets: Int64 = 0
    var syncDrops: Int64 = 0
}

struct LocalRecordingItem: Identifiable, Hashable, Sendable {
    let url: URL
    let filename: String
    let sizeBytes: Int64
    let createdAt: Date

    var id: String { url.path }
    var sizeMb: Double { Double(sizeBytes) / 1_048_576.0 }
}

// MARK: - /api/status (Optional Companion Server)

struct ServerStatus: Codable, Sendable {
    let connected: Bool
    let ip: String
    let ffmpegAvailable: Bool
    let system: SystemInfo
    let signal: SignalInfo
    let streaming: StreamingInfo
    let recording: RecordingStatus
    let channelsCount: Int
    let epgCount: Int
    let favoritesCount: Int
    let virtualDongle: VirtualDongleStatus?

    enum CodingKeys: String, CodingKey {
        case connected, ip, system, signal, streaming, recording
        case ffmpegAvailable = "ffmpeg_available"
        case channelsCount = "channels_count"
        case epgCount = "epg_count"
        case favoritesCount = "favorites_count"
        case virtualDongle = "virtual_dongle"
    }
}

struct SystemInfo: Codable, Sendable {
    let diskFreeMb: Double
    let diskTotalMb: Double
    let vaapiAvailable: Bool
    let activeClients: Int
    let timeshiftMb: Double
    let timeshiftInRam: Bool
    let hlsInRam: Bool

    enum CodingKeys: String, CodingKey {
        case diskFreeMb = "disk_free_mb"
        case diskTotalMb = "disk_total_mb"
        case vaapiAvailable = "vaapi_available"
        case activeClients = "active_clients"
        case timeshiftMb = "timeshift_mb"
        case timeshiftInRam = "timeshift_in_ram"
        case hlsInRam = "hls_in_ram"
    }
}

struct SignalInfo: Codable, Sendable {
    let locked: Bool
    let strength: Int
    let quality: Int
}

struct EpgNowInfo: Codable, Sendable {
    let progIdx: Int
    let currentShow: String
    let currentTime: String
    let nextShow: String
    let showProgress: Int
    let showRemainingMin: Int

    enum CodingKeys: String, CodingKey {
        case progIdx = "prog_idx"
        case currentShow = "current_show"
        case currentTime = "current_time"
        case nextShow = "next_show"
        case showProgress = "show_progress"
        case showRemainingMin = "show_remaining_min"
    }
}

struct AudioTrack: Codable, Identifiable, Hashable, Sendable {
    let index: Int
    let pid: Int
    let codec: String
    let lang: String
    let label: String

    var id: Int { index }
}

struct StreamingInfo: Codable, Sendable {
    let isStreaming: Bool
    let channelName: String
    let progIdx: Int
    let kbps: Double?
    let bytes: Int?
    let elapsed: Double?
    let pipeline: String?
    let epgNow: EpgNowInfo?
    let audioTracks: [AudioTrack]?

    enum CodingKeys: String, CodingKey {
        case isStreaming = "is_streaming"
        case channelName = "channel_name"
        case progIdx = "prog_idx"
        case kbps, bytes, elapsed, pipeline
        case epgNow = "epg_now"
        case audioTracks = "audio_tracks"
    }
}

struct RecordingStatus: Codable, Sendable {
    let active: Bool
    let path: String
    let bytes: Int
    let seconds: Double
    let timerId: String?

    enum CodingKeys: String, CodingKey {
        case active, path, bytes, seconds
        case timerId = "timer_id"
    }
}

struct VirtualDongleStatus: Codable, Sendable {
    let running: Bool?
    let clientConnected: Bool?
    let clientIp: String?
    let streaming: Bool?
    let activeChannel: String?
    let udpBlocks: Int?
    let kbps: Double?

    enum CodingKeys: String, CodingKey {
        case running, streaming, kbps
        case clientConnected = "client_connected"
        case clientIp = "client_ip"
        case activeChannel = "active_channel"
        case udpBlocks = "udp_blocks"
    }
}

// MARK: - Channels

struct ChannelsResponse: Codable, Sendable {
    let success: Bool
    let count: Int
    let channels: [ChannelItem]
}

struct ChannelItem: Codable, Identifiable, Hashable, Sendable {
    let progIdx: Int
    let progIdxHex: String
    let serviceId: Int
    let tsId: Int
    let freq: Int
    let pol: String
    let sym: Int
    let lcn: Int
    let name: String
    let fta: Bool
    let isRadio: Bool
    let isEncrypted: Bool
    let chType: String
    var isFavorite: Bool
    var currentShow: String
    var currentTime: String
    var nextShow: String
    var showProgress: Int
    var showRemainingMin: Int

    var id: Int { progIdx }

    enum CodingKeys: String, CodingKey {
        case freq, pol, sym, lcn, name, fta
        case progIdx = "prog_idx"
        case progIdxHex = "prog_idx_hex"
        case serviceId = "service_id"
        case tsId = "ts_id"
        case isRadio = "is_radio"
        case isEncrypted = "is_encrypted"
        case chType = "ch_type"
        case isFavorite = "is_favorite"
        case currentShow = "current_show"
        case currentTime = "current_time"
        case nextShow = "next_show"
        case showProgress = "show_progress"
        case showRemainingMin = "show_remaining_min"
    }
}

// MARK: - EPG & Details

struct EpgResponse: Codable, Sendable {
    let success: Bool
    let epg: [String: [EpgEventItem]]
}

struct EpgDetailResponse: Codable, Sendable {
    let success: Bool
    let progIdx: Int?
    let eventId: Int?
    let description: String

    enum CodingKeys: String, CodingKey {
        case success, description
        case progIdx = "prog_idx"
        case eventId = "event_id"
    }
}

struct EpgEventItem: Codable, Identifiable, Hashable, Sendable {
    let eventId: Int?
    let title: String?
    let date: String?
    let time: String?
    let duration: String?

    var id: String {
        "\(eventId ?? 0)-\(date ?? "")-\(time ?? "")-\(title ?? "")"
    }

    var displayTitle: String {
        let t = (title ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        return t.isEmpty ? "Ohne Titel" : t
    }

    enum CodingKeys: String, CodingKey {
        case title, date, time, duration
        case eventId = "event_id"
    }

    var startDate: Date? {
        guard let date, let time, !date.isEmpty, time.contains(":") else { return nil }
        let cleanDate = date.trimmingCharacters(in: .whitespacesAndNewlines)
        let cleanTime = time.trimmingCharacters(in: .whitespacesAndNewlines)
        let formats = ["yyyy-MM-dd HH:mm", "dd/MM/yyyy HH:mm", "dd.MM.yyyy HH:mm"]
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.timeZone = TimeZone.current
        for fmt in formats {
            formatter.dateFormat = fmt
            if let parsed = formatter.date(from: "\(cleanDate) \(cleanTime)") {
                return parsed
            }
        }
        return nil
    }

    var durationMinutes: Int {
        guard let duration, duration.contains(":") else { return 60 }
        let parts = duration.split(separator: ":")
        guard parts.count >= 2,
              let hours = Int(parts[0]),
              let mins = Int(parts[1]) else {
            return 60
        }
        return max(5, hours * 60 + mins)
    }

    var endDate: Date? {
        guard let start = startDate else { return nil }
        return start.addingTimeInterval(TimeInterval(durationMinutes * 60))
    }
}

// MARK: - Server Recordings & Timers (Optional Companion)

struct RecordingsResponse: Codable, Sendable {
    let success: Bool
    let recordings: [RecordingItem]
}

struct RecordingItem: Codable, Identifiable, Hashable, Sendable {
    let filename: String
    let isMp4: Bool
    let sizeMb: Double
    let created: String
    let hasNfo: Bool?
    let hasThumb: Bool?

    var id: String { filename }

    enum CodingKeys: String, CodingKey {
        case filename, created
        case isMp4 = "is_mp4"
        case sizeMb = "size_mb"
        case hasNfo = "has_nfo"
        case hasThumb = "has_thumb"
    }
}

struct TimersResponse: Codable, Sendable {
    let success: Bool
    let timers: [TimerItem]
}

struct TimerItem: Codable, Identifiable, Hashable, Sendable {
    let id: String
    let progIdx: Int
    let channelName: String
    let title: String
    let startTime: Double
    let startStr: String
    let durationMinutes: Int
    let status: String
    let filename: String
    let repeatMode: String

    enum CodingKeys: String, CodingKey {
        case id, title, status, filename
        case progIdx = "prog_idx"
        case channelName = "channel_name"
        case startTime = "start_time"
        case startStr = "start_str"
        case durationMinutes = "duration_minutes"
        case repeatMode = "repeat"
    }
}

struct TimerAlternative: Codable, Identifiable, Hashable, Sendable {
    let progIdx: Int
    let channelName: String
    let title: String
    let startTime: Double
    let startStr: String
    let durationMinutes: Int

    var id: String { "\(progIdx)-\(Int(startTime))" }

    enum CodingKeys: String, CodingKey {
        case title
        case progIdx = "prog_idx"
        case channelName = "channel_name"
        case startTime = "start_time"
        case startStr = "start_str"
        case durationMinutes = "duration_minutes"
    }
}

struct TimerCreateResponse: Codable, Sendable {
    let success: Bool
    let message: String
    let timer: TimerItem?
    let conflict: Bool?
    let alternatives: [TimerAlternative]?
}

// MARK: - /api/power & /api/auth & Generic Responses

struct PowerStatusResponse: Codable, Sendable {
    let success: Bool
    let power: PowerStatus
}

struct PowerStatus: Codable, Sendable {
    let lanIface: String?
    let macAddress: String?
    let powerWakeup: String?
    let wolMode: String?
    let rtcSupported: Bool?
    let logindConfigured: Bool?
    let sleepHookInstalled: Bool?
    let wolServiceInstalled: Bool?

    enum CodingKeys: String, CodingKey {
        case lanIface = "lan_iface"
        case macAddress = "mac_address"
        case powerWakeup = "power_wakeup"
        case wolMode = "wol_mode"
        case rtcSupported = "rtc_supported"
        case logindConfigured = "logind_configured"
        case sleepHookInstalled = "sleep_hook_installed"
        case wolServiceInstalled = "wol_service_installed"
    }
}

struct AuthStatusResponse: Codable, Sendable {
    let success: Bool
    let authEnabled: Bool

    enum CodingKeys: String, CodingKey {
        case success
        case authEnabled = "auth_enabled"
    }
}

struct StreamTokenResponse: Codable, Sendable {
    let success: Bool
    let token: String
}

struct BasicAPIResponse: Codable, Sendable {
    let success: Bool
    let message: String?
}

struct FavoriteToggleResponse: Codable, Sendable {
    let success: Bool
    let progIdx: Int
    let isFavorite: Bool

    enum CodingKeys: String, CodingKey {
        case success
        case progIdx = "prog_idx"
        case isFavorite = "is_favorite"
    }
}
