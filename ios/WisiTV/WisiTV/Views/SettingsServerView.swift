import SwiftUI

struct SettingsServerView: View {
    @EnvironmentObject private var appState: AppState
    @StateObject private var discovery = ServerDiscovery()
    @State private var showSuspendConfirm = false

    var body: some View {
        NavigationStack {
            Form {
                connectionSection

                if !discovery.discoveredTargets.isEmpty {
                    discoveredTargetsSection
                }

                playbackSection

                if appState.companionEnabled && (appState.serverReachable || !appState.savedServerMAC.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty) {
                    quickPowerSection
                }

                detailsNavigationSection
            }
            .navigationTitle("System")
            .navigationBarTitleDisplayMode(.inline)
            .alert("Server in Energie sparen versetzen?", isPresented: $showSuspendConfirm) {
                Button("Abbrechen", role: .cancel) {}
                Button("Energie sparen", role: .destructive) {
                    Task { await appState.suspendServer() }
                }
            } message: {
                Text("Geplante Aufnahmen wecken den Server automatisch per RTC wieder auf.")
            }
        }
    }

    private var connectionSection: some View {
        Section {
            HStack(spacing: 10) {
                Image(systemName: appState.directConnected ? "checkmark.circle.fill" : "exclamationmark.circle.fill")
                    .foregroundColor(appState.directConnected ? .green : .orange)
                VStack(alignment: .leading, spacing: 2) {
                    Text(appState.directConnected ? "Direkt verbunden" : "Nicht verbunden")
                        .font(.subheadline.weight(.semibold))
                    Text(appState.directConnected ? "TCP :\(appState.directTCPPort) · UDP :\(appState.directUDPPort)" : "Empfänger oder Proxy verbinden")
                        .font(.caption)
                        .foregroundColor(.secondary)
                }
                Spacer()
                if appState.directConnected {
                    Text("SNR \(appState.effectiveSignal.quality)%")
                        .font(.caption.monospacedDigit().weight(.semibold))
                        .padding(.horizontal, 8)
                        .padding(.vertical, 3)
                        .background(Color.green.opacity(0.16), in: Capsule())
                        .foregroundColor(.green)
                }
            }

            HStack {
                Text("Adresse")
                    .foregroundColor(.secondary)
                TextField("192.168.179.2 oder Dongle-IP", text: $appState.directHost)
                    .multilineTextAlignment(.trailing)
                    .autocorrectionDisabled()
                    .textInputAutocapitalization(.never)
            }

            if let err = appState.directError, !err.isEmpty, !appState.directConnected {
                Text(err)
                    .font(.caption2)
                    .foregroundColor(.orange)
            }

            Button {
                Task { await appState.bootstrap() }
            } label: {
                Label("Verbinden & Sender laden", systemImage: "arrow.triangle.2.circlepath")
                    .frame(maxWidth: .infinity)
            }
            .buttonStyle(.borderedProminent)

            Button {
                discovery.discover(
                    currentHost: appState.directHost,
                    tcpPort: appState.directTCPPort,
                    udpPort: appState.directUDPPort,
                    httpPort: appState.serverPort,
                    useHTTPS: appState.useHTTPS
                )
            } label: {
                HStack {
                    Label(discovery.isSearching ? "Suche im Heimnetz…" : "Gerät automatisch suchen", systemImage: "antenna.radiowaves.left.and.right")
                    Spacer()
                    if discovery.isSearching { ProgressView() }
                }
            }
        } header: {
            Text("Empfänger & Verbindung")
        } footer: {
            Text("Lädt Sender, EPG und Live-TV direkt über das WISI-Protokoll – Entschlüsselung läuft auf diesem iPhone.")
        }
    }

