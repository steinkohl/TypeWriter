import socket
import threading
import unittest

from typewriter import keymap
from typewriter.daemon import Config, JobServer, Typewriter
from typewriter.link import Link, LinkError, morse_text
from typewriter.sim import FakeMega
from typewriter.text import decode, prepare
from typewriter import keywalk, wiringtest as wt


class KeymapTest(unittest.TestCase):
    def test_layers(self):
        self.assertEqual(keymap.taps_for_char("e"), [keymap.Tap(((0, 3),))])
        self.assertEqual(keymap.taps_for_char("E"), [keymap.Tap(((8, 7), (0, 3)))])
        self.assertEqual(keymap.taps_for_char("Ä"), [keymap.Tap(((8, 7), (8, 5)))])
        self.assertEqual(keymap.taps_for_char("µ"), [keymap.Tap(((7, 9), (3, 1)))])
        self.assertIsNone(keymap.taps_for_char("€"))

    def test_no_key_on_non_matrix_rows(self):
        for table in (keymap.BASE, keymap.SHIFTED, keymap.CODED, keymap.FUNCTIONS):
            for row, col in table.values():
                self.assertNotIn(row, (4, 5))
                self.assertIn(col, range(10))

    def test_no_duplicate_keys_per_layer(self):
        for table in (keymap.BASE, keymap.SHIFTED):
            self.assertEqual(len(set(table.values())), len(table))

    def test_accents(self):
        acute, grave = keymap.Tap(((8, 0),)), keymap.Tap(((8, 7), (8, 0)))
        self.assertEqual(keymap.taps_for_char("é"), [acute, keymap.Tap(((0, 3),))])
        self.assertEqual(keymap.taps_for_char("À"), [grave, keymap.Tap(((8, 7), (3, 4)))])
        self.assertEqual(len(keymap.taps_for_char("ô")), 5)

    def test_fallbacks(self):
        fake = FakeMega()
        link = Link(fake)
        for tap in keymap.taps_for_text("„Hi“ – ça 5€ ☃"):
            link.tap(tap.keys, 0)
        self.assertEqual(fake.text, '"Hi" - ca 5EUR ?')
        link.close()


class TextTest(unittest.TestCase):
    def test_wrap_and_blank_lines(self):
        text = prepare("a\r\n\r\n" + "word " * 30 + "\n", width=20)
        lines = text.split("\n")
        self.assertEqual(lines[:2], ["a", ""])
        self.assertTrue(all(len(line) <= 20 for line in lines))
        self.assertTrue(text.endswith("word\n"))

    def test_control_characters(self):
        self.assertEqual(prepare("a\x07b\tc\x1b"), "ab      c\n")
        self.assertEqual(prepare("page1\x0c"), "page1\x0c")
        self.assertEqual(prepare("  \n\n"), "")

    def test_decode(self):
        self.assertEqual(decode("Grüße".encode("utf-8")), "Grüße")
        self.assertEqual(decode("Grüße".encode("latin-1")), "Grüße")


class LinkTest(unittest.TestCase):
    def test_commands_and_events(self):
        events = []
        fake = FakeMega()
        link = Link(fake, on_key=lambda down, key: events.append((down, key)))
        self.assertTrue(link.wait_hello(2))
        link.set_passthrough(False)
        self.assertFalse(fake.passthrough)
        link.tap([(8, 7), (0, 3)], 10)
        self.assertEqual(fake.commands[-1], "T 8703 10")
        self.assertEqual(link.query_status()["passthrough"], "0")
        fake.press((7, 9))
        link.command("?")  # make sure the reader got past the event
        self.assertEqual(events, [(True, (7, 9))])
        with self.assertRaises(LinkError):
            link.command("bogus")
        fake.scanning = False
        with self.assertRaises(LinkError):
            link.tap([(0, 0)], 0)
        link.close()


