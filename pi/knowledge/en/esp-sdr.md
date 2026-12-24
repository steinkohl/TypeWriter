# ESP as SDR
Keywords: ESP32, ESP-SDR, ESPARGOS, software defined radio, Funkempfänger, receiver, WLAN, wifi, spectrum, Spektrum, microcontroller

ESP-SDR turns an ESP32, a wifi microcontroller that costs a few euros, into a software radio receiver. The firmware uses an undocumented function of the chip to read the raw radio data, bypassing the wifi modem. The project comes from the ESPARGOS team.

## Limits
It can only receive, not transmit, from about 2.2 to 2.7 GHz. The ESP32-C5 can also receive the range around 5 GHz. Most of the chips only deliver short snapshots, which is enough for a spectrum display. The ESP32-S3 can also pass on a narrow range without gaps over USB.

## Trying it out
The firmware can be installed on many ESP32 boards directly from the browser and then shows a spectrum and a waterfall display.
