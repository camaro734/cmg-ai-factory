import Foundation
import WiFiAuditorKit

/// Estado y lógica de la pantalla de análisis: importar una captura, extraer el
/// handshake y ejecutar el ataque de diccionario en segundo plano.
@MainActor
final class AnalyzerViewModel: ObservableObject {

    @Published var status: String = "Importa una captura (.cap/.pcap) de tu red."
    @Published var handshakes: [Handshake] = []
    @Published var selectedIndex: Int = 0
    @Published var ssidOverride: String = ""
    @Published var wordlistName: String?
    @Published var tried: Int = 0
    @Published var running: Bool = false
    @Published var result: String?
    @Published var errorMessage: String?

    private var wordlistURL: URL?
    private var task: Task<Void, Never>?

    var selectedHandshake: Handshake? {
        guard handshakes.indices.contains(selectedIndex) else { return nil }
        return handshakes[selectedIndex]
    }

    func loadCapture(from url: URL) {
        errorMessage = nil
        result = nil
        let scoped = url.startAccessingSecurityScopedResource()
        defer { if scoped { url.stopAccessingSecurityScopedResource() } }
        do {
            let data = try Data(contentsOf: url)
            let frames = try PcapParser.frames(from: data)
            let override = ssidOverride.isEmpty ? nil : ssidOverride
            handshakes = Dot11.extractHandshakes(frames, ssidOverride: override)
            selectedIndex = 0
            if handshakes.isEmpty {
                status = "No se encontró un handshake completo. Si no capturaste el "
                    + "beacon, escribe el SSID abajo y vuelve a importar."
            } else {
                status = "Encontrados \(handshakes.count) handshake(s)."
            }
        } catch {
            errorMessage = "No se pudo leer la captura: \(error.localizedDescription)"
        }
    }

    func loadWordlist(from url: URL) {
        let scoped = url.startAccessingSecurityScopedResource()
        // Copiamos a una URL propia para poder leerla al lanzar el ataque.
        do {
            let dest = FileManager.default.temporaryDirectory
                .appendingPathComponent(url.lastPathComponent)
            try? FileManager.default.removeItem(at: dest)
            try FileManager.default.copyItem(at: url, to: dest)
            wordlistURL = dest
            wordlistName = url.lastPathComponent
        } catch {
            errorMessage = "No se pudo leer la wordlist: \(error.localizedDescription)"
        }
        if scoped { url.stopAccessingSecurityScopedResource() }
    }

    func start() {
        guard let handshake = selectedHandshake else {
            errorMessage = "Primero selecciona un handshake."
            return
        }
        guard let wordlistURL else {
            errorMessage = "Primero importa una wordlist."
            return
        }
        errorMessage = nil
        result = nil
        tried = 0
        running = true

        task = Task.detached(priority: .userInitiated) {
            do {
                let words = try DictionaryAttack.candidates(fromFileAt: wordlistURL)
                let outcome = DictionaryAttack.run(
                    handshake: handshake,
                    candidates: words,
                    progressEvery: 50,
                    progress: { count in
                        Task { @MainActor in self.tried = count }
                    },
                    isCancelled: { Task.isCancelled }
                )
                await MainActor.run {
                    self.running = false
                    self.tried = outcome.tried
                    if let pass = outcome.passphrase {
                        self.result = "✅ Contraseña encontrada: \(pass)\n"
                            + "\(outcome.tried) candidatas en "
                            + String(format: "%.1f s", outcome.elapsed)
                    } else if Task.isCancelled {
                        self.result = "Cancelado tras \(outcome.tried) candidatas."
                    } else {
                        self.result = "No se encontró la contraseña "
                            + "(\(outcome.tried) candidatas probadas)."
                    }
                }
            } catch {
                await MainActor.run {
                    self.running = false
                    self.errorMessage = "Error leyendo la wordlist: "
                        + error.localizedDescription
                }
            }
        }
    }

    func cancel() {
        task?.cancel()
        running = false
    }

    func macString(_ data: Data) -> String {
        data.map { String(format: "%02x", $0) }.joined(separator: ":")
    }
}
