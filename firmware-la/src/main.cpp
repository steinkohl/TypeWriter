/*
 * SUMP / OpenBench Logic Sniffer compatible logic analyzer for the
 * TypewriterBridge harness. sigrok (PulseView, sigrok-cli) talks to it with
 * the "ols" driver at 115200 baud.
 *
 * Channels (same pins as the bridge firmware, docs/wiring.md):
 *   0..7    mainboard rows R0 R1 R2 R3 R6 R7 R8 R9   (D22..D29, PINA)
 *   8..14   mainboard columns L0..L6                 (D53..D50, D10..D12, PINB)
 *   15      mainboard column L7                      (D2, PE4)
 *   16, 17  mainboard columns L8, L9                 (D15, D14, PINJ)
 *   18      D38 (mainboard R5 / caps LED, if wired)
 *   19..31  always 0
 *
 * All pins are inputs; nothing is driven. The typewriter only pulls its
 * columns low, so without pull-ups they float between strobes:
 * COLUMN_PULLUPS 1 (default build) puts the Mega's pull-ups on them.
 *
 * Key builds (KEY_ROW / KEY_COL defined, see platformio.ini): during every
 * capture the Mega also plays one key, from KEY_START_PCT % of the capture
 * to its end, like a real key: the row is pulled low exactly while the
 * column is low (polled between samples, well under 1 us late). Triggers
 * are ignored then.
 *
 * Up to 2300 samples (at 100 kHz: 23 ms, one full keyboard scan), up to
 * 250 kHz. A trigger (stage 0, mask/value)
 * with pre-trigger samples is supported; no RLE.
 */

#include <Arduino.h>

#ifndef COLUMN_PULLUPS
#define COLUMN_PULLUPS 1
#endif

#define MAX_SAMPLES 2300
#define BYTES_PER_SAMPLE 3
#define MAX_RATE_HZ 250000UL
#define MIN_TICKS 64			/* 4 us at 16 MHz */

static uint8_t buf[MAX_SAMPLES * BYTES_PER_SAMPLE];

static uint32_t divider = 999;	/* 100 MHz / (divider + 1) = 100 kHz */
static uint16_t readCount = 1000;
static uint16_t delayCount = 1000;
static uint8_t disabledGroups = 0;
static uint32_t trigMask = 0;
static uint32_t trigValue = 0;

static inline void sample(uint8_t *p)
{
	uint8_t b0 = PINA;
	uint8_t b1 = (PINB & 0x7F) | ((PINE & _BV(PE4)) ? 0x80 : 0);
	uint8_t b2 = (PINJ & 0x03) | ((PIND & _BV(PD7)) ? 0x04 : 0);
	p[0] = b0;
	p[1] = b1;
	p[2] = b2;
}

static inline uint32_t value(const uint8_t *p)
{
	return p[0] | ((uint32_t) p[1] << 8) | ((uint32_t) p[2] << 16);
}

static inline bool serialPending()
{
	return UCSR0A & _BV(RXC0);
}

/* Timer1 in CTC mode; OCF1A marks each sample instant */
static void startTimer()
{
	/* period = (divider + 1) * 10 ns */
	uint64_t ticks = (uint64_t) (divider + 1) * 16 / 100;
	if (ticks < MIN_TICKS) {
		ticks = MIN_TICKS;
	}
	static const uint16_t PRESCALE[] = { 1, 8, 64, 256, 1024 };
	uint8_t cs = 0;
	while (cs < 4 && ticks / PRESCALE[cs] > 65536) {
		cs++;
	}
	uint32_t top = ticks / PRESCALE[cs];
	if (top > 65536) {
		top = 65536;
	}
	if (top < 1) {
		top = 1;
	}
	TCCR1B = 0;
	TCCR1A = 0;
	TCNT1 = 0;
	OCR1A = top - 1;
	TIFR1 = _BV(OCF1A);
	TCCR1B = _BV(WGM12) | (cs + 1);
}

#ifdef KEY_ROW
#ifndef KEY_START_PCT
#define KEY_START_PCT 25
#endif
/* mainboard row -> PORTA bit, column -> PIN register / bit */
#define ROW_BIT(r) ((r) < 4 ? (r) : (r) - 2)
#define KEY_ROW_MASK _BV(ROW_BIT(KEY_ROW))
#if KEY_COL < 7
#define KEY_PIN PINB
#define KEY_COL_MASK _BV(KEY_COL)
#elif KEY_COL == 7
#define KEY_PIN PINE
#define KEY_COL_MASK _BV(PE4)
#else
#define KEY_PIN PINJ
#define KEY_COL_MASK _BV(KEY_COL - 8)
#endif

/* wait for the next sample instant, meanwhile play the key */
static inline void waitTickKey()
{
	while (!(TIFR1 & _BV(OCF1A))) {
		DDRA = (KEY_PIN & KEY_COL_MASK) ? 0 : KEY_ROW_MASK;
	}
	TIFR1 = _BV(OCF1A);
	DDRA = (KEY_PIN & KEY_COL_MASK) ? 0 : KEY_ROW_MASK;
}
#endif

static inline void waitTick()
{
	while (!(TIFR1 & _BV(OCF1A))) {
	}
	TIFR1 = _BV(OCF1A);
}

static void sendGroups(const uint8_t *p)
{
	for (uint8_t g = 0; g < 4; g++) {
		if (!(disabledGroups & (1 << g))) {
			Serial.write(g < BYTES_PER_SAMPLE ? p[g] : 0);
		}
	}
}

