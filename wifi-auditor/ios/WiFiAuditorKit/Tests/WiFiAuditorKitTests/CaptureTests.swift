import XCTest
@testable import WiFiAuditorKit

/// Construye una captura pcap sintética con un handshake real y comprueba que el
/// parser + el ataque de diccionario recuperan la contraseña.
final class CaptureTests: XCTestCase {

    let ap: [UInt8] = [0xaa, 0xbb, 0xcc, 0xdd, 0xee, 0xff]
    let client: [UInt8] = [0x11, 0x22, 0x33, 0x44, 0x55, 0x66]
    let ssid = "RedDePrueba"
    let passphrase = "clave-secreta-123"
    var anonce: [UInt8] { (1...32).map { UInt8($0) } }
    var snonce: [UInt8] { (33...64).map { UInt8($0) } }

    private func be16(_ v: Int) -> [UInt8] { [UInt8((v >> 8) & 0xFF), UInt8(v & 0xFF)] }
    private func le32(_ v: Int) -> [UInt8] {
        [UInt8(v & 0xFF), UInt8((v >> 8) & 0xFF), UInt8((v >> 16) & 0xFF), UInt8((v >> 24) & 0xFF)]
    }

    private func buildEapol(keyInfo: Int, nonce: [UInt8], mic: [UInt8]) -> [UInt8] {
        var body = [UInt8](repeating: 0, count: 95)
        body[0] = 2                              // descriptor RSN
        body[1] = UInt8((keyInfo >> 8) & 0xFF)
        body[2] = UInt8(keyInfo & 0xFF)
        body[3] = 0; body[4] = 16                // key length
        for i in 0..<32 { body[13 + i] = nonce[i] }   // nonce (eapol offset 17)
        for i in 0..<16 { body[77 + i] = mic[i] }     // mic (eapol offset 81)
        return [2, 3] + be16(body.count) + body
    }

    private func dataFrame(fromDS: Bool, a1: [UInt8], a2: [UInt8], a3: [UInt8],
                           eapol: [UInt8]) -> [UInt8] {
        let fc1: UInt8 = fromDS ? 0x02 : 0x01
        let hdr: [UInt8] = [0x08, fc1, 0, 0] + a1 + a2 + a3 + [0, 0]
        let llcSnap: [UInt8] = [0xAA, 0xAA, 0x03, 0x00, 0x00, 0x00, 0x88, 0x8E]
        return hdr + llcSnap + eapol
    }

    private func beacon() -> [UInt8] {
        let fc: [UInt8] = [0x80, 0x00, 0, 0]
        let hdr = fc + [UInt8](repeating: 0xFF, count: 6) + ap + ap + [0, 0]
        let fixed: [UInt8] = [UInt8](repeating: 0, count: 8) + [0x64, 0x00] + [0x01, 0x04]
        let ssidTag: [UInt8] = [0, UInt8(ssid.utf8.count)] + Array(ssid.utf8)
        return hdr + fixed + ssidTag
    }

    private func writePcap(_ frames: [[UInt8]]) -> Data {
        var out: [UInt8] = []
        // Cabecera global LE, linktype 105.
        out += [0xa1, 0xb2, 0xc3, 0xd4]
        out += [0x02, 0x00, 0x04, 0x00]         // versión 2.4
        out += le32(0) + le32(0)                // thiszone, sigfigs
        out += le32(65535) + le32(105)          // snaplen, network
        for (i, data) in frames.enumerated() {
            out += le32(i) + le32(0) + le32(data.count) + le32(data.count)
            out += data
        }
        return Data(out)
    }

    private func makeCapture(includeBeacon: Bool) throws -> Data {
        let pmk = WPACrypto.derivePMK(passphrase: passphrase, ssid: ssid)
        let kck = WPACrypto.derivePTK(pmk: pmk, apMAC: Data(ap), clientMAC: Data(client),
                                      anonce: Data(anonce), snonce: Data(snonce)).prefix(16)
        let msg1 = dataFrame(fromDS: true, a1: client, a2: ap, a3: ap,
                             eapol: buildEapol(keyInfo: 0x008A, nonce: anonce,
                                               mic: [UInt8](repeating: 0, count: 16)))
        let eapolZero = buildEapol(keyInfo: 0x010A, nonce: snonce,
                                   mic: [UInt8](repeating: 0, count: 16))
        let mic = try WPACrypto.computeMIC(kck: Data(kck), eapolFrame: Data(eapolZero),
                                           keyVersion: 2)
        let msg2 = dataFrame(fromDS: false, a1: ap, a2: client, a3: ap,
                             eapol: buildEapol(keyInfo: 0x010A, nonce: snonce,
                                               mic: [UInt8](mic)))
        return includeBeacon ? writePcap([beacon(), msg1, msg2]) : writePcap([msg1, msg2])
    }

    func testExtractAndCrack() throws {
        let data = try makeCapture(includeBeacon: true)
        let frames = try PcapParser.frames(from: data)
        let handshakes = Dot11.extractHandshakes(frames)
        XCTAssertEqual(handshakes.count, 1)
        let hs = handshakes[0]
        XCTAssertEqual(hs.ssid, ssid)
        XCTAssertEqual(hs.keyVersion, 2)

        let result = DictionaryAttack.run(
            handshake: hs,
            candidates: ["password", "12345678", passphrase, "admin1234"])
        XCTAssertEqual(result.passphrase, passphrase)
    }

    func testSSIDOverrideWithoutBeacon() throws {
        let data = try makeCapture(includeBeacon: false)
        let frames = try PcapParser.frames(from: data)
        XCTAssertTrue(Dot11.extractHandshakes(frames).isEmpty)
        let withSSID = Dot11.extractHandshakes(frames, ssidOverride: ssid)
        XCTAssertEqual(withSSID.count, 1)
        XCTAssertTrue(withSSID[0].matches(passphrase))
    }
}
