import Foundation

/// Ataque de diccionario offline contra un handshake capturado.
///
/// No hay atajo: por cada candidata se deriva la PMK (PBKDF2) y se verifica el
/// MIC. En un iPhone el ritmo es de unos cientos/miles de intentos por segundo,
/// suficiente para listas cortas o para comprobar contraseñas concretas, no para
/// fuerza bruta a gran escala (para eso está el hardware del ordenador).
public enum DictionaryAttack {

    public struct Result {
        public let passphrase: String?
        public let tried: Int
        public let elapsed: TimeInterval
    }

    /// WPA2 exige contraseñas de 8 a 63 caracteres.
    public static func isValidLength(_ passphrase: String) -> Bool {
        let n = passphrase.count
        return n >= 8 && n <= 63
    }

    /// Ejecuta el ataque sobre una secuencia de candidatas.
    /// - progress: se llama periódicamente con el número de candidatas probadas.
    /// - isCancelled: si devuelve true, se aborta y se retorna sin resultado.
    public static func run<S: Sequence>(
        handshake: Handshake,
        candidates: S,
        progressEvery: Int = 100,
        progress: ((Int) -> Void)? = nil,
        isCancelled: (() -> Bool)? = nil
    ) -> Result where S.Element == String {
        let start = Date()
        var tried = 0
        for candidate in candidates {
            if let isCancelled, isCancelled() {
                return Result(passphrase: nil, tried: tried,
                              elapsed: Date().timeIntervalSince(start))
            }
            guard isValidLength(candidate) else { continue }
            tried += 1
            if handshake.matches(candidate) {
                return Result(passphrase: candidate, tried: tried,
                              elapsed: Date().timeIntervalSince(start))
            }
            if let progress, tried % progressEvery == 0 { progress(tried) }
        }
        return Result(passphrase: nil, tried: tried,
                      elapsed: Date().timeIntervalSince(start))
    }

    /// Lee una wordlist (un candidato por línea) como secuencia perezosa.
    public static func candidates(fromFileAt url: URL) throws -> [String] {
        let content = try String(contentsOf: url, encoding: .utf8)
        return content.split(whereSeparator: \.isNewline).map(String.init)
    }
}
