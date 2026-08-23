import Foundation

/// Lector minimalista de capturas libpcap (.pcap/.cap) y pcapng (.pcapng).
/// Réplica del parser del motor de referencia. Solo lee; nunca transmite.
public enum PcapParser {

    public static let linktype80211 = 105
    public static let linktype80211Radiotap = 127

    public struct Frame {
        public let linktype: Int
        public let data: [UInt8]
    }

    public enum PcapError: Error, LocalizedError {
        case unrecognizedFormat(String)
        case truncatedHeader

        public var errorDescription: String? {
            switch self {
            case .unrecognizedFormat(let m):
                return "Formato de captura no reconocido (\(m))."
            case .truncatedHeader:
                return "Cabecera de captura incompleta."
            }
        }
    }

    public static func frames(from data: Data) throws -> [Frame] {
        let bytes = [UInt8](data)
        guard bytes.count >= 4 else { throw PcapError.truncatedHeader }
        let magic = Array(bytes[0..<4])
        switch magic {
        case [0xa1, 0xb2, 0xc3, 0xd4], [0xd4, 0xc3, 0xb2, 0xa1],
             [0xa1, 0xb2, 0x3c, 0x4d], [0x4d, 0x3c, 0xb2, 0xa1]:
            return parseLibpcap(bytes)
        case [0x0a, 0x0d, 0x0d, 0x0a]:
            return parsePcapng(bytes)
        default:
            throw PcapError.unrecognizedFormat(magic.map { String(format: "%02x", $0) }.joined())
        }
    }

    // MARK: - Lectura de enteros

    private static func u16(_ b: [UInt8], _ o: Int, big: Bool) -> Int {
        big ? (Int(b[o]) << 8 | Int(b[o + 1]))
            : (Int(b[o + 1]) << 8 | Int(b[o]))
    }

    private static func u32(_ b: [UInt8], _ o: Int, big: Bool) -> Int {
        if big {
            return Int(b[o]) << 24 | Int(b[o + 1]) << 16 | Int(b[o + 2]) << 8 | Int(b[o + 3])
        }
        return Int(b[o + 3]) << 24 | Int(b[o + 2]) << 16 | Int(b[o + 1]) << 8 | Int(b[o])
    }

    // MARK: - libpcap clásico

    private static func parseLibpcap(_ b: [UInt8]) -> [Frame] {
        let big = (b[0] == 0xa1)
        guard b.count >= 24 else { return [] }
        let linktype = u32(b, 20, big: big)
        var out: [Frame] = []
        var off = 24
        while off + 16 <= b.count {
            let inclLen = u32(b, off + 8, big: big)
            off += 16
            guard inclLen >= 0, off + inclLen <= b.count else { break }
            out.append(Frame(linktype: linktype, data: Array(b[off..<off + inclLen])))
            off += inclLen
        }
        return out
    }

    // MARK: - pcapng

    private static func parsePcapng(_ b: [UInt8]) -> [Frame] {
        var big = false
        var off = 0
        var interfaces: [Int] = []
        var out: [Frame] = []

        while off + 12 <= b.count {
            let blockType = u32(b, off, big: big)

            if blockType == 0x0A0D0D0A {  // Section Header Block
                let bom = u32(b, off + 8, big: false)
                big = (bom != 0x1A2B3C4D)
                interfaces = []
            }

            let totalLen = u32(b, off + 4, big: big)
            guard totalLen >= 12, off + totalLen <= b.count else { break }

            if blockType == 0x00000001 {  // Interface Description Block
                interfaces.append(u16(b, off + 8, big: big))
            } else if blockType == 0x00000006 {  // Enhanced Packet Block
                let ifaceID = u32(b, off + 8, big: big)
                let capLen = u32(b, off + 20, big: big)
                let start = off + 28
                if start + capLen <= b.count {
                    let lt = ifaceID < interfaces.count ? interfaces[ifaceID] : 0
                    out.append(Frame(linktype: lt, data: Array(b[start..<start + capLen])))
                }
            } else if blockType == 0x00000003 {  // Simple Packet Block
                let capLen = u32(b, off + 8, big: big)
                let start = off + 12
                if start + capLen <= b.count {
                    let lt = interfaces.first ?? 0
                    out.append(Frame(linktype: lt, data: Array(b[start..<start + capLen])))
                }
            }

            off += totalLen
        }
        return out
    }
}
