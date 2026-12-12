import SwiftUI

struct LiveTVView: View {
    @EnvironmentObject private var appState: AppState
    @State private var showFullscreenVLC = false

    var body: some View {
        NavigationStack {
            VStack(spacing: 0) {
                playerHeaderSection

                filterChipsBar
                    .padding(.vertical, 8)
                    .background(Color(.systemGroupedBackground))

                channelListView
            }
            .navigationTitle("WISI OR S2D")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .navigationBarLeading) {
                    connectionBadge
                }
                ToolbarItem(placement: .navigationBarTrailing) {
                    HStack(spacing: 12) {
                        if !appState.usingVLCPlayer {
                            AirPlayRoutePicker()
                                .frame(width: 28, height: 28)
                        }
                        Button {
                            Task { await appState.loadChannels(forceRefreshFromDongle: true) }
                        } label: {
                            Image(systemName: "arrow.clockwise")
                        }
                        .accessibilityLabel("Sender neu laden")
                    }
                }
            }
            .searchable(text: $appState.searchText, prompt: "Sender oder Sendung suchen")
            .fullScreenCover(isPresented: $showFullscreenVLC) {
                VLCFullscreenView(onDismiss: { showFullscreenVLC = false })
                    .environmentObject(appState)
            }
        }
    }

    private var connectionBadge: some View {
        let sig = appState.effectiveSignal
        let online = appState.isAnyTargetConnected
        return HStack(spacing: 6) {
            Circle()
                .fill(appState.directConnected ? Color.green : (online ? Color.blue : Color.red))
                .frame(width: 8, height: 8)
            if appState.directConnected {
                Text(sig.quality > 0 ? "Direkt · SNR \(sig.quality)%" : "Direkt :8802")
                    .font(.caption2.monospacedDigit().weight(.semibold))
                    .foregroundColor(.secondary)
            } else if online {
                Text("Server · SNR \(sig.quality)%")
                    .font(.caption2.monospacedDigit().weight(.semibold))
                    .foregroundColor(.secondary)
            } else {
                Text("Getrennt")
                    .font(.caption2.weight(.semibold))
                    .foregroundColor(.secondary)
            }
        }
    }

    private var playerHeaderSection: some View {
        VStack(spacing: 8) {
            ZStack(alignment: .bottomTrailing) {
                Group {
                    if appState.usingVLCPlayer {
                        VLCPlayerView(controller: appState.vlcController)
                    } else {
                        VideoPlayerView(player: appState.player)
                    }
                }
                .aspectRatio(16 / 9, contentMode: .fit)
                .background(Color.black)

                if appState.activeProgIdx == nil && appState.activeRecordingFilename == nil {
                    VStack(spacing: 10) {
                        Image(systemName: appState.isAnyTargetConnected ? "antenna.radiowaves.left.and.right" : "wifi.slash")
                            .font(.system(size: 32))
                            .foregroundColor(.blue)
                        Text(appState.isAnyTargetConnected ? "Sender antippen – lokal entschlüsseln" : "Dongle / Server nicht verbunden")
                            .font(.subheadline.weight(.semibold))
                            .foregroundColor(.white)
                        Text(appState.playbackMode == .direct ? "Direkt-Protokoll (TCP :8802 / UDP :8800) · AES-128-ECB auf iPhone" : "Server-HLS Modus")
                            .font(.caption2)
                            .foregroundColor(.white.opacity(0.72))
                        if !appState.isAnyTargetConnected && !appState.savedServerMAC.isEmpty {
                            Button {
                                Task { await appState.wakeServer() }
                            } label: {
                                Label("Server aufwecken (WoL)", systemImage: "power")
                                    .font(.caption.weight(.semibold))
                            }
                            .buttonStyle(.borderedProminent)
                        }
                    }
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                    .background(Color.black.opacity(0.75))
                } else if appState.isLoadingStream || (appState.usingVLCPlayer && appState.vlcController.isBuffering && !appState.vlcController.isPlaying) {
                    ProgressView("Entschlüssle & puffere lokal…")
                        .padding(12)
                        .background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: 10))
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                } else if appState.usingVLCPlayer {
                    HStack(spacing: 10) {
                        Button {
                            appState.vlcController.togglePause()
                        } label: {
                            Image(systemName: appState.vlcController.isPlaying ? "pause.fill" : "play.fill")
                                .font(.caption.weight(.bold))
                                .padding(8)
                                .background(.ultraThinMaterial, in: Circle())
                                .foregroundColor(.white)
                        }
                        Button {
                            showFullscreenVLC = true
                        } label: {
                            Image(systemName: "arrow.up.left.and.arrow.down.right")
                                .font(.caption.weight(.bold))
                                .padding(8)
                                .background(.ultraThinMaterial, in: Circle())
                                .foregroundColor(.white)
                        }
                    }
                    .padding(8)
                }
            }

            // Now Playing, Entschlüsselungs-Status & Stream-Steuerung
            VStack(alignment: .leading, spacing: 6) {
                HStack(alignment: .center, spacing: 8) {
                    VStack(alignment: .leading, spacing: 2) {
                        HStack(spacing: 6) {
                            Text(activeTitle)
                                .font(.headline)
                                .lineLimit(1)
                            if appState.playbackMode == .direct && appState.activeProgIdx != nil {
                                Text("AES-128 Lokal")
                                    .font(.system(size: 10, weight: .bold))
                                    .padding(.horizontal, 6)
                                    .padding(.vertical, 2)
                                    .background(Color.green.opacity(0.22), in: Capsule())
                                    .foregroundColor(.green)
                            }
                        }
                        Text(activeSubtitle)
                            .font(.caption)
                            .foregroundColor(.secondary)
                            .lineLimit(1)
                    }
                    Spacer()
                    if appState.playbackMode == .direct && appState.activeProgIdx != nil {
                        VStack(alignment: .trailing, spacing: 1) {
                            let mbit = (appState.directStats.kbps * 8.0) / 1000.0
                            Text(String(format: "%.1f Mbit/s", mbit))
                                .font(.caption2.monospacedDigit().weight(.semibold))
                                .padding(.horizontal, 7)
                                .padding(.vertical, 2)
                                .background(Color.blue.opacity(0.18), in: Capsule())
                            if appState.directStats.encryptedPackets > 0 {
                                Text("\(appState.directStats.encryptedPackets) AES-Pkt")
                                    .font(.system(size: 9, weight: .medium, design: .monospaced))
                                    .foregroundColor(.secondary)
                            }
                        }
                    } else if let kbps = appState.status?.streaming.kbps, appState.status?.streaming.isStreaming == true {
                        Text("\(Int(kbps)) kbps")
                            .font(.caption2.monospacedDigit().weight(.medium))
                            .padding(.horizontal, 7)
                            .padding(.vertical, 3)
                            .background(Color.blue.opacity(0.18), in: Capsule())
                    }
                }

                if let prog = currentShowProgress, prog > 0 {
                    ProgressView(value: Double(min(100, max(0, prog))), total: 100)
                        .tint(.blue)
                }

                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 8) {
                        Button {
                            Task { await appState.zapChannel(delta: -1) }
                        } label: {
                            Label("Zurück", systemImage: "backward.end.fill")
                                .font(.caption.weight(.semibold))
                        }
                        .buttonStyle(.bordered)
                        .disabled(appState.channels.isEmpty)

                        Button {
                            Task { await appState.zapChannel(delta: 1) }
                        } label: {
                            Label("Weiter", systemImage: "forward.end.fill")
                                .font(.caption.weight(.semibold))
                        }
                        .buttonStyle(.bordered)
                        .disabled(appState.channels.isEmpty)

                        if appState.activeProgIdx != nil || appState.activeRecordingFilename != nil {
                            Button(role: .destructive) {
                                Task { await appState.stopPlayback(stopServerStream: appState.playbackMode == .serverHLS && appState.activeProgIdx != nil) }
                            } label: {
                                Label("Stopp", systemImage: "stop.fill")
                                    .font(.caption.weight(.semibold))
                            }
                            .buttonStyle(.bordered)
                        }

                        Menu {
                            ForEach(PlaybackMode.allCases) { mode in
                                Button {
                                    Task { await appState.switchPlaybackMode(mode) }
                                } label: {
                                    HStack {
                                        Text(mode.displayName)
                                        if appState.playbackMode == mode {
                                            Image(systemName: "checkmark")
                                        }
                                    }
                                }
                            }
                            if appState.playbackMode == .serverHLS {
                                Divider()
                                ForEach(StreamFormat.allCases) { fmt in
                                    Button {
                                        Task { await appState.switchStreamFormat(fmt) }
                                    } label: {
                                        HStack {
                                            Text(fmt.displayName)
                                            if appState.selectedFormat == fmt {
                                                Image(systemName: "checkmark")
                                            }
                                        }
                                    }
                                }
                            }
                        } label: {
                            Label(appState.playbackMode.shortLabel, systemImage: "cpu")
                                .font(.caption.weight(.semibold))
                        }
                        .buttonStyle(.bordered)

                        if !appState.audioTracks.isEmpty {
                            Menu {
                                ForEach(appState.audioTracks) { track in
                                    Button {
                                        Task { await appState.switchAudioTrack(track.index) }
                                    } label: {
                                        HStack {
                                            Text(track.label)
                                            let isSelected = appState.usingVLCPlayer
                                                ? (Int32(track.index) == appState.vlcController.currentTrackIndex)
                                                : (appState.selectedAudioIndex == track.index)
                                            if isSelected {
                                                Image(systemName: "checkmark")
                                            }
                                        }
                                    }
                                }
                            } label: {
                                Label("Tonspur", systemImage: "speaker.wave.2.fill")
                                    .font(.caption.weight(.semibold))
                            }
                            .buttonStyle(.bordered)
                        }

                        Button {
                            Task { await appState.toggleInstantRecording() }
                        } label: {
                            let isRec = appState.playbackMode == .direct
                                ? appState.isLocalRecording
                                : (appState.status?.recording.active == true)
                            let title = appState.playbackMode == .direct
                                ? (isRec ? "Aufn. Stopp" : "Lokal aufn.")
                                : (isRec ? "REC Stopp" : "Server REC")
                            Label(title, systemImage: isRec ? "stop.circle.fill" : "record.circle")
                                .font(.caption.weight(.semibold))
                        }
                        .buttonStyle(.bordered)
                        .tint((appState.isLocalRecording || appState.status?.recording.active == true) ? .red : .blue)
                        .disabled(appState.activeProgIdx == nil && !appState.isLocalRecording && appState.status?.recording.active != true)

                        if appState.playbackMode == .serverHLS && appState.activeProgIdx != nil && appState.companionEnabled && appState.serverReachable {
                            Button {
                                Task { await appState.saveTimeshift() }
                            } label: {
                                Label("Timeshift sichern", systemImage: "clock.arrow.circlepath")
                                    .font(.caption.weight(.semibold))
                            }
                            .buttonStyle(.bordered)
                        }
                    }
                }
            }
            .padding(.horizontal, 12)
            .padding(.bottom, 8)
            .background(Color(.secondarySystemBackground))
        }
    }

    private var activeTitle: String {
        if let rec = appState.activeRecordingFilename {
            return "Aufnahme: \(rec)"
        }
        return appState.activeChannel?.name ?? "Kein aktiver Sender"
    }

    private var activeSubtitle: String {
        if appState.activeLocalRecordingURL != nil {
            return "Lokale iPhone-Aufnahme (.ts) • MobileVLCKit"
        }
        if appState.activeRecordingFilename != nil {
            return "Server-Mediathek"
        }
        if let ch = appState.activeChannel, !ch.currentShow.isEmpty {
            let nextPart = ch.nextShow.isEmpty ? "" : " • Danach: \(ch.nextShow)"
            return "\(ch.currentShow)\(nextPart)"
        }
        if let epg = appState.status?.streaming.epgNow,
           epg.progIdx == appState.activeProgIdx,
           !epg.currentShow.isEmpty {
            let nextPart = epg.nextShow.isEmpty ? "" : " • Danach: \(epg.nextShow)"
            return "\(epg.currentShow)\(nextPart)"
        }
        return appState.playbackMode == .direct
            ? "Direkt-UDP-TS • AES-128-ECB Entschlüsselung auf diesem iPhone"
            : "Server-HLS (AVPlayer mit AirPlay & Bild-in-Bild)"
    }

    private var currentShowProgress: Int? {
        if let prog = appState.activeChannel?.showProgress, prog > 0 {
            return prog
        }
        if let epg = appState.status?.streaming.epgNow, epg.progIdx == appState.activeProgIdx {
            return epg.showProgress
        }
        return nil
    }

    private var filterChipsBar: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                ForEach(ChannelFilter.allCases) { filter in
                    Button {
                        appState.channelFilter = filter
                    } label: {
                        Text(filter.rawValue)
                            .font(.caption.weight(.semibold))
                            .padding(.horizontal, 12)
                            .padding(.vertical, 6)
                            .background(
                                appState.channelFilter == filter ? Color.accentColor : Color(.secondarySystemGroupedBackground),
                                in: Capsule()
                            )
                            .foregroundColor(appState.channelFilter == filter ? .white : .primary)
                    }
                    .buttonStyle(.plain)
                }
            }
            .padding(.horizontal, 12)
        }
    }

    @ViewBuilder
    private var channelListView: some View {
        if appState.channels.isEmpty {
            VStack(spacing: 12) {
                Spacer()
                Image(systemName: "antenna.radiowaves.left.and.right.slash")
                    .font(.largeTitle)
                    .foregroundColor(.secondary)
                Text(appState.isAnyTargetConnected ? "Keine Sender geladen" : "Keine Verbindung zum WISI Dongle / Proxy")
                    .font(.headline)
                Text("Prüfe IP & Ports (:8802 / :8800) im Tab \"System\".")
                    .font(.caption)
                    .foregroundColor(.secondary)
                Button("Direkt verbinden & Sender laden") {
                    Task { await appState.bootstrap() }
                }
                .buttonStyle(.borderedProminent)
                Spacer()
            }
            .frame(maxWidth: .infinity)
        } else {
            List(appState.filteredChannels) { channel in
                ChannelRowView(
                    channel: channel,
                    isActive: appState.activeProgIdx == channel.progIdx,
                    onPlay: {
                        Task { await appState.playChannel(channel) }
                    },
                    onToggleFav: {
                        Task { await appState.toggleFavorite(channel) }
                    }
                )
                .listRowInsets(EdgeInsets(top: 8, leading: 12, bottom: 8, trailing: 12))
            }
            .listStyle(.plain)
            .refreshable {
                await appState.loadChannels(forceRefreshFromDongle: true)
            }
        }
    }
}

