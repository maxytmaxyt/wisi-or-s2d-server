import Darwin
import Foundation

enum WisiDirectError: LocalizedError, Sendable {
    case invalidHost
    case tcpConnectFailed(String)
    case handshakeFailed
    case shortResponse(String)
    case tuneFailed
    case udpSocketFailed(String)

    var errorDescription: String? {
        switch self {
        case .invalidHost:
            return "Ungültige Dongle-/Proxy-Adresse."
        case .tcpConnectFailed(let detail):
            return "TCP :8802 Verbindung fehlgeschlagen (\(detail))."
        case .handshakeFailed:
            return "WISI APIX Handshake (0xF6/0x16) fehlgeschlagen."
        case .shortResponse(let label):
            return "Unvollständige Antwort bei \(label)."
        case .tuneFailed:
            return "Kanalwechsel (0xF6/0x03) konnte nicht getunt werden."
        case .udpSocketFailed(let detail):
            return "UDP-Stream-Socket Fehler (\(detail))."
        }
    }
}

/// Direkter Client für das binäre WISI OR S2D Protokoll (TCP :8802 + UDP :8800).
/// Funktioniert sowohl direkt mit dem Hardware-Dongle als auch mit dem Virtuellen Dongle-Proxy.
final class WisiDirectClient: @unchecked Sendable {
    private let controlQueue = DispatchQueue(label: "de.wisi.s2d.direct.control", qos: .userInitiated)
    private let streamQueue = DispatchQueue(label: "de.wisi.s2d.direct.udp", qos: .userInteractive)
    private let stateLock = NSLock()

    private var host: String = "192.168.179.2"
    private var tcpPort: UInt16 = WisiProtocol.defaultTCPPort
    private var udpPort: UInt16 = WisiProtocol.defaultUDPPort

    private var tcpFD: Int32 = -1
    private var lastPreparedProgIdx: Int?
    private var activeStreamStop = false
    private var activeStreamToken = UUID()
    private let decryptor = WisiTSDecryptor()
    private var keepaliveTimer: DispatchSourceTimer?

    var onSignalUpdate: ((SignalInfo) -> Void)?
    var onConnectionDrop: (() -> Void)?

    func configure(host: String, tcpPort: UInt16, udpPort: UInt16, hexKey: String) {
        stateLock.lock()
        let endpointChanged = (self.host != host || self.tcpPort != tcpPort || self.udpPort != udpPort)
        self.host = host
        self.tcpPort = tcpPort
        self.udpPort = udpPort
        stateLock.unlock()

        decryptor.updateKey(hex: hexKey)
        if endpointChanged {
            disconnect()
        }
    }

    func updateDecryptionKey(hex: String) {
        decryptor.updateKey(hex: hex)
    }

    var isConnected: Bool {
        stateLock.lock()
        defer { stateLock.unlock() }
        return tcpFD >= 0
    }

    func connectAndFetchInfo() async throws -> (DirectDongleInfo, SignalInfo) {
        try await withCheckedThrowingContinuation { cont in
            controlQueue.async {
                do {
                    try self.ensureConnectedSync()
                    let info = self.fetchDongleInfoSync()
                    let sig = (try? self.fetchSignalSync()) ?? SignalInfo(locked: false, strength: 0, quality: 0)
                    self.startKeepaliveTimerLocked()
                    cont.resume(returning: (info, sig))
                } catch {
                    cont.resume(throwing: error)
                }
            }
        }
    }

    func disconnect() {
        stopUDPStream(sendRelease: true)
        controlQueue.async {
            self.stopKeepaliveTimerLocked()
            if self.tcpFD >= 0 {
                _ = try? self.sendRecvSync(WisiProtocol.cmd17Confirm(), dataLen: 4, timeoutMs: 800)
                Darwin.close(self.tcpFD)
                self.tcpFD = -1
            }
            self.lastPreparedProgIdx = nil
        }
    }

