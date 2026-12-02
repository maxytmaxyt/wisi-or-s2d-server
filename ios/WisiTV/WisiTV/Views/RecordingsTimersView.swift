import SwiftUI

private enum MediaSectionTab: String, CaseIterable, Identifiable {
    case recordings = "Aufnahmen"
    case timers = "Timer"
    var id: String { rawValue }
}

struct RecordingsTimersView: View {
    @EnvironmentObject private var appState: AppState
    let onOpenPlayer: () -> Void

    @State private var selectedSection: MediaSectionTab = .recordings
    @State private var showNewTimerSheet = false

    var body: some View {
        NavigationStack {
            VStack(spacing: 0) {
                Picker("Bereich", selection: $selectedSection) {
                    ForEach(MediaSectionTab.allCases) { tab in
                        Text(tab.rawValue).tag(tab)
                    }
                }
                .pickerStyle(.segmented)
                .padding(.horizontal, 16)
                .padding(.vertical, 8)

                if selectedSection == .recordings {
                    recordingsList
                } else {
                    timersList
                }
            }
            .navigationTitle("Mediathek & Timer")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .navigationBarTrailing) {
                    if selectedSection == .timers {
                        Button {
                            showNewTimerSheet = true
                        } label: {
                            Image(systemName: "plus")
                        }
                        .accessibilityLabel("Neuer Timer")
                    } else {
                        Button {
                            Task { await appState.loadRecordings() }
                        } label: {
                            Image(systemName: "arrow.clockwise")
                        }
                    }
                }
            }
            .sheet(isPresented: $showNewTimerSheet) {
                NewTimerSheet()
                    .environmentObject(appState)
            }
            .task {
                await appState.loadRecordings()
                await appState.loadTimers()
            }
        }
    }

    @ViewBuilder
    private var recordingsList: some View {
        if appState.recordings.isEmpty {
            VStack(spacing: 12) {
                Spacer()
                Image(systemName: "film")
                    .font(.largeTitle)
                    .foregroundColor(.secondary)
                Text("Noch keine Aufnahmen")
                    .font(.headline)
                Text("Starte im Live-TV eine Aufnahme oder programmiere einen Timer.")
                    .font(.caption)
                    .foregroundColor(.secondary)
                    .multilineTextAlignment(.center)
                    .padding(.horizontal)
                Spacer()
            }
        } else {
            List {
                ForEach(appState.recordings) { rec in
                    Button {
                        Task {
                            await appState.playRecording(rec)
                            onOpenPlayer()
                        }
                    } label: {
                        HStack(spacing: 12) {
                            recordingThumb(for: rec)
                            VStack(alignment: .leading, spacing: 4) {
                                Text(rec.filename)
                                    .font(.subheadline.weight(.semibold))
                                    .lineLimit(2)
                                    .foregroundColor(.primary)
                                HStack(spacing: 8) {
                                    Text(rec.isMp4 ? "MP4" : "TS")
                                        .font(.caption2.weight(.bold))
                                        .padding(.horizontal, 6)
                                        .padding(.vertical, 2)
                                        .background(Color.blue.opacity(0.2), in: Capsule())
                                    Text(String(format: "%.1f MB", rec.sizeMb))
                                        .font(.caption)
                                        .foregroundColor(.secondary)
                                }
                                Text(rec.created)
                                    .font(.caption2)
                                    .foregroundColor(.secondary)
                            }
                            Spacer()
                            Image(systemName: "play.circle.fill")
                                .font(.title2)
                                .foregroundColor(.accentColor)
                        }
                    }
                    .buttonStyle(.plain)
                    .swipeActions(edge: .trailing, allowsFullSwipe: true) {
                        Button(role: .destructive) {
                            Task { await appState.deleteRecording(rec) }
                        } label: {
                            Label("Löschen", systemImage: "trash")
                        }
                    }
                }
            }
            .listStyle(.plain)
            .refreshable {
                await appState.loadRecordings()
            }
        }
    }

    @ViewBuilder
    private func recordingThumb(for rec: RecordingItem) -> some View {
        if rec.hasThumb == true,
           let url = appState.api.recordingThumbnailURL(filename: rec.filename, streamToken: appState.streamToken) {
            AsyncImage(url: url) { phase in
                switch phase {
                case .success(let img):
                    img.resizable().aspectRatio(contentMode: .fill)
                default:
                    placeholderThumb
                }
            }
            .frame(width: 88, height: 50)
            .clipShape(RoundedRectangle(cornerRadius: 8))
        } else {
            placeholderThumb
        }
    }

    private var placeholderThumb: some View {
        ZStack {
            RoundedRectangle(cornerRadius: 8)
                .fill(Color(.secondarySystemBackground))
            Image(systemName: "video.fill")
                .foregroundColor(.secondary)
        }
        .frame(width: 88, height: 50)
    }

    @ViewBuilder
    private var timersList: some View {
        if appState.timers.isEmpty {
            VStack(spacing: 12) {
                Spacer()
                Image(systemName: "timer")
                    .font(.largeTitle)
                    .foregroundColor(.secondary)
                Text("Keine Timer programmiert")
                    .font(.headline)
                Button("Timer erstellen") {
                    showNewTimerSheet = true
                }
                .buttonStyle(.borderedProminent)
                Spacer()
            }
        } else {
            List {
                ForEach(appState.timers) { timer in
                    VStack(alignment: .leading, spacing: 4) {
                        HStack {
                            Text(timer.title.isEmpty ? timer.channelName : timer.title)
                                .font(.subheadline.weight(.semibold))
                            Spacer()
                            Text(timer.status.uppercased())
                                .font(.caption2.weight(.bold))
                                .padding(.horizontal, 6)
                                .padding(.vertical, 2)
                                .background(timerColor(timer.status).opacity(0.2), in: Capsule())
                                .foregroundColor(timerColor(timer.status))
                        }
                        Text("\(timer.channelName) • \(timer.startStr) • \(timer.durationMinutes) Min.")
                            .font(.caption)
                            .foregroundColor(.secondary)
                        if timer.repeatMode != "once" {
                            Text("Wiederholung: \(timer.repeatMode)")
                                .font(.caption2)
                                .foregroundColor(.blue)
                        }
                    }
                    .swipeActions(edge: .trailing, allowsFullSwipe: true) {
                        Button(role: .destructive) {
                            Task { await appState.deleteTimer(timer) }
                        } label: {
                            Label("Löschen", systemImage: "trash")
                        }
                    }
                }
            }
            .listStyle(.plain)
            .refreshable {
                await appState.loadTimers()
            }
        }
    }

    private func timerColor(_ status: String) -> Color {
        switch status {
        case "recording": return .red
        case "scheduled": return .blue
        case "completed": return .green
        default: return .orange
        }
    }
}

