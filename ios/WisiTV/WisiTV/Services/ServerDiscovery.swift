import Foundation
import Network

@MainActor
final class ServerDiscovery: ObservableObject {
    @Published private(set) var isSearching = false
    @Published private(set) var discoveredServers: [ServerEndpoint] = []

    private var browser: NWBrowser?

    func discover(extraCandidates: [ServerEndpoint] = []) {
        stop()
        isSearching = true
        discoveredServers = []

        var candidates: [ServerEndpoint] = extraCandidates + [
            ServerEndpoint(host: "wisi-tv.local", port: 8888, useHTTPS: false, displayName: "WISI Server (mDNS)"),
            ServerEndpoint(host: "192.168.179.2", port: 8888, useHTTPS: false, displayName: "WISI Server (LAN)"),
            ServerEndpoint(host: "wisi-tv.local", port: 8443, useHTTPS: true, displayName: "WISI Server (HTTPS)"),
        ]

        // Deduplizieren
        var seen = Set<String>()
        candidates = candidates.filter { seen.insert($0.id).inserted }

        Task {
            await withTaskGroup(of: ServerEndpoint?.self) { group in
                for cand in candidates {
                    group.addTask {
                        await Self.probeServer(cand)
                    }
                }
                for await match in group {
                    if let match, !self.discoveredServers.contains(where: { $0.id == match.id }) {
                        self.discoveredServers.append(match)
                    }
                }
            }
            if self.browser == nil {
                self.isSearching = false
            }
        }

        let params = NWParameters.tcp
        let nwBrowser = NWBrowser(for: .bonjour(type: "_http._tcp", domain: "local."), using: params)
        nwBrowser.browseResultsChangedHandler = { [weak self] results, _ in
            let names: [String] = results.compactMap { result in
                if case .service(let name, _, _, _) = result.endpoint {
                    return name
                }
                return nil
            }
            Task { @MainActor [weak self] in
                guard let self else { return }
                for name in names {
                    let lower = name.lowercased()
                    if lower.contains("wisi") || lower.contains("debian") || lower.contains("wyse") || lower.contains("tv") {
                        let hostName = name.hasSuffix(".local") ? name : "\(name).local"
                        for port in [8888, 80] {
                            let ep = ServerEndpoint(host: hostName, port: port, useHTTPS: false, displayName: name)
                            if !self.discoveredServers.contains(where: { $0.id == ep.id }) {
                                if let verified = await Self.probeServer(ep),
                                   !self.discoveredServers.contains(where: { $0.id == verified.id }) {
                                    self.discoveredServers.append(verified)
                                }
                            }
                        }
                    }
                }
            }
        }
        nwBrowser.start(queue: .main)
        self.browser = nwBrowser

        Task {
            try? await Task.sleep(nanoseconds: 4_000_000_000)
            self.stop()
        }
    }

    func stop() {
        browser?.cancel()
        browser = nil
        isSearching = false
    }

    nonisolated static func probeServer(_ endpoint: ServerEndpoint) async -> ServerEndpoint? {
        guard let base = endpoint.baseURL,
              let url = URL(string: "\(base.absoluteString)/api/auth/status") else {
            return nil
        }
        var req = URLRequest(url: url, timeoutInterval: 1.8)
        req.httpMethod = "GET"
        do {
            let delegate = endpoint.useHTTPS ? ProbeTrustDelegate(host: endpoint.host) : nil
            let cfg = URLSessionConfiguration.ephemeral
            cfg.timeoutIntervalForRequest = 1.8
            let probeSession = URLSession(configuration: cfg, delegate: delegate, delegateQueue: nil)
            defer { probeSession.invalidateAndCancel() }
            let (data, response) = try await probeSession.data(for: req)
            guard let http = response as? HTTPURLResponse, http.statusCode == 200 else { return nil }
            let decoded = try JSONDecoder().decode(AuthStatusResponse.self, from: data)
            guard decoded.success else { return nil }
            return endpoint
        } catch {
            return nil
        }
    }
}

private final class ProbeTrustDelegate: NSObject, URLSessionDelegate, @unchecked Sendable {
    private let host: String

    init(host: String) {
        self.host = host
    }

    func urlSession(
        _ session: URLSession,
        didReceive challenge: URLAuthenticationChallenge,
        completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void
    ) {
        if challenge.protectionSpace.authenticationMethod == NSURLAuthenticationMethodServerTrust,
           let trust = challenge.protectionSpace.serverTrust,
           challenge.protectionSpace.host.caseInsensitiveCompare(host) == .orderedSame {
            completionHandler(.useCredential, URLCredential(trust: trust))
            return
        }
        completionHandler(.performDefaultHandling, nil)
    }
}
