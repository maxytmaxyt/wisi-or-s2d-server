import Foundation

enum WisiProtocol {
    static let defaultTCPPort: UInt16 = 8802
    static let defaultUDPPort: UInt16 = 8800
    static let magicTag: [UInt8] = [0xA0, 0xCB, 0x03, 0x37]
    static let udpRequestLen = 0xBC00 // 48_128 bytes
    static let udpResponseSize = 48_205 // 48_128 + 64 + 13
    static let tsPacketSize = 188
    static let tsSyncByte: UInt8 = 0x47
    static let usbsLen = 13

    static let tv2sMagic: UInt32 = 0x54563253
    static let tv2sVersion: UInt16 = 0x0100
    static let tv2sDiscoverOpcode: UInt16 = 0x0001

    // MARK: - 31-Byte USBC Command Block Builder (matches protocol.py)

    static func buildUSBC(
        dataLen: UInt32,
        flags: UInt8,
        prefix: UInt8,
        opcode: UInt8,
        payload: [UInt8] = []
    ) -> Data {
        var cdb = [UInt8]()
        cdb.reserveCapacity(16)
        cdb.append(prefix)
        cdb.append(contentsOf: [0x41, 0x50, 0x49, 0x58]) // "APIX"
        cdb.append(opcode)
        cdb.append(contentsOf: payload)
        if cdb.count < 16 {
            cdb.append(contentsOf: repeatElement(0x00, count: 16 - cdb.count))
        } else if cdb.count > 16 {
            cdb = Array(cdb.prefix(16))
        }

        var packet = Data(capacity: 31)
        packet.append(contentsOf: [0x55, 0x53, 0x42, 0x43]) // "USBC"
        packet.append(contentsOf: magicTag)
        var beLen = dataLen.bigEndian
        withUnsafeBytes(of: &beLen) { packet.append(contentsOf: $0) }
        packet.append(flags)
        packet.append(0x00)
        packet.append(0x10)
        packet.append(contentsOf: cdb)
        return packet
    }

    private static func bigEndianBytes(_ value: UInt32) -> [UInt8] {
        var be = value.bigEndian
        return withUnsafeBytes(of: &be) { Array($0) }
    }

    private static func bigEndianBytes(_ value: UInt16) -> [UInt8] {
        var be = value.bigEndian
        return withUnsafeBytes(of: &be) { Array($0) }
    }

    // MARK: - TCP Commands (0xF6 / 0xF8 / 0xFA)

    static func cmd16() -> Data {
        buildUSBC(dataLen: 12, flags: 0x80, prefix: 0xF6, opcode: 0x16)
    }

    static func cmd17Init() -> Data {
        buildUSBC(dataLen: 4, flags: 0x80, prefix: 0xF6, opcode: 0x17)
    }

    static func cmd17Confirm() -> Data {
        buildUSBC(dataLen: 4, flags: 0x80, prefix: 0xF6, opcode: 0x17, payload: [0x01, 0x00, 0x00, 0x00])
    }

    static func cmdSignal() -> Data {
        buildUSBC(dataLen: 17, flags: 0x80, prefix: 0xF6, opcode: 0x02)
    }

    static func cmdPrepare(progIdx: UInt32) -> Data {
        buildUSBC(
            dataLen: 4,
            flags: 0x80,
            prefix: 0xF6,
            opcode: 0x03,
            payload: [0x00, 0x00, 0x00, 0x02] + bigEndianBytes(progIdx)
        )
    }

    static func cmdStreamRelease() -> Data {
        var data = buildUSBC(dataLen: 4, flags: 0x00, prefix: 0xF8, opcode: 0x07)
        data.append(contentsOf: [0x01, 0x00, 0x00, 0x00])
        return data
    }

    static func cmdChListSize() -> Data {
        buildUSBC(dataLen: 8, flags: 0x80, prefix: 0xF6, opcode: 0x20)
    }

    static func cmdChListData(size: UInt32) -> Data {
        buildUSBC(dataLen: size, flags: 0x80, prefix: 0xF6, opcode: 0x21)
    }

    static func cmdChListAck() -> Data {
        buildUSBC(dataLen: 8, flags: 0x80, prefix: 0xF6, opcode: 0x22)
    }

