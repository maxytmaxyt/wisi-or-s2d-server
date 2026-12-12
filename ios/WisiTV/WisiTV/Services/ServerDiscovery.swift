import Darwin
import Foundation
import Network

@MainActor
final class ServerDiscovery: ObservableObject {
    @Published private(set) var isSearching = false
    @Published private(set) var discoveredTargets: [DirectTargetEndpoint] = []
    @Published private(set) var discoveredServers: [ServerEndpoint] = []

    private var browser: NWBrowser?

    func discover(
        currentHost: String = "192.168.179.2",
        tcpPort: UInt16 = WisiProtocol.defaultTCPPort,
        udpPort: UInt16 = WisiProtocol.defaultUDPPort,
        httpPort: Int = 8888,
        useHTTPS: Bool = false
    ) {
        stop()
        isSearching = true
        discoveredTargets = []
        discoveredServers = []

        var hostSet = [String]()
        func addHost(_ h: String) {
            let trimmed = h.trimmingCharacters(in: .whitespacesAndNewlines)
            if !trimmed.isEmpty && !hostSet.contains(trimmed) {
                hostSet.append(trimmed)
            }
        }

        addHost(currentHost)
        addHost("192.168.179.2")
        addHost("wisi-tv.local")
        addHost("debian.local")
        addHost("192.168.178.32")
        addHost("10.42.0.189")
        addHost("192.168.1.32")
        addHost("192.168.0.32")
        addHost("192.168.2.80")

        let httpCandidates = [
            ServerEndpoint(host: currentHost, port: httpPort, useHTTPS: useHTTPS, displayName: "WISI Server"),
            ServerEndpoint(host: "192.168.179.2", port: 8888, useHTTPS: false, displayName: "WISI Server (LAN)"),
            ServerEndpoint(host: "wisi-tv.local", port: 8888, useHTTPS: false, displayName: "WISI Server (mDNS)"),
            ServerEndpoint(host: "wisi-tv.local", port: 8443, useHTTPS: true, displayName: "WISI Server (HTTPS)"),
        ]

        Task {
            // 1. Direkte Suche auf bekannten IPs/Hostnamen (TCP :8802 + optional :8888)
            await probeHostList(hostSet, tcpPort: tcpPort, udpPort: udpPort, httpPort: httpPort)

            // 2. HTTP-Companion-Suche
            await withTaskGroup(of: ServerEndpoint?.self) { group in
                for cand in httpCandidates {
                    group.addTask { await Self.probeServer(cand) }
                }
                for await match in group {
                    if let match, !self.discoveredServers.contains(where: { $0.id == match.id }) {
                        self.discoveredServers.append(match)
                    }
                }
            }

            // 3. Aktives WLAN-Subnetz des iPhones nach direktem Dongle (:8802) scannen
            if let subnet = Self.localWiFiSubnetPrefix() {
                let subnetHosts = (1...254)
                    .map { "\(subnet).\($0)" }
                    .filter { !hostSet.contains($0) }
                await probeHostList(subnetHosts, tcpPort: tcpPort, udpPort: udpPort, httpPort: httpPort, batchSize: 32)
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
                        await self.probeHostList([hostName], tcpPort: tcpPort, udpPort: udpPort, httpPort: httpPort)
                        for port in [8888, 80] {
                            let ep = ServerEndpoint(host: hostName, port: port, useHTTPS: false, displayName: name)
                            if !self.discoveredServers.contains(where: { $0.id == ep.id }),
                               let verified = await Self.probeServer(ep),
                               !self.discoveredServers.contains(where: { $0.id == verified.id }) {
                                self.discoveredServers.append(verified)
                            }
                        }
                    }
                }
            }
        }
        nwBrowser.start(queue: .main)
        self.browser = nwBrowser

        Task {
            try? await Task.sleep(nanoseconds: 5_000_000_000)
            self.stop()
        }
    }

    func stop() {
        browser?.cancel()
        browser = nil
        isSearching = false
    }

    private func probeHostList(
        _ hosts: [String],
        tcpPort: UInt16,
        udpPort: UInt16,
        httpPort: Int,
        batchSize: Int = 16
    ) async {
        var idx = 0
        while idx < hosts.count {
            let end = min(hosts.count, idx + batchSize)
            let slice = Array(hosts[idx..<end])
            await withTaskGroup(of: DirectTargetEndpoint?.self) { group in
                for host in slice {
                    group.addTask {
                        let ok = await Task.detached(priority: .utility) {
                            WisiDirectClient.probeAPITCP(host: host, port: tcpPort, timeoutMs: 380)
                        }.value
                        guard ok else { return nil }
                        let hasHTTP = await Self.probeServer(
                            ServerEndpoint(host: host, port: httpPort, useHTTPS: false, displayName: host)
                        ) != nil
                        return DirectTargetEndpoint(
                            host: host,
                            tcpPort: tcpPort,
                            udpPort: udpPort,
                            displayName: hasHTTP ? "WISI Proxy / Server (\(host))" : "WISI OR S2D Dongle (\(host))",
                            modelName: hasHTTP ? "Virtueller Dongle-Proxy" : "Direkt-Dongle",
                            hasCompanionHTTP: hasHTTP
                        )
                    }
                }
                for await found in group {
                    if let found, !self.discoveredTargets.contains(where: { $0.id == found.id }) {
                        self.discoveredTargets.append(found)
                    }
                }
            }
            idx = end
        }
    }

    nonisolated static func localWiFiSubnetPrefix() -> String? {
        var ifaddr: UnsafeMutablePointer<ifaddrs>?
        guard getifaddrs(&ifaddr) == 0, let first = ifaddr else { return nil }
        defer { freeifaddrs(ifaddr) }

        var fallbackPrefix: String?
        var cur: UnsafeMutablePointer<ifaddrs>? = first
        while let ptr = cur {
            defer { cur = ptr.pointee.ifa_next }
            guard let addr = ptr.pointee.ifa_addr, addr.pointee.sa_family == UInt8(AF_INET) else {
                continue
            }
            let flags = Int32(bitPattern: ptr.pointee.ifa_flags)
            guard (flags & IFF_UP) != 0, (flags & IFF_LOOPBACK) == 0,
                  let cName = ptr.pointee.ifa_name else { continue }
            let name = String(cString: cName)
            var buf = [CChar](repeating: 0, count: Int(INET_ADDRSTRLEN))
            var sin = addr.withMemoryRebound(to: sockaddr_in.self, capacity: 1) { $0.pointee.sin_addr }
            guard inet_ntop(AF_INET, &sin, &buf, socklen_t(INET_ADDRSTRLEN)) != nil else { continue }
            let ipStr = String(cString: buf)
            let parts = ipStr.split(separator: ".")
            guard parts.count == 4 else { continue }
            let prefix = "\(parts[0]).\(parts[1]).\(parts[2])"
            if name == "en0" {
                return prefix
            }
            if fallbackPrefix == nil {
                fallbackPrefix = prefix
            }
        }
        return fallbackPrefix
    }

    nonisolated static func probeServer(_ endpoint: ServerEndpoint) async -> ServerEndpoint? {
        guard let base = endpoint.baseURL,
              let url = URL(string: "\(base.absoluteString)/api/auth/status") else {
            return nil
        }
        var req = URLRequest(url: url, timeoutInterval: 1.4)
        req.httpMethod = "GET"
        do {
            let delegate = endpoint.useHTTPS ? ProbeTrustDelegate(host: endpoint.host) : nil
            let cfg = URLSessionConfiguration.ephemeral
            cfg.timeoutIntervalForRequest = 1.4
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
