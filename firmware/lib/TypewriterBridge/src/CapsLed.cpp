#include "CapsLed.h"

#define PIN_FROM_MAINBOARD 38
#define PIN_TO_KEYBOARD 39
#define CAPS_DEBOUNCE_MS 20		/* report only levels stable this long */

namespace {

CapsLed::CapsHandler onCaps;
CapsLed::Mode currentMode = CapsLed::AUTO;
bool overridden;
bool overrideOn;

bool reported;					/* caps lock state last reported */
bool candidate;
unsigned long candidateSince;

inline uint8_t level(bool on)
{
	return on ? CAPS_LED_ON_LEVEL : !CAPS_LED_ON_LEVEL;
}

}

namespace CapsLed {

void begin(CapsHandler handler)
{
	onCaps = handler;
	pinMode(PIN_FROM_MAINBOARD, INPUT);
	pinMode(PIN_TO_KEYBOARD, OUTPUT);
	digitalWrite(PIN_TO_KEYBOARD, level(false));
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
	digitalWrite(PIN_TO_KEYBOARD, out);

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
