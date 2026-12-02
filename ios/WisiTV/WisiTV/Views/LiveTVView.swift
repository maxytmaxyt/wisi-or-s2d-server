import SwiftUI

struct LiveTVView: View {
    @EnvironmentObject private var appState: AppState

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
                        AirPlayRoutePicker()
                            .frame(width: 28, height: 28)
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
        }
    }

    private var connectionBadge: some View {
        HStack(spacing: 6) {
            Circle()
                .fill(appState.serverReachable ? (appState.status?.connected == true ? Color.green : Color.orange) : Color.red)
                .frame(width: 8, height: 8)
            if let sig = appState.status?.signal, appState.status?.connected == true {
                Text("SNR \(sig.quality)%")
                    .font(.caption2.monospacedDigit().weight(.semibold))
                    .foregroundColor(.secondary)
            } else {
                Text(appState.serverReachable ? "Kein Dongle" : "Offline")
                    .font(.caption2.weight(.semibold))
                    .foregroundColor(.secondary)
            }
        }
    }

    private var playerHeaderSection: some View {
        VStack(spacing: 8) {
            ZStack {
                VideoPlayerView(player: appState.player)
                    .aspectRatio(16 / 9, contentMode: .fit)
                    .background(Color.black)

                if appState.activeProgIdx == nil && appState.activeRecordingFilename == nil {
                    VStack(spacing: 10) {
                        Image(systemName: appState.serverReachable ? "antenna.radiowaves.left.and.right" : "wifi.slash")
                            .font(.system(size: 32))
                            .foregroundColor(.blue)
                        Text(appState.serverReachable ? "Sender antippen zum Starten" : "Server nicht erreichbar")
                            .font(.subheadline.weight(.semibold))
                            .foregroundColor(.white)
                        if !appState.serverReachable && !appState.savedServerMAC.isEmpty {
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
                } else if appState.isLoadingStream {
                    ProgressView("Verbinde Stream…")
                        .padding(12)
                        .background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: 10))
                }
            }

            // Now Playing & Stream Controls
            VStack(alignment: .leading, spacing: 6) {
                HStack(alignment: .center, spacing: 8) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(activeTitle)
                            .font(.headline)
                            .lineLimit(1)
                        Text(activeSubtitle)
                            .font(.caption)
                            .foregroundColor(.secondary)
                            .lineLimit(1)
                    }
                    Spacer()
                    if let kbps = appState.status?.streaming.kbps, appState.status?.streaming.isStreaming == true {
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
                                Task { await appState.stopPlayback(stopServerStream: appState.activeProgIdx != nil) }
                            } label: {
                                Label("Stopp", systemImage: "stop.fill")
                                    .font(.caption.weight(.semibold))
                            }
                            .buttonStyle(.bordered)
                        }

                        Menu {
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
                        } label: {
                            Label(appState.selectedFormat.shortLabel, systemImage: "film")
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
                                            if appState.selectedAudioIndex == track.index {
                                                Image(systemName: "checkmark")
                                            }
                                        }
                                    }
                                }
                            } label: {
                                Label("Spur \(appState.selectedAudioIndex + 1)", systemImage: "speaker.wave.2.fill")
                                    .font(.caption.weight(.semibold))
                            }
                            .buttonStyle(.bordered)
                        }

                        Button {
                            Task { await appState.toggleInstantRecording() }
                        } label: {
                            let isRec = appState.status?.recording.active == true
                            Label(isRec ? "REC Stopp" : "Aufnehmen", systemImage: isRec ? "stop.circle.fill" : "record.circle")
                                .font(.caption.weight(.semibold))
                        }
                        .buttonStyle(.bordered)
                        .tint(appState.status?.recording.active == true ? .red : .blue)
                        .disabled(appState.activeProgIdx == nil && appState.status?.recording.active != true)

                        if appState.activeProgIdx != nil {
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
        if appState.activeRecordingFilename != nil {
            return "Wiedergabe aus Mediathek (AirPlay & PiP aktiv)"
        }
        if let epg = appState.status?.streaming.epgNow,
           epg.progIdx == appState.activeProgIdx,
           !epg.currentShow.isEmpty {
            let nextPart = epg.nextShow.isEmpty ? "" : " • Danach: \(epg.nextShow)"
            return "\(epg.currentShow)\(nextPart)"
        }
        if let ch = appState.activeChannel, !ch.currentShow.isEmpty {
            return ch.currentShow
        }
        return "Native AVPlayer-Wiedergabe mit AirPlay & Bild-in-Bild"
    }

    private var currentShowProgress: Int? {
        if let epg = appState.status?.streaming.epgNow, epg.progIdx == appState.activeProgIdx {
            return epg.showProgress
        }
        return appState.activeChannel?.showProgress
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
                Text(appState.serverReachable ? "Keine Sender geladen" : "Keine Verbindung zum WISI-Server")
                    .font(.headline)
                Text("Prüfe Server-IP & Dongle im Tab \"Server\".")
                    .font(.caption)
                    .foregroundColor(.secondary)
                Button("Erneut laden") {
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
                await appState.loadChannels()
            }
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