private struct NewTimerSheet: View {
    @EnvironmentObject private var appState: AppState
    @Environment(\.dismiss) private var dismiss

    @State private var selectedProgIdx: Int = 0
    @State private var title: String = ""
    @State private var startDate: Date = Date().addingTimeInterval(300)
    @State private var durationMinutes: Int = 60
    @State private var repeatMode: String = "once"
    @State private var errorMsg: String?
    @State private var isSaving = false

    var body: some View {
        NavigationStack {
            Form {
                Section("Sender & Sendung") {
                    Picker("Sender", selection: $selectedProgIdx) {
                        ForEach(appState.channels) { ch in
                            Text(ch.name).tag(ch.progIdx)
                        }
                    }
                    TextField("Titel (optional)", text: $title)
                }

                Section("Zeitplan") {
                    DatePicker("Startzeit", selection: $startDate)
                    Stepper("Dauer: \(durationMinutes) Min.", value: $durationMinutes, in: 5...360, step: 5)
                    Picker("Wiederholung", selection: $repeatMode) {
                        Text("Einmalig").tag("once")
                        Text("Täglich").tag("daily")
                        Text("Wöchentlich").tag("weekly")
                    }
                }

                if let errorMsg {
                    Section {
                        Text(errorMsg)
                            .font(.caption)
                            .foregroundColor(.red)
                    }
                }
            }
            .navigationTitle("Neuer Timer")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .navigationBarLeading) {
                    Button("Abbrechen") { dismiss() }
                }
                ToolbarItem(placement: .navigationBarTrailing) {
                    Button("Speichern") {
                        Task { await save() }
                    }
                    .disabled(selectedProgIdx == 0 || isSaving)
                }
            }
            .onAppear {
                if selectedProgIdx == 0 {
                    selectedProgIdx = appState.activeProgIdx ?? appState.channels.first?.progIdx ?? 0
                }
            }
        }
    }

    private func save() async {
        isSaving = true
        defer { isSaving = false }
        errorMsg = nil
        do {
            let res = try await appState.api.createTimer(
                progIdx: selectedProgIdx,
                title: title,
                startTime: startDate.timeIntervalSince1970,
                durationMinutes: durationMinutes,
                repeatMode: repeatMode
            )
            appState.showToast(res.message, level: res.success ? .success : .error)
            await appState.loadTimers()
            if res.success { dismiss() }
        } catch {
            errorMsg = error.localizedDescription
        }
    }
}