    static func cmdEpgSize(progIdx: UInt32) -> Data {
        buildUSBC(
            dataLen: 6,
            flags: 0x80,
            prefix: 0xF6,
            opcode: 0x30,
            payload: [0x00, 0x00, 0x00, 0x00] + bigEndianBytes(progIdx)
        )
    }

    static func cmdEpgData(progIdx: UInt32, offset: UInt16 = 0, length: UInt32) -> Data {
        buildUSBC(
            dataLen: length,
            flags: 0x80,
            prefix: 0xF6,
            opcode: 0x31,
            payload: [0x00, 0x00, 0x00, 0x00] + bigEndianBytes(progIdx) + bigEndianBytes(offset)
        )
    }

    static func cmdEvtDescSize(progIdx: UInt32, eventId: UInt16) -> Data {
        buildUSBC(
            dataLen: 6,
            flags: 0x80,
            prefix: 0xF6,
            opcode: 0x35,
            payload: [0x00, 0x00] + bigEndianBytes(eventId) + bigEndianBytes(progIdx)
        )
    }

    static func cmdEvtDescData(progIdx: UInt32, length: UInt32, eventId: UInt16) -> Data {
        buildUSBC(
            dataLen: length,
            flags: 0x80,
            prefix: 0xF6,
            opcode: 0x36,
            payload: [0x00, 0x00] + bigEndianBytes(eventId) + bigEndianBytes(progIdx)
        )
    }

    static func cmdDongleInfoPhase1() -> Data {
        buildUSBC(dataLen: 64, flags: 0x80, prefix: 0xFA, opcode: 0x00)
    }

    static func cmdDongleInfoPhase2() -> Data {
        buildUSBC(dataLen: 51, flags: 0x80, prefix: 0xFA, opcode: 0x07)
    }

    static func cmdDongleInfoPhase3() -> Data {
        buildUSBC(dataLen: 480, flags: 0x80, prefix: 0xFA, opcode: 0x08)
    }

    // MARK: - UDP Stream Commands (0xF9)

    static func cmdUdpInit() -> Data {
        buildUSBC(dataLen: 0, flags: 0x00, prefix: 0xF9, opcode: 0x02, payload: [0x01])
    }

    static func cmdUdpTsBlock(first: Bool) -> Data {
        buildUSBC(
            dataLen: UInt32(udpRequestLen),
            flags: 0x80,
            prefix: 0xF9,
            opcode: 0x01,
            payload: [first ? 0x00 : 0x01]
        )
    }

    // MARK: - TV2S Discovery Request (Port 8802 UDP)

    static func buildDiscoveryRequest(sequenceId: UInt32 = 1) -> Data {
        let body = Data("{\"cmd\":\"DISCOVER_DONGLE\",\"app_id\":\"com.tivicon.tv2smart\"}".utf8)
        var pkt = Data(capacity: 16 + body.count)
        pkt.append(contentsOf: bigEndianBytes(tv2sMagic))
        pkt.append(contentsOf: bigEndianBytes(tv2sVersion))
        pkt.append(contentsOf: bigEndianBytes(tv2sDiscoverOpcode))
        pkt.append(contentsOf: bigEndianBytes(sequenceId))
        pkt.append(contentsOf: bigEndianBytes(UInt32(body.count)))
        pkt.append(body)
        return pkt
    }

    // MARK: - Binary Helpers

    static func readUInt16BE(_ data: Data, offset: Int) -> UInt16 {
        guard offset >= 0, offset + 2 <= data.count else { return 0 }
        return (UInt16(data[offset]) << 8) | UInt16(data[offset + 1])
    }

    static func readUInt32BE(_ data: Data, offset: Int) -> UInt32 {
        guard offset >= 0, offset + 4 <= data.count else { return 0 }
        return (UInt32(data[offset]) << 24)
            | (UInt32(data[offset + 1]) << 16)
            | (UInt32(data[offset + 2]) << 8)
            | UInt32(data[offset + 3])
    }

    // MARK: - Dongle Info Parsers