    private var discoveredTargetsSection: some View {
        Section("Im WLAN gefunden") {
            ForEach(discovery.discoveredTargets) { target in
                Button {
                    appState.applyDiscoveredTarget(target)
                } label: {
                    HStack {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(target.displayName)
                                .font(.subheadline.weight(.medium))
                                .foregroundColor(.primary)
                            Text("\(target.host) • \(target.modelName)")
                                .font(.caption)
                                .foregroundColor(.secondary)
                        }
                        Spacer()
                        Image(systemName: appState.directHost == target.host ? "checkmark.circle.fill" : "arrow.right.circle")
                            .foregroundColor(appState.directHost == target.host ? .green : .accentColor)
                    }
                }
            }
        }
    }

    private var playbackSection: some View {
        Section("Wiedergabe") {
            Picker("Modus", selection: $appState.playbackMode) {
                ForEach(PlaybackMode.allCases) { mode in
                    Text(mode.displayName).tag(mode)
                }
            }
            .onChange(of: appState.playbackMode) { newMode in
                Task { await appState.switchPlaybackMode(newMode) }
            }

            if appState.playbackMode == .direct {
                Picker("WLAN-Puffer", selection: $appState.bufferPreset) {
                    ForEach(DirectBufferPreset.allCases) { preset in
                        Text(preset.displayName).tag(preset)
                    }
                }
                .onChange(of: appState.bufferPreset) { _ in
                    appState.syncClientConfiguration()
                }
            } else {
                Picker("HLS-Format", selection: $appState.selectedFormat) {
                    ForEach(StreamFormat.allCases) { fmt in
                        Text(fmt.displayName).tag(fmt)
                    }
                }
                .onChange(of: appState.selectedFormat) { _ in
                    appState.syncClientConfiguration()
                }
            }
        }
    }

    private var quickPowerSection: some View {
        Section("Dell-Server Energie") {
            Button {
                appState.syncClientConfiguration()
                Task { await appState.wakeServer() }
            } label: {
                Label("Server aufwecken (Wake-on-LAN)", systemImage: "bolt.fill")
            }
            .disabled(appState.savedServerMAC.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)

            Button(role: .destructive) {
                showSuspendConfirm = true
            } label: {
                Label("In Energie sparen versetzen", systemImage: "moon.zzz.fill")
            }
            .disabled(!appState.serverReachable)
        }
    }

    private var detailsNavigationSection: some View {
        Section("Weitere Einstellungen") {
            NavigationLink {
                HardwareSignalDetailView()
            } label: {
                HStack {
                    Label("Hardware & Signal", systemImage: "cpu")
                    Spacer()
                    Text(appState.directConnected ? appState.directInfo.modelName : "Offline")
                        .font(.caption)
                        .foregroundColor(.secondary)
                }
            }

            NavigationLink {
                CompanionSettingsView()
            } label: {
                HStack {
                    Label("Dell Server Companion", systemImage: "server.rack")
                    Spacer()
                    Text(appState.companionEnabled ? (appState.serverReachable ? "Aktiv" : "Standby") : "Aus")
                        .font(.caption)
                        .foregroundColor(.secondary)
                }
            }

            NavigationLink {
                AdvancedProtocolSettingsView()
            } label: {
                HStack {
                    Label("Erweitert (Ports & AES)", systemImage: "slider.horizontal.3")
                    Spacer()
                    Text(":\(appState.directTCPPort)")
                        .font(.caption.monospacedDigit())
                        .foregroundColor(.secondary)
                }
            }
        }
    }
}

private struct HardwareSignalDetailView: View {
    @EnvironmentObject private var appState: AppState