class LedTest(unittest.TestCase):
    def test_morse_text(self):
        self.assertEqual(morse_text("Grüße, Welt!"), "GRUESSE WELT")
        self.assertEqual(morse_text("  Ça va? 42 "), "CA VA 42")
        self.assertEqual(morse_text("€€"), "")
        self.assertEqual(len(morse_text("x" * 100)), 60)

    def test_commands_and_caps_event(self):
        fake = FakeMega()
        link = Link(fake)
        link.morse("sos", 80)
        link.morse("hi")
        link.morse("")
        link.set_led("on")
        self.assertEqual(fake.commands, ["M 80 SOS", "M HI", "M", "L 1"])
        self.assertEqual(fake.led, "1")
        fake.caps(True)
        link.command("?")
        self.assertTrue(link.caps_lock)
        link.close()


class WiringTestAnalysis(unittest.TestCase):
    def test_wiring_findings(self):
        problems = wt.analyze_wiring(["low 30", "short 22 23", "short 37 49"])
        self.assertIn("Keyboard R9 (D30)", problems[0])
        self.assertIn("Mainboard R0 (D22) and Mainboard R1 (D23)", problems[1])
        self.assertIn("key is held", problems[2])

    def scan(self, order, **counts):
        data = {"ms": "500", "multi": "0", "low_us": "200-200", "gap_us": "5", "order": order}
        data.update({f"c{c}": "40" for c in range(10)})
        data.update({k: str(v) for k, v in counts.items()})
        return data

    def test_scan_ok(self):
        problems, info = wt.analyze_scan(self.scan("9876543210" * 4))
        self.assertEqual(problems, [])
        self.assertIn("L9 L8 L7", info[1])

    def test_scan_problems(self):
        self.assertIn("switched off", wt.analyze_scan(self.scan("", **{f"c{c}": 0 for c in range(10)}))[0][0])
        problems, _ = wt.analyze_scan(self.scan("9876543201" * 4))
        self.assertIn("Mainboard L1 is wired to D53 (belongs on D52)", problems[0])
        problems, _ = wt.analyze_scan(self.scan("987654321" * 4, c0=0))
        self.assertIn("Mainboard L0 (D53) is never strobed", problems[0])
        # column 6 missing is fine, but swapped wires are still found
        problems, info = wt.analyze_scan(self.scan("987543210" * 4, c6=0))
        self.assertEqual(problems, [])
        self.assertIn("Column 6 has no keys", info[0])
        problems, _ = wt.analyze_scan(self.scan("987541230" * 4, c6=0))
        self.assertIn("Mainboard L3 is wired to D52 (belongs on D50)", problems[0])
        self.assertIn("Mainboard L1 is wired to D50 (belongs on D52)", problems[0])
        # the real result: L7 and L9 swapped, L6 not strobed
        problems, _ = wt.analyze_scan(self.scan("954321078" * 4, c6=0))
        self.assertIn("Mainboard L9 is wired to D13 (belongs on D14); "
                      "Mainboard L7 is wired to D14 (belongs on D13)", problems[0])
        # short overlaps are a slow line, long ones a short circuit
        problems, info = wt.analyze_scan(self.scan("9876543210" * 4, multi=227, overlap_us=6))
        self.assertEqual(problems, [])
        self.assertIn("rises slowly", " ".join(info))
        problems, _ = wt.analyze_scan(self.scan("9876543210" * 4, multi=50, overlap_us=200))
        self.assertIn("shorted", problems[0])

    def test_keys(self):
        self.assertEqual(wt.analyze_keys([("q", (1, 2), [(1, 2)])]), [])
        problems = wt.analyze_keys([("q", (1, 2), [(2, 2)]), ("1", (0, 0), [])])
        self.assertIn("row R1 should arrive on D36, but arrives on D35", problems[0])
        self.assertIn("nothing arrived", problems[1])
        self.assertIn("several keys", wt.analyze_keys([("e", (0, 3), [(0, 3), (0, 2)])])[0])
        # the real result of a keyboard plug turned around
        rotated = [("1", (0, 0), [(9, 9)]), ("2", (0, 1), [(8, 9)]), ("q", (1, 2), [(7, 8)]),
                   ("z", (2, 3), []), ("y", (7, 7), [(2, 2)]), ("Space", (3, 9), [(0, 6)]),
                   ("+", (8, 2), [(7, 1)]), ("Backspace", (9, 2), [(7, 0)])]
        problems = wt.analyze_keys(rotated)
        self.assertEqual(len(problems), 1)
        self.assertIn("rotated by 180", problems[0])

    def test_printout(self):
        self.assertEqual(wt.analyze_printout("1 2 q z a ö y m +"), [])
        problems = wt.analyze_printout("1 2 q z a ö y m ?")
        self.assertIn("odd strikes", problems[0])
        problems = wt.analyze_printout("1 2 1 z a ö y m +")
        self.assertIn("row R1", problems[0])
        self.assertIn("No spaces", wt.analyze_printout("12qzaöym+")[0])

    def test_keys_cover_matrix(self):
        rows = {key[0] for _, key in wt.KEYBOARD_KEYS}
        cols = {key[1] for _, key in wt.KEYBOARD_KEYS}
        self.assertEqual(rows, set(wt.KB_ROW_PINS))
        self.assertEqual(cols, set(range(10)) - {6})

    def test_link_reports(self):
        fake = FakeMega()
        fake.wiring_findings = ["short 22 23"]
        link = Link(fake)
        self.assertEqual(link.wiring_test(), ["short 22 23"])
        self.assertEqual(link.scan_diag(500)["c0"], "40")
        caps = []
        link._on_caps = caps.append
        fake.caps(True)
        link.command("?")
        self.assertEqual(caps, [True])
        link.close()


