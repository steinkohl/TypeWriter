#include "TypewriterPort.h"

#include <avr/interrupt.h>
#include <avr/io.h>

/*
 * DDRA value (bit = 1: row pulled low) for every possible level of the ten
 * column inputs, indexed by
 * (PINB & 0x7F) | PE4 << 7 | (PINJ & 3) << 8 (the raw, active low levels;
 * column 7 is on D2 = PE4 instead of D13 = PB7, whose on-board LED loads it). The interrupt only has
 * to look it up: about 25 cycles (1.5 us) from the strobe to the rows, while
 * the typewriter's shortest strobes are ~100 us and it reads the rows early.
 * Aligned to 1 KiB, so the address is just the index with a fixed high part.
 */
extern "C" {
uint8_t twFastTable[1024] __attribute__((aligned(1024), used));
void __vector_twPcintSlow() __attribute__((signal, used, externally_visible));
}

/*
 * Fast part of the column interrupts (columns 0..6 on PCINT0, 7 on INT4,
 * 8/9 on PCINT1): rows out first, then the bookkeeping in __vector_twPcintSlow (which ends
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
		"andi r30, 0x7F\n\t"                                \
		"sbic %[pine], 4\n\t"                               \
		"ori r30, 0x80\n\t"                                 \
		"ld r30, Z\n\t"                                     \
		"out %[ddra], r30\n\t"                              \
		"pop r31\n\t"                                       \
		"pop r30\n\t"                                       \
		"out __SREG__, r30\n\t"                             \
		"pop r30\n\t"                                       \
		"jmp __vector_twPcintSlow\n\t"                               \
		:: [pinj] "n" (_SFR_MEM_ADDR(PINJ)),                \
		   [pinb] "I" (_SFR_IO_ADDR(PINB)),                 \
		   [pine] "I" (_SFR_IO_ADDR(PINE)),                 \
		   [ddra] "I" (_SFR_IO_ADDR(DDRA)))

ISR(PCINT0_vect, ISR_NAKED)
{
	FAST_LOOKUP_ASM;
}

ISR(PCINT1_vect, ISR_NAKED)
{
	FAST_LOOKUP_ASM;
}

ISR(INT4_vect, ISR_NAKED)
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
volatile uint16_t isrCount;			/* column interrupts (diagnostics) */

/* ---- main loop only ---- */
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

/* Raw levels of columns 0..7: PB0..PB6 and PE4 (D2) as bit 7 */
inline uint8_t colsLow8()
{
	return (PINB & 0x7F) | ((PINE & _BV(PE4)) ? 0x80 : 0);
}

/* Strobed columns, bit c = column pin c (active low on the wires) */
inline uint16_t strobedColumns()
{
	return (uint8_t) ~colsLow8() | ((uint16_t) (~PINJ & 0x03) << 8);
}

inline uint16_t tableIndex()
{
	return colsLow8() | ((uint16_t) (PINJ & 0x03) << 8);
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
	isrCount++;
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
	buildSelection();
	memset(twFastTable, 0, sizeof(twFastTable));

	/* rows: outputs, released = high */
	/*
	 * rows: open drain. A pressed row is an output driving low, a released
	 * row an input without pull-up. Driving released rows high (push-pull)
	 * disturbs the typewriter's scanning (measured: longer strobes, columns
	 * skipped).
	 */
	DDRA = 0;
	PORTA = 0;
	/*
	 * columns: plain inputs, no pull-up. The real keyboard does not pull
	 * the column lines up either; the typewriter may read them as option
	 * straps when it starts, and a pull-up from the Mega would change them.
	 */
	DDRB &= ~0x7F;
	PORTB &= ~0x7F;				/* PB7 (D13, on-board LED) unused */
	DDRE &= ~_BV(PE4);
	PORTE &= ~_BV(PE4);
	DDRJ &= ~0x03;
	PORTJ &= ~0x03;

	/* pin change interrupts on all column lines */
	PCMSK0 = 0x7F;				/* PB0..PB6 */
	PCMSK1 = _BV(PCINT9) | _BV(PCINT10);	/* PJ0, PJ1 (not PE0 = RX0) */
	PCICR = _BV(PCIE0) | _BV(PCIE1);
	EICRB = (EICRB & ~(_BV(ISC41) | _BV(ISC40))) | _BV(ISC40);	/* INT4: any edge */
	EIFR = _BV(INTF4);
	EIMSK |= _BV(INT4);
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
	uint8_t m[NUM_COLS];
	for (uint8_t c = 0; c < NUM_COLS; c++) {
		m[c] = injected[c] | (passthroughOn ? physical[c] : 0);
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
		/* open drain: pressed rows are outputs (low), the others inputs */
		twFastTable[i] = rows;
	}

	/* the column being read right now gets the new rows at once */
	uint8_t sreg = SREG;
	cli();
	DDRA = twFastTable[tableIndex()];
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

void watchColumn(uint8_t col)
{
	uint8_t sreg = SREG;
	cli();
	watchMask = (uint16_t) 1 << col;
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

/* Pull-ups on the column inputs (the typewriter only pulls them low) */
static void columnPullups(bool on)
{
	if (on) {
		PORTB |= 0x7F;
		PORTE |= _BV(PE4);
		PORTJ |= 0x03;
	} else {
		PORTB &= ~0x7F;
		PORTE &= ~_BV(PE4);
		PORTJ &= ~0x03;
	}
}

ScanDiag scanDiag(uint16_t ms, bool released)
{
	bool pullupsWereOn = PORTJ & 0x01;
	columnPullups(true);
	delay(2);
	uint8_t savedPcicr = PCICR;
	uint8_t savedEimsk = EIMSK;
	if (released) {
		/* column interrupts off (they write DDRA), rows floating */
		PCICR = 0;
		EIMSK &= ~_BV(INT4);
		DDRA = 0;
	}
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
	uint8_t prevRowsLow = 0;
	uint8_t sreg = SREG;
	cli();
	isrCount = 0;
	SREG = sreg;
	unsigned long start = millis();

	while (millis() - start < ms) {
		uint16_t now = strobedColumns();
		uint8_t ddra = DDRA;
		d.rowsDriven |= ddra;
		uint8_t rowsLow = (uint8_t) ~PINA & (uint8_t) ~ddra;
		if (rowsLow & ~prevRowsLow) {
			d.rowLowEvents++;
		}
		d.rowsSeenLow |= rowsLow;
		prevRowsLow = rowsLow;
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
				uint8_t lc = c;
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
				uint8_t logical = c;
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
	columnPullups(pullupsWereOn);
	sreg = SREG;
	cli();
	d.interrupts = isrCount;
	SREG = sreg;
	d.portA = PORTA;
	if (released) {
		DDRA = twFastTable[tableIndex()];
		PCIFR = _BV(PCIF0) | _BV(PCIF1);
		EIFR = _BV(INTF4);
		PCICR = savedPcicr;
		EIMSK = savedEimsk;
	}
	return d;
}

}
