import SwiftUI

struct SettingsServerView: View {
    @EnvironmentObject private var appState: AppState
    @StateObject private var discovery = ServerDiscovery()

    @State private var portText = "8888"
    @State private var loginPassword = ""
    @State private var showSuspendConfirm = false

    var body: some View {
        NavigationStack {
            Form {
                serverConnectionSection
                discoverySection
                if let status = appState.status {
                    dongleAndStatsSection(status)
                }
                powerAndWolSection
                streamingDefaultsSection
            }
            .navigationTitle("Server & System")
            .navigationBarTitleDisplayMode(.inline)
            .onAppear {
                portText = String(appState.serverPort)
            }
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

    private var serverConnectionSection: some View {
        Section("WISI Server Verbindung") {
            HStack {
                Text("Status")
                Spacer()
                Text(appState.serverReachable ? "Erreichbar" : "Nicht erreichbar")
                    .font(.subheadline.weight(.semibold))
                    .foregroundColor(appState.serverReachable ? .green : .red)
            }

            HStack {
                Text("Host / IP")
                    .foregroundColor(.secondary)
                TextField("192.168.179.2 oder wisi-tv.local", text: $appState.serverHost)
                    .multilineTextAlignment(.trailing)
                    .autocorrectionDisabled()
                    .textInputAutocapitalization(.never)
            }

            HStack {
                Text("Port")
                    .foregroundColor(.secondary)
                TextField("8888", text: $portText)
                    .keyboardType(.numberPad)
                    .multilineTextAlignment(.trailing)
            }

            Toggle("HTTPS nutzen (z. B. Port 8443)", isOn: $appState.useHTTPS)
                .onChange(of: appState.useHTTPS) { isHttps in
                    if isHttps && portText == "8888" { portText = "8443" }
                    if !isHttps && portText == "8443" { portText = "8888" }
                }

            if appState.useHTTPS {
                Toggle("Lokale CA / Self-Signed erlauben", isOn: $appState.allowUntrustedHTTPS)
                Text("Hinweis: Für AirPlay über HTTPS muss die Root-CA einmal über .mobileconfig vertraut sein. HTTP (:8888) funktioniert im Heimnetz sofort ohne Zertifikat.")
                    .font(.caption2)
                    .foregroundColor(.secondary)
            }

            Button("Verbindung speichern & testen") {
                if let p = Int(portText), (1...65535).contains(p) {
                    appState.serverPort = p
                }
                Task { await appState.bootstrap() }
            }
            .buttonStyle(.borderedProminent)

            if appState.authRequired {
                SecureField("Server-Passwort", text: $loginPassword)
                Button("Am Server anmelden") {
                    Task { await appState.login(password: loginPassword) }
                }
                .disabled(loginPassword.isEmpty)
            }
        }
    }

    private var discoverySection: some View {
        Section("Automatische Server-Suche (LAN / mDNS)") {
            Button {
                let custom = ServerEndpoint(
                    host: appState.serverHost,
                    port: Int(portText) ?? 8888,
                    useHTTPS: appState.useHTTPS,
                    displayName: appState.serverHost
                )
                discovery.discover(extraCandidates: [custom])
            } label: {
                HStack {
                    Label(discovery.isSearching ? "Suche läuft…" : "Im Heimnetz suchen", systemImage: "bonjour")
                    Spacer()
                    if discovery.isSearching { ProgressView() }
                }
            }

            ForEach(discovery.discoveredServers) { server in
                Button {
                    portText = String(server.port)
                    appState.applyDiscoveredServer(server)
                } label: {
                    HStack {
                        VStack(alignment: .leading) {
                            Text(server.displayName)
                                .font(.subheadline.weight(.medium))
                                .foregroundColor(.primary)
                            Text(server.id)
                                .font(.caption)
                                .foregroundColor(.secondary)
                        }
                        Spacer()
                        Image(systemName: "arrow.right.circle")
                            .foregroundColor(.accentColor)
                    }
                }
            }
        }
    }

    private func dongleAndStatsSection(_ status: ServerStatus) -> some View {
        Section("WISI Dongle & Server-Status") {
            HStack {
                Text("Dongle")
                Spacer()
                Text(status.connected ? "Verbunden (\(status.ip))" : "Getrennt")
                    .foregroundColor(status.connected ? .green : .orange)
            }

            HStack {
                Text("Signal / Qualität")
                Spacer()
                Text("AGC \(status.signal.strength)% • SNR \(status.signal.quality)% \(status.signal.locked ? "🔒" : "")")
                    .font(.caption.monospacedDigit())
            }

            HStack {
                Text("Speicher frei / RAM")
                Spacer()
                Text("\(Int(status.system.diskFreeMb / 1024)) GB frei • TS \(status.system.timeshiftInRam ? "RAM" : "Disk") • HLS \(status.system.hlsInRam ? "RAM" : "Disk")")
                    .font(.caption)
                    .foregroundColor(.secondary)
            }

            HStack {
                Button(status.connected ? "Dongle neu verbinden" : "Dongle verbinden") {
                    Task {
                        do {
                            let res = try await appState.api.connectDongle()
                            appState.showToast(res.message ?? "Dongle verbunden", level: res.success ? .success : .error)
                            await appState.bootstrap()
                        } catch {
                            appState.showToast(error.localizedDescription, level: .error)
                        }
                    }
                }
                .buttonStyle(.bordered)

                if status.connected {
                    Spacer()
                    Button("Trennen", role: .destructive) {
                        Task {
                            _ = try? await appState.api.disconnectDongle()
                            await appState.refreshStatusOnly()
                        }
                    }
                    .buttonStyle(.bordered)
                }
            }
        }
    }

    private var powerAndWolSection: some View {
        Section("Energie sparen & Wake-on-LAN") {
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
                    Text("RTC / WoL")
                    Spacer()
                    Text("RTC \(pwr.rtcSupported == true ? "OK" : "Aus") • WoL \(pwr.wolMode ?? "-")")
                        .font(.caption)
                        .foregroundColor(.secondary)
                }
            }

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
                Label("Server in Energie sparen versetzen", systemImage: "moon.zzz.fill")
            }
            .disabled(!appState.serverReachable)
        }
    }

    private var streamingDefaultsSection: some View {
        Section("Standard-Wiedergabe") {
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
