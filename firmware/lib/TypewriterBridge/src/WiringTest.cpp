#include "WiringTest.h"

#include <avr/interrupt.h>
#include <avr/io.h>

namespace {

struct Line {
	uint8_t port;				/* index into PORTS */
	uint8_t bit;
	uint8_t pin;				/* Arduino pin number, for the report */
};

enum { PA, PC, PL, PG, NUM_PORTS };

struct PortRegs {
	volatile uint8_t *pin;
	volatile uint8_t *ddr;
	volatile uint8_t *out;
	uint8_t mask;				/* bits under test */
};

const PortRegs PORTS[NUM_PORTS] = {
	{ &PINA, &DDRA, &PORTA, 0xFF },	/* mainboard rows  D22..D29 */
	{ &PINC, &DDRC, &PORTC, 0xFF },	/* keyboard cols   D37..D30 */
	{ &PINL, &DDRL, &PORTL, 0xFF },	/* keyboard rows   D49..D42 */
	{ &PING, &DDRG, &PORTG, 0x03 },	/* keyboard rows   D41, D40 */
};

const Line LINES[] = {
	{ PA, 0, 22 }, { PA, 1, 23 }, { PA, 2, 24 }, { PA, 3, 25 },
	{ PA, 4, 26 }, { PA, 5, 27 }, { PA, 6, 28 }, { PA, 7, 29 },
	{ PC, 0, 37 }, { PC, 1, 36 }, { PC, 2, 35 }, { PC, 3, 34 },
	{ PC, 4, 33 }, { PC, 5, 32 }, { PC, 6, 31 }, { PC, 7, 30 },
	{ PL, 0, 49 }, { PL, 1, 48 }, { PL, 2, 47 }, { PL, 3, 46 },
	{ PL, 4, 45 }, { PL, 5, 44 }, { PL, 6, 43 }, { PL, 7, 42 },
	{ PG, 0, 41 }, { PG, 1, 40 },
};
const uint8_t NUM_LINES = sizeof(LINES) / sizeof(LINES[0]);

void readAll(uint8_t * levels)
{
	for (uint8_t p = 0; p < NUM_PORTS; p++) {
		levels[p] = *PORTS[p].pin;
	}
}

bool isLow(const uint8_t * levels, const Line & l)
{
	return !(levels[l.port] & _BV(l.bit));
}

}

namespace WiringTest {

void run(Print & out)
{
	uint8_t savedDdr[NUM_PORTS], savedOut[NUM_PORTS];
	uint8_t baseline[NUM_PORTS], levels[NUM_PORTS];
	char findings[NUM_LINES * 2][14];
	uint8_t numFindings = 0;

	uint8_t sreg = SREG;
	cli();
	/* everything under test: input with pull-up */
	for (uint8_t p = 0; p < NUM_PORTS; p++) {
		const PortRegs & r = PORTS[p];
		savedDdr[p] = *r.ddr;
		savedOut[p] = *r.out;
		*r.ddr &= ~r.mask;
		*r.out |= r.mask;
	}
	delayMicroseconds(50);
	readAll(baseline);

	for (uint8_t i = 0; i < NUM_LINES; i++) {
		const Line & a = LINES[i];
		if (isLow(baseline, a)) {
			continue;			/* reported below */
		}
		const PortRegs & r = PORTS[a.port];
		*r.out &= ~_BV(a.bit);	/* drive this line low */
		*r.ddr |= _BV(a.bit);
		delayMicroseconds(5);
		readAll(levels);
		*r.ddr &= ~_BV(a.bit);	/* back to input with pull-up */
		*r.out |= _BV(a.bit);
		delayMicroseconds(5);

		for (uint8_t j = i + 1; j < NUM_LINES; j++) {
			const Line & b = LINES[j];
			if (!isLow(baseline, b) && isLow(levels, b)
				&& numFindings < sizeof(findings) / sizeof(findings[0])) {
				snprintf(findings[numFindings++], sizeof(findings[0]),
						 "short %u %u", a.pin, b.pin);
			}
		}
	}

	for (uint8_t p = 0; p < NUM_PORTS; p++) {
		const PortRegs & r = PORTS[p];
		*r.ddr = (*r.ddr & ~r.mask) | (savedDdr[p] & r.mask);
		*r.out = (*r.out & ~r.mask) | (savedOut[p] & r.mask);
	}
	SREG = sreg;

	/* report after interrupts are back on (serial output needs them) */
	for (uint8_t i = 0; i < NUM_LINES; i++) {
		if (isLow(baseline, LINES[i])) {
			out.print(F("low "));
			out.println(LINES[i].pin);
		}
	}
	for (uint8_t f = 0; f < numFindings; f++) {
		out.println(findings[f]);
	}
}

}
