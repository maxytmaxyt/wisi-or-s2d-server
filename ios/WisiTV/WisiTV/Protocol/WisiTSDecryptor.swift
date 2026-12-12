import CommonCrypto
import Foundation

/// Synchronisiert und validiert 188-Byte MPEG-TS-Pakete analog zu `ts_sync.py`.
final class WisiTSSyncAligner {
    private var lastSeq: Int = -1
    private var prevPayload: Data?

    func reset() {
        lastSeq = -1
        prevPayload = nil
    }

    func align(_ data: Data) -> (chunk: Data, dropped: Bool) {
        let pktSize = WisiProtocol.tsPacketSize
        if data.count < pktSize * 4 {
            return (Data(), true)
        }

        let payload: Data
        if data.count >= WisiProtocol.udpRequestLen + 64 {
            let extra = data.subdata(in: WisiProtocol.udpRequestLen..<(WisiProtocol.udpRequestLen + 64))
            let seq = Int(extra[12])
            let hasExtraCSW = extra.prefix(8) == Data("EXTRACSW".utf8)
            let candidatePayload = data.subdata(in: 0..<WisiProtocol.udpRequestLen)

            if hasExtraCSW || seq != 0 || lastSeq > 0 {
                if lastSeq < 0 {
                    lastSeq = seq
                } else {
                    let diff = (seq - lastSeq) & 0xFF
                    if diff >= 1 && diff < 128 {
                        lastSeq = seq
                    } else {
                        return (Data(), true)
                    }
                }
            } else {
                lastSeq = 0
                if let prev = prevPayload, prev == candidatePayload {
                    return (Data(), true)
                }
            }
            payload = candidatePayload
        } else if data.count > WisiProtocol.udpRequestLen {
            let candidatePayload = data.subdata(in: 0..<WisiProtocol.udpRequestLen)
            if let prev = prevPayload, prev == candidatePayload {
                return (Data(), true)
            }
            payload = candidatePayload
        } else {
            if let prev = prevPayload, prev == data {
                return (Data(), true)
            }
            payload = data
        }

        prevPayload = payload

        let count = payload.count
        var syncOffset = -1
        payload.withUnsafeBytes { rawBuf in
            guard let ptr = rawBuf.bindMemory(to: UInt8.self).baseAddress else { return }
            for i in 0..<count {
                if ptr[i] == WisiProtocol.tsSyncByte {
                    if i + 3 * pktSize < count,
                       ptr[i + pktSize] == WisiProtocol.tsSyncByte,
                       ptr[i + 2 * pktSize] == WisiProtocol.tsSyncByte,
                       ptr[i + 3 * pktSize] == WisiProtocol.tsSyncByte {
                        syncOffset = i
                        break
                    }
                }
            }
        }

        guard syncOffset >= 0 else {
            return (Data(), true)
        }

        let remaining = count - syncOffset
        let completeLen = remaining - (remaining % pktSize)
        guard completeLen > 0 else {
            return (Data(), true)
        }
        return (payload.subdata(in: syncOffset..<(syncOffset + completeLen)), false)
    }
}

/// Lokale AES-128-ECB MPEG-TS Link-Entschlüsselung auf dem iOS-Gerät (`CommonCrypto`).
/// Exakte Entsprechung von `src/wisi_s2d/core/decrypt.py::descramble_ts_block`.
final class WisiTSDecryptor: @unchecked Sendable {
    static let defaultHexKey = "1234567880ABCDEF1234567880ABCDEF"
    static let defaultKey = Data([
        0x12, 0x34, 0x56, 0x78, 0x80, 0xAB, 0xCD, 0xEF,
        0x12, 0x34, 0x56, 0x78, 0x80, 0xAB, 0xCD, 0xEF,
    ])

    private let lock = NSLock()
    private var keyBytes: [UInt8] = Array(defaultKey)

    struct DecryptMetrics: Sendable {
        let encryptedPackets: Int64
        let clearPackets: Int64
    }

