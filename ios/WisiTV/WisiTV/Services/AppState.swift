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

private final class LocalTSRecorder: @unchecked Sendable {
    private let lock = NSLock()
    private var handle: FileHandle?
    private(set) var activeURL: URL?
    private(set) var bytesWritten: Int64 = 0

    var isRecording: Bool {
        lock.lock()
        defer { lock.unlock() }
        return handle != nil
    }

    func start(channelName: String) throws -> URL {
        lock.lock()
        defer { lock.unlock() }
        stopLocked()

        let dir = Self.recordingsDirectory()
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)

        let cleanName = channelName
            .replacingOccurrences(of: "/", with: "-")
            .replacingOccurrences(of: ":", with: "-")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        let fmt = DateFormatter()
        fmt.locale = Locale(identifier: "en_US_POSIX")
        fmt.dateFormat = "yyyyMMdd_HHmmss"
        let fname = "\(cleanName.isEmpty ? "WISI" : cleanName)_\(fmt.string(from: Date())).ts"
        let url = dir.appendingPathComponent(fname)
        FileManager.default.createFile(atPath: url.path, contents: nil)
        let fh = try FileHandle(forWritingTo: url)
        handle = fh
        activeURL = url
        bytesWritten = 0
        return url
    }

    func append(_ data: Data) {
        guard !data.isEmpty else { return }
        lock.lock()
        if let fh = handle {
            try? fh.write(contentsOf: data)
            bytesWritten += Int64(data.count)
        }
        lock.unlock()
    }

    func stop() -> URL? {
        lock.lock()
        defer { lock.unlock() }
        return stopLocked()
    }

    private func stopLocked() -> URL? {
        let finishedURL = activeURL
        if let fh = handle {
            try? fh.synchronize()
            try? fh.close()
        }
        handle = nil
        activeURL = nil
        bytesWritten = 0
        return finishedURL
    }

    static func recordingsDirectory() -> URL {
        let docs = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask).first
            ?? FileManager.default.temporaryDirectory
        return docs.appendingPathComponent("Recordings", isDirectory: true)
    }

    static func listRecordings() -> [LocalRecordingItem] {
        let dir = recordingsDirectory()
        guard let urls = try? FileManager.default.contentsOfDirectory(
            at: dir,
            includingPropertiesForKeys: [.fileSizeKey, .creationDateKey],
            options: [.skipsHiddenFiles]
        ) else {
            return []
        }
        return urls
            .filter { $0.pathExtension.lowercased() == "ts" }
            .compactMap { url in
                let vals = try? url.resourceValues(forKeys: [.fileSizeKey, .creationDateKey])
                let size = Int64(vals?.fileSize ?? 0)
                let date = vals?.creationDate ?? Date.distantPast
                return LocalRecordingItem(url: url, filename: url.lastPathComponent, sizeBytes: size, createdAt: date)
            }
            .sorted { $0.createdAt > $1.createdAt }
    }
}

@MainActor
final class AppState: ObservableObject {
    private enum StorageKeys {
        static let directHost = "wisi_direct_host"
        static let directTCPPort = "wisi_direct_tcp_port"
        static let directUDPPort = "wisi_direct_udp_port"
        static let aesHexKey = "wisi_aes_hex_key"
        static let playbackMode = "wisi_playback_mode"
        static let bufferPreset = "wisi_buffer_preset"
        static let favorites = "wisi_local_favorites"
        static let host = "wisi_server_host"
        static let port = "wisi_server_port"
        static let useHTTPS = "wisi_server_https"
        static let allowUntrustedHTTPS = "wisi_allow_untrusted_https"
        static let companionEnabled = "wisi_companion_enabled"
        static let streamFormat = "wisi_stream_format"
        static let lastProgIdx = "wisi_last_prog_idx"
        static let serverMac = "wisi_server_mac"
    }

    // Core Services: Direct Binary Protocol + Local AES Decryptor + Local Player
    let directClient = WisiDirectClient()
    let localTSServer = LocalTSStreamServer()
    let vlcController = VLCPlayerController()
    private let localRecorder = LocalTSRecorder()

