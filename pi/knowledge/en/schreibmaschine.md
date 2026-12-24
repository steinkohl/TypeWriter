# The talking typewriter
Keywords: Schreibmaschine, Panasonic, KX-R191, you, yourself, du, hardware, software, built, gebaut, language model, Sprachmodell, LLM

The typewriter is an electronic daisy wheel typewriter, a Panasonic KX-R191. It can be used normally, serve as a printer and argue with visitors on paper.

## Hardware
Between the keyboard and the main board sits an Arduino Mega 2560. It reads the real keyboard and pretends to the main board that somebody is pressing keys. The main board scans the key matrix about every 20 milliseconds, each column for only about 150 microseconds. Nothing was changed in the mechanics. A Raspberry Pi 5 with 8 GB of memory is connected to the Arduino by USB.

## Language model
A small language model runs locally on the Raspberry Pi with Ollama. There is no cloud and no internet, nothing leaves the machine. What it knows about the projects is in simple text files; for each question the matching paragraphs are looked up.

## Troubleshooting
During construction the machine printed wrong characters for a long time. The electronics were not to blame, but a loose contact in the ribbon cable of the stepper motor for the daisy wheel: the motor lost steps. This was found after much measuring with a logic analyzer, which was also made from the Arduino Mega.

## How to use it
Type a line and press Return, then the machine answers. Code and F together open the question desk in English. Code and A together start a conversation in German with the grumpy character, Code and S one in English. Code and Q end everything, then it is an ordinary typewriter again. Code alone interrupts the current answer. When the sheet is full, put in a new one by hand and press Code and N.
