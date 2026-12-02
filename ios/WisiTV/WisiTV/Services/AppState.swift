import AVFoundation
import Combine
import Foundation
import MediaPlayer

enum ToastLevel: Sendable {
    case info, success, error
}

struct ToastBanner: Equatable, Sendable {
    let id = UUID()
    let text: String
    let level: ToastLevel
}

@MainActor
final class AppState: ObservableObject {
    private enum StorageKeys {
        static let host = "wisi_server_host"
        static let port = "wisi_server_port"
        static let useHTTPS = "wisi_server_https"
        static let allowUntrustedHTTPS = "wisi_allow_untrusted_https"
        static let streamFormat = "wisi_stream_format"
        static let lastProgIdx = "wisi_last_prog_idx"
        static let serverMac = "wisi_server_mac"
    }

    let api = WisiAPIClient()
    let player = AVPlayer()

    // Server Connection Config
    @Published var serverHost: String
    @Published var serverPort: Int
    @Published var useHTTPS: Bool
    @Published var allowUntrustedHTTPS: Bool
    @Published var savedServerMAC: String

    // App & Auth State
    @Published var serverReachable = false
    @Published var authRequired = false
    @Published var authError: String?
    @Published var streamToken = ""
    @Published var toast: ToastBanner?

    // Live TV & Channel State
    @Published var status: ServerStatus?
    @Published var powerStatus: PowerStatus?
    @Published var channels: [ChannelItem] = []
    @Published var activeProgIdx: Int?
    @Published var activeRecordingFilename: String?
    @Published var selectedFormat: StreamFormat
    @Published var selectedAudioIndex: Int = 0
    @Published var isLoadingStream = false

    // Filter & Search
    @Published var searchText = ""
    @Published var channelFilter: ChannelFilter = .all

    // EPG, Recordings, Timers
    @Published var epgByServiceId: [Int: [EpgEventItem]] = [:]
    @Published var recordings: [RecordingItem] = []
    @Published var timers: [TimerItem] = []

    private var pollTask: Task<Void, Never>?
    private var toastTask: Task<Void, Never>?
    private var remoteCommandsConfigured = false

    init() {
        let defaults = UserDefaults.standard
        let host = defaults.string(forKey: StorageKeys.host) ?? "192.168.179.2"
        let port = defaults.object(forKey: StorageKeys.port) as? Int ?? 8888
        let https = defaults.bool(forKey: StorageKeys.useHTTPS)
        let allowUntrusted = defaults.object(forKey: StorageKeys.allowUntrustedHTTPS) as? Bool ?? true
        let fmtRaw = defaults.string(forKey: StorageKeys.streamFormat) ?? StreamFormat.ts.rawValue
        let mac = defaults.string(forKey: StorageKeys.serverMac) ?? ""

        self.serverHost = host
        self.serverPort = port
        self.useHTTPS = https
        self.allowUntrustedHTTPS = allowUntrusted
        self.selectedFormat = StreamFormat(rawValue: fmtRaw) ?? .ts
        self.savedServerMAC = mac

        self.player.allowsExternalPlayback = true
        self.player.isMuted = false
        self.player.volume = 1.0
        self.player.automaticallyWaitsToMinimizeStalling = true

        syncClientConfiguration()
        configureRemoteCommands()
    }

    var activeChannel: ChannelItem? {
        guard let activeProgIdx else { return nil }
        return channels.first { $0.progIdx == activeProgIdx }
    }

    var filteredChannels: [ChannelItem] {
        channels.filter { ch in
            switch channelFilter {
            case .all: break
            case .favorites: if !ch.isFavorite { return false }
            case .tv: if ch.isRadio { return false }
            case .radio: if !ch.isRadio { return false }
            case .fta: if !ch.fta { return false }
            }
            let query = searchText.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            if query.isEmpty { return true }
            return ch.name.lowercased().contains(query)
                || ch.currentShow.lowercased().contains(query)
                || String(ch.lcn) == query
        }
    }

    var audioTracks: [AudioTrack] {
        guard let activeProgIdx, status?.streaming.progIdx == activeProgIdx else { return [] }
        return status?.streaming.audioTracks ?? []
    }

