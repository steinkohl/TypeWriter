# ESP als SDR
Stichworte: ESP32, ESP-SDR, ESPARGOS, Software Defined Radio, Funkempfänger, receiver, WLAN, wifi, Spektrum, spectrum, Mikrocontroller, microcontroller

ESP-SDR macht aus einem ESP32, einem WLAN-Mikrocontroller für wenige Euro, einen Software-Funkempfänger. Die Firmware nutzt eine undokumentierte Funktion des Chips, um am WLAN-Modem vorbei die rohen Funkdaten auszulesen. Das Projekt stammt vom Team ESPARGOS.

## Grenzen
Es kann nur empfangen, nicht senden, und zwar etwa von 2,2 bis 2,7 GHz. Der ESP32-C5 kann zusätzlich den Bereich um 5 GHz. Die meisten Chips liefern nur kurze Schnappschüsse, das reicht für eine Spektrumanzeige. Der ESP32-S3 kann auch einen schmalen Bereich lückenlos über USB weitergeben.

## Ausprobieren
Die Firmware lässt sich direkt aus dem Browser auf viele ESP32-Boards spielen und zeigt dann Spektrum und Wasserfall.
