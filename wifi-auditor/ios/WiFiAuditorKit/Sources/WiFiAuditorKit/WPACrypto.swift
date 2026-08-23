import Foundation
import CommonCrypto

/// Núcleo criptográfico de WPA/WPA2-PSK (IEEE 802.11i).
///
/// Réplica exacta del motor de referencia en Python, validado con vectores
/// conocidos. Deriva PMK/PTK y verifica el MIC del 4-way handshake. Es la parte
/// que de verdad comprueba una contraseña candidata contra un handshake.
///
/// No hay atajo matemático contra WPA2: cada candidata cuesta 4096 iteraciones
/// de PBKDF2, así que auditar es un ataque de diccionario offline.
public enum WPACrypto {

    public static let pbkdf2Iterations = 4096
    public static let pmkLength = 32

    public enum CryptoError: Error {
        case unsupportedKeyVersion(Int)
    }

    /// PMK = PBKDF2-HMAC-SHA1(passphrase, ssid, 4096, 32). La operación cara.
    public static func derivePMK(passphrase: String, ssid: String) -> Data {
        let salt = Array(ssid.utf8)
        var derived = [UInt8](repeating: 0, count: pmkLength)
        let status = derived.withUnsafeMutableBufferPointer { out in
            salt.withUnsafeBufferPointer { saltPtr in
                CCKeyDerivationPBKDF(
                    CCPBKDFAlgorithm(kCCPBKDF2),
                    passphrase, passphrase.utf8.count,
                    saltPtr.baseAddress, salt.count,
                    CCPseudoRandomAlgorithm(kCCPRFHmacAlgSHA1),
                    UInt32(pbkdf2Iterations),
                    out.baseAddress, pmkLength
                )
            }
        }
        precondition(status == Int32(kCCSuccess), "PBKDF2 falló")
        return Data(derived)
    }

    // MARK: - HMAC

    private static func hmac(_ algorithm: CCHmacAlgorithm, digestLen: Int,
                            key: Data, message: Data) -> Data {
        var mac = [UInt8](repeating: 0, count: digestLen)
        key.withUnsafeBytes { keyPtr in
            message.withUnsafeBytes { msgPtr in
                CCHmac(algorithm,
                       keyPtr.baseAddress, key.count,
                       msgPtr.baseAddress, message.count,
                       &mac)
            }
        }
        return Data(mac)
    }

    static func hmacSHA1(key: Data, message: Data) -> Data {
        hmac(CCHmacAlgorithm(kCCHmacAlgSHA1), digestLen: Int(CC_SHA1_DIGEST_LENGTH),
             key: key, message: message)
    }

    static func hmacMD5(key: Data, message: Data) -> Data {
        hmac(CCHmacAlgorithm(kCCHmacAlgMD5), digestLen: Int(CC_MD5_DIGEST_LENGTH),
             key: key, message: message)
    }

    // MARK: - PRF y PTK

    /// PRF de 802.11i: concatena HMAC-SHA1(key, label || 0x00 || data || i).
    static func prf(key: Data, label: Data, data: Data, nbytes: Int) -> Data {
        var result = Data()
        var counter: UInt8 = 0
        while result.count < nbytes {
            var input = label
            input.append(0x00)
            input.append(data)
            input.append(counter)
            result.append(hmacSHA1(key: key, message: input))
            counter &+= 1
        }
        return result.prefix(nbytes)
    }

    private static func ordered(_ a: Data, _ b: Data) -> (Data, Data) {
        Array(a).lexicographicallyPrecedes(Array(b)) ? (a, b) : (b, a)
    }

    /// PTK = PRF-384(PMK, "Pairwise key expansion", macs||nonces ordenados).
    public static func derivePTK(pmk: Data, apMAC: Data, clientMAC: Data,
                                 anonce: Data, snonce: Data,
                                 length: Int = 48) -> Data {
        let (macLo, macHi) = ordered(apMAC, clientMAC)
        let (nonceLo, nonceHi) = ordered(anonce, snonce)
        var data = Data()
        data.append(macLo); data.append(macHi)
        data.append(nonceLo); data.append(nonceHi)
        let label = Data("Pairwise key expansion".utf8)
        return prf(key: pmk, label: label, data: data, nbytes: length)
    }

    /// MIC del marco EAPOL-Key (con el campo MIC a cero).
    /// keyVersion 1 = WPA/HMAC-MD5, 2 = WPA2/HMAC-SHA1 truncado a 16 bytes.
    public static func computeMIC(kck: Data, eapolFrame: Data,
                                  keyVersion: Int) throws -> Data {
        switch keyVersion {
        case 1: return hmacMD5(key: kck, message: eapolFrame).prefix(16)
        case 2: return hmacSHA1(key: kck, message: eapolFrame).prefix(16)
        default: throw CryptoError.unsupportedKeyVersion(keyVersion)
        }
    }
}

/// Datos mínimos de un 4-way handshake necesarios para auditar la clave.
public struct Handshake: Equatable, Sendable {
    public let ssid: String
    public let apMAC: Data
    public let clientMAC: Data
    public let anonce: Data
    public let snonce: Data
    public let keyVersion: Int
    /// Marco EAPOL-Key del mensaje 2 con el campo MIC PUESTO A CERO.
    public let eapolFrame: Data
    /// MIC capturado que hay que reproducir.
    public let mic: Data

    public init(ssid: String, apMAC: Data, clientMAC: Data, anonce: Data,
                snonce: Data, keyVersion: Int, eapolFrame: Data, mic: Data) {
        self.ssid = ssid
        self.apMAC = apMAC
        self.clientMAC = clientMAC
        self.anonce = anonce
        self.snonce = snonce
        self.keyVersion = keyVersion
        self.eapolFrame = eapolFrame
        self.mic = mic
    }

    /// True si la contraseña reproduce el MIC capturado.
    public func matches(_ passphrase: String) -> Bool {
        let pmk = WPACrypto.derivePMK(passphrase: passphrase, ssid: ssid)
        return matches(pmk: pmk)
    }

    /// Igual que matches(_:) reutilizando una PMK ya derivada.
    public func matches(pmk: Data) -> Bool {
        let ptk = WPACrypto.derivePTK(pmk: pmk, apMAC: apMAC, clientMAC: clientMAC,
                                      anonce: anonce, snonce: snonce)
        let kck = ptk.prefix(16)
        guard let candidate = try? WPACrypto.computeMIC(
            kck: Data(kck), eapolFrame: eapolFrame, keyVersion: keyVersion)
        else { return false }
        // Comparación en tiempo constante.
        guard candidate.count == mic.count else { return false }
        var diff: UInt8 = 0
        for (x, y) in zip(candidate, mic) { diff |= x ^ y }
        return diff == 0
    }
}