    func syncClientConfiguration() {
        let defaults = UserDefaults.standard
        defaults.set(serverHost, forKey: StorageKeys.host)
        defaults.set(serverPort, forKey: StorageKeys.port)
        defaults.set(useHTTPS, forKey: StorageKeys.useHTTPS)
        defaults.set(allowUntrustedHTTPS, forKey: StorageKeys.allowUntrustedHTTPS)
        defaults.set(selectedFormat.rawValue, forKey: StorageKeys.streamFormat)
        defaults.set(savedServerMAC, forKey: StorageKeys.serverMac)

        api.updateEndpoint(ServerEndpoint(
            host: serverHost,
            port: serverPort,
            useHTTPS: useHTTPS,
            displayName: serverHost
        ))
        api.allowUntrustedLocalHTTPS = allowUntrustedHTTPS
    }

    func applyDiscoveredServer(_ ep: ServerEndpoint) {
        serverHost = ep.host
        serverPort = ep.port
        useHTTPS = ep.useHTTPS
        syncClientConfiguration()
        Task { await bootstrap() }
    }

    func startPolling() {
        guard pollTask == nil else { return }
        pollTask = Task { [weak self] in
            await self?.bootstrap()
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: 3_000_000_000)
                guard let self, !Task.isCancelled else { break }
                await self.refreshStatusOnly()
            }
        }
    }

    func stopPolling() {
        pollTask?.cancel()
        pollTask = nil
    }

    func showToast(_ text: String, level: ToastLevel = .info) {
        toastTask?.cancel()
        toast = ToastBanner(text: text, level: level)
        toastTask = Task {
            try? await Task.sleep(nanoseconds: 3_000_000_000)
            if !Task.isCancelled {
                toast = nil
            }
        }
    }

    func bootstrap() async {
        syncClientConfiguration()
        do {
            let auth = try await api.fetchAuthStatus()
            serverReachable = true
            if auth.authEnabled {
                do {
                    streamToken = try await api.fetchStreamToken()
                    authRequired = false
                    authError = nil
                } catch WisiAPIError.authRequired {
                    authRequired = true
                    return
                }
            } else {
                authRequired = false
                streamToken = ""
            }
            async let stReq: Void = refreshStatusOnly()
            async let chReq: Void = loadChannels()
            async let recReq: Void = loadRecordings()
            async let timReq: Void = loadTimers()
            async let pwrReq: Void = loadPowerStatus()
            await stReq
            await chReq
            await recReq
            await timReq
            await pwrReq
        } catch WisiAPIError.authRequired {
            serverReachable = true
            authRequired = true
        } catch {
            serverReachable = false
        }
    }

    func login(password: String) async {
        authError = nil
        do {
            _ = try await api.login(password: password)
            authRequired = false
            showToast("Erfolgreich angemeldet", level: .success)
            await bootstrap()
        } catch {
            authError = error.localizedDescription
        }
    }

    func refreshStatusOnly() async {
        do {
            let next = try await api.fetchStatus()
            status = next
            serverReachable = true
            authRequired = false
            updateNowPlayingInfo()
        } catch WisiAPIError.authRequired {
            authRequired = true
        } catch {
            serverReachable = false
        }
    }

    func loadChannels(forceRefreshFromDongle: Bool = false) async {
        do {
            if forceRefreshFromDongle {
                _ = try await api.refreshChannels()
            }
            channels = try await api.fetchChannels()
        } catch {
            if forceRefreshFromDongle {
                showToast(error.localizedDescription, level: .error)
            }
        }
    }

    func toggleFavorite(_ channel: ChannelItem) async {
        do {
            let resp = try await api.toggleFavorite(progIdx: channel.progIdx)
            channels = channels.map { item in
                guard item.progIdx == channel.progIdx else { return item }
                return ChannelItem(
                    progIdx: item.progIdx,
                    progIdxHex: item.progIdxHex,
                    serviceId: item.serviceId,
                    tsId: item.tsId,
                    freq: item.freq,
                    pol: item.pol,
                    sym: item.sym,
                    lcn: item.lcn,
                    name: item.name,
                    fta: item.fta,
                    isRadio: item.isRadio,
                    isEncrypted: item.isEncrypted,
                    chType: item.chType,
                    isFavorite: resp.isFavorite,
                    currentShow: item.currentShow,
                    currentTime: item.currentTime,
                    nextShow: item.nextShow,
                    showProgress: item.showProgress,
                    showRemainingMin: item.showRemainingMin
                )
            }
            showToast(resp.isFavorite ? "Zu Favoriten hinzugefügt" : "Aus Favoriten entfernt")
        } catch {
            showToast(error.localizedDescription, level: .error)
        }
    }

    // MARK: - Playback (AVPlayer + AirPlay + PiP + Audio Unmuted)

    func playChannel(_ channel: ChannelItem, resetAudio: Bool = true) async {
        isLoadingStream = true
        defer { isLoadingStream = false }

        if resetAudio && activeProgIdx != channel.progIdx {
            selectedAudioIndex = 0
        }
        activeProgIdx = channel.progIdx
        activeRecordingFilename = nil
        UserDefaults.standard.set(channel.progIdx, forKey: StorageKeys.lastProgIdx)

        do {
            let auth = try await api.fetchAuthStatus()
            if auth.authEnabled {
                streamToken = try await api.fetchStreamToken()
            }
        } catch {}

        guard let url = api.liveHLSURL(
            progIdx: channel.progIdx,
            format: selectedFormat,
            audioIndex: selectedAudioIndex,
            streamToken: streamToken
        ) else {
            showToast("Ungültige Stream-URL", level: .error)
            return
        }

        let item = AVPlayerItem(url: url)
        item.preferredForwardBufferDuration = 2.0
        player.isMuted = false
        player.volume = 1.0
        player.replaceCurrentItem(with: item)
        player.play()
        updateNowPlayingInfo(channelOverride: channel)
        showToast("Starte \(channel.name)...", level: .info)

        Task {
            try? await Task.sleep(nanoseconds: 1_000_000_000)
            await self.refreshStatusOnly()
        }
    }

    func playRecording(_ rec: RecordingItem) async {
        isLoadingStream = true
        defer { isLoadingStream = false }
        activeProgIdx = nil
        activeRecordingFilename = rec.filename

        do {
            let auth = try await api.fetchAuthStatus()
            if auth.authEnabled {
                streamToken = try await api.fetchStreamToken()
            }
        } catch {}

        guard let url = api.recordingPlaybackURL(item: rec, streamToken: streamToken) else {
            showToast("Aufnahme-URL ungültig", level: .error)
            return
        }
        let item = AVPlayerItem(url: url)
        player.isMuted = false
        player.volume = 1.0
        player.replaceCurrentItem(with: item)
        player.play()
        updateNowPlayingInfo(titleOverride: rec.filename)
        showToast("Spiele Aufnahme: \(rec.filename)")
    }

    func stopPlayback(stopServerStream: Bool = true) async {
        player.pause()
        player.replaceCurrentItem(with: nil)
        activeProgIdx = nil
        activeRecordingFilename = nil
        MPNowPlayingInfoCenter.default().nowPlayingInfo = nil
        if stopServerStream {
            do {
                let res = try await api.stopStream()
                if let msg = res.message { showToast(msg) }
            } catch {
                showToast(error.localizedDescription, level: .error)
            }
        }
    }

    func zapChannel(delta: Int) async {
        let list = filteredChannels.isEmpty ? channels : filteredChannels
        guard !list.isEmpty else { return }
        let idx = list.firstIndex(where: { $0.progIdx == activeProgIdx }) ?? 0
        let targetIdx = (idx + delta + list.count) % list.count
        await playChannel(list[targetIdx])
    }

    func switchStreamFormat(_ nextFormat: StreamFormat) async {
        selectedFormat = nextFormat
        syncClientConfiguration()
        if let ch = activeChannel {
            await playChannel(ch, resetAudio: false)
        }
    }

    func switchAudioTrack(_ audioIndex: Int) async {
        selectedAudioIndex = audioIndex
        if let ch = activeChannel {
            await playChannel(ch, resetAudio: false)
        }
    }

    // MARK: - Recording & Timeshift

    func toggleInstantRecording() async {
        do {
            if status?.recording.active == true {
                let res = try await api.stopRecording()
                showToast(res.message ?? "Aufnahme beendet", level: res.success ? .success : .error)
            } else {
                guard let progIdx = activeProgIdx else {
                    showToast("Bitte erst einen Live-Sender starten.", level: .error)
                    return
                }
                let res = try await api.startRecording(progIdx: progIdx)
                showToast(res.message ?? "Aufnahme gestartet", level: res.success ? .success : .error)
            }
            await refreshStatusOnly()
            await loadRecordings()
        } catch {
            showToast(error.localizedDescription, level: .error)
        }
    }

    func saveTimeshift() async {
        do {
            let res = try await api.saveTimeshift()
            showToast(res.message ?? "Timeshift gesichert", level: res.success ? .success : .error)
            await loadRecordings()
        } catch {
            showToast(error.localizedDescription, level: .error)
        }
    }

    // MARK: - EPG / Recordings / Timers / Power

    func loadEPG(forceRefresh: Bool = false) async {
        do {
            if forceRefresh {
                let msg = try await api.refreshEPG()
                if let text = msg.message { showToast(text, level: .info) }
            }
            let raw = try await api.fetchEPG()
            var parsed = [Int: [EpgEventItem]]()
            for (k, v) in raw {
                if let sid = Int(k) {
                    parsed[sid] = v
                }
            }
            epgByServiceId = parsed
        } catch {
            showToast(error.localizedDescription, level: .error)
        }
    }

    func loadRecordings() async {
        do {
            recordings = try await api.fetchRecordings()
        } catch {}
    }

    func deleteRecording(_ item: RecordingItem) async {
        do {
            let res = try await api.deleteRecording(filename: item.filename)
            showToast(res.message ?? "Aufnahme gelöscht", level: res.success ? .success : .error)
            await loadRecordings()
        } catch {
            showToast(error.localizedDescription, level: .error)
        }
    }

    func loadTimers() async {
        do {
            timers = try await api.fetchTimers()
        } catch {}
    }

    func deleteTimer(_ timer: TimerItem) async {
        do {
            let res = try await api.deleteTimer(timerId: timer.id)
            showToast(res.message ?? "Timer gelöscht", level: .success)
            await loadTimers()
        } catch {
            showToast(error.localizedDescription, level: .error)
        }
    }

    func loadPowerStatus() async {
        do {
            let pwr = try await api.fetchPowerStatus()
            powerStatus = pwr
            if let mac = pwr.macAddress, !mac.isEmpty {
                savedServerMAC = mac
                UserDefaults.standard.set(mac, forKey: StorageKeys.serverMac)
            }
        } catch {}
    }

    func suspendServer(force: Bool = false) async {
        do {
            let res = try await api.suspendServer(force: force)
            showToast(res.message ?? "Server wechselt in Energie sparen", level: res.success ? .success : .error)
        } catch {
            showToast(error.localizedDescription, level: .error)
        }
    }

    func wakeServer() async {
        let mac = powerStatus?.macAddress?.isEmpty == false ? (powerStatus?.macAddress ?? "") : savedServerMAC
        guard !mac.isEmpty else {
            showToast("MAC-Adresse noch unbekannt – einmal bei laufendem Server verbinden oder eintragen.", level: .error)
            return
        }
        let (_, msg) = await api.sendWakeOnLAN(macAddress: mac, host: serverHost, tcpWakePort: serverPort)
        showToast(msg, level: .info)
        try? await Task.sleep(nanoseconds: 3_000_000_000)
        await bootstrap()
    }

    // MARK: - Lock Screen / Control Center Now Playing

    private func configureRemoteCommands() {
        guard !remoteCommandsConfigured else { return }
        remoteCommandsConfigured = true
        let center = MPRemoteCommandCenter.shared()
        center.playCommand.addTarget { [weak self] _ in
            Task { @MainActor in self?.player.play() }
            return .success
        }
        center.pauseCommand.addTarget { [weak self] _ in
            Task { @MainActor in self?.player.pause() }
            return .success
        }
        center.nextTrackCommand.addTarget { [weak self] _ in
            Task { @MainActor in await self?.zapChannel(delta: 1) }
            return .success
        }
        center.previousTrackCommand.addTarget { [weak self] _ in
            Task { @MainActor in await self?.zapChannel(delta: -1) }
            return .success
        }
    }

    private func updateNowPlayingInfo(channelOverride: ChannelItem? = nil, titleOverride: String? = nil) {
        var info = [String: Any]()
        if let titleOverride {
            info[MPMediaItemPropertyTitle] = titleOverride
            info[MPMediaItemPropertyArtist] = "WISI OR S2D Aufnahme"
        } else if let ch = channelOverride ?? activeChannel {
            let showTitle = status?.streaming.epgNow?.currentShow
            let title = (showTitle?.isEmpty == false ? showTitle : nil) ?? ch.name
            info[MPMediaItemPropertyTitle] = title
            info[MPMediaItemPropertyArtist] = ch.name
            info[MPNowPlayingInfoPropertyIsLiveStream] = true
        } else {
            return
        }
        MPNowPlayingInfoCenter.default().nowPlayingInfo = info
    }
}
