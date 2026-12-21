/*
 * The caps lock LED in the keyboard.
 *
 * The LED line (row connector pin 5) is routed through the Mega instead of
 * being wired straight through:
 *
 *   mainboard R5 -> D38 (input, 10k pull-down to GND)
 *   D39 (output) -> 330 ohm -> keyboard R5
 *
 * In AUTO mode the Mega copies the mainboard's level to the LED, so caps
 * lock looks as before. The Pi can switch the LED on or off, or let it
 * blink Morse code (see Morse.h). The caps lock state the mainboard shows
 * is reported to the Pi either way.
 *
 * With the rotated keyboard wiring (KeyboardScanner::setRotated) the LED
 * sits on D45 against D44 instead, without a series resistor; it is then
 * lit through the internal pull-up only and looks dimmer.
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

/* Follow a change of the keyboard wiring (KeyboardScanner::setRotated) */
void reconfigure();
void poll();

void setMode(Mode mode);
Mode mode();

/* Temporary override used by the Morse player; release() returns to mode() */
void override(bool on);
void release();

/* Caps lock as shown by the mainboard */
bool capsLock();

}