    var body: some View {
        Form {
            Section("Tuner & Signal (0xF6/0x02)") {
                infoRow("Status", appState.directConnected ? "Verbunden" : "Getrennt")
                VStack(alignment: .leading, spacing: 6) {
                    infoRow("Signalstärke (AGC)", "\(appState.effectiveSignal.strength)%")
                    ProgressView(value: Double(min(100, max(0, appState.effectiveSignal.strength))), total: 100)
                        .tint(.blue)
                }
                VStack(alignment: .leading, spacing: 6) {
                    infoRow("Signalqualität (SNR)", "\(appState.effectiveSignal.quality)% \(appState.effectiveSignal.locked ? "· Lock" : "")")
                    ProgressView(value: Double(min(100, max(0, appState.effectiveSignal.quality))), total: 100)
                        .tint(appState.effectiveSignal.locked ? .green : .orange)
                }
            }

            Section("Gerätedaten (0xFA)") {
                infoRow("Modell", appState.directInfo.modelName)
                infoRow("Tuner-Typ", appState.directInfo.tunerName)
                infoRow("Firmware", appState.directInfo.swVersionStr)
                infoRow("Hardware", appState.directInfo.hwVersionStr)
                infoRow("SVN-Revision", "\(appState.directInfo.svnRevision)")
                if !appState.directInfo.chipId.isEmpty {
                    infoRow("Chip-ID", appState.directInfo.chipId)
                }
                if !appState.directInfo.dongleMac.isEmpty {
                    infoRow("Dongle-MAC", appState.directInfo.dongleMac)
                }
            }

            if appState.activeProgIdx != nil && appState.playbackMode == .direct {
                Section("Lokale Entschlüsselung") {
                    infoRow("Verfahren", "AES-128-ECB (CommonCrypto)")
                    infoRow("Entschlüsselte Pakete", "\(appState.directStats.encryptedPackets)")
                    infoRow("Verworfene Syncs", "\(appState.directStats.syncDrops)")
                    infoRow("Empfangen", String(format: "%.1f MB", Double(appState.directStats.bytes) / 1_048_576.0))
                }
            }

            Section {
                Button("Daten neu auslesen") {
                    Task { await appState.bootstrap() }
                }
            }
        }
        .navigationTitle("Hardware & Signal")
        .navigationBarTitleDisplayMode(.inline)
    }

    private func infoRow(_ label: String, _ value: String) -> some View {
        HStack {
            Text(label)
            Spacer()
            Text(value)
                .font(.caption.monospaced())
                .foregroundColor(.secondary)
                .multilineTextAlignment(.trailing)
        }
    }
}

private struct CompanionSettingsView: View {
    @EnvironmentObject private var appState: AppState
    @State private var portText = "8888"
    @State private var loginPassword = ""

    var body: some View {
        Form {
            Section {
                Toggle("Dell Server Companion nutzen", isOn: $appState.companionEnabled)
                    .onChange(of: appState.companionEnabled) { _ in
                        appState.syncClientConfiguration()
                    }
            } footer: {
                Text("Optional für Server-Timer, Server-Aufnahmen, Wake-on-LAN sowie den Server-HLS-Modus (AirPlay / PiP).")
            }

            if appState.companionEnabled {
                Section("Server-Verbindung") {
                    HStack {
                        Text("Status")
                        Spacer()
                        Text(appState.serverReachable ? "Erreichbar" : "Nicht erreichbar")
                            .font(.caption.weight(.semibold))
                            .foregroundColor(appState.serverReachable ? .green : .secondary)
                    }

                    HStack {
                        Text("IP / Host")
                            .foregroundColor(.secondary)
                        TextField("192.168.179.2", text: $appState.serverHost)
                            .multilineTextAlignment(.trailing)
                            .autocorrectionDisabled()
                            .textInputAutocapitalization(.never)
                    }

                    HStack {
                        Text("HTTP Port")
                            .foregroundColor(.secondary)
                        TextField("8888", text: $portText)
                            .keyboardType(.numberPad)
                            .multilineTextAlignment(.trailing)
                    }

                    Toggle("HTTPS nutzen (:8443)", isOn: $appState.useHTTPS)
                        .onChange(of: appState.useHTTPS) { isHttps in
                            if isHttps && portText == "8888" { portText = "8443" }
                            if !isHttps && portText == "8443" { portText = "8888" }
                        }

                    if appState.useHTTPS {
                        Toggle("Self-Signed CA erlauben", isOn: $appState.allowUntrustedHTTPS)
                    }

                    Button("Speichern & testen") {
                        if let p = Int(portText), (1...65535).contains(p) {
                            appState.serverPort = p
                        }
                        Task { await appState.bootstrap() }
                    }
                    .buttonStyle(.borderedProminent)
                }

                if appState.authRequired {
                    Section("Anmeldung") {
                        SecureField("Server-Passwort", text: $loginPassword)
                        Button("Anmelden") {
                            Task { await appState.login(password: loginPassword) }
                        }
                        .disabled(loginPassword.isEmpty)
                    }
                }

                Section("Wake-on-LAN & RTC") {
                    HStack {
                        Text("Server-MAC")
                            .foregroundColor(.secondary)
                        TextField("AA:BB:CC:DD:EE:FF", text: $appState.savedServerMAC)
                            .multilineTextAlignment(.trailing)
                            .autocorrectionDisabled()
                            .textInputAutocapitalization(.never)
                    }

                    if let pwr = appState.powerStatus {
                        HStack {
                            Text("Status")
                            Spacer()
                            Text("RTC \(pwr.rtcSupported == true ? "OK" : "Aus") • WoL \(pwr.wolMode ?? "-")")
                                .font(.caption)
                                .foregroundColor(.secondary)
                        }
                    }
                }
            }
        }
        .navigationTitle("Dell Server Companion")
        .navigationBarTitleDisplayMode(.inline)
        .onAppear {
            portText = String(appState.serverPort)
        }
    }
}