/* the host waits for exactly readCount samples: pad beyond the buffer */
static void sendSamples(uint16_t newest, uint16_t count)
{
	/* SUMP sends the newest sample first */
	uint16_t i = newest;
	for (uint16_t n = 0; n < count; n++) {
		sendGroups(&buf[i * BYTES_PER_SAMPLE]);
		i = (i == 0) ? count - 1 : i - 1;
	}
	static const uint8_t zero[BYTES_PER_SAMPLE] = { 0 };
	for (uint16_t n = count; n < readCount; n++) {
		sendGroups(zero);
	}
}

static void run()
{
	uint16_t count = readCount > MAX_SAMPLES ? MAX_SAMPLES : readCount;
	/* samples after the trigger; without a trigger, all of them */
	uint16_t after = (!trigMask || delayCount > count) ? count : delayCount;
	uint16_t idx = 0;

	uint8_t sreg = SREG;
	cli();
#ifdef KEY_ROW
	PORTA = 0;			/* open drain: DDRA bit 1 = row pulled low */
	DDRA = 0;
	startTimer();
	uint16_t keyStart = (uint32_t) count * KEY_START_PCT / 100;
	for (uint16_t n = 0; n < count; n++) {
		if (n < keyStart) {
			waitTick();
		} else {
			waitTickKey();
		}
		sample(&buf[idx * BYTES_PER_SAMPLE]);
		idx = (idx + 1 == count) ? 0 : idx + 1;
	}
	DDRA = 0;
	TCCR1B = 0;
	SREG = sreg;
	sendSamples(count - 1, count);
	return;
#endif
	startTimer();
	if (trigMask) {
		/* pre-trigger: fill the ring buffer until the trigger matches */
		for (;;) {
			waitTick();
			uint8_t *p = &buf[idx * BYTES_PER_SAMPLE];
			sample(p);
			idx = (idx + 1 == count) ? 0 : idx + 1;
			if ((value(p) & trigMask) == (trigValue & trigMask)) {
				break;
			}
			if (serialPending()) {	/* aborted (reset from the host) */
				TCCR1B = 0;
				SREG = sreg;
				return;
			}
		}
		after = after ? after - 1 : 0;
	}
	for (uint16_t n = 0; n < after; n++) {
		waitTick();
		sample(&buf[idx * BYTES_PER_SAMPLE]);
		idx = (idx + 1 == count) ? 0 : idx + 1;
	}
	TCCR1B = 0;
	SREG = sreg;

	uint16_t newest = (idx == 0) ? count - 1 : idx - 1;
	sendSamples(newest, count);
}

static void putU32(uint32_t v)
{
	Serial.write((uint8_t) (v >> 24));
	Serial.write((uint8_t) (v >> 16));
	Serial.write((uint8_t) (v >> 8));
	Serial.write((uint8_t) v);
}

static void metadata()
{
	Serial.write(0x01);
	Serial.print(F("TypewriterBridge LA"));
	Serial.write((uint8_t) 0);
	Serial.write(0x02);
	Serial.print(F("1"));
	Serial.write((uint8_t) 0);
	Serial.write(0x21);
	putU32((uint32_t) MAX_SAMPLES * BYTES_PER_SAMPLE);
	Serial.write(0x23);
	putU32(MAX_RATE_HZ);
	Serial.write(0x40);
	Serial.write(24);			/* channels (3 groups of 8) */
	Serial.write(0x41);
	Serial.write(2);			/* protocol version */
	Serial.write((uint8_t) 0);
}

static uint8_t readByte()
{
	while (!Serial.available()) {
	}
	return Serial.read();
}

void setup()
{
	/* rows: inputs, no pull-up (the typewriter pulls them up itself) */
	DDRA = 0;
	PORTA = 0;
	/* columns */
	DDRB &= ~0x7F;
	DDRE &= ~_BV(PE4);
	DDRJ &= ~0x03;
#if COLUMN_PULLUPS
	PORTB |= 0x7F;
	PORTE |= _BV(PE4);
	PORTJ |= 0x03;
#else
	PORTB &= ~0x7F;
	PORTE &= ~_BV(PE4);
	PORTJ &= ~0x03;
#endif
	DDRD &= ~_BV(PD7);
	PORTD &= ~_BV(PD7);
	Serial.begin(115200);
}

void loop()
{
	uint8_t cmd = readByte();
	uint8_t a[4] = { 0, 0, 0, 0 };
	if (cmd & 0x80) {
		for (uint8_t i = 0; i < 4; i++) {
			a[i] = readByte();
		}
	}
	uint32_t v = a[0] | ((uint32_t) a[1] << 8) | ((uint32_t) a[2] << 16)
		| ((uint32_t) a[3] << 24);
	switch (cmd) {
	case 0x00:					/* reset */
		break;
	case 0x01:					/* run */
		run();
		break;
	case 0x02:					/* ID */
		Serial.print(F("1ALS"));
		break;
	case 0x04:
		metadata();
		break;
	case 0x80:					/* divider */
		divider = v & 0xFFFFFF;
		break;
	case 0x81:					/* read / delay count */
		readCount = ((v & 0xFFFF) + 1) * 4;
		delayCount = (((v >> 16) & 0xFFFF) + 1) * 4;
		break;
	case 0x82:					/* flags */
		disabledGroups = (v >> 2) & 0x0F;
		break;
	case 0xC0:					/* trigger stage 0 mask */
		trigMask = v;
		break;
	case 0xC1:					/* trigger stage 0 values */
		trigValue = v;
		break;
	default:					/* other stages, config: ignored */
		break;
	}
}
