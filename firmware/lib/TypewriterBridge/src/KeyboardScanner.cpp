#include "KeyboardScanner.h"

#include <avr/io.h>

#define SCAN_INTERVAL_US 2000	/* scan period */
#define SETTLE_US 30			/* settle time after selecting a column */
#define DEBOUNCE_SCANS 4		/* identical scans before a change counts */

#define COL_D39 0xFE			/* column 4: PG2 */
#define COL_GND 0xFF			/* column 5: tied to GND */
#define ROW_BITS_L 0xCF			/* PL0..3, PL6, PL7 (PL4/5: keyboard LED, GND) */

namespace {

KeyboardScanner::KeyHandler onKey;
uint8_t state[NUM_COLS];		/* debounced */
uint8_t raw[NUM_COLS];
uint8_t stable[NUM_COLS];
unsigned long lastScan;

/* PORTC bit of each column (or COL_D39 / COL_GND) */
const uint8_t COL_BIT[NUM_COLS] = { 7, 6, 5, 4, COL_D39, COL_GND, 3, 2, 1, 0 };

inline void select(uint8_t col)
{
	/* PORTC / PORTG bits are 0: switching to output drives the line low */
	uint8_t bit = COL_BIT[col];
	if (bit == COL_D39) {
		DDRG |= _BV(2);
	} else if (bit != COL_GND) {
		DDRC = _BV(bit);
	}
}

inline void deselect()
{
	DDRC = 0;
	DDRG &= ~_BV(2);
}

/* row mask (bits for rows 0,1,2,3,6,7,8,9) of the rows pulled low */
inline uint8_t readRows()
{
	uint8_t l = ~PINL;
	uint8_t g = ~PING;
	uint8_t m = 0;
	if (g & _BV(1)) m |= _BV(0);	/* R0 D40 */
	if (g & _BV(0)) m |= _BV(1);	/* R1 D41 */
	if (l & _BV(7)) m |= _BV(2);	/* R2 D42 */
	if (l & _BV(6)) m |= _BV(3);	/* R3 D43 */
	if (l & _BV(3)) m |= _BV(4);	/* R6 D46 */
	if (l & _BV(2)) m |= _BV(5);	/* R7 D47 */
	if (l & _BV(1)) m |= _BV(6);	/* R8 D48 */
	if (l & _BV(0)) m |= _BV(7);	/* R9 D49 */
	return m;
}

uint8_t readColumn(uint8_t c, uint8_t col5)
{
	if (COL_BIT[c] == COL_GND) {
		return col5;
	}
	select(c);
	delayMicroseconds(SETTLE_US);
	uint8_t now = readRows();
	deselect();
	return now & ~col5;
}

bool scan()
{
	bool changed = false;
	uint8_t col5 = readRows();	/* nothing selected: only column 5 */

	for (uint8_t c = 0; c < NUM_COLS; c++) {
		uint8_t now = readColumn(c, col5);

		if (now != raw[c]) {
			raw[c] = now;
			stable[c] = 0;
			continue;
		}
		if (stable[c] < DEBOUNCE_SCANS) {
			stable[c]++;
			continue;
		}
		uint8_t diff = now ^ state[c];
		if (!diff) {
			continue;
		}
		state[c] = now;
		changed = true;
		if (onKey) {
			for (uint8_t b = 0; b < 8; b++) {
				if (diff & _BV(b)) {
					onKey(now & _BV(b), bitToRow(b), c);
				}
			}
		}
	}
	return changed;
}

}

namespace KeyboardScanner {

void begin(KeyHandler handler)
{
	onKey = handler;
	/* columns: open drain, released */
	PORTC = 0;
	DDRC = 0;
	PORTG &= ~_BV(2);
	DDRG &= ~_BV(2);
	/* rows: inputs with pull-up */
	DDRL &= ~ROW_BITS_L;
	PORTL |= ROW_BITS_L;
	DDRG &= ~0x03;
	PORTG |= 0x03;
}

bool poll()
{
	unsigned long now = micros();
	if (now - lastScan < SCAN_INTERVAL_US) {
		return false;
	}
	lastScan = now;
	return scan();
}

uint8_t rows(uint8_t col)
{
	return state[col];
}

}