    static func parseDongleInfo(phase1: Data, phase2: Data, phase3: Data) -> DirectDongleInfo {
        var info = DirectDongleInfo()
        if phase1.count >= 32 {
            let tt = Int(phase1[2])
            let tunerNames = [26: "DVB-S2", 25: "DVB-S", 1: "DVB-T", 2: "DVB-C", 4: "ISDB-T"]
            info.tunerType = tt
            info.tunerName = tunerNames[tt] ?? "Unbekannt (\(tt))"
            let hw = Int(readUInt16BE(phase1, offset: 5))
            let sw = Int(readUInt16BE(phase1, offset: 7))
            info.hwVersionStr = hw > 0 ? String(format: "v%d.%d (0x%04X)", (hw >> 8) & 0xFF, hw & 0xFF, hw) : "0"
            info.swVersionStr = sw > 0 ? String(format: "v%d.%d (0x%04X)", (sw >> 8) & 0xFF, sw & 0xFF, sw) : "0"
            info.loaderVersion = Int(phase1[9])
            if phase1.count >= 20 {
                info.chipId = phase1[12..<20].map { String(format: "%02x", $0) }.joined()
            }
            if phase1.count >= 26 {
                info.serialId = phase1[20..<26].map { String(format: "%02x", $0) }.joined()
            }
        }
        if phase2.count >= 35 {
            let modelSlice = phase2[3..<35]
            let rawModel = modelSlice.prefix { $0 != 0 }
            if let modelStr = String(data: Data(rawModel), encoding: .ascii)?
                .trimmingCharacters(in: .whitespacesAndNewlines), !modelStr.isEmpty {
                info.modelName = modelStr
            }
            if phase2.count >= 39 {
                info.svnRevision = Int(readUInt32BE(phase2, offset: 35))
            }
        }
        if phase3.count >= 16 {
            info.dongleMac = phase3[2..<8].map { String(format: "%02x", $0) }.joined(separator: ":")
            info.dongleIp = phase3[8..<12].map { String($0) }.joined(separator: ".")
            info.clientIp = phase3[12..<16].map { String($0) }.joined(separator: ".")
        }
        return info
    }

    // MARK: - XML Helpers (<ch_List>, EPG, Event Descriptions)

    static func unescapeHTML(_ raw: String) -> String {
        var result = raw
            .replacingOccurrences(of: "&amp;", with: "&")
            .replacingOccurrences(of: "&lt;", with: "<")
            .replacingOccurrences(of: "&gt;", with: ">")
            .replacingOccurrences(of: "&quot;", with: "\"")
            .replacingOccurrences(of: "&apos;", with: "'")
            .replacingOccurrences(of: "&#39;", with: "'")
        if result.contains("&#"), let regex = try? NSRegularExpression(pattern: "&#(x?[0-9A-Fa-f]+);") {
            let ns = result as NSString
            let matches = regex.matches(in: result, range: NSRange(location: 0, length: ns.length))
            for m in matches.reversed() {
                let codeStr = ns.substring(with: m.range(at: 1))
                let code: UInt32? = codeStr.lowercased().hasPrefix("x")
                    ? UInt32(codeStr.dropFirst(), radix: 16)
                    : UInt32(codeStr, radix: 10)
                if let code, let scalar = UnicodeScalar(code) {
                    result = (result as NSString).replacingCharacters(in: m.range, with: String(Character(scalar)))
                }
            }
        }
        return result
    }

    private static func parseAttrs(from tagBody: String) -> [String: String] {
        var attrs = [String: String]()
        guard let regex = try? NSRegularExpression(pattern: "(\\w+)\\s*=\\s*([\"'])(.*?)\\2", options: [.dotMatchesLineSeparators]) else {
            return attrs
        }
        let ns = tagBody as NSString
        for match in regex.matches(in: tagBody, range: NSRange(location: 0, length: ns.length)) {
            let key = ns.substring(with: match.range(at: 1))
            let val = ns.substring(with: match.range(at: 3))
            attrs[key] = unescapeHTML(val).trimmingCharacters(in: .whitespacesAndNewlines)
        }
        return attrs
    }

    private static func parseProgIdx(_ raw: String?, fallback: Int = 0) -> Int {
        guard let raw else { return fallback }
        let s = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        if s.isEmpty { return fallback }
        if s.lowercased().hasPrefix("0x") {
            return Int(s.dropFirst(2), radix: 16) ?? fallback
        }
        if s.contains(where: { ("a"..."f").contains($0) || ("A"..."F").contains($0) }) {
            return Int(s, radix: 16) ?? fallback
        }
        return Int(s, radix: 10) ?? Int(s, radix: 16) ?? fallback
    }

