import Foundation

/// Extracción del 4-way handshake WPA/WPA2 desde marcos 802.11.
/// Réplica del motor de referencia (offsets validados con vectores conocidos).
public enum Dot11 {

    private static let eapolEthertype = 0x888E
    private static let eapolTypeKey = 3

    // Bits de Key Information.
    private static let kiInstall = 0x0040
    private static let kiACK = 0x0080
    private static let kiMIC = 0x0100
    private static let kiSecure = 0x0200

    // Offsets dentro del marco EAPOL-Key completo.
    private static let keyInfoOffset = 5
    private static let nonceOffset = 17
    private static let nonceLen = 32
    private static let micOffset = 81
    private static let micLen = 16

    private struct Parsed {
        let ftype: Int
        let subtype: Int
        let toDS: Bool
        let fromDS: Bool
        let protectedFrame: Bool
        let addr1: [UInt8]
        let addr2: [UInt8]
        let addr3: [UInt8]
        let body: [UInt8]
    }

    private static func stripRadiotap(_ data: [UInt8]) -> [UInt8] {
        guard data.count >= 4 else { return [] }
        let rtLen = Int(data[2]) | (Int(data[3]) << 8)  // LE
        guard rtLen <= data.count else { return [] }
        return Array(data[rtLen...])
    }

    private static func parse80211(_ data: [UInt8]) -> Parsed? {
        guard data.count >= 24 else { return nil }
        let fc = data[0]
        let flags = data[1]
        guard (fc & 0x03) == 0 else { return nil }  // versión 0
        let ftype = Int((fc >> 2) & 0x03)
        let subtype = Int((fc >> 4) & 0x0F)
        let toDS = (flags & 0x01) != 0
        let fromDS = (flags & 0x02) != 0
        let protectedFrame = (flags & 0x40) != 0

        var hdrLen = 24
        if toDS && fromDS { hdrLen += 6 }         // addr4
        if ftype == 2 && (subtype & 0x08) != 0 { hdrLen += 2 }  // QoS control
        guard data.count >= hdrLen else { return nil }

        return Parsed(
            ftype: ftype, subtype: subtype, toDS: toDS, fromDS: fromDS,
            protectedFrame: protectedFrame,
            addr1: Array(data[4..<10]), addr2: Array(data[10..<16]),
            addr3: Array(data[16..<22]), body: Array(data[hdrLen...])
        )
    }

    private static func eapolFromData(_ p: Parsed) -> [UInt8]? {
        guard p.ftype == 2, !p.protectedFrame, p.body.count >= 8 else { return nil }
        // LLC/SNAP: AA AA 03 00 00 00 <ethertype>
        guard p.body[0] == 0xAA, p.body[1] == 0xAA, p.body[2] == 0x03 else { return nil }
        let ethertype = Int(p.body[6]) << 8 | Int(p.body[7])
        guard ethertype == eapolEthertype else { return nil }
        return Array(p.body[8...])
    }

    private static func ssidFromBeacon(_ p: Parsed) -> (bssid: [UInt8], ssid: String)? {
        guard p.ftype == 0, p.subtype == 8 || p.subtype == 5 else { return nil }
        let tagged = p.body.count > 12 ? Array(p.body[12...]) : []
        var i = 0
        while i + 2 <= tagged.count {
            let tagID = Int(tagged[i])
            let tagLen = Int(tagged[i + 1])
            guard i + 2 + tagLen <= tagged.count else { break }
            if tagID == 0 {
                let raw = Array(tagged[(i + 2)..<(i + 2 + tagLen)])
                let ssid = String(bytes: raw, encoding: .utf8)
                    ?? String(bytes: raw, encoding: .isoLatin1) ?? ""
                return (p.addr3, ssid)
            }
            i += 2 + tagLen
        }
        return nil
    }

    /// Recorre los marcos y reconstruye los handshakes completos que encuentre.
    public static func extractHandshakes(_ frames: [PcapParser.Frame],
                                         ssidOverride: String? = nil) -> [Handshake] {
        struct Key: Hashable { let ap: [UInt8]; let client: [UInt8] }
        var m1: [Key: [UInt8]] = [:]
        var m2: [Key: (snonce: [UInt8], mic: [UInt8], frame: [UInt8], version: Int)] = [:]
        var ssids: [String: String] = [:]  // bssid hex -> ssid

        func hex(_ b: [UInt8]) -> String { b.map { String(format: "%02x", $0) }.joined() }

        for frame in frames {
            var data = frame.data
            if frame.linktype == PcapParser.linktype80211Radiotap {
                data = stripRadiotap(data)
            }
            guard let p = parse80211(data) else { continue }

            if let beacon = ssidFromBeacon(p) {
                ssids[hex(beacon.bssid)] = ssids[hex(beacon.bssid)] ?? beacon.ssid
                continue
            }

            guard let eapol = eapolFromData(p), eapol.count >= micOffset + micLen,
                  eapol[1] == UInt8(eapolTypeKey) else { continue }

            let keyInfo = Int(eapol[keyInfoOffset]) << 8 | Int(eapol[keyInfoOffset + 1])
            let keyVersion = keyInfo & 0x0007
            let nonce = Array(eapol[nonceOffset..<nonceOffset + nonceLen])

            let ap: [UInt8], client: [UInt8]
            if p.fromDS && !p.toDS { ap = p.addr2; client = p.addr1 }
            else if p.toDS && !p.fromDS { ap = p.addr1; client = p.addr2 }
            else { ap = p.addr3; client = p.addr2 }

            let key = Key(ap: ap, client: client)
            let isACK = (keyInfo & kiACK) != 0
            let isMIC = (keyInfo & kiMIC) != 0
            let isSecure = (keyInfo & kiSecure) != 0

            if isACK && !isMIC {
                m1[key] = nonce  // mensaje 1: ANonce
            } else if isMIC && !isACK && !isSecure {
                let mic = Array(eapol[micOffset..<micOffset + micLen])
                var zeroed = eapol
                for j in micOffset..<micOffset + micLen { zeroed[j] = 0 }
                m2[key] = (nonce, mic, zeroed, keyVersion)
            }
        }

        var handshakes: [Handshake] = []
        for (key, msg2) in m2 {
            guard let anonce = m1[key] else { continue }
            guard let ssid = ssidOverride ?? ssids[hex(key.ap)] else { continue }
            handshakes.append(Handshake(
                ssid: ssid, apMAC: Data(key.ap), clientMAC: Data(key.client),
                anonce: Data(anonce), snonce: Data(msg2.snonce),
                keyVersion: msg2.version, eapolFrame: Data(msg2.frame),
                mic: Data(msg2.mic)
            ))
        }
        return handshakes
    }
}