private struct AdvancedProtocolSettingsView: View {
    @EnvironmentObject private var appState: AppState
    @State private var directTCPText = "8802"
    @State private var directUDPText = "8800"

    var body: some View {
        Form {
            Section {
                HStack {
                    Text("TCP-Steuerport")
                        .foregroundColor(.secondary)
                    TextField("8802", text: $directTCPText)
                        .keyboardType(.numberPad)
                        .multilineTextAlignment(.trailing)
                }

                HStack {
                    Text("UDP-Streamport")
                        .foregroundColor(.secondary)
                    TextField("8800", text: $directUDPText)
                        .keyboardType(.numberPad)
                        .multilineTextAlignment(.trailing)
                }

                Button("Ports übernehmen & neu verbinden") {
                    if let t = UInt16(directTCPText), t > 0 { appState.directTCPPort = t }
                    if let u = UInt16(directUDPText), u > 0 { appState.directUDPPort = u }
                    Task { await appState.bootstrap() }
                }
            } header: {
                Text("Binärprotokoll-Ports")
            }

            Section {
                VStack(alignment: .leading, spacing: 6) {
                    Text("AES-128-ECB Schlüssel (32 Hex-Zeichen)")
                        .font(.caption)
                        .foregroundColor(.secondary)
                    TextField(WisiTSDecryptor.defaultHexKey, text: $appState.aesHexKey)
                        .font(.caption.monospaced())
                        .autocorrectionDisabled()
                        .textInputAutocapitalization(.never)
                        .onChange(of: appState.aesHexKey) { _ in
                            appState.syncClientConfiguration()
                        }
                }

                if appState.aesHexKey.uppercased() != WisiTSDecryptor.defaultHexKey {
                    Button("Standard-Schlüssel wiederherstellen") {
                        appState.aesHexKey = WisiTSDecryptor.defaultHexKey
                        appState.syncClientConfiguration()
                    }
                }
            } header: {
                Text("Lokale Entschlüsselung")
            } footer: {
                Text("Standardmäßig nutzt der WISI OR S2D den Schlüssel 1234567880ABCDEF1234567880ABCDEF.")
            }
        }
        .navigationTitle("Erweitert")
        .navigationBarTitleDisplayMode(.inline)
        .onAppear {
            directTCPText = String(appState.directTCPPort)
            directUDPText = String(appState.directUDPPort)
        }
    }
}
