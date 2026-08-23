import Foundation

/// Estimación del tiempo de descifrado de una contraseña WPA/WPA2.
///
/// Contra WPA2-PSK no hay atajo: capturado el handshake, el atacante solo puede
/// adivinar y comprobar. El coste por intento (PBKDF2, 4096 iteraciones) fija el
/// ritmo en "intentos por segundo", que depende del hardware.
public enum Rig: String, CaseIterable, Identifiable {
    case cpuLaptop = "CPU portátil"
    case gpuMid = "GPU gama media"
    case gpuHigh = "GPU gama alta"
    case gpuFarm = "Granja de GPUs"

    public var id: String { rawValue }

    /// Intentos por segundo de referencia (órdenes de magnitud, no benchmark).
    public var guessesPerSecond: Double {
        switch self {
        case .cpuLaptop: return 5_000
        case .gpuMid: return 300_000
        case .gpuHigh: return 1_500_000
        case .gpuFarm: return 500_000_000
        }
    }
}

/// Conjuntos de caracteres habituales.
public enum Charset: String, CaseIterable, Identifiable {
    case digits = "Solo dígitos"
    case lower = "Minúsculas"
    case lowerDigits = "Minúsculas + dígitos"
    case alpha = "Letras"
    case alnum = "Alfanumérico"
    case alnumSymbols = "Alfanumérico + símbolos"

    public var id: String { rawValue }

    public var size: Int {
        switch self {
        case .digits: return 10
        case .lower: return 26
        case .lowerDigits: return 36
        case .alpha: return 52
        case .alnum: return 62
        case .alnumSymbols: return 94
        }
    }
}

public struct Estimate {
    /// Combinaciones posibles (Double para no desbordar con longitudes grandes).
    public let keyspace: Double
    public let guessesPerSecond: Double
    public let entropyBits: Double
    /// Tiempo medio esperado (mitad del espacio) y peor caso (todo el espacio).
    public let averageSeconds: Double
    public let worstCaseSeconds: Double
}

public enum Estimator {

    public static func keyspaceSize(charsetSize: Int, length: Int) -> Double {
        guard charsetSize > 0, length > 0 else { return 0 }
        return pow(Double(charsetSize), Double(length))
    }

    public static func bruteforce(charsetSize: Int, length: Int,
                                  guessesPerSecond: Double) -> Estimate {
        let space = keyspaceSize(charsetSize: charsetSize, length: length)
        let entropy = space > 0 ? log2(space) : 0
        let worst = guessesPerSecond > 0 ? space / guessesPerSecond : .infinity
        return Estimate(keyspace: space, guessesPerSecond: guessesPerSecond,
                        entropyBits: entropy, averageSeconds: worst / 2,
                        worstCaseSeconds: worst)
    }

    public static func dictionary(wordlistSize: Int,
                                  guessesPerSecond: Double) -> Estimate {
        let space = Double(wordlistSize)
        let entropy = space > 0 ? log2(space) : 0
        let worst = guessesPerSecond > 0 ? space / guessesPerSecond : .infinity
        return Estimate(keyspace: space, guessesPerSecond: guessesPerSecond,
                        entropyBits: entropy, averageSeconds: worst / 2,
                        worstCaseSeconds: worst)
    }

    /// Tamaño del alfabeto realmente usado por una contraseña concreta.
    public static func charsetSize(of password: String) -> Int {
        var size = 0
        let lower = CharacterSet.lowercaseLetters
        let upper = CharacterSet.uppercaseLetters
        let digits = CharacterSet.decimalDigits
        var hasLower = false, hasUpper = false, hasDigit = false, hasSymbol = false
        for scalar in password.unicodeScalars {
            if lower.contains(scalar) { hasLower = true }
            else if upper.contains(scalar) { hasUpper = true }
            else if digits.contains(scalar) { hasDigit = true }
            else { hasSymbol = true }
        }
        if hasLower { size += 26 }
        if hasUpper { size += 26 }
        if hasDigit { size += 10 }
        if hasSymbol { size += 33 }
        return max(size, 1)
    }

    /// Duración legible en español.
    public static func humanize(_ seconds: Double) -> String {
        if seconds.isInfinite { return "prácticamente infinito" }
        if seconds < 1 { return "\(Int(seconds * 1000)) ms" }

        let year = 365.25 * 24 * 3600
        let years = seconds / year
        if years >= 1000 {
            if years >= 1e12 {
                return String(format: "%.1e años", years)
            }
            return "\(numberString(years)) años"
        }

        let units: [(String, Double)] = [
            ("año", year), ("día", 24 * 3600), ("hora", 3600),
            ("minuto", 60), ("segundo", 1),
        ]
        var parts: [String] = []
        var remaining = seconds
        for (name, size) in units {
            if remaining >= size {
                let value = Int(remaining / size)
                remaining -= Double(value) * size
                let plural = value != 1 ? "s" : ""
                parts.append("\(value) \(name)\(plural)")
            }
            if parts.count == 2 { break }
        }
        return parts.isEmpty ? "menos de 1 segundo" : parts.joined(separator: " ")
    }

    private static func numberString(_ value: Double) -> String {
        let f = NumberFormatter()
        f.numberStyle = .decimal
        f.maximumFractionDigits = 0
        return f.string(from: NSNumber(value: value)) ?? String(Int(value))
    }
}