private struct VLCFullscreenView: View {
    @EnvironmentObject private var appState: AppState
    let onDismiss: () -> Void

    var body: some View {
        ZStack(alignment: .topLeading) {
            Color.black.ignoresSafeArea()

            VLCPlayerView(controller: appState.vlcController)
                .ignoresSafeArea()

            HStack {
                Button {
                    onDismiss()
                } label: {
                    Label("Zurück", systemImage: "xmark.circle.fill")
                        .font(.subheadline.weight(.semibold))
                        .padding(.horizontal, 12)
                        .padding(.vertical, 8)
                        .background(.ultraThinMaterial, in: Capsule())
                        .foregroundColor(.white)
                }

                Spacer()

                if let ch = appState.activeChannel {
                    Text(ch.name)
                        .font(.subheadline.weight(.bold))
                        .padding(.horizontal, 12)
                        .padding(.vertical, 6)
                        .background(.ultraThinMaterial, in: Capsule())
                        .foregroundColor(.white)
                }

                Spacer()

                HStack(spacing: 8) {
                    Button {
                        Task { await appState.zapChannel(delta: -1) }
                    } label: {
                        Image(systemName: "backward.end.fill")
                            .padding(10)
                            .background(.ultraThinMaterial, in: Circle())
                            .foregroundColor(.white)
                    }
                    Button {
                        appState.vlcController.togglePause()
                    } label: {
                        Image(systemName: appState.vlcController.isPlaying ? "pause.fill" : "play.fill")
                            .padding(10)
                            .background(.ultraThinMaterial, in: Circle())
                            .foregroundColor(.white)
                    }
                    Button {
                        Task { await appState.zapChannel(delta: 1) }
                    } label: {
                        Image(systemName: "forward.end.fill")
                            .padding(10)
                            .background(.ultraThinMaterial, in: Circle())
                            .foregroundColor(.white)
                    }
                }
            }
            .padding()
        }
    }
}