    private static func parseIntAuto(_ raw: String?, fallback: Int = 0) -> Int {
        guard let raw else { return fallback }
        let s = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        if s.isEmpty { return fallback }
        if s.lowercased().hasPrefix("0x") {
            return Int(s.dropFirst(2), radix: 16) ?? fallback
        }
        return Int(s, radix: 10) ?? fallback
    }

    static func parseChListXML(_ data: Data, favorites: Set<Int> = []) -> [ChannelItem] {
        let trimmed = Data(data.prefix { $0 != 0 })
        let text = String(data: trimmed, encoding: .utf8)
            ?? String(data: trimmed, encoding: .isoLatin1)
            ?? ""
        guard !text.isEmpty,
              let regex = try? NSRegularExpression(pattern: "<ch\\s+([^>]+?)(?:/>|>)", options: [.dotMatchesLineSeparators]) else {
            return []
        }

        let ns = text as NSString
        var items = [ChannelItem]()
        for match in regex.matches(in: text, range: NSRange(location: 0, length: ns.length)) {
            let attrs = parseAttrs(from: ns.substring(with: match.range(at: 1)))
            let progIdx = parseProgIdx(attrs["prog_idx"])
            let chType = attrs["type"] ?? "TV"
            let fta = (attrs["fta"] ?? "1") == "1"
            let isRadio = chType.uppercased().contains("RD") || chType.uppercased().contains("RAD")
            items.append(ChannelItem(
                progIdx: progIdx,
                progIdxHex: String(format: "0x%08X", UInt32(bitPattern: Int32(truncatingIfNeeded: progIdx))),
                serviceId: parseIntAuto(attrs["s_id"]),
                tsId: parseIntAuto(attrs["ts_id"]),
                freq: parseIntAuto(attrs["freq"]),
                pol: attrs["pol"] ?? "",
                sym: parseIntAuto(attrs["sym"]),
                lcn: parseIntAuto(attrs["lcn"]),
                name: attrs["s_name"] ?? "Unbekannt",
                fta: fta,
                isRadio: isRadio,
                isEncrypted: !fta,
                chType: chType,
                isFavorite: favorites.contains(progIdx),
                currentShow: "",
                currentTime: "",
                nextShow: "",
                showProgress: 0,
                showRemainingMin: 0
            ))
        }
        return items.sorted {
            let lhsLcn = $0.lcn > 0 ? $0.lcn : 999_999
            let rhsLcn = $1.lcn > 0 ? $1.lcn : 999_999
            if lhsLcn != rhsLcn { return lhsLcn < rhsLcn }
            return $0.name.localizedCaseInsensitiveCompare($1.name) == .orderedAscending
        }
    }

    static func normalizeEpgDate(_ rawDate: String) -> String {
        let s = rawDate.trimmingCharacters(in: .whitespacesAndNewlines)
        if let mjd = Int(s), (40000...99999).contains(mjd), s.allSatisfy(\.isNumber) {
            var comps = DateComponents()
            comps.year = 1858
            comps.month = 11
            comps.day = 17
            comps.timeZone = TimeZone(secondsFromGMT: 0)
            let cal = Calendar(identifier: .gregorian)
            if let epoch = cal.date(from: comps),
               let date = cal.date(byAdding: .day, value: mjd, to: epoch) {
                let fmt = DateFormatter()
                fmt.locale = Locale(identifier: "en_US_POSIX")
                fmt.timeZone = TimeZone(secondsFromGMT: 0)
                fmt.dateFormat = "yyyy-MM-dd"
                return fmt.string(from: date)
            }
        }
        return s
    }

