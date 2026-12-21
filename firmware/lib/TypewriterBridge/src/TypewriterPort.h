/*
 * The side facing the typewriter mainboard: the Mega pretends to be the
 * keyboard.
 *
 * Whenever the typewriter strobes a column low, the rows of all "pressed"
 * keys of that column are driven low, all other rows are driven high (like
 * the original build; a released row must rise before the typewriter looks
 * at the next column).
 * "Pressed" is the physical keyboard (if passthrough is on) OR'ed with the
 * keys injected by the Pi. This happens in a pin change interrupt that only
 * looks the answer up in a table prepared by commit(): the rows change about
 * 1.5 us after the strobe starts. The typewriter's strobes can be as short as
 * ~100 us and it reads the rows soon after it switches the column, so a
 * slower answer would show a key in the wrong column.
 *
 * Pins: rows 0,1,2,3,6,7,8,9 -> D22..D29 (PA0..PA7)
 *       cols 0..7            -> D53, D52, D51, D50, D10, D11, D12, D13
 *                               (PB0..PB7)
 *       cols 8,9             -> D15, D14 (PJ0, PJ1)
 *
 * Two mainboard column wires that ended up on each other's pins can be
 * swapped in software (setColumnSwap, kept in the EEPROM). Everything else
 * (taps, scan diagnostics) then works with the real column numbers.
 */
#pragma once

#include "Matrix.h"

namespace TypewriterPort {

void begin();

/* The two layers of the matrix. Call commit() to make changes visible. */
void setPhysical(uint8_t col, uint8_t rowMask);
void setInjected(const Key & key, bool down);
void clearInjected();
void setPassthrough(bool on);
bool passthrough();
void commit();

/* Main loop: follow a change of the learned strobe order */
void poll();

/* Mainboard column wires a and b are swapped (no swap if a == b); EEPROM */
void setColumnSwap(uint8_t a, uint8_t b);
bool columnSwap(uint8_t & a, uint8_t & b);

/* Count complete strobes of one column (to time injected key presses). */
void watchColumn(uint8_t col);
void watchOff();
uint8_t watchHits();

/* Scan diagnostics: what the typewriter does on its column lines */
struct ScanDiag {
	uint16_t count[NUM_COLS];	/* strobes seen per column */
	uint8_t order[40];			/* columns in the order they were strobed */
	uint8_t orderLen;
	uint16_t multi;				/* times more than one column was low */
	uint16_t maxOverlapUs;		/* ... for at most this long */
	uint16_t minLowUs;			/* shortest / longest strobe */
	uint16_t maxLowUs;
	uint16_t minGapUs;			/* shortest time from a release to the next strobe */
	uint16_t colMinUs[NUM_COLS];	/* shortest / longest strobe per column */
	uint16_t colMaxUs[NUM_COLS];
};

/* Watch the column lines for ms milliseconds (blocks meanwhile) */
ScanDiag scanDiag(uint16_t ms);

}
