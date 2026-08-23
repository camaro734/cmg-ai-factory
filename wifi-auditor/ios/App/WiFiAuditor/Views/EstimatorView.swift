import SwiftUI
import WiFiAuditorKit

/// Responde "¿en cuánto tiempo se descifra mi WiFi?" según la fuerza de la
/// contraseña y el hardware que se asuma en el atacante.
struct EstimatorView: View {
    private enum Mode: String, CaseIterable, Identifiable {
        case pattern = "Por patrón"
        case password = "Contraseña concreta"
        var id: String { rawValue }
    }

    @State private var mode: Mode = .pattern
    @State private var charset: Charset = .alnum
    @State private var length: Int = 8
    @State private var rig: Rig = .gpuHigh
    @State private var password: String = ""

    private var estimate: Estimate {
        let rate = rig.guessesPerSecond
        switch mode {
        case .pattern:
            return Estimator.bruteforce(charsetSize: charset.size, length: length,
                                        guessesPerSecond: rate)
        case .password:
            let size = Estimator.charsetSize(of: password)
            return Estimator.bruteforce(charsetSize: size, length: password.count,
                                        guessesPerSecond: rate)
        }
    }

    var body: some View {
        NavigationStack {
            Form {
                Picker("Modo", selection: $mode) {
                    ForEach(Mode.allCases) { Text($0.rawValue).tag($0) }
                }
                .pickerStyle(.segmented)

                Section("Contraseña") {
                    if mode == .pattern {
                        Picker("Alfabeto", selection: $charset) {
                            ForEach(Charset.allCases) { Text($0.rawValue).tag($0) }
                        }
                        Stepper("Longitud: \(length)", value: $length, in: 8...32)
                    } else {
                        TextField("Escribe una contraseña", text: $password)
                            .textInputAutocapitalization(.never)
                            .autocorrectionDisabled()
                        if !password.isEmpty && password.count < 8 {
                            Text("WPA2 exige mínimo 8 caracteres.")
                                .font(.caption).foregroundStyle(.orange)
                        }
                    }
                }

                Section("Hardware del atacante") {
                    Picker("Equipo", selection: $rig) {
                        ForEach(Rig.allCases) { Text($0.rawValue).tag($0) }
                    }
                    Text("~\(formatted(rig.guessesPerSecond)) intentos/segundo")
                        .font(.caption).foregroundStyle(.secondary)
                }

                if mode == .password && password.count < 8 {
                    Section {
                        Text("Introduce una contraseña de al menos 8 caracteres.")
                            .foregroundStyle(.secondary)
                    }
                } else {
                    resultsSection
                }
            }
            .navigationTitle("Tiempo de descifrado")
        }
    }

    private var resultsSection: some View {
        Section("Resultado") {
            row("Combinaciones", formatted(estimate.keyspace))
            row("Entropía", String(format: "%.1f bits", estimate.entropyBits))
            row("Tiempo medio", Estimator.humanize(estimate.averageSeconds))
            row("Peor caso", Estimator.humanize(estimate.worstCaseSeconds))
            VStack(alignment: .leading, spacing: 4) {
                Text(verdict(estimate.averageSeconds))
                    .font(.subheadline).bold()
                    .foregroundStyle(verdictColor(estimate.averageSeconds))
            }
        }
    }

    private func row(_ title: String, _ value: String) -> some View {
        HStack {
            Text(title)
            Spacer()
            Text(value).foregroundStyle(.secondary)
        }
    }

    private func verdict(_ seconds: Double) -> String {
        switch seconds {
        case ..<3600: return "⚠️ Muy débil: se descifra en menos de una hora."
        case ..<(30 * 24 * 3600): return "⚠️ Débil: cuestión de días."
        case ..<(10 * 365.25 * 24 * 3600): return "🟡 Aceptable, pero mejorable."
        default: return "✅ Robusta frente a fuerza bruta."
        }
    }

    private func verdictColor(_ seconds: Double) -> Color {
        switch seconds {
        case ..<(30 * 24 * 3600): return .red
        case ..<(10 * 365.25 * 24 * 3600): return .orange
        default: return .green
        }
    }

    private func formatted(_ value: Double) -> String {
        if value >= 1e15 { return String(format: "%.1e", value) }
        let f = NumberFormatter()
        f.numberStyle = .decimal
        f.maximumFractionDigits = 0
        return f.string(from: NSNumber(value: value)) ?? String(Int(value))
    }
}
