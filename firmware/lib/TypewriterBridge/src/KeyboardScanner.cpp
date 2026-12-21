#include "KeyboardScanner.h"

#include <avr/eeprom.h>
#include <avr/io.h>

#define SCAN_INTERVAL_US 2000	/* scan period */
#define SETTLE_US 30			/* settle time after selecting a column */
#define DEBOUNCE_SCANS 4		/* identical scans before a change counts */

#define EEPROM_ROTATED ((uint8_t *) 0)
#define ROTATED_MAGIC 0xA5			/* K 1 */
#define NORMAL_MAGIC 0x5A			/* K 0; anything else: build default */

/* wiring when K was never used: -DKEYBOARD_ROTATED_DEFAULT=1 in platformio.ini */
#ifndef KEYBOARD_ROTATED_DEFAULT
#define KEYBOARD_ROTATED_DEFAULT 0
#endif

namespace {

KeyboardScanner::KeyHandler onKey;
uint8_t state[NUM_COLS];		/* debounced */
uint8_t raw[NUM_COLS];
uint8_t stable[NUM_COLS];
unsigned long lastScan;
bool rotatedWiring;
bool forceChange;				/* report a change at the next scan */

/* ---- normal wiring ---- */

inline void select(uint8_t col)
{
	/* PORTL / PORTG bits are 0: switching to output drives the line low */
	if (col < 8) {
		DDRL = _BV(col);
	} else {
		DDRG |= _BV(col - 8);
	}
}

inline void deselect()
{
	DDRL = 0;
	DDRG &= ~0x03;
}

void configureNormal()
{
	/* rows: inputs with pull-up */
	DDRC = 0;
	PORTC = 0xFF;
	/* columns: open drain, released */
	PORTL = 0;
	DDRL = 0;
	PORTG &= ~0x03;
	DDRG &= ~0x03;
}

/* ---- rotated wiring ---- */

#define ROT_COL_D39 0xFE		/* column 4: PG2 */
#define ROT_COL_GND 0xFF		/* column 5: tied to GND */
const uint8_t ROT_COL_BIT[NUM_COLS] = {
	7, 6, 5, 4, ROT_COL_D39, ROT_COL_GND, 3, 2, 1, 0	/* PC bits */
};
#define ROT_ROWS_L 0xCF			/* PL0..3, PL6, PL7 (PL4/5: keyboard LED, GND) */

inline void selectRotated(uint8_t col)
{
	uint8_t bit = ROT_COL_BIT[col];
	if (bit == ROT_COL_D39) {
		DDRG |= _BV(2);
	} else if (bit != ROT_COL_GND) {
		DDRC = _BV(bit);
	}
}

inline void deselectRotated()
{
	DDRC = 0;
	DDRG &= ~_BV(2);
}

/* row mask (bits for rows 0,1,2,3,6,7,8,9) of the rows pulled low */
inline uint8_t readRowsRotated()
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

void configureRotated()
{
	/* column lines: open drain, released */
	PORTC = 0;
	DDRC = 0;
	PORTG &= ~_BV(2);
	DDRG &= ~_BV(2);
	/* row lines: inputs with pull-up (D44/D45 belong to CapsLed) */
	DDRL &= ~ROT_ROWS_L;
	PORTL |= ROT_ROWS_L;
	DDRG &= ~0x03;
	PORTG |= 0x03;
}

/* ---- both ---- */

uint8_t readColumn(uint8_t c, uint8_t col5)
{
	if (!rotatedWiring) {
		select(c);
		delayMicroseconds(SETTLE_US);
		uint8_t now = ~PINC;
		deselect();
		return now;
	}
	if (ROT_COL_BIT[c] == ROT_COL_GND) {
		return col5;
	}
	selectRotated(c);
	delayMicroseconds(SETTLE_US);
	uint8_t now = readRowsRotated();
	deselectRotated();
	return now & ~col5;
}

bool scan()
{
	bool changed = forceChange;
	forceChange = false;
	uint8_t col5 = 0;
	if (rotatedWiring) {
		col5 = readRowsRotated();	/* nothing selected: only column 5 */
	}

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

void configure()
{
	if (rotatedWiring) {
		configureRotated();
	} else {
		configureNormal();
	}
}

}

namespace KeyboardScanner {

void begin(KeyHandler handler)
{
	onKey = handler;
	uint8_t stored = eeprom_read_byte(EEPROM_ROTATED);
	rotatedWiring = stored == ROTATED_MAGIC
		|| (stored != NORMAL_MAGIC && KEYBOARD_ROTATED_DEFAULT);
	configure();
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

void setRotated(bool on, bool save)
{
	/* release whatever is held, then start over with the other wiring */
	for (uint8_t c = 0; c < NUM_COLS; c++) {
		for (uint8_t b = 0; b < 8; b++) {
			if ((state[c] & _BV(b)) && onKey) {
				onKey(false, bitToRow(b), c);
			}
		}
		state[c] = raw[c] = stable[c] = 0;
	}
	rotatedWiring = on;
	forceChange = true;
	configure();
	if (save) {
		eeprom_update_byte(EEPROM_ROTATED, on ? ROTATED_MAGIC : NORMAL_MAGIC);
	}
}

bool rotated()
{
	return rotatedWiring;
}

}
