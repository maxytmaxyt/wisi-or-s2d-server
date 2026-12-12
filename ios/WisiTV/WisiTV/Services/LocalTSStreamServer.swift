import Foundation
import Network

/// Lokaler Loopback-HTTP-Server (`127.0.0.1`) für bereits im iPhone entschlüsselte
/// 188-Byte MPEG-TS-Streams (`http://127.0.0.1:<port>/live/<session>.ts`).
/// Speist `MobileVLCKit` direkt aus dem Arbeitsspeicher ohne Server-HLS/Transcoding.
final class LocalTSStreamServer: @unchecked Sendable {
    private let queue = DispatchQueue(label: "de.wisi.s2d.loopback.ts", qos: .userInitiated)
    private var listener: NWListener?
    private(set) var port: UInt16 = 0

    private var activeSessionId: String = ""
    private var activeClients: [ObjectIdentifier: ClientPipe] = [:]
    private var pendingPrebuffer: [Data] = []
    private var pendingBytes: Int = 0
    private let maxBufferedBytes = 6 * 1024 * 1024

    private final class ClientPipe {
        let connection: NWConnection
        var headerSent = false
        var chunks: [Data] = []
        var queuedBytes: Int = 0
        var isSending = false

        init(connection: NWConnection) {
            self.connection = connection
        }
    }

    func start() async throws -> UInt16 {
        if listener != nil && port > 0 {
            return port
        }

        return try await withCheckedThrowingContinuation { cont in
            queue.async {
                if self.listener != nil && self.port > 0 {
                    cont.resume(returning: self.port)
                    return
                }
                do {
                    let params = NWParameters.tcp
                    params.allowLocalEndpointReuse = true
                    params.requiredInterfaceType = .loopback
                    let nwListener = try NWListener(using: params, on: .any)
                    var resumed = false

                    nwListener.stateUpdateHandler = { [weak self] state in
                        guard let self else { return }
                        switch state {
                        case .ready:
                            let boundPort = nwListener.port?.rawValue ?? 0
                            self.port = boundPort
                            if !resumed {
                                resumed = true
                                cont.resume(returning: boundPort)
                            }
                        case .failed(let err):
                            self.listener = nil
                            self.port = 0
                            if !resumed {
                                resumed = true
                                cont.resume(throwing: err)
                            }
                        default:
                            break
                        }
                    }

                    nwListener.newConnectionHandler = { [weak self] conn in
                        self?.acceptConnection(conn)
                    }

                    self.listener = nwListener
                    nwListener.start(queue: self.queue)
                } catch {
                    cont.resume(throwing: error)
                }
            }
        }
    }

    func beginNewStreamSession() -> (sessionId: String, url: URL?) {
        let sid = UUID().uuidString.replacingOccurrences(of: "-", with: "")
        return queue.sync {
            for (_, pipe) in activeClients {
                pipe.connection.cancel()
            }
            activeClients.removeAll()
            pendingPrebuffer.removeAll()
            pendingBytes = 0
            activeSessionId = sid
            let url = port > 0 ? URL(string: "http://127.0.0.1:\(port)/live/\(sid).ts") : nil
            return (sid, url)
        }
    }

    func pushDecryptedTS(_ data: Data) {
        guard !data.isEmpty else { return }
        queue.async {
            guard !self.activeSessionId.isEmpty else { return }

            if self.activeClients.isEmpty {
                self.pendingPrebuffer.append(data)
                self.pendingBytes += data.count
                while self.pendingBytes > 2 * 1024 * 1024, let first = self.pendingPrebuffer.first {
                    self.pendingPrebuffer.removeFirst()
                    self.pendingBytes -= first.count
                }
                return
            }

            for (id, pipe) in self.activeClients {
                pipe.chunks.append(data)
                pipe.queuedBytes += data.count
                while pipe.queuedBytes > self.maxBufferedBytes, let dropped = pipe.chunks.first {
                    pipe.chunks.removeFirst()
                    pipe.queuedBytes -= dropped.count
                }
                self.pumpClient(id: id)
            }
        }
    }

    func stopAllStreams() {
        queue.async {
            self.activeSessionId = ""
            self.pendingPrebuffer.removeAll()
            self.pendingBytes = 0
            for (_, pipe) in self.activeClients {
                pipe.connection.cancel()
            }
            self.activeClients.removeAll()
        }
    }

    private func acceptConnection(_ conn: NWConnection) {
        let pipe = ClientPipe(connection: conn)
        let id = ObjectIdentifier(pipe)
        conn.stateUpdateHandler = { [weak self] state in
            guard let self else { return }
            switch state {
            case .ready:
                self.readHTTPRequest(id: id, pipe: pipe, accumulated: Data())
            case .failed, .cancelled:
                self.activeClients.removeValue(forKey: id)
            default:
                break
            }
        }
        conn.start(queue: queue)
    }

    private func readHTTPRequest(id: ObjectIdentifier, pipe: ClientPipe, accumulated: Data) {
        pipe.connection.receive(minimumIncompleteLength: 1, maximumLength: 8192) { [weak self] data, _, isComplete, error in
            guard let self else { return }
            if error != nil {
                pipe.connection.cancel()
                return
            }
            var buffer = accumulated
            if let data { buffer.append(data) }

            if let headerEnd = buffer.range(of: Data("\r\n\r\n".utf8)) {
                let reqHead = String(data: buffer[..<headerEnd.lowerBound], encoding: .utf8) ?? ""
                let firstLine = reqHead.split(separator: "\r\n", maxSplits: 1).first ?? ""
                let expectedPath = "/live/\(self.activeSessionId).ts"
                guard !self.activeSessionId.isEmpty, firstLine.contains(expectedPath) else {
                    let notFound = Data("HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".utf8)
                    pipe.connection.send(content: notFound, completion: .contentProcessed { _ in
                        pipe.connection.cancel()
                    })
                    return
                }

                let responseHeader = Data(
                    "HTTP/1.1 200 OK\r\nContent-Type: video/mp2t\r\nCache-Control: no-store, no-cache\r\nConnection: close\r\n\r\n".utf8
                )
                self.activeClients[id] = pipe
                if !self.pendingPrebuffer.isEmpty {
                    pipe.chunks.append(contentsOf: self.pendingPrebuffer)
                    pipe.queuedBytes += self.pendingBytes
                    self.pendingPrebuffer.removeAll()
                    self.pendingBytes = 0
                }
                pipe.isSending = true
                pipe.connection.send(content: responseHeader, completion: .contentProcessed { [weak self] err in
                    guard let self else { return }
                    pipe.headerSent = true
                    pipe.isSending = false
                    if err != nil {
                        self.activeClients.removeValue(forKey: id)
                        pipe.connection.cancel()
                        return
                    }
                    self.pumpClient(id: id)
                })
            } else if isComplete || buffer.count > 16384 {
                pipe.connection.cancel()
            } else {
                self.readHTTPRequest(id: id, pipe: pipe, accumulated: buffer)
            }
        }
    }

    private func pumpClient(id: ObjectIdentifier) {
        guard let pipe = activeClients[id], pipe.headerSent, !pipe.isSending, !pipe.chunks.isEmpty else {
            return
        }
        let batch = pipe.chunks.removeFirst()
        pipe.queuedBytes = max(0, pipe.queuedBytes - batch.count)
        pipe.isSending = true

        pipe.connection.send(content: batch, completion: .contentProcessed { [weak self] err in
            guard let self else { return }
            pipe.isSending = false
            if err != nil {
                self.activeClients.removeValue(forKey: id)
                pipe.connection.cancel()
                return
            }
            self.pumpClient(id: id)
        })
    }
}
