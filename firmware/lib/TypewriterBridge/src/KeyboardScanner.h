/*
 * The physical keyboard: scans the key matrix and debounces it.
 *
 * Pins: rows 0,1,2,3,6,7,8,9 -> D37..D30 (PC0..PC7), inputs with pull-up
 *       cols 0..7            -> D49..D42 (PL0..PL7), driven low one at a time
 *       cols 8,9             -> D41, D40 (PG0, PG1)
 *
 * Rotated wiring (keyboard plug turned by 180°, see docs/wiring.md): both
 * keyboard connectors swapped and mirrored. Switched with the K command and
 * remembered in the EEPROM. The pins then carry:
 *       keyboard rows 0,1,2,3,6,7,8,9 -> D40, D41, D42, D43, D46, D47, D48, D49
 *       keyboard cols 0,1,2,3         -> D30, D31, D32, D33
 *       keyboard cols 6,7,8,9         -> D34, D35, D36, D37
 *       keyboard col 4                -> D39 (through the 330 ohm LED resistor)
 *       keyboard col 5                -> GND, i.e. always selected
 *       keyboard GND (row pin 4)      -> D44, LED (row pin 5) -> D45
 * Column 5 is read while no other column is selected and masked out of the
 * others, so a key on column 5 hides the keys of its row in other columns
 * while it is held (e.g. Shift + ä gives ä).
 */
#pragma once

#include "Matrix.h"

namespace KeyboardScanner {

/* Called for every key that went down or up */
typedef void (*KeyHandler) (bool down, uint8_t row, uint8_t col);

void begin(KeyHandler handler);

/* Scan if it is time to. Returns true if any key changed. */
bool poll();

/* Debounced state of one column */
uint8_t rows(uint8_t col);

/* Keyboard plug wired rotated by 180° (see above); save: store in EEPROM */
void setRotated(bool on, bool save);
bool rotated();

}
