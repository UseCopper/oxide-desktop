"""The wire format: frames, bounds, and the messages the compositor sends."""

import unittest

from oxide_panel_qt import protocol


class Framing(unittest.TestCase):
    def test_text_round_trip(self):
        payload = b"list\t1\t7\t1\t0\tfoot\tA title"
        frame = protocol.encode_text(payload.decode())
        self.assertTrue(frame.startswith(f"{len(payload)}\n".encode()))
        reader = protocol.FrameReader()
        reader.feed(frame)
        self.assertEqual(
            reader.next_frame(), b"list\t1\t7\t1\t0\tfoot\tA title"
        )
        self.assertIsNone(reader.next_frame())

    def test_a_partial_frame_waits_for_the_rest(self):
        frame = protocol.encode_text("switch_end")
        reader = protocol.FrameReader()
        reader.feed(frame[:4])
        self.assertIsNone(reader.next_frame())
        reader.feed(frame[4:])
        self.assertEqual(reader.next_frame(), b"switch_end")

    def test_two_frames_in_one_read(self):
        reader = protocol.FrameReader()
        reader.feed(protocol.encode_text("menu") + protocol.encode_text("switch_end"))
        self.assertEqual(reader.next_frame(), b"menu")
        self.assertEqual(reader.next_frame(), b"switch_end")

    def test_a_length_without_a_newline_is_fatal(self):
        reader = protocol.FrameReader()
        reader.feed(b"9" * 21)
        with self.assertRaises(protocol.FrameError):
            reader.next_frame()

    def test_a_lie_about_the_length_is_fatal(self):
        reader = protocol.FrameReader()
        reader.feed(b"999999999999999999999999999\n")
        with self.assertRaises(protocol.FrameError):
            reader.next_frame()

    def test_zero_length_frames_are_legal(self):
        reader = protocol.FrameReader()
        reader.feed(b"0\n1\nx")
        self.assertEqual(reader.next_frame(), b"")
        self.assertEqual(reader.next_frame(), b"x")


class Images(unittest.TestCase):
    def test_an_image_round_trips_with_its_pixels(self):
        pixels = bytes(range(16))
        frame = protocol.encode_image(3, 2, 2, pixels)
        image = protocol.parse_image(frame[frame.index(b"\n") + 1 :])
        self.assertEqual(image.id, 3)
        self.assertEqual((image.width, image.height), (2, 2))
        self.assertEqual(image.pixels, pixels)

    def test_dimensions_outside_the_limit_are_refused(self):
        self.assertIsNone(protocol.image_len(513, 10))
        self.assertIsNone(protocol.image_len(0, 10))
        self.assertIsNone(protocol.image_len(-1, 10))
        self.assertIsNone(protocol.encode_image(1, 2, 2, b"short"))

    def test_a_full_frame_reaches_the_parser(self):
        pixels = bytes(4 * 4 * 4)
        frame = protocol.encode_image(1, 4, 4, pixels)
        reader = protocol.FrameReader()
        reader.feed(frame)
        parsed = protocol.parse_frame(reader.next_frame())
        self.assertEqual(parsed.kind, "image")
        self.assertEqual(parsed.image.pixels, pixels)


class Messages(unittest.TestCase):
    def test_a_window_list_with_the_wrong_field_count_is_rejected(self):
        self.assertIsNone(
            protocol.parse_frame(b"list\t2\t1\t1\t0\tfoot\tOne")
        )

    def test_a_window_list_is_read_in_order(self):
        message = b"list\t2\t1\t1\t0\tfoot\tOne\t2\t0\t1\tcalc\tTwo"
        event = protocol.parse_frame(message)
        self.assertEqual(event.kind, "snapshot")
        self.assertEqual([w.id for w in event.windows], [1, 2])
        self.assertTrue(event.windows[0].focused)
        self.assertTrue(event.windows[1].minimized)
        self.assertEqual(event.windows[1].title, "Two")

    def test_a_switch_carries_its_cards(self):
        message = b"switch\t0\t0\t1920\t1080\t7\t7\t800\t600\t8\t640\t480"
        event = protocol.parse_frame(message)
        self.assertEqual(event.kind, "switch")
        self.assertEqual(event.switch.selected, 7)
        self.assertEqual(
            [(card.id, card.width, card.height) for card in event.switch.cards],
            [(7, 800, 600), (8, 640, 480)],
        )

    def test_an_accent_outside_the_range_is_ignored(self):
        self.assertIsNone(protocol.parse_frame(b"accent\t1.5\t0\t0"))
        event = protocol.parse_frame(b"accent\t1\t0.5\t0.25")
        self.assertEqual(event.accent, (1.0, 0.5, 0.25))

    def test_unknown_messages_are_skipped_not_fatal(self):
        self.assertIsNone(protocol.parse_frame(b"future\tthing"))
        self.assertIsNone(protocol.parse_frame(b"\xff\xfe"))

    def test_closing_and_refusing_lists(self):
        event = protocol.parse_frame(b"closing\t3\t9")
        self.assertEqual((event.kind, event.ids), ("closing", (3, 9)))
        event = protocol.parse_frame(b"refusing\t4")
        self.assertEqual((event.kind, event.ids), ("refusing", (4,)))

    def test_tray_list(self):
        event = protocol.parse_frame(
            b"tray\t2\tone\t/apps/a.svg\tAlpha\ttwo\tbeta\tBravo"
        )
        self.assertEqual(event.kind, "tray")
        self.assertEqual(
            [(item.id, item.icon, item.title) for item in event.trays],
            [("one", "/apps/a.svg", "Alpha"), ("two", "beta", "Bravo")],
        )
        self.assertIsNone(protocol.parse_frame(b"tray\t1\tone"))

    def test_leaving_and_staying(self):
        self.assertEqual(protocol.parse_frame(b"leaving").kind, "leaving")
        self.assertEqual(protocol.parse_frame(b"staying").kind, "staying")
        self.assertIsNone(protocol.parse_frame(b"leaving\t1"))


class Writer(unittest.TestCase):
    def test_a_partial_write_keeps_the_frame_order(self):
        writer = protocol.FrameWriter()
        writer.push_text("one")
        writer.push_text("two")
        first = writer.next_chunk()
        self.assertEqual(first, protocol.encode_text("one"))
        writer.advance(2)
        self.assertEqual(writer.next_chunk(), first[2:])
        writer.advance(len(first) - 2)
        self.assertEqual(writer.next_chunk(), protocol.encode_text("two"))
        writer.advance(len(protocol.encode_text("two")))
        self.assertIsNone(writer.next_chunk())


if __name__ == "__main__":
    unittest.main()
