#include "TypewriterPort.h"

#include <avr/eeprom.h>
#include <avr/interrupt.h>
#include <avr/io.h>

/*
 * PORTA value for every possible level of the ten column inputs, indexed by
 * PINB | (PINJ & 3) << 8 (the raw, active low levels). The interrupt only has
 * to look it up: about 25 cycles (1.5 us) from the strobe to the rows, while
 * the typewriter's shortest strobes are ~100 us and it reads the rows early.
 * Aligned to 1 KiB, so the address is just the index with a fixed high part.
 */
extern "C" {
uint8_t twFastTable[1024] __attribute__((aligned(1024), used));
void __vector_twPcintSlow() __attribute__((signal, used, externally_visible));
}

/*
 * Fast part of the pin change interrupts (columns 0..7 on PCINT0, 8/9 on
 * PCINT1): rows out first, then the bookkeeping in __vector_twPcintSlow (which ends
 * with reti).
 */
#define FAST_LOOKUP_ASM                                     \
	asm volatile(                                           \
		"push r30\n\t"                                      \
		"in r30, __SREG__\n\t"                              \
		"push r30\n\t"                                      \
		"push r31\n\t"                                      \
		"lds r31, %[pinj]\n\t"                              \
		"andi r31, 3\n\t"                                   \
		"ori r31, hi8(twFastTable)\n\t"                     \
		"in r30, %[pinb]\n\t"                               \
		"ld r30, Z\n\t"                                     \
		"out %[porta], r30\n\t"                             \
		"pop r31\n\t"                                       \
		"pop r30\n\t"                                       \
		"out __SREG__, r30\n\t"                             \
		"pop r30\n\t"                                       \
		"jmp __vector_twPcintSlow\n\t"                               \
		:: [pinj] "n" (_SFR_MEM_ADDR(PINJ)),                \
		   [pinb] "I" (_SFR_IO_ADDR(PINB)),                 \
		   [porta] "I" (_SFR_IO_ADDR(PORTA)))

ISR(PCINT0_vect, ISR_NAKED)
{
	FAST_LOOKUP_ASM;
}

ISR(PCINT1_vect, ISR_NAKED)
{
	FAST_LOOKUP_ASM;
}

namespace {

/* ---- shared with the interrupt handler ---- */
volatile uint8_t lastFell = 0xFF;	/* column pin strobed last */
volatile uint8_t learnedNext[NUM_COLS] = {	/* pin strobed after each pin */
	0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF
};
volatile uint8_t orderChanged;
volatile uint16_t prevCols;			/* columns low at the last interrupt */
volatile uint16_t watchMask;		/* column pin whose strobes are counted */
volatile uint8_t watchArmed;
volatile uint8_t hits;				/* complete strobes of the watched column */

/* ---- main loop only ---- */
/* (bytes 1/2 held a column swap in an earlier version: ignored on purpose) */
#define EEPROM_SWAP_A ((uint8_t *) 3)
#define EEPROM_SWAP_B ((uint8_t *) 4)
#define NO_SWAP 0xFF
uint8_t swapA = NO_SWAP, swapB = NO_SWAP;	/* mainboard column wires swapped */

/* Mega column pin for logical column col, and vice versa (a swap is its own inverse) */
inline uint8_t pinFor(uint8_t col)
{
	return col == swapA ? swapB : col == swapB ? swapA : col;
}

/*
 * Which column pin the typewriter is reading for each table index:
 * a pin, SEL_NONE or SEL_UNION (unexpected combination: answer for all).
 * The typewriter only pulls columns low, so the previous column may still
 * look low for a moment when the next one starts: of two columns strobed
 * one after the other, the later one is being read. The strobe order is
 * learned from the strobes themselves (learnedNext); until it is known, two
 * low columns get the rows of both.
 */
#define SEL_NONE 0xFF
#define SEL_UNION 0xFE
uint8_t selection[1024];

uint8_t physical[NUM_COLS];
uint8_t injected[NUM_COLS];
bool passthroughOn = true;

/* Strobed columns, bit c = column pin c (active low on the wires) */
inline uint16_t strobedColumns()
{
	return (uint8_t) ~PINB | ((uint16_t) (~PINJ & 0x03) << 8);
}

inline uint16_t tableIndex()
{
	return PINB | ((uint16_t) (PINJ & 0x03) << 8);
}

void buildSelection()
{
	uint8_t next[NUM_COLS];
	for (uint8_t p = 0; p < NUM_COLS; p++) {
		next[p] = learnedNext[p];
	}
	for (uint16_t i = 0; i < 1024; i++) {
		uint16_t low = ~i & 0x3FF;
		uint8_t pins[3];
		uint8_t n = 0;
		for (uint8_t p = 0; p < NUM_COLS && n < 3; p++) {
			if (low & ((uint16_t) 1 << p)) {
				pins[n++] = p;
			}
		}
		uint8_t sel;
		if (n == 0) {
			sel = SEL_NONE;
		} else if (n == 1) {
			sel = pins[0];
		} else if (n == 2 && next[pins[0]] == pins[1]) {
			sel = pins[1];
		} else if (n == 2 && next[pins[1]] == pins[0]) {
			sel = pins[0];
		} else {
			sel = SEL_UNION;
		}
		selection[i] = sel;
	}
}

}

