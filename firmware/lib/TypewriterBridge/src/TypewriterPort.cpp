#include "TypewriterPort.h"

#include <avr/eeprom.h>
#include <avr/interrupt.h>
#include <avr/io.h>

namespace {

/* ---- shared with the interrupt handler ---- */
/*
 * What the typewriter shall see, prepared for a fast lookup: the rows for
 * any combination of strobed columns 0..3 / 4..7, and columns 8 and 9.
 */
volatile uint8_t rowsLo[16];
volatile uint8_t rowsHi[16];
volatile uint8_t rows8;
volatile uint8_t rows9;
volatile uint8_t prevLo, prevHi;	/* columns low at the last interrupt */
volatile uint8_t activeLo, activeHi;	/* column(s) the typewriter is reading */
volatile uint16_t watchMask;		/* column whose strobes are counted */
volatile uint8_t watchArmed;
volatile uint8_t hits;				/* complete strobes of the watched column */

/* ---- main loop only ---- */
#define EEPROM_SWAP_A ((uint8_t *) 1)
#define EEPROM_SWAP_B ((uint8_t *) 2)
#define NO_SWAP 0xFF
uint8_t swapA = NO_SWAP, swapB = NO_SWAP;	/* mainboard column wires swapped */

/* Mega column pin for logical column col, and vice versa (a swap is its own inverse) */
inline uint8_t pinFor(uint8_t col)
{
	return col == swapA ? swapB : col == swapB ? swapA : col;
}

uint8_t physical[NUM_COLS];
uint8_t injected[NUM_COLS];
bool passthroughOn = true;

/* Strobed columns, bit c = column c (active low on the wires) */
inline uint16_t strobedColumns()
{
	return (uint8_t) ~PINB | ((uint16_t) (~PINJ & 0x03) << 8);
}

/*
 * Mirror the matrix to the row lines for the currently strobed column(s).
 * Runs in the pin change interrupts and, with interrupts disabled, whenever
 * the matrix changed. Kept short: the typewriter samples the rows soon
 * after it switches to the next column.
 */
inline __attribute__((always_inline)) void mirror()
{
	uint8_t lo = ~PINB;					/* cols 0..7, active low */
	uint8_t hi = ~PINJ & 0x03;			/* cols 8, 9 */

	/*
	 * Only the column that went low last is being read. The previous one
	 * may still look low for a few microseconds while its line rises
	 * (the typewriter only pulls columns low); answering for it too would
	 * show its keys in the new column as well.
	 */
	uint8_t fellLo = lo & ~prevLo;
	uint8_t fellHi = hi & ~prevHi;
	uint8_t aLo, aHi;
	if (fellLo | fellHi) {
		aLo = fellLo;
		aHi = fellHi;
	} else {
		aLo = activeLo & lo;
		aHi = activeHi & hi;
	}
	uint8_t rows = rowsLo[aLo & 0x0F] | rowsHi[__builtin_avr_swap(aLo) & 0x0F];

	if (aHi & 0x01) {
		rows |= rows8;
	}
	if (aHi & 0x02) {
		rows |= rows9;
	}
	/*
	 * Push-pull like the original build: pressed rows are driven low,
	 * all others actively high, so a released row rises at once.
	 */
	PORTA = ~rows;
	activeLo = aLo;
	activeHi = aHi;

	uint16_t now = lo | ((uint16_t) hi << 8);
	uint16_t prevCols = prevLo | ((uint16_t) prevHi << 8);
	if (watchMask) {
		if (now & ~prevCols & watchMask) {
			watchArmed = 1;				/* strobe of the watched column began */
		} else if (watchArmed && (prevCols & ~now & watchMask)) {
			watchArmed = 0;				/* ... and ended: one full strobe */
			if (hits < 255) {
				hits++;
			}
		}
	}
	prevLo = lo;
	prevHi = hi;
}

}

ISR(PCINT0_vect)
{
	mirror();
}

ISR(PCINT1_vect, ISR_ALIASOF(PCINT0_vect));