    init(hexKey: String = defaultHexKey) {
        updateKey(hex: hexKey)
    }

    func updateKey(hex: String) {
        let parsed = Self.parseHexKey(hex) ?? Array(Self.defaultKey)
        lock.lock()
        keyBytes = parsed
        lock.unlock()
    }

    static func parseHexKey(_ raw: String) -> [UInt8]? {
        let cleaned = raw.filter(\.isHexDigit)
        guard cleaned.count == 32 else { return nil }
        var bytes = [UInt8]()
        bytes.reserveCapacity(16)
        var idx = cleaned.startIndex
        for _ in 0..<16 {
            let next = cleaned.index(idx, offsetBy: 2)
            guard let byte = UInt8(cleaned[idx..<next], radix: 16) else { return nil }
            bytes.append(byte)
            idx = next
        }
        return bytes
    }

    func descrambleBlock(_ block: Data) -> (data: Data, metrics: DecryptMetrics) {
        let pktSize = WisiProtocol.tsPacketSize
        let nPkts = block.count / pktSize
        guard nPkts > 0 else {
            return (block, DecryptMetrics(encryptedPackets: 0, clearPackets: 0))
        }

        lock.lock()
        let activeKey = keyBytes
        lock.unlock()

        var outBytes = [UInt8](block)
        var encSlices = [(offset: Int, length: Int)]()
        encSlices.reserveCapacity(nPkts)
        var cipherBuffer = [UInt8]()
        cipherBuffer.reserveCapacity(block.count)
        var encryptedCount: Int64 = 0
        var clearCount: Int64 = 0

        for i in 0..<nPkts {
            let off = i * pktSize
            if outBytes[off] != WisiProtocol.tsSyncByte {
                continue
            }
            let b3 = outBytes[off + 3]
            let scram = (b3 >> 6) & 0x03
            let hasPayload = ((b3 >> 4) & 0x01) == 1
            if scram == 2 && hasPayload {
                encryptedCount += 1
                outBytes[off + 3] = b3 & 0x7F
                let hasAdapt = (b3 & 0x30) == 0x30
                let adaptLen = hasAdapt ? (Int(outBytes[off + 4]) + 1) : 0
                if adaptLen >= 0 && adaptLen < 184 {
                    let payOff = off + 4 + adaptLen
                    let payLen = 184 - adaptLen
                    let encLen = (payLen / 16) * 16
                    if encLen > 0 {
                        encSlices.append((offset: payOff, length: encLen))
                        cipherBuffer.append(contentsOf: outBytes[payOff..<(payOff + encLen)])
                    }
                }
            } else {
                clearCount += 1
                outBytes[off + 3] = b3 & 0x3F
            }
        }

        if !cipherBuffer.isEmpty {
            let totalEnc = cipherBuffer.count
            var plainBuffer = [UInt8](repeating: 0, count: totalEnc)
            var outMoved: size_t = 0
            let status: CCCryptorStatus = activeKey.withUnsafeBytes { keyPtr in
                cipherBuffer.withUnsafeBytes { inPtr in
                    plainBuffer.withUnsafeMutableBytes { outPtr in
                        CCCrypt(
                            CCOperation(kCCDecrypt),
                            CCAlgorithm(kCCAlgorithmAES),
                            CCOptions(kCCOptionECBMode),
                            keyPtr.baseAddress,
                            kCCKeySizeAES128,
                            nil,
                            inPtr.baseAddress,
                            totalEnc,
                            outPtr.baseAddress,
                            totalEnc,
                            &outMoved
                        )
                    }
                }
            }

            if status == CCCryptorStatus(kCCSuccess) && outMoved == totalEnc {
                var pos = 0
                for slice in encSlices {
                    outBytes.replaceSubrange(
                        slice.offset..<(slice.offset + slice.length),
                        with: plainBuffer[pos..<(pos + slice.length)]
                    )
                    pos += slice.length
                }
            }
        }

        return (Data(outBytes), DecryptMetrics(encryptedPackets: encryptedCount, clearPackets: clearCount))
    }
}
