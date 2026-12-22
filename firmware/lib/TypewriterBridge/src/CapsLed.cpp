#include "CapsLed.h"


#define PIN_FROM_MAINBOARD 3	/* D3, PE5 */
#define PIN_LED 45				/* keyboard connector: LED pin */
#define PIN_LED_GND 44			/* keyboard connector: GND pin, held low */
#define CAPS_DEBOUNCE_MS 20		/* report only levels stable this long */

namespace {

CapsLed::CapsHandler onCaps;
CapsLed::Mode currentMode = CapsLed::AUTO;
bool overridden;
bool overrideOn;

bool reported;					/* caps lock state last reported */
bool candidate;
unsigned long candidateSince;

int8_t lastOut = -1;

inline uint8_t level(bool on)
{
	return on ? CAPS_LED_ON_LEVEL : !CAPS_LED_ON_LEVEL;
}

void writeLed(uint8_t out)
{
	if (out == lastOut) {
		return;
	}
	lastOut = out;
	if (out) {
		/*
		 * No series resistor on this wire: "high" is only the internal
		 * pull-up, which limits the current (the LED is dim).
		 */
		pinMode(PIN_LED, INPUT_PULLUP);
	} else {
		digitalWrite(PIN_LED, LOW);	/* pull-up off before driving */
		pinMode(PIN_LED, OUTPUT);
	}
}

}

namespace CapsLed {

void begin(CapsHandler handler)
{
	onCaps = handler;
	pinMode(PIN_FROM_MAINBOARD, INPUT);
	digitalWrite(PIN_LED_GND, LOW);
	pinMode(PIN_LED_GND, OUTPUT);
	writeLed(level(false));
	reported = candidate = (digitalRead(PIN_FROM_MAINBOARD) == CAPS_LED_ON_LEVEL);
}

void poll()
{
	uint8_t in = digitalRead(PIN_FROM_MAINBOARD);

	uint8_t out;
	if (overridden) {
		out = level(overrideOn);
	} else if (currentMode == AUTO) {
		out = in;				/* plain copy, independent of polarity */
	} else {
		out = level(currentMode == ON);
	}
	writeLed(out);

	bool caps = (in == CAPS_LED_ON_LEVEL);
	if (caps != candidate) {
		candidate = caps;
		candidateSince = millis();
	} else if (caps != reported && millis() - candidateSince >= CAPS_DEBOUNCE_MS) {
		reported = caps;
		if (onCaps) {
			onCaps(caps);
		}
	}
}

void setMode(Mode mode)
{
	currentMode = mode;
}

Mode mode()
{
	return currentMode;
}

void override(bool on)
{
	overridden = true;
	overrideOn = on;
}

void release()
{
	overridden = false;
}

bool capsLock()
{
	return reported;
}

}