    func fetchChannels(favorites: Set<Int>) async throws -> [ChannelItem] {
        try await withCheckedThrowingContinuation { cont in
            controlQueue.async {
                do {
                    let channels = try self.withTCPRetry {
                        let rSize = try self.sendRecvSync(WisiProtocol.cmdChListSize(), dataLen: 8, timeoutMs: 5000)
                        guard rSize.count >= 6 else { throw WisiDirectError.shortResponse("0xF6/0x20") }
                        let xmlSize = WisiProtocol.readUInt32BE(rSize, offset: 2)
                        if xmlSize == 0 || xmlSize > 10 * 1024 * 1024 {
                            return [ChannelItem]()
                        }
                        let xmlData = try self.sendRecvSync(
                            WisiProtocol.cmdChListData(size: xmlSize),
                            dataLen: Int(xmlSize),
                            timeoutMs: 15000
                        )
                        _ = try? self.sendRecvSync(WisiProtocol.cmdChListAck(), dataLen: 8, timeoutMs: 2500)
                        return WisiProtocol.parseChListXML(xmlData, favorites: favorites)
                    }
                    cont.resume(returning: channels)
                } catch {
                    cont.resume(throwing: error)
                }
            }
        }
    }

    func fetchSignal() async throws -> SignalInfo {
        try await withCheckedThrowingContinuation { cont in
            controlQueue.async {
                do {
                    try self.ensureConnectedSync()
                    cont.resume(returning: try self.fetchSignalSync())
                } catch {
                    cont.resume(throwing: error)
                }
            }
        }
    }

    func fetchEPG(for progIdx: Int) async throws -> [EpgEventItem] {
        try await withCheckedThrowingContinuation { cont in
            controlQueue.async {
                do {
                    let pIdx = UInt32(bitPattern: Int32(truncatingIfNeeded: progIdx))
                    let events = try self.withTCPRetry {
                        try self.fetchEpgForProgSync(progIdx: pIdx)
                    }
                    cont.resume(returning: events)
                } catch {
                    cont.resume(throwing: error)
                }
            }
        }
    }

    func fetchEPGDetail(progIdx: Int, eventId: Int) async throws -> String {
        try await withCheckedThrowingContinuation { cont in
            controlQueue.async {
                do {
                    let pIdx = UInt32(bitPattern: Int32(truncatingIfNeeded: progIdx))
                    let eId = UInt16(truncatingIfNeeded: eventId)
                    let desc = try self.withTCPRetry {
                        let sizeResp = try self.sendRecvSync(
                            WisiProtocol.cmdEvtDescSize(progIdx: pIdx, eventId: eId),
                            dataLen: 6,
                            timeoutMs: 4000
                        )
                        guard sizeResp.count >= 6 else { return "" }
                        let size = WisiProtocol.readUInt32BE(sizeResp, offset: 2)
                        guard size > 0, size <= 256 * 1024 else { return "" }
                        let dataResp = try self.sendRecvSync(
                            WisiProtocol.cmdEvtDescData(progIdx: pIdx, length: size, eventId: eId),
                            dataLen: Int(size),
                            timeoutMs: 6000
                        )
                        return WisiProtocol.parseEventDescription(dataResp)
                    }
                    cont.resume(returning: desc)
                } catch {
                    cont.resume(throwing: error)
                }
            }
        }
    }

