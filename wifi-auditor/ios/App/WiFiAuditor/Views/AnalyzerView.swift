import SwiftUI
import UniformTypeIdentifiers
import WiFiAuditorKit

/// Analiza un handshake capturado en TU red y prueba una wordlist contra él.
///
/// Nota importante: iOS no permite capturar el handshake desde el propio iPhone
/// (no hay modo monitor). La captura se hace en un ordenador/Raspberry Pi con
/// tarjeta compatible y aquí se importa el fichero .cap para analizarlo.
struct AnalyzerView: View {
    @StateObject private var vm = AnalyzerViewModel()
    @State private var confirmedOwnership = false
    @State private var showingCaptureImporter = false
    @State private var showingWordlistImporter = false

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    Toggle("Confirmo que esta red es mía o tengo autorización",
                           isOn: $confirmedOwnership)
                    Text("Usar esto contra redes ajenas es ilegal.")
                        .font(.caption).foregroundStyle(.secondary)
                }

                Section("1 · Captura del handshake") {
                    Button {
                        showingCaptureImporter = true
                    } label: {
                        Label("Importar .cap / .pcap", systemImage: "square.and.arrow.down")
                    }
                    Text(vm.status).font(.caption).foregroundStyle(.secondary)

                    TextField("SSID (si no hay beacon en la captura)",
                              text: $vm.ssidOverride)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()

                    if let mensaje = vm.errorMessage {
                        Text(mensaje).font(.caption).foregroundStyle(.red)
                    }
                }

                if !vm.handshakes.isEmpty {
                    Section("2 · Handshake") {
                        Picker("Red", selection: $vm.selectedIndex) {
                            ForEach(Array(vm.handshakes.enumerated()), id: \.offset) { i, hs in
                                Text("\(hs.ssid) · \(vm.macString(hs.apMAC))").tag(i)
                            }
                        }
                        if let hs = vm.selectedHandshake {
                            LabeledContent("SSID", value: hs.ssid)
                            LabeledContent("AP", value: vm.macString(hs.apMAC))
                            LabeledContent("Cifrado",
                                           value: hs.keyVersion == 1 ? "WPA/TKIP" : "WPA2/CCMP")
                        }
                    }
                }

                Section("3 · Diccionario") {
                    Button {
                        showingWordlistImporter = true
                    } label: {
                        Label(vm.wordlistName ?? "Importar wordlist (.txt)",
                              systemImage: "list.bullet.rectangle")
                    }
                }

                Section("4 · Ataque") {
                    if vm.running {
                        HStack {
                            ProgressView()
                            Text("Probando... \(vm.tried) candidatas")
                                .font(.caption)
                        }
                        Button("Cancelar", role: .destructive) { vm.cancel() }
                    } else {
                        Button {
                            vm.start()
                        } label: {
                            Label("Iniciar ataque de diccionario", systemImage: "play.fill")
                        }
                        .disabled(!canStart)
                    }

                    if let result = vm.result {
                        Text(result)
                            .font(.callout)
                            .textSelection(.enabled)
                    }
                }
            }
            .navigationTitle("Analizar")
            .fileImporter(isPresented: $showingCaptureImporter,
                          allowedContentTypes: captureTypes) { result in
                if case .success(let url) = result { vm.loadCapture(from: url) }
            }
            .fileImporter(isPresented: $showingWordlistImporter,
                          allowedContentTypes: [.plainText, .text, .data]) { result in
                if case .success(let url) = result { vm.loadWordlist(from: url) }
            }
        }
    }

    private var canStart: Bool {
        confirmedOwnership && vm.selectedHandshake != nil && vm.wordlistName != nil
    }

    private var captureTypes: [UTType] {
        var types: [UTType] = [.data]
        if let cap = UTType(filenameExtension: "cap") { types.append(cap) }
        if let pcap = UTType(filenameExtension: "pcap") { types.append(pcap) }
        if let pcapng = UTType(filenameExtension: "pcapng") { types.append(pcapng) }
        return types
    }
}
