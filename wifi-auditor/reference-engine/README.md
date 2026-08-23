# Motor de referencia (Python)

Implementación de referencia, **validada con vectores conocidos**, de la misma
lógica que usa la app de iOS. Sirve para verificar la criptografía y para auditar
desde la línea de comandos. Solo usa la librería estándar de Python 3.9+.

> ⚠️ Úsalo **solo en redes propias o con autorización explícita por escrito**.

## Uso

```bash
cd reference-engine

# ¿En cuánto tiempo? (por patrón)
python3 -m wifi_auditor estimate --length 8 --charset alnum --rig gpu-high

# ¿En cuánto tiempo? (una contraseña concreta)
python3 -m wifi_auditor estimate --password "MiClave2024!" --rig gpu-farm

# Inspeccionar los handshakes de una captura
python3 -m wifi_auditor info --capture captura-01.cap

# Ataque de diccionario offline contra TU red
python3 -m wifi_auditor crack \
    --capture captura-01.cap \
    --wordlist rockyou.txt \
    --ssid MiRedWiFi \
    --i-own-this-network
```

`--rig` acepta `cpu-laptop`, `gpu-mid`, `gpu-high`, `gpu-farm`.
`--charset` acepta `digits`, `lower`, `lower+digits`, `alpha`, `alnum`,
`alnum+symbols`. Pasa `--ssid` si la captura no incluye el beacon de la red.

## Tests

```bash
cd reference-engine
python3 -m pytest -q
```

Cubren:

- Vectores PBKDF2-HMAC-SHA1 publicados en IEEE 802.11i (PMK).
- Simetría de la derivación de PTK.
- Verificación de MIC correcta/incorrecta con un handshake sintético.
- Parser de `.pcap`/`.pcapng` + extracción del handshake, descifrando de extremo
  a extremo una captura sintética.
- Calculador de tiempos de descifrado.

## Módulos

| Módulo             | Responsabilidad                                      |
|--------------------|------------------------------------------------------|
| `wpa_crypto.py`    | PMK, PTK, PRF, MIC y verificación de contraseñas     |
| `estimate.py`      | Cálculo de espacio de claves y tiempos               |
| `pcap.py`          | Lector de capturas libpcap / pcapng                  |
| `dot11.py`         | Parseo 802.11/EAPOL y extracción del handshake       |
| `cli.py`           | Interfaz de línea de comandos                        |
