/*
 * The physical keyboard: scans the key matrix and debounces it.
 *
 * Pins, as wired in this machine (docs/wiring.md):
 *   keyboard cols 0,1,2,3  -> D30, D31, D32, D33 (PC7..PC4), driven low one at a time
 *   keyboard cols 6,7,8,9  -> D34, D35, D36, D37 (PC3..PC0)
 *   keyboard col 4         -> D39 (PG2, through the 330 ohm resistor)
 *   keyboard col 5         -> GND, i.e. always selected
 *   keyboard rows 0,1      -> D40, D41 (PG1, PG0), inputs with pull-up
 *   keyboard rows 2,3      -> D42, D43 (PL7, PL6)
 *   keyboard rows 6,7,8,9  -> D46, D47, D48, D49 (PL3..PL0)
 *   (D44 / D45: GND and LED pin of the keyboard connector, see CapsLed)
 *
 * Column 5 is read while no other column is selected and masked out of the
 * others, so while a key on column 5 is held (s, d, h, j, ö, ä), the keys of
 * its row in other columns are hidden (Shift + ä gives ä).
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

}