    // Optional Companion Server API (Recordings archive, scheduled Timers, WoL, HLS AirPlay/PiP)
    let api = WisiAPIClient()
    let player = AVPlayer()

    // Direct Dongle / Proxy Config
    @Published var directHost: String
    @Published var directTCPPort: UInt16
    @Published var directUDPPort: UInt16
    @Published var aesHexKey: String
    @Published var playbackMode: PlaybackMode
    @Published var bufferPreset: DirectBufferPreset

    // Direct Protocol Live State
    @Published var directConnected = false
    @Published var directError: String?
    @Published var directInfo = DirectDongleInfo()
    @Published var directSignal = SignalInfo(locked: false, strength: 0, quality: 0)
    @Published var directStats = DirectStreamStats()
    @Published var localFavorites: Set<Int>
    @Published var localRecordings: [LocalRecordingItem] = []
    @Published var isLocalRecording = false
    @Published var localRecordingFilename: String = ""
    @Published var localRecordingBytes: Int64 = 0
    @Published var epgFetchProgressText: String?

    // Optional Companion Server Config
    @Published var companionEnabled: Bool
    @Published var serverHost: String
    @Published var serverPort: Int
    @Published var useHTTPS: Bool
    @Published var allowUntrustedHTTPS: Bool
    @Published var savedServerMAC: String

    // Companion & Auth State
    @Published var serverReachable = false
    @Published var authRequired = false
    @Published var authError: String?
    @Published var streamToken = ""
    @Published var toast: ToastBanner?

    // Channels & Playback State
    @Published var status: ServerStatus?
    @Published var powerStatus: PowerStatus?
    @Published var channels: [ChannelItem] = []
    @Published var activeProgIdx: Int?
    @Published var activeRecordingFilename: String?
    @Published var activeLocalRecordingURL: URL?
    @Published var selectedFormat: StreamFormat
    @Published var selectedAudioIndex: Int = 0
    @Published var isLoadingStream = false

    // Filter & Search
    @Published var searchText = ""
    @Published var channelFilter: ChannelFilter = .all

    // EPG, Companion Recordings & Timers
    @Published var epgByServiceId: [Int: [EpgEventItem]] = [:]
    @Published var recordings: [RecordingItem] = []
    @Published var timers: [TimerItem] = []

    private var pollTask: Task<Void, Never>?
    private var toastTask: Task<Void, Never>?
    private var epgScanTask: Task<Void, Never>?
    private var remoteCommandsConfigured = false
    private var cancellables = Set<AnyCancellable>()

    init() {
        let defaults = UserDefaults.standard
        let dHost = defaults.string(forKey: StorageKeys.directHost)
            ?? defaults.string(forKey: StorageKeys.host)
            ?? "192.168.179.2"
        let dTCP = UInt16(clamping: defaults.object(forKey: StorageKeys.directTCPPort) as? Int ?? Int(WisiProtocol.defaultTCPPort))
        let dUDP = UInt16(clamping: defaults.object(forKey: StorageKeys.directUDPPort) as? Int ?? Int(WisiProtocol.defaultUDPPort))
        let hexKey = defaults.string(forKey: StorageKeys.aesHexKey) ?? WisiTSDecryptor.defaultHexKey
        let modeRaw = defaults.string(forKey: StorageKeys.playbackMode) ?? PlaybackMode.direct.rawValue
        let bufRaw = defaults.object(forKey: StorageKeys.bufferPreset) as? Int ?? DirectBufferPreset.balanced.rawValue
        let favRaw = (defaults.array(forKey: StorageKeys.favorites) as? [Int]) ?? []

        let host = defaults.string(forKey: StorageKeys.host) ?? dHost
        let port = defaults.object(forKey: StorageKeys.port) as? Int ?? 8888
        let https = defaults.bool(forKey: StorageKeys.useHTTPS)
        let allowUntrusted = defaults.object(forKey: StorageKeys.allowUntrustedHTTPS) as? Bool ?? true
        let compEnabled = defaults.object(forKey: StorageKeys.companionEnabled) as? Bool ?? true
        let fmtRaw = defaults.string(forKey: StorageKeys.streamFormat) ?? StreamFormat.ts.rawValue
        let mac = defaults.string(forKey: StorageKeys.serverMac) ?? ""

        self.directHost = dHost
        self.directTCPPort = dTCP == 0 ? WisiProtocol.defaultTCPPort : dTCP
        self.directUDPPort = dUDP == 0 ? WisiProtocol.defaultUDPPort : dUDP
        self.aesHexKey = hexKey
        self.playbackMode = PlaybackMode(rawValue: modeRaw) ?? .direct
        self.bufferPreset = DirectBufferPreset(rawValue: bufRaw) ?? .balanced
        self.localFavorites = Set(favRaw)

        self.companionEnabled = compEnabled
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

        setupDirectCallbacks()
        loadCachedEPGFromDisk()
        reloadLocalRecordings()
        syncClientConfiguration()
        configureRemoteCommands()

        vlcController.objectWillChange
            .sink { [weak self] _ in
                self?.objectWillChange.send()
            }
            .store(in: &cancellables)
    }