    func startUDPStream(
        progIdx: Int,
        onDecryptedTS: @escaping @Sendable (Data) -> Void,
        onStats: @escaping @Sendable (DirectStreamStats) -> Void,
        onError: @escaping @Sendable (String) -> Void
    ) {
        stopUDPStream(sendRelease: true)

        let token = UUID()
        stateLock.lock()
        activeStreamStop = false
        activeStreamToken = token
        let targetHost = host
        let targetUDPPort = udpPort
        stateLock.unlock()

        controlQueue.async {
            do {
                try self.withTCPRetry {
                    if self.lastPreparedProgIdx != progIdx {
                        let pIdx = UInt32(bitPattern: Int32(truncatingIfNeeded: progIdx))
                        try self.prepareChannelSync(progIdx: pIdx)
                        self.lastPreparedProgIdx = progIdx
                    }
                }
                guard self.isStreamActive(token: token) else { return }

                self.streamQueue.async {
                    self.runUDPPullLoop(
                        token: token,
                        progIdx: progIdx,
                        host: targetHost,
                        port: targetUDPPort,
                        onDecryptedTS: onDecryptedTS,
                        onStats: onStats,
                        onError: onError
                    )
                }
            } catch {
                onError(error.localizedDescription)
            }
        }
    }

    func stopUDPStream(sendRelease: Bool) {
        stateLock.lock()
        activeStreamStop = true
        activeStreamToken = UUID()
        stateLock.unlock()

        if sendRelease {
            controlQueue.async {
                self.lastPreparedProgIdx = nil
                guard self.tcpFD >= 0 else { return }
                _ = try? self.sendRecvSync(WisiProtocol.cmdStreamRelease(), dataLen: 0, timeoutMs: 1200)
            }
        }
    }

    private func isStreamActive(token: UUID) -> Bool {
        stateLock.lock()
        defer { stateLock.unlock() }
        return !activeStreamStop && activeStreamToken == token
    }

    // MARK: - Control Queue Internal Sync Methods

    private func withTCPRetry<T>(_ body: () throws -> T) throws -> T {
        try ensureConnectedSync()
        do {
            return try body()
        } catch {
            if tcpFD >= 0 {
                Darwin.close(tcpFD)
                tcpFD = -1
            }
            lastPreparedProgIdx = nil
            Thread.sleep(forTimeInterval: 0.08)
            try ensureConnectedSync()
            return try body()
        }
    }

    private func ensureConnectedSync() throws {
        if tcpFD >= 0 { return }

        stateLock.lock()
        let h = host.trimmingCharacters(in: .whitespacesAndNewlines)
        let p = tcpPort
        stateLock.unlock()

        guard !h.isEmpty else { throw WisiDirectError.invalidHost }
        let fd = try Self.connectTCP(host: h, port: p, timeoutMs: 4500)

        tcpFD = fd
        do {
            var r16 = try sendRecvSync(WisiProtocol.cmd16(), dataLen: 12, timeoutMs: 3500)
            guard r16.count >= 3 else { throw WisiDirectError.handshakeFailed }
            _ = try? sendRecvSync(WisiProtocol.cmd17Init(), dataLen: 4, timeoutMs: 3000)

            if r16[2] != 0x01 {
                for _ in 0..<8 {
                    Thread.sleep(forTimeInterval: 0.18)
                    r16 = try sendRecvSync(WisiProtocol.cmd16(), dataLen: 12, timeoutMs: 2500)
                    if r16.count >= 3 && r16[2] == 0x01 { break }
                }
            }
        } catch {
            Darwin.close(fd)
            tcpFD = -1
            throw error
        }
    }

    private func fetchDongleInfoSync() -> DirectDongleInfo {
        let p1 = (try? sendRecvSync(WisiProtocol.cmdDongleInfoPhase1(), dataLen: 64, timeoutMs: 3000)) ?? Data()
        let p2 = (try? sendRecvSync(WisiProtocol.cmdDongleInfoPhase2(), dataLen: 51, timeoutMs: 3000)) ?? Data()
        let p3 = (try? sendRecvSync(WisiProtocol.cmdDongleInfoPhase3(), dataLen: 480, timeoutMs: 3500)) ?? Data()
        return WisiProtocol.parseDongleInfo(phase1: p1, phase2: p2, phase3: p3)
    }