namespace TypewriterPort {

void begin()
{
	uint8_t a = eeprom_read_byte(EEPROM_SWAP_A);
	uint8_t b = eeprom_read_byte(EEPROM_SWAP_B);
	if (a < NUM_COLS && b < NUM_COLS && a != b) {
		swapA = a;
		swapB = b;
	}

	/* rows: outputs, released = high */
	PORTA = 0xFF;
	DDRA = 0xFF;
	/* columns: inputs with pull-up */
	DDRB = 0;
	PORTB = 0xFF;
	DDRJ &= ~0x03;
	PORTJ |= 0x03;

	/* pin change interrupts on all column lines */
	PCMSK0 = 0xFF;				/* PB0..PB7 */
	PCMSK1 = _BV(PCINT9) | _BV(PCINT10);	/* PJ0, PJ1 (not PE0 = RX0) */
	PCICR = _BV(PCIE0) | _BV(PCIE1);
}

void setPhysical(uint8_t col, uint8_t rowMask)
{
	physical[col] = rowMask;
}

void setInjected(const Key & key, bool down)
{
	if (down) {
		injected[key.col] |= key.rowMask;
	} else {
		injected[key.col] &= ~key.rowMask;
	}
}

void clearInjected()
{
	memset(injected, 0, sizeof(injected));
}

void setPassthrough(bool on)
{
	passthroughOn = on;
}

bool passthrough()
{
	return passthroughOn;
}

void commit()
{
	uint8_t m[NUM_COLS];				/* indexed by Mega column pin */
	for (uint8_t p = 0; p < NUM_COLS; p++) {
		uint8_t c = pinFor(p);			/* logical column on that pin */
		m[p] = injected[c] | (passthroughOn ? physical[c] : 0);
	}
	uint8_t lo[16], hi[16];
	for (uint8_t i = 0; i < 16; i++) {
		lo[i] = hi[i] = 0;
		for (uint8_t b = 0; b < 4; b++) {
			if (i & _BV(b)) {
				lo[i] |= m[b];
				hi[i] |= m[b + 4];
			}
		}
	}

	uint8_t sreg = SREG;
	cli();
	for (uint8_t i = 0; i < 16; i++) {
		rowsLo[i] = lo[i];
		rowsHi[i] = hi[i];
	}
	rows8 = m[8];
	rows9 = m[9];
	mirror();
	SREG = sreg;
}

void setColumnSwap(uint8_t a, uint8_t b)
{
	if (a >= NUM_COLS || b >= NUM_COLS || a == b) {
		a = b = NO_SWAP;
	}
	swapA = a;
	swapB = b;
	eeprom_update_byte(EEPROM_SWAP_A, a);
	eeprom_update_byte(EEPROM_SWAP_B, b);
	commit();
}

bool columnSwap(uint8_t & a, uint8_t & b)
{
	a = swapA;
	b = swapB;
	return swapA != NO_SWAP;
}

void watchColumn(uint8_t col)
{
	uint8_t sreg = SREG;
	cli();
	watchMask = (uint16_t) 1 << pinFor(col);
	watchArmed = 0;
	hits = 0;
	SREG = sreg;
}

void watchOff()
{
	uint8_t sreg = SREG;
	cli();
	watchMask = 0;
	SREG = sreg;
}

uint8_t watchHits()
{
	return hits;
}

ScanDiag scanDiag(uint16_t ms)
{
	/*
	 * Polls the column lines in a tight loop instead of measuring in the
	 * interrupt, so the interrupt stays as short as possible. The poll
	 * loop takes a few microseconds; strobes are much longer.
	 */
	ScanDiag d;
	memset(&d, 0, sizeof(d));
	d.minLowUs = 65535;
	d.minGapUs = 65535;
	unsigned long lowSince[NUM_COLS] = { 0 };
	unsigned long lastRelease = 0;
	unsigned long multiSince = 0;
	uint16_t prev = strobedColumns();
	unsigned long start = millis();

	while (millis() - start < ms) {
		uint16_t now = strobedColumns();
		if (now == prev) {
			continue;
		}
		unsigned long t = micros();
		uint16_t fell = now & ~prev;
		uint16_t rose = prev & ~now;
		for (uint8_t c = 0; c < NUM_COLS; c++) {
			uint16_t bit = (uint16_t) 1 << c;
			if ((rose & bit) && lowSince[c]) {
				unsigned long w = t - lowSince[c];
				if (w < d.minLowUs) {
					d.minLowUs = w;
				}
				if (w > d.maxLowUs) {
					d.maxLowUs = w > 65535 ? 65535 : w;
				}
				lastRelease = t;
			}
		}
		for (uint8_t c = 0; c < NUM_COLS; c++) {
			uint16_t bit = (uint16_t) 1 << c;
			if (fell & bit) {
				lowSince[c] = t;
				uint8_t logical = pinFor(c);
				if (d.count[logical] < 65535) {
					d.count[logical]++;
				}
				if (d.orderLen < sizeof(d.order)) {
					d.order[d.orderLen++] = logical;
				}
				if (lastRelease && t - lastRelease < d.minGapUs) {
					d.minGapUs = t - lastRelease;
				}
			}
		}
		bool several = now & (now - 1);
		if (several && !multiSince) {
			d.multi++;			/* more than one column low */
			multiSince = t | 1;
		} else if (!several && multiSince) {
			unsigned long o = t - multiSince;
			if (o > d.maxOverlapUs) {
				d.maxOverlapUs = o > 65535 ? 65535 : o;
			}
			multiSince = 0;
		}
		prev = now;
	}
	return d;
}

}
