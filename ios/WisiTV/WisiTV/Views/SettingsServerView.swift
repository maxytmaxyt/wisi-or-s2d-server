import SwiftUI

struct SettingsServerView: View {
    @EnvironmentObject private var appState: AppState
    @StateObject private var discovery = ServerDiscovery()

    @State private var directTCPText = "8802"
    @State private var directUDPText = "8800"
    @State private var portText = "8888"
    @State private var loginPassword = ""
    @State private var showSuspendConfirm = false

    var body: some View {
        NavigationStack {
            Form {
                directConnectionSection
                discoverySection
                if appState.directConnected {
                    directHardwareSection
                }
                localDecryptionSection
                companionServerSection
                if appState.companionEnabled {
                    powerAndWolSection
                }
            }
            .navigationTitle("Direkt & System")
            .navigationBarTitleDisplayMode(.inline)
            .onAppear {
                directTCPText = String(appState.directTCPPort)
                directUDPText = String(appState.directUDPPort)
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

    private var directConnectionSection: some View {
        Section {
            HStack {
                Text("Direkt-Protokoll")
                Spacer()
                Text(appState.directConnected ? "Verbunden (:8802 / :8800)" : "Getrennt")
                    .font(.subheadline.weight(.semibold))
                    .foregroundColor(appState.directConnected ? .green : .red)
            }

            HStack {
                Text("Dongle / Proxy IP")
                    .foregroundColor(.secondary)
                TextField("192.168.179.2 oder Dongle-IP", text: $appState.directHost)
                    .multilineTextAlignment(.trailing)
                    .autocorrectionDisabled()
                    .textInputAutocapitalization(.never)
            }

            HStack {
                Text("TCP / UDP Port")
                    .foregroundColor(.secondary)
                Spacer()
                TextField("8802", text: $directTCPText)
                    .keyboardType(.numberPad)
                    .multilineTextAlignment(.trailing)
                    .frame(width: 64)
                Text("/")
                    .foregroundColor(.secondary)
                TextField("8800", text: $directUDPText)
                    .keyboardType(.numberPad)
                    .multilineTextAlignment(.trailing)
                    .frame(width: 64)
            }

            if let err = appState.directError, !err.isEmpty, !appState.directConnected {
                Text(err)
                    .font(.caption2)
                    .foregroundColor(.orange)
            }

            Button("Direkt verbinden & Sender laden") {
                if let t = UInt16(directTCPText), t > 0 { appState.directTCPPort = t }
                if let u = UInt16(directUDPText), u > 0 { appState.directUDPPort = u }
                Task { await appState.bootstrap() }
            }
            .buttonStyle(.borderedProminent)
        } header: {
            Text("Direkte WISI Verbindung (kein Browser / Web-HLS)")
        } footer: {
            Text("Nutzt das binäre APIX-Protokoll direkt mit der Hardware oder über den transparenten Raw-Proxy (:8802 / :8800).")
        }
    }

    private var discoverySection: some View {
        Section("Dongle & Proxy im WLAN suchen") {
            Button {
                discovery.discover(
                    currentHost: appState.directHost,
                    tcpPort: UInt16(directTCPText) ?? WisiProtocol.defaultTCPPort,
                    udpPort: UInt16(directUDPText) ?? WisiProtocol.defaultUDPPort,
                    httpPort: Int(portText) ?? 8888,
                    useHTTPS: appState.useHTTPS
                )
            } label: {
                HStack {
                    Label(discovery.isSearching ? "Scanne Heimnetz & Subnetz…" : "Dongle / Proxy automatisch finden", systemImage: "antenna.radiowaves.left.and.right")
                    Spacer()
                    if discovery.isSearching { ProgressView() }
                }
            }

            ForEach(discovery.discoveredTargets) { target in
                Button {
                    directTCPText = String(target.tcpPort)
                    directUDPText = String(target.udpPort)
                    appState.applyDiscoveredTarget(target)
                } label: {
                    HStack {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(target.displayName)
                                .font(.subheadline.weight(.medium))
                                .foregroundColor(.primary)
                            Text("TCP :\(target.tcpPort) • UDP :\(target.udpPort) • \(target.modelName)")
                                .font(.caption)
                                .foregroundColor(.secondary)
                        }
                        Spacer()
                        Image(systemName: "checkmark.circle")
                            .foregroundColor(.green)
                    }
                }
            }
        }
    }

    private var directHardwareSection: some View {
        Section("WISI Hardware & Signal (0xFA / 0xF6)") {
            HStack {
                Text("Modell / Tuner")
                Spacer()
                Text("\(appState.directInfo.modelName) • \(appState.directInfo.tunerName)")
                    .font(.caption)
                    .foregroundColor(.secondary)
            }
            HStack {
                Text("Signal")
                Spacer()
                Text("AGC \(appState.directSignal.strength)% • SNR \(appState.directSignal.quality)% \(appState.directSignal.locked ? "🔒" : "")")
                    .font(.caption.monospacedDigit())
            }
            HStack {
                Text("Firmware / SVN")
                Spacer()
                Text("\(appState.directInfo.swVersionStr) • SVN \(appState.directInfo.svnRevision)")
                    .font(.caption.monospacedDigit())
                    .foregroundColor(.secondary)
            }
            if !appState.directInfo.chipId.isEmpty {
                HStack {
                    Text("Chip-ID / MAC")
                    Spacer()
                    Text("\(appState.directInfo.chipId) • \(appState.directInfo.dongleMac)")
                        .font(.caption2.monospaced())
                        .foregroundColor(.secondary)
                }
            }
        }
    }

    private var localDecryptionSection: some View {
        Section {
            Picker("Wiedergabe-Engine", selection: $appState.playbackMode) {
                ForEach(PlaybackMode.allCases) { mode in
                    Text(mode.displayName).tag(mode)
                }
            }
            .onChange(of: appState.playbackMode) { newMode in
                Task { await appState.switchPlaybackMode(newMode) }
            }

            if appState.playbackMode == .direct {
                Picker("Puffer auf iPhone", selection: $appState.bufferPreset) {
                    ForEach(DirectBufferPreset.allCases) { preset in
                        Text(preset.displayName).tag(preset)
                    }
                }
                .onChange(of: appState.bufferPreset) { _ in
                    appState.syncClientConfiguration()
                }
            }

            VStack(alignment: .leading, spacing: 4) {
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
                .font(.caption)
            }
        } header: {
            Text("Lokale AES-128-ECB Entschlüsselung (CommonCrypto)")
        } footer: {
            Text("Im Direkt-Modus entschlüsselt dein iPhone alle verschlüsselten 188-Byte MPEG-TS-Pakete selbst lokal im Speicher (0 % Crypto-/Transcode-Last auf dem Server).")
        }
    }

    private var companionServerSection: some View {
        Section {
            Toggle("Dell Companion-Server nutzen (Timer / NAS)", isOn: $appState.companionEnabled)
                .onChange(of: appState.companionEnabled) { _ in
                    appState.syncClientConfiguration()
                }

            if appState.companionEnabled {
                HStack {
                    Text("HTTP Status")
                    Spacer()
                    Text(appState.serverReachable ? "Erreichbar" : "Aus / nicht erreichbar")
                        .font(.caption.weight(.semibold))
                        .foregroundColor(appState.serverReachable ? .green : .secondary)
                }

                HStack {
                    Text("Server IP / Host")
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
                    Toggle("Lokale CA / Self-Signed erlauben", isOn: $appState.allowUntrustedHTTPS)
                }

                if appState.playbackMode == .serverHLS {
                    Picker("Server HLS-Format", selection: $appState.selectedFormat) {
                        ForEach(StreamFormat.allCases) { fmt in
                            Text(fmt.displayName).tag(fmt)
                        }
                    }
                    .onChange(of: appState.selectedFormat) { _ in
                        appState.syncClientConfiguration()
                    }
                }

                Button("Companion speichern & testen") {
                    if let p = Int(portText), (1...65535).contains(p) {
                        appState.serverPort = p
                    }
                    Task { await appState.bootstrap() }
                }

                if appState.authRequired {
                    SecureField("Server-Passwort", text: $loginPassword)
                    Button("Am Server anmelden") {
                        Task { await appState.login(password: loginPassword) }
                    }
                    .disabled(loginPassword.isEmpty)
                }
            }
        } header: {
            Text("Optional: Dell Server Companion (nur Timer, Archiv & WoL)")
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
}
