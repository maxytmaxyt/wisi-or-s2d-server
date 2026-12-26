import SwiftUI

struct ContentView: View {
    @EnvironmentObject private var appState: AppState
    @Environment(\.scenePhase) private var scenePhase
    @State private var selectedTab: Int = 0
    @State private var loginPassword: String = ""

    var body: some View {
        ZStack(alignment: .top) {
            TabView(selection: $selectedTab) {
                LiveTVView()
                    .tabItem {
                        Label("Live TV", systemImage: "tv")
                    }
                    .tag(0)

                EPGView(onPlayChannel: { ch in
                    selectedTab = 0
                    Task { await appState.playChannel(ch) }
                })
                .tabItem {
                    Label("EPG", systemImage: "calendar.day.timeline.leading")
                }
                .tag(1)

                RecordingsTimersView(onOpenPlayer: {
                    selectedTab = 0
                })
                .tabItem {
                    Label("Aufnahmen", systemImage: "record.circle")
                }
                .tag(2)

                SettingsServerView()
                    .tabItem {
                        Label("System", systemImage: "cpu")
                    }
                    .tag(3)
            }
            .tint(Color.accentColor)

            if let toast = appState.toast {
                ToastOverlayView(toast: toast)
                    .padding(.top, 8)
                    .padding(.horizontal, 16)
                    .transition(.move(edge: .top).combined(with: .opacity).combined(with: .scale(scale: 0.96)))
                    .zIndex(99)
            }
        }
        .animation(.spring(response: 0.34, dampingFraction: 0.82), value: appState.toast)
        .onAppear {
            appState.startPolling()
        }
        .onChange(of: scenePhase) { newPhase in
            switch newPhase {
            case .active:
                appState.startPolling()
            case .background:
                appState.stopPolling()
            default:
                break
            }
        }
        .sheet(isPresented: $appState.authRequired) {
            NavigationStack {
                Form {
                    Section("Anmeldung am WISI-Server") {
                        SecureField("Passwort", text: $loginPassword)
                            .submitLabel(.go)
                            .onSubmit {
                                Task { await appState.login(password: loginPassword) }
                            }
                        if let err = appState.authError {
                            Text(err)
                                .font(.caption)
                                .foregroundColor(.red)
                        }
                    }
                    Section {
                        Button("Anmelden") {
                            Task { await appState.login(password: loginPassword) }
                        }
                        .disabled(loginPassword.isEmpty)
                    }
                }
                .navigationTitle("Login erforderlich")
                .navigationBarTitleDisplayMode(.inline)
            }
            .interactiveDismissDisabled(false)
        }
    }
}

private struct ToastOverlayView: View {
    let toast: ToastBanner

    private var tint: Color {
        switch toast.level {
        case .info: return .blue
        case .success: return .green
        case .error: return .red
        }
    }

    private var iconName: String {
        switch toast.level {
        case .info: return "info.circle.fill"
        case .success: return "checkmark.circle.fill"
        case .error: return "exclamationmark.triangle.fill"
        }
    }

    var body: some View {
        HStack(spacing: 10) {
            Image(systemName: iconName)
                .foregroundColor(tint)
            Text(toast.text)
                .font(.subheadline.weight(.medium))
                .foregroundColor(.white)
                .lineLimit(2)
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
        .background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .stroke(tint.opacity(0.6), lineWidth: 1)
        )
        .shadow(radius: 8)
    }
}