    private func fetchSignalSync() throws -> SignalInfo {
        let r = try sendRecvSync(WisiProtocol.cmdSignal(), dataLen: 17, timeoutMs: 2500)
        guard r.count >= 5 else { throw WisiDirectError.shortResponse("0xF6/0x02") }
        let strength = min(100, max(0, Int(r[3])))
        let quality = min(100, max(0, Int(r[4])))
        let locked = (r[2] & 0x01) != 0 || quality > 0
        return SignalInfo(locked: locked, strength: strength, quality: quality)
    }

    private func prepareChannelSync(progIdx: UInt32) throws {
        var r = try sendRecvSync(WisiProtocol.cmdPrepare(progIdx: progIdx), dataLen: 4, timeoutMs: 4000)
        var retry = 0
        while r.count >= 3 && r[2] == 0 && retry < 3 {
            retry += 1
            Thread.sleep(forTimeInterval: 0.14)
            r = try sendRecvSync(WisiProtocol.cmdPrepare(progIdx: progIdx), dataLen: 4, timeoutMs: 4000)
        }
        if r.count < 3 {
            throw WisiDirectError.tuneFailed
        }
        if let sig = try? fetchSignalSync() {
            onSignalUpdate?(sig)
        }
    }

    private func fetchEpgForProgSync(progIdx: UInt32) throws -> [EpgEventItem] {
        let sizeResp = try sendRecvSync(WisiProtocol.cmdEpgSize(progIdx: progIdx), dataLen: 6, timeoutMs: 4000)
        guard sizeResp.count >= 6 else { return [] }
        let size = WisiProtocol.readUInt32BE(sizeResp, offset: 2)
        guard size > 0, size <= 512 * 1024 else { return [] }
        let xmlData = try sendRecvSync(WisiProtocol.cmdEpgData(progIdx: progIdx, length: size), dataLen: Int(size), timeoutMs: 8000)
        return WisiProtocol.parseEpgXML(xmlData)
    }

    private func startKeepaliveTimerLocked() {
        keepaliveTimer?.cancel()
        let timer = DispatchSource.makeTimerSource(queue: controlQueue)
        timer.schedule(deadline: .now() + 2.5, repeating: 2.5)
        timer.setEventHandler { [weak self] in
            guard let self, self.tcpFD >= 0 else { return }
            do {
                _ = try self.sendRecvSync(WisiProtocol.cmd16(), dataLen: 12, timeoutMs: 2500)
                if let sig = try? self.fetchSignalSync() {
                    self.onSignalUpdate?(sig)
                }
            } catch {
                if self.tcpFD >= 0 {
                    Darwin.close(self.tcpFD)
                    self.tcpFD = -1
                }
                self.stopKeepaliveTimerLocked()
                self.onConnectionDrop?()
            }
        }
        keepaliveTimer = timer
        timer.resume()
    }

    private func stopKeepaliveTimerLocked() {
        keepaliveTimer?.cancel()
        keepaliveTimer = nil
    }

    private func sendRecvSync(_ command: Data, dataLen: Int, timeoutMs: Int32) throws -> Data {
        guard tcpFD >= 0 else {
            throw WisiDirectError.tcpConnectFailed("Socket geschlossen")
        }
        try Self.sendAll(fd: tcpFD, data: command)
        let total = dataLen + WisiProtocol.usbsLen
        let raw = try Self.recvExact(fd: tcpFD, count: total, timeoutMs: timeoutMs)
        if raw.count < min(total, max(dataLen, 1)) {
            throw WisiDirectError.shortResponse("TCP RX \(raw.count)/\(total)B")
        }
        return raw.prefix(dataLen)
    }

    // MARK: - UDP Pull & Local AES-128-ECB Descramble Loop