    static func convertUtcToLocalEpg(rawDate: String, rawTime: String) -> (String, String) {
        let normDate = normalizeEpgDate(rawDate)
        let cleanTime = rawTime.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !normDate.isEmpty, cleanTime.contains(":") else {
            return (normDate, cleanTime)
        }
        let timeParts = cleanTime.split(separator: ":")
        guard timeParts.count >= 2, let hh = Int(timeParts[0]), let mm = Int(timeParts[1]) else {
            return (normDate, cleanTime)
        }

        let inFmt = DateFormatter()
        inFmt.locale = Locale(identifier: "en_US_POSIX")
        inFmt.timeZone = TimeZone(secondsFromGMT: 0)
        var parsedDate: Date?
        for fmt in ["yyyy-MM-dd", "dd/MM/yyyy", "dd.MM.yyyy"] {
            inFmt.dateFormat = fmt
            if let d = inFmt.date(from: normDate) {
                parsedDate = d
                break
            }
        }
        guard let base = parsedDate else { return (normDate, cleanTime) }
        var utcCal = Calendar(identifier: .gregorian)
        utcCal.timeZone = TimeZone(secondsFromGMT: 0)!
        var comps = utcCal.dateComponents([.year, .month, .day], from: base)
        comps.hour = hh
        comps.minute = mm
        comps.second = 0
        guard let utcDate = utcCal.date(from: comps) else { return (normDate, cleanTime) }

        let outDateFmt = DateFormatter()
        outDateFmt.locale = Locale(identifier: "en_US_POSIX")
        outDateFmt.timeZone = TimeZone.current
        outDateFmt.dateFormat = "yyyy-MM-dd"

        let outTimeFmt = DateFormatter()
        outTimeFmt.locale = Locale(identifier: "en_US_POSIX")
        outTimeFmt.timeZone = TimeZone.current
        outTimeFmt.dateFormat = "HH:mm"
        return (outDateFmt.string(from: utcDate), outTimeFmt.string(from: utcDate))
    }

    static func parseEpgXML(_ data: Data) -> [EpgEventItem] {
        let trimmed = Data(data.prefix { $0 != 0 })
        guard let startIdx = trimmed.firstIndex(of: UInt8(ascii: "<")) else { return [] }
        let xmlSlice = Data(trimmed[startIdx...])
        let text = String(data: xmlSlice, encoding: .utf8)
            ?? String(data: xmlSlice, encoding: .isoLatin1)
            ?? ""
        guard !text.isEmpty,
              let regex = try? NSRegularExpression(pattern: "<evt\\s+([^>]+?)(?:/>|>)", options: [.dotMatchesLineSeparators]) else {
            return []
        }

        let ns = text as NSString
        var events = [EpgEventItem]()
        for match in regex.matches(in: text, range: NSRange(location: 0, length: ns.length)) {
            let attrs = parseAttrs(from: ns.substring(with: match.range(at: 1)))
            let (localDate, localTime) = convertUtcToLocalEpg(
                rawDate: attrs["date"] ?? "",
                rawTime: attrs["time"] ?? ""
            )
            events.append(EpgEventItem(
                eventId: Int(attrs["id"] ?? "0"),
                title: attrs["des"] ?? "",
                date: localDate,
                time: localTime,
                duration: attrs["dur"] ?? ""
            ))
        }
        return events
    }

    static func parseEventDescription(_ data: Data) -> String {
        let trimmed = Data(data.prefix { $0 != 0 })
        let raw = (String(data: trimmed, encoding: .utf8)
            ?? String(data: trimmed, encoding: .isoLatin1)
            ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        guard !raw.isEmpty else { return "" }

        var parts = [String]()
        if let regex = try? NSRegularExpression(
            pattern: "\\b(?:ext_txt|short_txt|desc|des|detail|text)\\s*=\\s*([\"'])(.*?)\\1",
            options: [.dotMatchesLineSeparators]
        ) {
            let ns = raw as NSString
            for match in regex.matches(in: raw, range: NSRange(location: 0, length: ns.length)) {
                let candidate = unescapeHTML(ns.substring(with: match.range(at: 2)))
                    .trimmingCharacters(in: .whitespacesAndNewlines)
                if !candidate.isEmpty && !parts.contains(candidate) {
                    parts.append(candidate)
                }
            }
        }
        if !parts.isEmpty {
            return parts.joined(separator: "\n\n")
        }
        let stripped = raw.replacingOccurrences(of: "<[^>]+>", with: " ", options: .regularExpression)
        return unescapeHTML(stripped).trimmingCharacters(in: .whitespacesAndNewlines)
    }
}