/* Bookkeeping after the rows are out: count strobes of the watched column. */
void __vector_twPcintSlow()
{
	uint16_t now = strobedColumns();
	uint16_t fell = now & ~prevCols;
	if (fell && !(fell & (fell - 1))) {	/* exactly one column started */
		uint8_t p = 0;
		while (!(fell & 1)) {
			fell >>= 1;
			p++;
		}
		if (lastFell < NUM_COLS && learnedNext[lastFell] != p) {
			learnedNext[lastFell] = p;
			orderChanged = 1;
		}
		lastFell = p;
	}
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
	prevCols = now;
}

namespace TypewriterPort {

void begin()
{
	uint8_t a = eeprom_read_byte(EEPROM_SWAP_A);
	uint8_t b = eeprom_read_byte(EEPROM_SWAP_B);
	if (a < NUM_COLS && b < NUM_COLS && a != b) {
		swapA = a;
		swapB = b;
	}

	buildSelection();
	memset(twFastTable, 0xFF, sizeof(twFastTable));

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
	/*
	 * Entries are replaced one by one while the interrupt keeps running;
	 * each single entry is always either the old or the new state.
	 */
	for (uint16_t i = 0; i < 1024; i++) {
		uint8_t sel = selection[i];
		uint8_t rows;
		if (sel < NUM_COLS) {
			rows = m[sel];
		} else if (sel == SEL_NONE) {
			rows = 0;
		} else {
			rows = 0;
			uint16_t low = ~i & 0x3FF;
			for (uint8_t p = 0; p < NUM_COLS; p++) {
				if (low & ((uint16_t) 1 << p)) {
					rows |= m[p];
				}
			}
		}
		/* push-pull: pressed rows low, all others actively high */
		twFastTable[i] = ~rows;
	}

	/* the column being read right now gets the new rows at once */
	uint8_t sreg = SREG;
	cli();
	PORTA = twFastTable[tableIndex()];
	SREG = sreg;
}

void poll()
{
	if (orderChanged) {
		orderChanged = 0;
		buildSelection();
		commit();
	}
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
	buildSelection();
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
				uint8_t lc = pinFor(c);
				uint16_t w16 = w > 65535 ? 65535 : w;
				if (!d.colMinUs[lc] || w16 < d.colMinUs[lc]) {
					d.colMinUs[lc] = w16;
				}
				if (w16 > d.colMaxUs[lc]) {
					d.colMaxUs[lc] = w16;
				}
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