    private func runUDPPullLoop(
        token: UUID,
        progIdx: Int,
        host: String,
        port: UInt16,
        onDecryptedTS: @escaping (Data) -> Void,
        onStats: @escaping (DirectStreamStats) -> Void,
        onError: @escaping (String) -> Void
    ) {
        var resolvedAddr = sockaddr_in()
        guard Self.resolveIPv4Address(host: host, port: port, into: &resolvedAddr) else {
            onError("Konnte UDP-Ziel \(host):\(port) nicht auflösen.")
            return
        }

        let udpFD = Darwin.socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP)
        guard udpFD >= 0 else {
            onError("UDP Socket fehlgeschlagen: \(String(cString: strerror(errno)))")
            return
        }
        defer { Darwin.close(udpFD) }

        // Großen Kernel-Empfangspuffer anfordern (48.205-Byte UDP-Datagramme sicher puffern)
        for desiredBuf: Int32 in [4 * 1024 * 1024, 2 * 1024 * 1024, 1024 * 1024, 512 * 1024, 256 * 1024] {
            var val = desiredBuf
            if Darwin.setsockopt(udpFD, SOL_SOCKET, SO_RCVBUF, &val, socklen_t(MemoryLayout<Int32>.size)) == 0 {
                break
            }
        }

        // Ephemeral bind damit Quellport stabil bleibt
        var localAddr = sockaddr_in()
        localAddr.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        localAddr.sin_family = sa_family_t(AF_INET)
        localAddr.sin_port = 0
        localAddr.sin_addr.s_addr = INADDR_ANY.bigEndian
        _ = withUnsafePointer(to: &localAddr) { ptr in
            ptr.withMemoryRebound(to: sockaddr.self, capacity: 1) { saPtr in
                Darwin.bind(udpFD, saPtr, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }

        // 0xF9/0x02 UDP-Init senden + kurzes Ack abholen
        Self.sendUDP(fd: udpFD, data: WisiProtocol.cmdUdpInit(), to: &resolvedAddr)
        var rxBuf = [UInt8](repeating: 0, count: 65535)
        _ = Self.recvUDP(fd: udpFD, buffer: &rxBuf, timeoutMs: 120)

        let aligner = WisiTSSyncAligner()
        let cmdFirst = WisiProtocol.cmdUdpTsBlock(first: true)
        let cmdRetry = WisiProtocol.cmdUdpTsBlock(first: false)

        let startMono = DispatchTime.now().uptimeNanoseconds
        var winStart = startMono
        var winBytes: Int64 = 0
        var lastKbps = 0.0
        var stats = DirectStreamStats(progIdx: progIdx)
        var retryLast = false

        while isStreamActive(token: token) {
            Self.sendUDP(fd: udpFD, data: retryLast ? cmdRetry : cmdFirst, to: &resolvedAddr)
            stats.pulls += 1

            var packetData: Data?
            let pullDeadline = DispatchTime.now().uptimeNanoseconds + 160_000_000
            while isStreamActive(token: token) {
                let nowNs = DispatchTime.now().uptimeNanoseconds
                if nowNs >= pullDeadline { break }
                let remMs = max(10, min(50, Int32((pullDeadline - nowNs) / 1_000_000)))
                guard let rx = Self.recvUDP(fd: udpFD, buffer: &rxBuf, timeoutMs: remMs) else {
                    break
                }
                if rx.count >= 4 && rx[0] == 0x55 && rx[1] == 0x53 && rx[2] == 0x42 && rx[3] == 0x53 {
                    continue // USBS
                }
                if rx.count >= 2 && rx[0] == 0xF9 && rx[1] == 0x0A {
                    continue // Speedtest header
                }
                packetData = rx
                break
            }

            guard let rawUdp = packetData else {
                retryLast = true
                continue
            }

            let aligned = aligner.align(rawUdp)
            if aligned.dropped || aligned.chunk.isEmpty {
                retryLast = true
                stats.syncDrops += 1
                Thread.sleep(forTimeInterval: 0.008)
                continue
            }
            retryLast = false

            // Lokale AES-128-ECB Entschlüsselung direkt auf dem iPhone!
            let descrambled = decryptor.descrambleBlock(aligned.chunk)
            onDecryptedTS(descrambled.data)

            stats.blocks += 1
            stats.bytes += Int64(descrambled.data.count)
            stats.encryptedPackets += descrambled.metrics.encryptedPackets
            stats.clearPackets += descrambled.metrics.clearPackets
            stats.decryptedPackets += descrambled.metrics.encryptedPackets + descrambled.metrics.clearPackets

            winBytes += Int64(descrambled.data.count)
            let nowNs = DispatchTime.now().uptimeNanoseconds
            stats.elapsedSeconds = Double(nowNs - startMono) / 1_000_000_000.0
            let winDt = Double(nowNs - winStart) / 1_000_000_000.0
            if winDt >= 1.5 {
                lastKbps = (Double(winBytes) / 1024.0) / winDt
                winStart = nowNs
                winBytes = 0
                stats.kbps = lastKbps
            } else if lastKbps > 0 {
                stats.kbps = lastKbps
            } else {
                stats.kbps = (Double(winBytes) / 1024.0) / max(winDt, 0.05)
            }

            if stats.blocks == 1 || stats.blocks % 8 == 0 {
                let snap = stats
                onStats(snap)
            }
        }
    }

    // MARK: - Low-Level POSIX Socket Helpers

    static func probeAPITCP(host: String, port: UInt16 = WisiProtocol.defaultTCPPort, timeoutMs: Int32 = 450) -> Bool {
        guard let fd = try? connectTCP(host: host, port: port, timeoutMs: timeoutMs) else {
            return false
        }
        defer { Darwin.close(fd) }
        guard (try? sendAll(fd: fd, data: WisiProtocol.cmd16())) != nil,
              let rx = try? recvExact(fd: fd, count: 25, timeoutMs: timeoutMs),
              rx.count >= 3,
              rx[0] == 0xF6, rx[1] == 0x16 else {
            return false
        }
        return true
    }

    private static func resolveIPv4Address(host: String, port: UInt16, into addrOut: inout sockaddr_in) -> Bool {
        var hints = addrinfo()
        hints.ai_family = AF_INET
        hints.ai_socktype = SOCK_STREAM

        var resPtr: UnsafeMutablePointer<addrinfo>?
        let status = getaddrinfo(host, String(port), &hints, &resPtr)
        guard status == 0, let first = resPtr else {
            return false
        }
        defer { freeaddrinfo(resPtr) }

        var cur: UnsafeMutablePointer<addrinfo>? = first
        while let info = cur {
            if info.pointee.ai_family == AF_INET,
               let sa = info.pointee.ai_addr,
               Int(info.pointee.ai_addrlen) >= MemoryLayout<sockaddr_in>.size {
                sa.withMemoryRebound(to: sockaddr_in.self, capacity: 1) { inPtr in
                    addrOut = inPtr.pointee
                }
                addrOut.sin_port = port.bigEndian
                return true
            }
            cur = info.pointee.ai_next
        }
        return false
    }

    private static func connectTCP(host: String, port: UInt16, timeoutMs: Int32) throws -> Int32 {
        var addr = sockaddr_in()
        guard resolveIPv4Address(host: host, port: port, into: &addr) else {
            throw WisiDirectError.invalidHost
        }

        let fd = Darwin.socket(AF_INET, SOCK_STREAM, IPPROTO_TCP)
        guard fd >= 0 else {
            throw WisiDirectError.tcpConnectFailed(String(cString: strerror(errno)))
        }

        var noDelay: Int32 = 1
        _ = Darwin.setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &noDelay, socklen_t(MemoryLayout<Int32>.size))
        var noSigPipe: Int32 = 1
        _ = Darwin.setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &noSigPipe, socklen_t(MemoryLayout<Int32>.size))