    private func setupDirectCallbacks() {
        directClient.onSignalUpdate = { [weak self] sig in
            Task { @MainActor [weak self] in
                self?.directSignal = sig
            }
        }
        directClient.onConnectionDrop = { [weak self] in
            Task { @MainActor [weak self] in
                self?.directConnected = false
            }
        }
    }

    var isAnyTargetConnected: Bool {
        directConnected || (playbackMode == .serverHLS && serverReachable && status?.connected == true)
    }

    var effectiveSignal: SignalInfo {
        if directConnected && (directSignal.quality > 0 || directSignal.strength > 0 || directSignal.locked) {
            return directSignal
        }
        if let srvSig = status?.signal, serverReachable {
            return srvSig
        }
        return directSignal
    }

    var usingVLCPlayer: Bool {
        if activeLocalRecordingURL != nil { return true }
        return playbackMode == .direct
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
        if usingVLCPlayer {
            return vlcController.playerTracks
        }
        guard let activeProgIdx, status?.streaming.progIdx == activeProgIdx else { return [] }
        return status?.streaming.audioTracks ?? []
    }

    func syncClientConfiguration() {
        let defaults = UserDefaults.standard
        defaults.set(directHost, forKey: StorageKeys.directHost)
        defaults.set(Int(directTCPPort), forKey: StorageKeys.directTCPPort)
        defaults.set(Int(directUDPPort), forKey: StorageKeys.directUDPPort)
        defaults.set(aesHexKey, forKey: StorageKeys.aesHexKey)
        defaults.set(playbackMode.rawValue, forKey: StorageKeys.playbackMode)
        defaults.set(bufferPreset.rawValue, forKey: StorageKeys.bufferPreset)
        defaults.set(Array(localFavorites).sorted(), forKey: StorageKeys.favorites)

        defaults.set(companionEnabled, forKey: StorageKeys.companionEnabled)
        defaults.set(serverHost, forKey: StorageKeys.host)
        defaults.set(serverPort, forKey: StorageKeys.port)
        defaults.set(useHTTPS, forKey: StorageKeys.useHTTPS)
        defaults.set(allowUntrustedHTTPS, forKey: StorageKeys.allowUntrustedHTTPS)
        defaults.set(selectedFormat.rawValue, forKey: StorageKeys.streamFormat)
        defaults.set(savedServerMAC, forKey: StorageKeys.serverMac)

        directClient.configure(
            host: directHost,
            tcpPort: directTCPPort,
            udpPort: directUDPPort,
            hexKey: aesHexKey
        )

        api.updateEndpoint(ServerEndpoint(
            host: serverHost,
            port: serverPort,
            useHTTPS: useHTTPS,
            displayName: serverHost
        ))
        api.allowUntrustedLocalHTTPS = allowUntrustedHTTPS
    }

    func applyDiscoveredTarget(_ target: DirectTargetEndpoint) {
        directHost = target.host
        directTCPPort = target.tcpPort
        directUDPPort = target.udpPort
        if target.hasCompanionHTTP {
            serverHost = target.host
            companionEnabled = true
        }
        syncClientConfiguration()
        Task { await bootstrap() }
    }

