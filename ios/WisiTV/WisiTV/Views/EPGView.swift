import SwiftUI

private struct SelectedEpgContext: Identifiable {
    let channel: ChannelItem
    let event: EpgEventItem
    var id: String { "\(channel.progIdx)-\(event.id)" }
}

struct EPGView: View {
    @EnvironmentObject private var appState: AppState
    let onPlayChannel: (ChannelItem) -> Void

    @State private var searchQuery = ""
    @State private var selectedContext: SelectedEpgContext?
    @State private var isRefreshing = false

    private var visibleChannels: [ChannelItem] {
        let base = appState.channels.filter { !(appState.epgByServiceId[$0.serviceId] ?? []).isEmpty || !$0.currentShow.isEmpty }
        let source = base.isEmpty ? appState.channels : base
        let q = searchQuery.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard !q.isEmpty else { return source }
        return appState.channels.filter { ch in
            if ch.name.lowercased().contains(q) { return true }
            let evs = appState.epgByServiceId[ch.serviceId] ?? []
            return evs.contains { $0.displayTitle.lowercased().contains(q) }
        }
    }

    var body: some View {
        NavigationStack {
            VStack(spacing: 0) {
                if let progress = appState.epgFetchProgressText {
                    HStack(spacing: 10) {
                        ProgressView()
                            .scaleEffect(0.85)
                        Text(progress)
                            .font(.caption)
                            .foregroundColor(.secondary)
                            .lineLimit(1)
                        Spacer()
                    }
                    .padding(.horizontal, 14)
                    .padding(.vertical, 8)
                    .background(Color(.secondarySystemBackground))
                }

                if appState.epgByServiceId.isEmpty && appState.channels.isEmpty {
                    VStack(spacing: 12) {
                        Spacer()
                        Image(systemName: "calendar")
                            .font(.largeTitle)
                            .foregroundColor(.secondary)
                        Text("Noch keine EPG-Daten geladen")
                            .font(.headline)
                        Button("EPG direkt vom Dongle laden") {
                            Task {
                                isRefreshing = true
                                await appState.loadEPG(forceRefresh: true, priorityQuery: searchQuery)
                                isRefreshing = false
                            }
                        }
                        .buttonStyle(.borderedProminent)
                        Spacer()
                    }
                } else {
                    List {
                        ForEach(visibleChannels) { ch in
                            Section {
                                let events = (appState.epgByServiceId[ch.serviceId] ?? []).prefix(10)
                                if events.isEmpty {
                                    HStack {
                                        Text("Noch kein EPG geladen")
                                            .font(.caption)
                                            .foregroundColor(.secondary)
                                        Spacer()
                                        if appState.directConnected {
                                            Button("Jetzt abrufen") {
                                                Task {
                                                    let ok = await appState.fetchSingleChannelEPGDirect(ch)
                                                    if !ok {
                                                        appState.showToast("Keine EPG-Daten für \(ch.name) im Dongle-Cache")
                                                    }
                                                }
                                            }
                                            .font(.caption.weight(.semibold))
                                        }
                                    }
                                } else {
                                    ForEach(Array(events)) { ev in
                                        Button {
                                            selectedContext = SelectedEpgContext(channel: ch, event: ev)
                                        } label: {
                                            HStack(alignment: .top, spacing: 10) {
                                                VStack(alignment: .leading, spacing: 2) {
                                                    Text(ev.time ?? "–")
                                                        .font(.caption.monospacedDigit().weight(.bold))
                                                        .foregroundColor(.accentColor)
                                                    if let d = ev.duration, !d.isEmpty {
                                                        Text(d)
                                                            .font(.caption2.monospacedDigit())
                                                            .foregroundColor(.secondary)
                                                    }
                                                }
                                                .frame(width: 48, alignment: .leading)

                                                VStack(alignment: .leading, spacing: 2) {
                                                    Text(ev.displayTitle)
                                                        .font(.subheadline.weight(.medium))
                                                        .foregroundColor(.primary)
                                                        .multilineTextAlignment(.leading)
                                                    if let dateStr = ev.date, !dateStr.isEmpty {
                                                        Text(dateStr)
                                                            .font(.caption2)
                                                            .foregroundColor(.secondary)
                                                    }
                                                }
                                                Spacer()
                                                Image(systemName: "info.circle")
                                                    .foregroundColor(.secondary)
                                            }
                                        }
                                        .buttonStyle(.plain)
                                    }
                                }
                            } header: {
                                HStack {
                                    Text(ch.name)
                                        .font(.subheadline.weight(.bold))
                                    Spacer()
                                    Button("Live") {
                                        onPlayChannel(ch)
                                    }
                                    .font(.caption.weight(.semibold))
                                }
                            }
                        }
                    }
                    .listStyle(.insetGrouped)
                    .refreshable {
                        await appState.loadEPG(forceRefresh: true, priorityQuery: searchQuery)
                    }
                }
            }
            .navigationTitle("EPG Direkt")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .navigationBarTrailing) {
                    Button {
                        Task {
                            isRefreshing = true
                            await appState.loadEPG(forceRefresh: true, priorityQuery: searchQuery)
                            isRefreshing = false
                        }
                    } label: {
                        if isRefreshing {
                            ProgressView()
                        } else {
                            Image(systemName: "arrow.clockwise")
                        }
                    }
                }
            }
            .searchable(text: $searchQuery, prompt: "Sendung oder Sender filtern")
            .task {
                if appState.epgByServiceId.isEmpty && !appState.channels.isEmpty {
                    await appState.loadEPG(forceRefresh: false)
                }
            }
            .sheet(item: $selectedContext) { ctx in
                EpgDetailSheet(channel: ctx.channel, event: ctx.event, onPlayChannel: onPlayChannel)
                    .environmentObject(appState)
            }
        }
    }
}