class KeyWalkTest(unittest.TestCase):
    PINS = (wt.KB_ROW_PINS, wt.KB_COL_PINS, wt.MB_ROW_PINS, wt.MB_COL_PINS, wt.analyze_keys)

    def test_layout_covers_matrix(self):
        positions = [k.key for k in keywalk.all_keys()] + keywalk.free_positions()
        self.assertEqual(len(set(positions)), 80)  # 8 rows x 10 columns
        self.assertTrue(set(keymap.BASE.values()) <= {k.key for k in keywalk.all_keys()})

    def test_grid_and_function_keys(self):
        grid = keywalk.print_grid()
        self.assertEqual("".join(k.printed for k in grid[0]), "1234567890ß´")
        self.assertEqual("".join(k.printed for k in grid[3]), "Eyxcvbnm,.-")
        functions = keywalk.function_keys()
        positions = [k.key for row in grid for k in row] + [k.key for k in functions]
        self.assertEqual(len(positions), len(set(positions)))  # each position once
        self.assertEqual(set(positions), {k.key for k in keywalk.all_keys()})
        ref = keywalk.grid_reference(grid, wt.MB_ROW_PINS, wt.MB_COL_PINS)
        self.assertIn("    q  w  e  r  t  z  u  i  o  p  ü  +", ref)

    def test_mainboard_swap(self):
        scan = {"ms": "500", "order": "789543210" * 4,
                **{f"c{c}": "40" for c in range(10) if c != 6}, "c6": "0"}
        self.assertEqual(wt.detected_swap(scan), (7, 9))
        self.assertIn("Y 79", " ".join(wt.analyze_scan(scan)[0]))
        self.assertIsNone(wt.detected_swap({**scan, "order": "987543210" * 4}))
        try:
            wt.use_mainboard_swap(wt.parse_swap("79"))
            self.assertEqual((wt.MB_COL_PINS[7], wt.MB_COL_PINS[9]), (14, 13))
        finally:
            wt.use_mainboard_swap(None)
        self.assertEqual(wt.MB_COL_PINS[7], 13)
        fake = FakeMega()
        link = Link(fake)
        link.set_column_swap((7, 9))
        self.assertEqual(link.query_status()["mbswap"], "79")
        link.set_column_swap(None)
        self.assertEqual(link.query_status()["mbswap"], "-")
        link.close()

    def test_rotated_keyboard_tables(self):
        try:
            wt.use_keyboard_wiring(True)
            self.assertEqual(wt.KB_ROW_PINS[0], 40)
            self.assertEqual(wt.pin("GND"), "Keyboard L5 (GND)")
            # with the firmware rotated, a rotated result means the plug was turned back
            res = [(l, k, [(9 - k[1], 9 - k[0])]) for l, k in wt.KEYBOARD_KEYS]
            self.assertIn("K 0", wt.analyze_keys(res)[0])
        finally:
            wt.use_keyboard_wiring(False)
        self.assertEqual(wt.KB_ROW_PINS[0], 37)
        fake = FakeMega()
        link = Link(fake)
        link.set_keyboard_rotated(True)
        self.assertEqual(link.query_status()["kb"], "1")
        link.close()

    def test_all_good(self):
        res = keywalk.WalkResult()
        for wk in keywalk.all_keys():
            res.keyboard.append((wk, [wk.key]))
            res.typewriter.append((wk, ""))
        problems, info = keywalk.analyze_walk(res, *self.PINS)
        self.assertEqual(problems, [])
        self.assertIn("61 of 61", info[0])

    def test_dead_mainboard_column(self):
        res = keywalk.WalkResult()
        for wk in keywalk.all_keys():
            res.keyboard.append((wk, [wk.key]))
            res.typewriter.append((wk, "beep" if wk.key[1] == 7 else ""))  # every key on L7 fails
        problems, _ = keywalk.analyze_walk(res, *self.PINS)
        self.assertIn("every key on mainboard L7 failed: check the mainboard L7 wire on D13",
                      problems)

    def test_right_shift_note_and_free_positions(self):
        res = keywalk.WalkResult()
        shift = [wk for wk in keywalk.all_keys() if wk.label == "SHIFT (right)"][0]
        res.keyboard.append((shift, [(8, 8)]))
        res.free.append(((9, 3), "beep"))
        problems, info = keywalk.analyze_walk(res, *self.PINS)
        self.assertIn("same pins as the left Shift", problems[0])
        self.assertIn("R9/L3", info[0])


