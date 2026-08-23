# WiFi Auditor

Herramienta educativa para **auditar la seguridad de tu propia red WiFi**
WPA/WPA2-PSK: estima cuánto costaría descifrar la contraseña y permite
comprobarlo con un ataque de diccionario offline sobre un handshake capturado.

> ⚠️ **AVISO LEGAL.** Úsala **solo en redes de tu propiedad** o con
> **autorización explícita por escrito** del propietario. Interceptar tráfico o
> acceder a redes ajenas es ilegal en España (arts. 197 bis y 264 del Código
> Penal) y en la mayoría de países. Esta herramienta se entrega con fines
> educativos y de auditoría autorizada.

## La respuesta corta: ¿en cuánto tiempo se descifra mi WiFi?

Contra WPA2-PSK **no existe un atajo matemático**. Un atacante solo puede:

1. **Capturar el _4-way handshake_** cuando un dispositivo se conecta al router.
2. **Probar contraseñas una a una** contra ese handshake (ataque offline).

Cada intento cuesta **4096 iteraciones de PBKDF2-HMAC-SHA1**, deliberadamente
lento. Por eso el tiempo depende **casi por completo de la fuerza de tu
contraseña**. Órdenes de magnitud reales (con una GPU de gama alta, ~1,5M
intentos/s):

| Contraseña                         | Combinaciones | Tiempo medio            |
|------------------------------------|---------------|-------------------------|
| 8 dígitos (`12345678`)             | 10⁸           | segundos                |
| 8 minúsculas                       | 26⁸           | ~1 día                  |
| 8 alfanuméricos                    | 62⁸           | ~2 meses                |
| 10 alfanuméricos                   | 62¹⁰          | siglos                  |
| 12+ alfanuméricos + símbolos       | 94¹²⁺         | prácticamente infinito  |

Palabras de diccionario y datos personales caen en **segundos**
independientemente de la longitud, porque no se prueba todo el espacio: se
prueban primero las candidatas probables. Conclusión práctica: **12+ caracteres,
mezclando tipos, sin palabras reconocibles, y WPA3 si tu router lo permite.**

La app trae una pestaña **Estimar** que hace esta cuenta para cualquier patrón o
contraseña concreta y el hardware que elijas.

## ⚠️ Realidad importante en iOS

**Un iPhone no puede capturar el handshake por sí mismo.** iOS **no ofrece modo
monitor** ni captura de tramas 802.11: no hay API pública para poner la tarjeta
WiFi en modo escucha (Apple lo bloquea a nivel de sistema). Ninguna app de la
App Store puede sniffar WiFi, y esta tampoco.

Por eso el reparto de tareas es:

- **Capturar** el handshake → en un **ordenador o Raspberry Pi** con una tarjeta
  WiFi compatible con modo monitor (ver más abajo).
- **Analizar y descifrar** → la app de iOS importa el fichero `.cap` y ejecuta el
  ataque de diccionario **en el propio móvil** (útil para listas cortas o para
  comprobar contraseñas concretas; el iPhone hace cientos/miles de intentos por
  segundo, no millones).

Si lo que quieres es fuerza bruta a gran escala, lo natural es hacer también el
ataque en el ordenador (`hashcat`/`aircrack-ng`); el motor de referencia de este
repo replica esa misma lógica para que entiendas cómo funciona por dentro.

## Cómo capturar el handshake (en un ordenador con Linux)

Sobre **tu propia red**, con una tarjeta compatible:

```bash
# 1. Poner la tarjeta en modo monitor
sudo airmon-ng start wlan0

# 2. Escuchar y localizar tu red (anota BSSID y canal)
sudo airodump-ng wlan0mon

# 3. Capturar en tu canal/BSSID hasta ver "WPA handshake"
sudo airodump-ng -c <canal> --bssid <TU_BSSID> -w captura wlan0mon
```

El handshake se produce cuando un dispositivo tuyo se (re)conecta. Se guarda en
`captura-01.cap`, que es el fichero que importas en la app o pasas al motor de
referencia. (Forzar una reconexión de **tus** dispositivos con `aireplay-ng
--deauth` es habitual en auditoría; hazlo solo con equipos tuyos.)

## Estructura del repositorio

```
wifi-auditor/
├── README.md               ← este documento
├── ios/                    ← la app de iOS (SwiftUI)
│   ├── WiFiAuditorKit/      Paquete Swift: criptografía WPA2, parser, estimador
│   │   ├── Sources/         (lógica pura, sin UI)
│   │   └── Tests/           XCTest con vectores conocidos + handshake sintético
│   ├── App/                 App SwiftUI (Estimar / Analizar / Acerca de)
│   │   ├── WiFiAuditor/
│   │   └── project.yml      Definición del proyecto para XcodeGen
│   └── README.md            Cómo compilar y ejecutar en Xcode
└── reference-engine/       ← motor de referencia en Python (validado con tests)
    ├── wifi_auditor/        Misma lógica que Swift: estimate / info / crack
    ├── tests/               11 tests (criptografía + parser end-to-end)
    └── README.md
```

El **motor de referencia en Python** implementa exactamente la misma
criptografía que la app y está validado con vectores públicos de IEEE 802.11i y
un handshake sintético. Sirve para verificar que la implementación Swift es
correcta y para auditar desde la línea de comandos.

## Cómo funciona por dentro (WPA/WPA2-PSK)

```
PMK  = PBKDF2-HMAC-SHA1(contraseña, SSID, 4096, 32 bytes)      ← paso caro
PTK  = PRF-384(PMK, "Pairwise key expansion",
               min/max(MAC_AP,MAC_cliente) ‖ min/max(ANonce,SNonce))
KCK  = PTK[0:16]
MIC  = HMAC-SHA1(KCK, marco_EAPOL_con_MIC_a_cero)[0:16]        ← WPA2 (v2)
```

Auditar = para cada contraseña candidata, derivar la PMK, la PTK y recalcular el
MIC; si coincide con el MIC capturado en el handshake, la contraseña es correcta.

## Cómo empezar

- **App iOS**: sigue [`ios/README.md`](ios/README.md).
- **Motor de referencia / CLI**: sigue
  [`reference-engine/README.md`](reference-engine/README.md).
