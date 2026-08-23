# WiFi Auditor — app de iOS

App SwiftUI con tres pestañas:

- **Estimar** — calcula el tiempo de descifrado según la fuerza de la contraseña
  (por patrón o una contraseña concreta) y el hardware que se asuma.
- **Analizar** — importa una captura `.cap/.pcap` de **tu** red, extrae el
  handshake y ejecuta un ataque de diccionario en el propio dispositivo.
- **Acerca de** — explicación técnica y aviso legal.

> Recuerda: iOS no puede capturar el handshake (no hay modo monitor). La captura
> se hace en un ordenador; la app la analiza. Ver el README principal.

## Estructura

```
ios/
├── WiFiAuditorKit/      Paquete Swift con toda la lógica (sin UI) + tests
└── App/                 App SwiftUI
    ├── WiFiAuditor/     Código de la app (@main, vistas, view model, Info.plist)
    └── project.yml      Definición del proyecto para XcodeGen
```

La lógica vive en `WiFiAuditorKit` para poder **testearla sin simulador**.

## Requisitos

- macOS con **Xcode 15** o superior.
- Para descifrar en el dispositivo real necesitas una cuenta de desarrollador
  (aunque sea gratuita) para firmar la app. En el simulador funciona todo salvo,
  lógicamente, cualquier acceso a hardware WiFi (que la app no usa).

## 1. Verificar la lógica (sin Xcode completo)

```bash
cd ios/WiFiAuditorKit
swift test
```

Debe pasar la batería de tests: vectores PBKDF2 de IEEE 802.11i, derivación de
PTK/MIC, parser de capturas y un handshake sintético descifrado de extremo a
extremo.

## 2. Generar el proyecto Xcode

La forma recomendada es [XcodeGen](https://github.com/yonaskolb/XcodeGen):

```bash
brew install xcodegen
cd ios/App
xcodegen generate
open WiFiAuditor.xcodeproj
```

Pulsa **Run** (⌘R) con un simulador o tu iPhone seleccionado.

### Alternativa sin XcodeGen (a mano en Xcode)

1. **File ▸ New ▸ Project ▸ iOS ▸ App**, nombre `WiFiAuditor`, interfaz SwiftUI,
   lenguaje Swift.
2. Borra el `ContentView.swift` y el `App.swift` generados y **arrastra** al
   proyecto los ficheros de `App/WiFiAuditor/` (incluida la carpeta `Views/`).
3. **File ▸ Add Package Dependencies… ▸ Add Local…** y elige la carpeta
   `ios/WiFiAuditorKit`. Añade el producto `WiFiAuditorKit` al target de la app.
4. Compila y ejecuta.

## Uso

1. Captura el handshake de tu red en un ordenador (ver README principal) y pásate
   el `.cap` al iPhone (AirDrop, Archivos, iCloud Drive…).
2. En **Analizar**: activa la confirmación de propiedad, importa el `.cap`
   (escribe el SSID si tu captura no incluye el beacon), importa una wordlist
   `.txt` y pulsa **Iniciar ataque**.
3. En **Estimar**: comprueba lo robusta que es tu contraseña actual.

## Notas de implementación

- La criptografía usa **CommonCrypto** (PBKDF2 y HMAC), disponible en
  plataformas Apple. Por eso `WiFiAuditorKit` declara `platforms: [.iOS, .macOS]`.
- El ataque corre en una `Task.detached` para no bloquear la interfaz; en un
  iPhone el ritmo es de cientos/miles de intentos por segundo.