class DaemonTest(unittest.TestCase):
    def setUp(self):
        self.fake = FakeMega()
        self.tw = Typewriter(
            Config(key_gap_ms=1, return_gap_ms=3, width=30, morse_on_done="ok"), self.fake
        )
        self.worker = threading.Thread(target=self.tw.run, daemon=True)
        self.worker.start()

    def tearDown(self):
        self.tw.stop()
        self.worker.join(5)

    def test_job_round_trip(self):
        self.tw.submit("Füße & Öl: 100%\nLine 2".encode("utf-8"))
        self.tw.wait_idle()
        self.assertEqual(self.fake.text, "\nFüße & Öl: 100%\nLine 2\n")
        self.assertTrue(self.fake.passthrough)
        self.assertIn("P 0", self.fake.commands)
        self.assertEqual(self.fake.gaps[0], 3)   # return
        self.assertEqual(self.fake.gaps[1], 1)   # ordinary key
        self.assertEqual(self.fake.morsed, ["120 HI", "120 OK"])  # connect, done

    def test_job_over_tcp(self):
        server = JobServer(("127.0.0.1", 0), self.tw)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with socket.create_connection(server.server_address) as sock:
                sock.sendall(b"Hello world\n")
            for _ in range(200):
                if self.fake.text.endswith("world\n"):
                    break
                threading.Event().wait(0.02)
            self.assertEqual(self.fake.text, "\nHello world\n")
        finally:
            server.shutdown()
            server.server_close()

    def test_cancel_with_code_key(self):
        self.tw.config.key_gap_ms = 0
        original = self.fake._tap

        def tap_and_cancel(arg):
            original(arg)
            if len(self.fake.typed) == 5:
                self.fake.press(keymap.CODE)
                threading.Event().wait(0.2)

        self.fake._tap = tap_and_cancel
        self.tw.submit(b"x" * 25)
        self.tw.wait_idle()
        self.assertLess(len(self.fake.typed), 25)
        self.assertTrue(self.fake.passthrough)
        self.assertEqual(self.fake.morsed[-1], "120 SOS")

    def test_typewriter_off(self):
        self.fake.scanning = False
        self.tw.submit(b"abc")
        self.tw.wait_idle()
        self.assertEqual(self.fake.text, "")
        # the link itself is fine: no reconnect (which would reset the Mega)
        self.assertIsNotNone(self.tw._link)


if __name__ == "__main__":
    unittest.main()