        let origFlags = Darwin.fcntl(fd, F_GETFL, 0)
        _ = Darwin.fcntl(fd, F_SETFL, origFlags | O_NONBLOCK)

        let rc = withUnsafePointer(to: &addr) { ptr in
            ptr.withMemoryRebound(to: sockaddr.self, capacity: 1) { saPtr in
                Darwin.connect(fd, saPtr, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }
        if rc != 0 && errno != EINPROGRESS {
            let err = String(cString: strerror(errno))
            Darwin.close(fd)
            throw WisiDirectError.tcpConnectFailed(err)
        }

        if rc != 0 {
            var pfd = pollfd(fd: fd, events: Int16(POLLOUT), revents: 0)
            let pr = Darwin.poll(&pfd, 1, timeoutMs)
            if pr <= 0 {
                Darwin.close(fd)
                throw WisiDirectError.tcpConnectFailed("Zeitüberschreitung")
            }
            var soErr: Int32 = 0
            var soLen = socklen_t(MemoryLayout<Int32>.size)
            _ = Darwin.getsockopt(fd, SOL_SOCKET, SO_ERROR, &soErr, &soLen)
            if soErr != 0 {
                Darwin.close(fd)
                throw WisiDirectError.tcpConnectFailed(String(cString: strerror(soErr)))
            }
        }

        _ = Darwin.fcntl(fd, F_SETFL, origFlags & ~O_NONBLOCK)
        return fd
    }

    private static func sendAll(fd: Int32, data: Data) throws {
        try data.withUnsafeBytes { rawBuf in
            guard let base = rawBuf.baseAddress else { return }
            var sent = 0
            while sent < data.count {
                let n = Darwin.send(fd, base.advanced(by: sent), data.count - sent, 0)
                if n <= 0 {
                    throw WisiDirectError.tcpConnectFailed(String(cString: strerror(errno)))
                }
                sent += n
            }
        }
    }

    private static func recvExact(fd: Int32, count: Int, timeoutMs: Int32) throws -> Data {
        var buf = Data(capacity: count)
        var tmp = [UInt8](repeating: 0, count: min(65536, max(1024, count)))
        let deadline = DispatchTime.now().uptimeNanoseconds + UInt64(timeoutMs) * 1_000_000

        while buf.count < count {
            let now = DispatchTime.now().uptimeNanoseconds
            if now >= deadline { break }
            let remMs = max(1, Int32((deadline - now) / 1_000_000))
            var pfd = pollfd(fd: fd, events: Int16(POLLIN), revents: 0)
            let pr = Darwin.poll(&pfd, 1, remMs)
            if pr <= 0 { break }
            let want = min(tmp.count, count - buf.count)
            let n = tmp.withUnsafeMutableBytes { ptr -> Int in
                guard let base = ptr.baseAddress else { return -1 }
                return Darwin.recv(fd, base, want, 0)
            }
            if n <= 0 { break }
            buf.append(contentsOf: tmp.prefix(n))
        }
        return buf
    }

    private static func sendUDP(fd: Int32, data: Data, to addr: inout sockaddr_in) {
        data.withUnsafeBytes { rawBuf in
            guard let base = rawBuf.baseAddress else { return }
            withUnsafePointer(to: &addr) { ptr in
                ptr.withMemoryRebound(to: sockaddr.self, capacity: 1) { saPtr in
                    _ = Darwin.sendto(fd, base, data.count, 0, saPtr, socklen_t(MemoryLayout<sockaddr_in>.size))
                }
            }
        }
    }

    private static func recvUDP(fd: Int32, buffer: inout [UInt8], timeoutMs: Int32) -> Data? {
        var pfd = pollfd(fd: fd, events: Int16(POLLIN), revents: 0)
        let pr = Darwin.poll(&pfd, 1, timeoutMs)
        guard pr > 0 else { return nil }
        let maxLen = buffer.count
        let n = buffer.withUnsafeMutableBytes { ptr -> Int in
            guard let base = ptr.baseAddress else { return -1 }
            return Darwin.recvfrom(fd, base, maxLen, 0, nil, nil)
        }
        guard n > 0 else { return nil }
        return Data(buffer.prefix(n))
    }
}