private struct ChannelRowView: View {
    let channel: ChannelItem
    let isActive: Bool
    let onPlay: () -> Void
    let onToggleFav: () -> Void

    var body: some View {
        HStack(spacing: 10) {
            Button(action: onToggleFav) {
                Image(systemName: channel.isFavorite ? "star.fill" : "star")
                    .foregroundColor(channel.isFavorite ? .yellow : .secondary)
                    .frame(width: 28, height: 28)
            }
            .buttonStyle(.plain)

            Button(action: onPlay) {
                HStack(spacing: 10) {
                    Text(channel.lcn > 0 ? "\(channel.lcn)" : "–")
                        .font(.caption.monospacedDigit().weight(.bold))
                        .foregroundColor(.secondary)
                        .frame(width: 30, alignment: .trailing)

                    VStack(alignment: .leading, spacing: 3) {
                        HStack(spacing: 6) {
                            Text(channel.name)
                                .font(.body.weight(isActive ? .bold : .medium))
                                .foregroundColor(isActive ? .accentColor : .primary)
                                .lineLimit(1)
                            if channel.isRadio {
                                Text("RADIO")
                                    .font(.system(size: 9, weight: .bold))
                                    .padding(.horizontal, 5)
                                    .padding(.vertical, 2)
                                    .background(Color.purple.opacity(0.25), in: Capsule())
                            }
                            if !channel.fta {
                                Image(systemName: "lock.fill")
                                    .font(.caption2)
                                    .foregroundColor(.orange)
                            }
                        }

                        if !channel.currentShow.isEmpty {
                            Text("\(channel.currentShow) • \(channel.currentTime)")
                                .font(.caption)
                                .foregroundColor(.secondary)
                                .lineLimit(1)
                            if channel.showProgress > 0 {
                                ProgressView(value: Double(min(100, channel.showProgress)), total: 100)
                                    .tint(isActive ? .accentColor : .gray)
                            }
                        } else {
                            Text("\(channel.freq) MHz \(channel.pol)")
                                .font(.caption2)
                                .foregroundColor(.secondary)
                        }
                    }

                    Spacer()

                    Image(systemName: isActive ? "waveform.circle.fill" : "play.circle")
                        .font(.title3)
                        .foregroundColor(isActive ? .green : .accentColor)
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
        }
    }
}
