/*
 * Blinks text as Morse code on the caps lock LED, without blocking.
 *
 * Supports A-Z, 0-9 and spaces (lower case is upper-cased, anything else
 * is skipped). Timing follows the usual rules: dot = 1 unit, dash = 3,
 * gap inside a letter = 1, between letters = 3, between words = 7.
 */
#pragma once

#include <Arduino.h>

#define MORSE_MAX_TEXT 60
#define MORSE_DEFAULT_UNIT_MS 120	/* ~10 words per minute */

namespace Morse {

/* Start blinking text (replaces a running message). Empty text stops. */
void start(const char *text, uint16_t unitMs);
void stop();
void poll();
bool busy();

}