private struct EpgDetailSheet: View {
    @EnvironmentObject private var appState: AppState
    @Environment(\.dismiss) private var dismiss

    let channel: ChannelItem
    let event: EpgEventItem
    let onPlayChannel: (ChannelItem) -> Void

    @State private var descriptionText = "Lade Beschreibung direkt via 0xF6/0x35…"
    @State private var isScheduling = false
    @State private var conflictAlternatives: [TimerAlternative] = []
    @State private var conflictMessage: String?

    var body: some View {
        NavigationStack {
            List {
                Section(channel.name) {
                    Text(event.displayTitle)
                        .font(.headline)
                    HStack {
                        if let date = event.date, !date.isEmpty {
                            Label(date, systemImage: "calendar")
                        }
                        if let time = event.time, !time.isEmpty {
                            Label("\(time) (\(event.durationMinutes) Min.)", systemImage: "clock")
                        }
                    }
                    .font(.caption)
                    .foregroundColor(.secondary)
                }

                Section("Beschreibung") {
                    Text(descriptionText)
                        .font(.body)
                }

                Section {
                    Button {
                        dismiss()
                        onPlayChannel(channel)
                    } label: {
                        Label("Sender direkt lokal entschlüsseln & starten", systemImage: "play.fill")
                    }

                    if appState.companionEnabled && appState.serverReachable {
                        Button {
                            Task { await scheduleTimer() }
                        } label: {
                            if isScheduling {
                                ProgressView("Programmiere Server-Timer…")
                            } else {
                                Label("Als Server-Timer programmieren", systemImage: "record.circle")
                            }
                        }
                        .disabled(isScheduling || event.startDate == nil)
                    }
                }

                if let msg = conflictMessage {
                    Section("Konflikt erkannt") {
                        Text(msg)
                            .font(.caption)
                            .foregroundColor(.orange)
                        ForEach(conflictAlternatives) { alt in
                            Button {
                                Task { await scheduleAlternative(alt) }
                            } label: {
                                VStack(alignment: .leading, spacing: 2) {
                                    Text("Ausweichtermin: \(alt.channelName)")
                                        .font(.subheadline.weight(.semibold))
                                    Text("\(alt.startStr) • \(alt.durationMinutes) Min.")
                                        .font(.caption)
                                        .foregroundColor(.secondary)
                                }
                            }
                        }
                    }
                }
            }
            .navigationTitle("Sendungsdetails")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .navigationBarTrailing) {
                    Button("Schließen") { dismiss() }
                }
            }
            .task {
                if let eid = event.eventId, eid > 0 {
                    do {
                        let desc = try await appState.fetchEPGDetailDirectOrServer(progIdx: channel.progIdx, eventId: eid)
                        descriptionText = desc.isEmpty ? "Keine weitere Beschreibung vom Sender übertragen." : desc
                    } catch {
                        descriptionText = "Beschreibung konnte nicht geladen werden: \(error.localizedDescription)"
                    }
                } else {
                    descriptionText = "Keine Detail-ID vorhanden."
                }
            }
        }
    }

    private func scheduleTimer() async {
        guard let start = event.startDate else { return }
        isScheduling = true
        defer { isScheduling = false }
        conflictMessage = nil
        conflictAlternatives = []

        do {
            let res = try await appState.api.createTimer(
                progIdx: channel.progIdx,
                title: event.displayTitle,
                startTime: start.timeIntervalSince1970,
                durationMinutes: event.durationMinutes
            )
            appState.showToast(res.message, level: res.success ? .success : .error)
            await appState.loadTimers()
            if res.success { dismiss() }
        } catch WisiAPIError.conflict(let msg, let alts) {
            conflictMessage = msg
            conflictAlternatives = alts
        } catch {
            appState.showToast(error.localizedDescription, level: .error)
        }
    }

    private func scheduleAlternative(_ alt: TimerAlternative) async {
        isScheduling = true
        defer { isScheduling = false }
        do {
            let res = try await appState.api.createTimer(
                progIdx: alt.progIdx,
                title: alt.title,
                startTime: alt.startTime,
                durationMinutes: alt.durationMinutes
            )
            appState.showToast(res.message, level: res.success ? .success : .error)
            await appState.loadTimers()
            if res.success { dismiss() }
        } catch {
            appState.showToast(error.localizedDescription, level: .error)
        }
    }
}