    func applyDiscoveredServer(_ ep: ServerEndpoint) {
        serverHost = ep.host
        serverPort = ep.port
        useHTTPS = ep.useHTTPS
        companionEnabled = true
        if directHost.isEmpty {
            directHost = ep.host
        }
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
                if self.companionEnabled {
                    await self.refreshStatusOnly()
                }
                if self.usingVLCPlayer {
                    self.vlcController.refreshAudioTracks()
                }
                self.updateNowPlayingInfo()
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
        reloadLocalRecordings()

        // 1. Direktes binäres Protokoll (TCP :8802) zuerst verbinden – unabhängig von Web-UI
        do {
            let (info, sig) = try await directClient.connectAndFetchInfo()
            directInfo = info
            directSignal = sig
            directConnected = true
            directError = nil
            await loadChannelsDirect()
        } catch {
            directConnected = false
            directError = error.localizedDescription
        }

        // 2. Optionalen Server-Companion (nur für Server-Timer, Archiv & WoL) prüfen
        if companionEnabled {
            await bootstrapCompanion()
        } else {
            serverReachable = false
            authRequired = false
        }
    }

    private func bootstrapCompanion() async {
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
            async let recReq: Void = loadRecordings()
            async let timReq: Void = loadTimers()
            async let pwrReq: Void = loadPowerStatus()
            await stReq
            await recReq
            await timReq
            await pwrReq

            if channels.isEmpty {
                await loadChannels(forceRefreshFromDongle: false)
            }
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
            showToast("Erfolgreich am Server angemeldet", level: .success)
            await bootstrapCompanion()
        } catch {
            authError = error.localizedDescription
        }
    }

    func refreshStatusOnly() async {
        guard companionEnabled else { return }
        do {
            let next = try await api.fetchStatus()
            status = next
            serverReachable = true
            authRequired = false
        } catch WisiAPIError.authRequired {
            authRequired = true
        } catch {
            serverReachable = false
        }
    }

    func loadChannelsDirect() async {
        do {
            let directList = try await directClient.fetchChannels(favorites: localFavorites)
            if !directList.isEmpty {
                channels = enrichChannelsWithLocalEPG(directList)
                saveChannelListCache(directList)
            }
        } catch {
            directError = error.localizedDescription
            if channels.isEmpty {
                loadChannelListCache()
            }
        }
    }

    func loadChannels(forceRefreshFromDongle: Bool = false) async {
        if playbackMode == .direct || directConnected {
            await loadChannelsDirect()
            if !channels.isEmpty { return }
        }
        guard companionEnabled else { return }
        do {
            if forceRefreshFromDongle {
                _ = try await api.refreshChannels()
            }
            let fetched = try await api.fetchChannels()
            channels = fetched.map { item in
                var copy = item
                if localFavorites.contains(item.progIdx) {
                    copy.isFavorite = true
                }
                return copy
            }
        } catch {
            if forceRefreshFromDongle {
                showToast(error.localizedDescription, level: .error)
            }
        }
    }

    func toggleFavorite(_ channel: ChannelItem) async {
        if localFavorites.contains(channel.progIdx) {
            localFavorites.remove(channel.progIdx)
        } else {
            localFavorites.insert(channel.progIdx)
        }
        let nowFav = localFavorites.contains(channel.progIdx)
        UserDefaults.standard.set(Array(localFavorites).sorted(), forKey: StorageKeys.favorites)

        channels = channels.map { item in
            guard item.progIdx == channel.progIdx else { return item }
            var updated = item
            updated.isFavorite = nowFav
            return updated
        }
        showToast(nowFav ? "Zu Favoriten hinzugefügt" : "Aus Favoriten entfernt")

        if companionEnabled && serverReachable {
            _ = try? await api.toggleFavorite(progIdx: channel.progIdx)
        }
    }

    // MARK: - Playback: Direct Local Decrypt (MobileVLCKit) vs Optional Server HLS (AVPlayer)

    func playChannel(_ channel: ChannelItem, resetAudio: Bool = true) async {
        if playbackMode == .direct {
            await playChannelDirect(channel)
            return
        }
        await playChannelViaServerHLS(channel, resetAudio: resetAudio)
    }

    private func playChannelDirect(_ channel: ChannelItem) async {
        isLoadingStream = true
        defer { isLoadingStream = false }

        stopAnyPlaybackInternal(stopServerStream: false)

        activeProgIdx = channel.progIdx
        activeRecordingFilename = nil
        activeLocalRecordingURL = nil
        selectedAudioIndex = 0
        directStats = DirectStreamStats(progIdx: channel.progIdx)
        UserDefaults.standard.set(channel.progIdx, forKey: StorageKeys.lastProgIdx)

        do {
            syncClientConfiguration()
            _ = try await localTSServer.start()
            let (_, streamURL) = localTSServer.beginNewStreamSession()
            guard let localURL = streamURL else {
                showToast("Lokaler Stream-Server nicht bereit", level: .error)
                return
            }

            let recorder = localRecorder
            let tsServer = localTSServer

            directClient.startUDPStream(
                progIdx: channel.progIdx,
                onDecryptedTS: { chunk in
                    tsServer.pushDecryptedTS(chunk)
                    if recorder.isRecording {
                        recorder.append(chunk)
                    }
                },
                onStats: { [weak self] stats in
                    Task { @MainActor [weak self] in
                        guard let self, self.activeProgIdx == stats.progIdx else { return }
                        self.directStats = stats
                        if self.isLocalRecording {
                            self.localRecordingBytes = recorder.bytesWritten
                        }
                    }
                },
                onError: { [weak self] errMsg in
                    Task { @MainActor [weak self] in
                        self?.directConnected = false
                        self?.directError = errMsg
                        self?.showToast("Direkt-Stream: \(errMsg)", level: .error)
                    }
                }
            )

            directConnected = true
            vlcController.play(url: localURL, networkCachingMs: bufferPreset.rawValue)
            updateNowPlayingInfo(channelOverride: channel)
            showToast("Lokal entschlüsselt: \(channel.name)", level: .info)

            // Nach Tune EPG dieses Senders frisch direkt vom Dongle holen
            Task {
                try? await Task.sleep(nanoseconds: 1_500_000_000)
                if self.activeProgIdx == channel.progIdx {
                    if let evs = try? await self.directClient.fetchEPG(for: channel.progIdx), !evs.isEmpty {
                        self.epgByServiceId[channel.serviceId] = Self.pruneAndSortEvents(evs)
                        self.channels = self.enrichChannelsWithLocalEPG(self.channels)
                        self.saveEPGCacheToDisk()
                    }
                }
            }
        } catch {
            showToast(error.localizedDescription, level: .error)
        }
    }

    private func playChannelViaServerHLS(_ channel: ChannelItem, resetAudio: Bool) async {
        isLoadingStream = true
        defer { isLoadingStream = false }

        stopAnyPlaybackInternal(stopServerStream: false)

        if resetAudio && activeProgIdx != channel.progIdx {
            selectedAudioIndex = 0
        }
        activeProgIdx = channel.progIdx
        activeRecordingFilename = nil
        activeLocalRecordingURL = nil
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
        showToast("Starte Server-HLS: \(channel.name)…", level: .info)

        Task {
            try? await Task.sleep(nanoseconds: 1_000_000_000)
            await self.refreshStatusOnly()
        }
    }

    func playLocalRecording(_ rec: LocalRecordingItem) {
        stopAnyPlaybackInternal(stopServerStream: true)
        activeProgIdx = nil
        activeRecordingFilename = rec.filename
        activeLocalRecordingURL = rec.url
        vlcController.play(url: rec.url, networkCachingMs: 300)
        updateNowPlayingInfo(titleOverride: rec.filename)
        showToast("Spiele lokale Aufnahme: \(rec.filename)")
    }

    func playRecording(_ rec: RecordingItem) async {
        isLoadingStream = true
        defer { isLoadingStream = false }
        stopAnyPlaybackInternal(stopServerStream: false)

        activeProgIdx = nil
        activeRecordingFilename = rec.filename
        activeLocalRecordingURL = nil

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
        showToast("Spiele Server-Aufnahme: \(rec.filename)")
    }

    private func stopAnyPlaybackInternal(stopServerStream: Bool) {
        if isLocalRecording {
            _ = localRecorder.stop()
            isLocalRecording = false
            localRecordingFilename = ""
            localRecordingBytes = 0
            reloadLocalRecordings()
        }
        directClient.stopUDPStream(sendRelease: true)
        localTSServer.stopAllStreams()
        vlcController.stop()
        player.pause()
        player.replaceCurrentItem(with: nil)
        if stopServerStream && companionEnabled && serverReachable {
            Task { _ = try? await api.stopStream() }
        }
    }

    func stopPlayback(stopServerStream: Bool = true) async {
        stopAnyPlaybackInternal(stopServerStream: stopServerStream)
        activeProgIdx = nil
        activeRecordingFilename = nil
        activeLocalRecordingURL = nil
        directStats = DirectStreamStats()
        MPNowPlayingInfoCenter.default().nowPlayingInfo = nil
        showToast("Wiedergabe gestoppt")
    }

    func zapChannel(delta: Int) async {
        let list = filteredChannels.isEmpty ? channels : filteredChannels
        guard !list.isEmpty else { return }
        let idx = list.firstIndex(where: { $0.progIdx == activeProgIdx }) ?? 0
        let targetIdx = (idx + delta + list.count) % list.count
        await playChannel(list[targetIdx])
    }

    func switchPlaybackMode(_ nextMode: PlaybackMode) async {
        playbackMode = nextMode
        syncClientConfiguration()
        if let ch = activeChannel {
            await playChannel(ch)
        }
    }

    func switchStreamFormat(_ nextFormat: StreamFormat) async {
        selectedFormat = nextFormat
        syncClientConfiguration()
        if playbackMode == .serverHLS, let ch = activeChannel {
            await playChannel(ch, resetAudio: false)
        }
    }

    func switchAudioTrack(_ audioIndex: Int) async {
        selectedAudioIndex = audioIndex
        if usingVLCPlayer {
            vlcController.selectAudioTrack(Int32(audioIndex))
            return
        }
        if let ch = activeChannel {
            await playChannel(ch, resetAudio: false)
        }
    }

    // MARK: - Local iPhone Recording (.ts) & Optional Server Recording

    func toggleLocalRecording() {
        if isLocalRecording {
            let finished = localRecorder.stop()
            isLocalRecording = false
            localRecordingFilename = ""
            localRecordingBytes = 0
            reloadLocalRecordings()
            if let finished {
                showToast("Gespeichert: \(finished.lastPathComponent)", level: .success)
            }
            return
        }

        guard playbackMode == .direct, let ch = activeChannel else {
            showToast("Lokale Aufnahme im Direkt-Modus starten, sobald ein Sender läuft.", level: .error)
            return
        }
        do {
            let url = try localRecorder.start(channelName: ch.name)
            isLocalRecording = true
            localRecordingFilename = url.lastPathComponent
            localRecordingBytes = 0
            showToast("Lokale Aufnahme gestartet: \(url.lastPathComponent)", level: .success)
        } catch {
            showToast("Aufnahme-Fehler: \(error.localizedDescription)", level: .error)
        }
    }

    func reloadLocalRecordings() {
        localRecordings = LocalTSRecorder.listRecordings()
    }

    func deleteLocalRecording(_ item: LocalRecordingItem) {
        if activeLocalRecordingURL == item.url {
            vlcController.stop()
            activeLocalRecordingURL = nil
            activeRecordingFilename = nil
        }
        do {
            try FileManager.default.removeItem(at: item.url)
            reloadLocalRecordings()
            showToast("Lokale Aufnahme gelöscht")
        } catch {
            showToast(error.localizedDescription, level: .error)
        }
    }

    func toggleInstantRecording() async {
        if playbackMode == .direct {
            toggleLocalRecording()
            return
        }
        do {
            if status?.recording.active == true {
                let res = try await api.stopRecording()
                showToast(res.message ?? "Server-Aufnahme beendet", level: res.success ? .success : .error)
            } else {
                guard let progIdx = activeProgIdx else {
                    showToast("Bitte erst einen Live-Sender starten.", level: .error)
                    return
                }
                let res = try await api.startRecording(progIdx: progIdx)
                showToast(res.message ?? "Server-Aufnahme gestartet", level: res.success ? .success : .error)
            }
            await refreshStatusOnly()
            await loadRecordings()
        } catch {
            showToast(error.localizedDescription, level: .error)
        }
    }

    func saveTimeshift() async {
        guard companionEnabled && serverReachable else { return }
        do {
            let res = try await api.saveTimeshift()
            showToast(res.message ?? "Timeshift gesichert", level: res.success ? .success : .error)
            await loadRecordings()
        } catch {
            showToast(error.localizedDescription, level: .error)
        }
    }

    // MARK: - EPG (Direct TCP :8802 Primary + Local Disk Cache)

    func loadEPG(forceRefresh: Bool = false, priorityQuery: String = "") async {
        epgScanTask?.cancel()

        if !forceRefresh {
            loadCachedEPGFromDisk()
            if !epgByServiceId.isEmpty {
                channels = enrichChannelsWithLocalEPG(channels)
                return
            }
        }

        if directConnected {
            let q = priorityQuery.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            var targets = channels.filter { ch in
                if !q.isEmpty {
                    return ch.name.lowercased().contains(q)
                }
                return ch.isFavorite || (!ch.isRadio && ch.fta)
            }
            if targets.isEmpty { targets = channels }
            if q.isEmpty && targets.count > 65 {
                let favs = targets.filter(\.isFavorite)
                let rest = targets.filter { !$0.isFavorite }
                targets = Array((favs + rest).prefix(65))
            }

            let total = targets.count
            if total > 0 {
                var merged = epgByServiceId
                for (index, ch) in targets.enumerated() {
                    if Task.isCancelled { break }
                    epgFetchProgressText = "EPG direkt vom Dongle: \(index + 1)/\(total) (\(ch.name))"
                    if let evs = try? await directClient.fetchEPG(for: ch.progIdx), !evs.isEmpty {
                        merged[ch.serviceId] = Self.pruneAndSortEvents(evs)
                    }
                    if index % 8 == 7 || index == total - 1 {
                        epgByServiceId = merged
                        channels = enrichChannelsWithLocalEPG(channels)
                    }
                }
                epgFetchProgressText = nil
                saveEPGCacheToDisk()
                showToast("EPG für \(merged.count) Sender direkt geladen", level: .success)
                return
            }
        }

        epgFetchProgressText = nil
        if companionEnabled && serverReachable {
            do {
                if forceRefresh {
                    let msg = try await api.refreshEPG()
                    if let text = msg.message { showToast(text, level: .info) }
                }
                let raw = try await api.fetchEPG()
                var parsed = [Int: [EpgEventItem]]()
                for (k, v) in raw {
                    if let sid = Int(k) {
                        parsed[sid] = Self.pruneAndSortEvents(v)
                    }
                }
                epgByServiceId = parsed
                channels = enrichChannelsWithLocalEPG(channels)
                saveEPGCacheToDisk()
            } catch {
                showToast(error.localizedDescription, level: .error)
            }
        }
    }

    func fetchSingleChannelEPGDirect(_ channel: ChannelItem) async -> Bool {
        guard directConnected else { return false }
        if let evs = try? await directClient.fetchEPG(for: channel.progIdx), !evs.isEmpty {
            epgByServiceId[channel.serviceId] = Self.pruneAndSortEvents(evs)
            channels = enrichChannelsWithLocalEPG(channels)
            saveEPGCacheToDisk()
            return true
        }
        return false
    }

    func fetchEPGDetailDirectOrServer(progIdx: Int, eventId: Int) async throws -> String {
        if directConnected {
            let directDesc = try await directClient.fetchEPGDetail(progIdx: progIdx, eventId: eventId)
            if !directDesc.isEmpty {
                return directDesc
            }
        }
        if companionEnabled && serverReachable {
            return try await api.fetchEPGDetail(progIdx: progIdx, eventId: eventId)
        }
        return ""
    }

    private func enrichChannelsWithLocalEPG(_ list: [ChannelItem]) -> [ChannelItem] {
        let now = Date()
        return list.map { ch in
            guard let evs = epgByServiceId[ch.serviceId], !evs.isEmpty else { return ch }
            var copy = ch
            var curEv: EpgEventItem?
            var nextEv: EpgEventItem?
            var progress = 0
            var remMin = 0

            for ev in evs {
                guard let start = ev.startDate, let end = ev.endDate else { continue }
                if start <= now && now < end {
                    curEv = ev
                    let span = max(1.0, end.timeIntervalSince(start))
                    progress = min(100, max(0, Int(((now.timeIntervalSince(start)) / span) * 100.0)))
                    remMin = max(1, Int(ceil(end.timeIntervalSince(now) / 60.0)))
                } else if start >= now && nextEv == nil {
                    nextEv = ev
                    if curEv != nil { break }
                }
            }

            if let curEv {
                copy.currentShow = curEv.displayTitle
                copy.currentTime = "\(curEv.time ?? "") (\(curEv.duration ?? ""))"
                copy.showProgress = progress
                copy.showRemainingMin = remMin
            }
            if let nextEv {
                copy.nextShow = nextEv.displayTitle
            }
            return copy
        }
    }

    private static func pruneAndSortEvents(_ events: [EpgEventItem]) -> [EpgEventItem] {
        let cutoff = Date().addingTimeInterval(-900)
        return events
            .filter { ev in
                if let end = ev.endDate { return end > cutoff }
                return true
            }
            .sorted {
                let d0 = $0.startDate ?? Date.distantFuture
                let d1 = $1.startDate ?? Date.distantFuture
                if d0 != d1 { return d0 < d1 }
                return ($0.eventId ?? 0) < ($1.eventId ?? 0)
            }
    }

    private func cacheFileURL(_ name: String) -> URL {
        let caches = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask).first
            ?? FileManager.default.temporaryDirectory
        return caches.appendingPathComponent(name)
    }

    private func saveChannelListCache(_ list: [ChannelItem]) {
        if let data = try? JSONEncoder().encode(list) {
            try? data.write(to: cacheFileURL("wisi_channels_cache.json"), options: .atomic)
        }
    }

    private func loadChannelListCache() {
        guard let data = try? Data(contentsOf: cacheFileURL("wisi_channels_cache.json")),
              let decoded = try? JSONDecoder().decode([ChannelItem].self, from: data) else {
            return
        }
        channels = enrichChannelsWithLocalEPG(decoded.map {
            var c = $0
            c.isFavorite = localFavorites.contains($0.progIdx)
            return c
        })
    }

    private func saveEPGCacheToDisk() {
        let stringDict = Dictionary(uniqueKeysWithValues: epgByServiceId.map { (String($0.key), $0.value) })
        if let data = try? JSONEncoder().encode(stringDict) {
            try? data.write(to: cacheFileURL("wisi_epg_cache.json"), options: .atomic)
        }
    }

    private func loadCachedEPGFromDisk() {
        guard let data = try? Data(contentsOf: cacheFileURL("wisi_epg_cache.json")),
              let decoded = try? JSONDecoder().decode([String: [EpgEventItem]].self, from: data) else {
            return
        }
        var parsed = [Int: [EpgEventItem]]()
        for (k, v) in decoded {
            if let sid = Int(k) {
                parsed[sid] = Self.pruneAndSortEvents(v)
            }
        }
        epgByServiceId = parsed
    }

    // MARK: - Companion Recordings / Timers / Power

    func loadRecordings() async {
        guard companionEnabled else { return }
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
        guard companionEnabled else { return }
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
        guard companionEnabled else { return }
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
        let targetHost = serverHost.isEmpty ? directHost : serverHost
        let (_, msg) = await api.sendWakeOnLAN(macAddress: mac, host: targetHost, tcpWakePort: serverPort)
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
            Task { @MainActor in
                guard let self else { return }
                if self.usingVLCPlayer {
                    self.vlcController.mediaPlayer.play()
                } else {
                    self.player.play()
                }
            }
            return .success
        }
        center.pauseCommand.addTarget { [weak self] _ in
            Task { @MainActor in
                guard let self else { return }
                if self.usingVLCPlayer {
                    self.vlcController.mediaPlayer.pause()
                } else {
                    self.player.pause()
                }
            }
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
            let showTitle = ch.currentShow.isEmpty ? status?.streaming.epgNow?.currentShow : ch.currentShow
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
