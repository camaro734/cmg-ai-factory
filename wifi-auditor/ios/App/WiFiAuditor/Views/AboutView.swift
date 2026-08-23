import SwiftUI

struct AboutView: View {
    var body: some View {
        NavigationStack {
            List {
                Section("Qué hace esta app") {
                    Text("WiFi Auditor estima cuánto costaría descifrar una "
                         + "contraseña WPA/WPA2 y permite auditar TU propia red "
                         + "con un ataque de diccionario sobre un handshake que "
                         + "hayas capturado.")
                }

                Section("Por qué el iPhone no captura la red") {
                    Text("iOS no ofrece modo monitor ni captura de tramas 802.11: "
                         + "no existe una API pública para ello. Por eso el paso de "
                         + "capturar el handshake se hace en un ordenador o Raspberry "
                         + "Pi (por ejemplo con airodump-ng) y aquí se importa el "
                         + "fichero .cap para analizarlo en el móvil.")
                }

                Section("Cómo funciona WPA2") {
                    Text("No hay atajo matemático: capturado el handshake, solo se "
                         + "puede probar contraseña por contraseña. Cada intento "
                         + "cuesta 4096 iteraciones de PBKDF2, así que la seguridad "
                         + "depende casi por completo de la fuerza de tu contraseña.")
                }

                Section("Uso legítimo") {
                    Label("Solo en redes de tu propiedad o con autorización "
                          + "explícita por escrito.", systemImage: "checkmark.shield")
                    Label("Acceder a redes ajenas es ilegal y puede ser delito.",
                          systemImage: "exclamationmark.triangle")
                }

                Section("Cómo proteger tu WiFi") {
                    Text("• Usa 12+ caracteres mezclando tipos.\n"
                         + "• Evita palabras de diccionario y datos personales.\n"
                         + "• Activa WPA3 si tu router lo soporta.\n"
                         + "• Desactiva WPS.")
                }
            }
            .navigationTitle("Acerca de")
        }
    }
}
