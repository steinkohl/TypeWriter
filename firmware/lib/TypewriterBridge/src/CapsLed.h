/*
 * The caps lock LED in the keyboard.
 *
 * The LED line (row connector pin 5) is routed through the Mega instead of
 * being wired straight through:
 *
 *   mainboard R5 -> D38 (input, 10k pull-down to GND)
 *   D45 -> keyboard LED pin, D44 (held low) -> keyboard GND pin
 *
 * D45 has no series resistor, so the LED is lit through the internal
 * pull-up only and is dim.
 *
 * In AUTO mode the Mega copies the mainboard's level to the LED, so caps
 * lock looks as before. The Pi can switch the LED on or off, or let it
 * blink Morse code (see Morse.h). The caps lock state the mainboard shows
 * is reported to the Pi either way.
 *
 * CAPS_LED_ON_LEVEL is the level on R5 while the LED is lit. Measure it
 * (caps lock on vs. off) and override it via build_flags if it is LOW.
 */
#pragma once

#include <Arduino.h>

#ifndef CAPS_LED_ON_LEVEL
#define CAPS_LED_ON_LEVEL HIGH
#endif

namespace CapsLed {

enum Mode { AUTO, OFF, ON };

/* Called when the mainboard's caps lock LED state changed */
typedef void (*CapsHandler) (bool on);

void begin(CapsHandler handler);

void poll();

void setMode(Mode mode);
Mode mode();

/* Temporary override used by the Morse player; release() returns to mode() */
void override(bool on);
void release();

/* Caps lock as shown by the mainboard */
bool capsLock();

}
