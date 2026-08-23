import XCTest
@testable import WiFiAuditorKit

final class WPACryptoTests: XCTestCase {

    func testPMKKnownVectors() {
        // Vectores PBKDF2-HMAC-SHA1 publicados en IEEE 802.11i.
        XCTAssertEqual(
            WPACrypto.derivePMK(passphrase: "password", ssid: "IEEE").hexString,
            "f42c6fc52df0ebef9ebb4b90b38a5f902e83fe1b135a70e23aed762e9710a12e")
        XCTAssertEqual(
            WPACrypto.derivePMK(passphrase: "ThisIsAPassword", ssid: "ThisIsASSID").hexString,
            "0dc0d6eb90555ed6419756b9a15ec3e3209b63df707dd508d14581f8982721af")
    }

    func testPTKSymmetric() {
        let pmk = WPACrypto.derivePMK(passphrase: "clave-de-prueba", ssid: "MiRed")
        let ap = Data((0..<6).map { UInt8(0xAA + $0) })
        let cl = Data((0..<6).map { UInt8(0x11 + $0) })
        let an = Data((0..<32).map { UInt8($0) })
        let sn = Data((32..<64).map { UInt8($0) })
        let ptk1 = WPACrypto.derivePTK(pmk: pmk, apMAC: ap, clientMAC: cl, anonce: an, snonce: sn)
        let ptk2 = WPACrypto.derivePTK(pmk: pmk, apMAC: cl, clientMAC: ap, anonce: sn, snonce: an)
        XCTAssertEqual(ptk1.count, 48)
        XCTAssertEqual(ptk1, ptk2)
    }

    private func syntheticHandshake(_ passphrase: String, _ ssid: String) throws -> Handshake {
        let ap = Data([0xaa, 0xbb, 0xcc, 0xdd, 0xee, 0xff])
        let cl = Data([0x11, 0x22, 0x33, 0x44, 0x55, 0x66])
        let an = Data((1...32).map { UInt8($0) })
        let sn = Data((33...64).map { UInt8($0) })
        let pmk = WPACrypto.derivePMK(passphrase: passphrase, ssid: ssid)
        let kck = WPACrypto.derivePTK(pmk: pmk, apMAC: ap, clientMAC: cl,
                                      anonce: an, snonce: sn).prefix(16)
        let frame = Data([2, 3, 0, 4] + [UInt8](repeating: 0, count: 12))
        let mic = try WPACrypto.computeMIC(kck: Data(kck), eapolFrame: frame, keyVersion: 2)
        return Handshake(ssid: ssid, apMAC: ap, clientMAC: cl, anonce: an, snonce: sn,
                         keyVersion: 2, eapolFrame: frame, mic: mic)
    }

    func testMatches() throws {
        let hs = try syntheticHandshake("SuperClave2024", "LaboratorioWiFi")
        XCTAssertTrue(hs.matches("SuperClave2024"))
        XCTAssertFalse(hs.matches("otra-clave"))
    }

    func testUnsupportedKeyVersionThrows() {
        XCTAssertThrowsError(
            try WPACrypto.computeMIC(kck: Data(repeating: 0, count: 16),
                                     eapolFrame: Data([1, 2, 3]), keyVersion: 3))
    }
}

extension Data {
    var hexString: String { map { String(format: "%02x", $0) }.joined() }
}
