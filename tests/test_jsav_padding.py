import pathlib
import struct
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'engine'))
import money


class JsavPaddingTest(unittest.TestCase):
    def test_every_final_json_offset_keeps_a_terminator(self):
        start = 48
        for spaces in range(16):
            with self.subTest(spaces=spaces):
                head = bytearray(start)
                struct.pack_into('<4sIII', head, 0, b'JSAV', 3, 1, 0)
                text = b'{}' + b' ' * spaces
                tail = b']\r\n}'
                end = start + len(text) + len(tail)
                for minimum in (0, 96):
                    out = money._rebuild(head, [[1, 1, 0, start, 0]], [text], [], tail, minimum)
                    self.assertEqual(len(out), max(minimum, end + 16 - end % 16))
                    self.assertEqual(out[start:end], text + tail)
                    self.assertEqual(out[end:], bytes(len(out) - end))
                    self.assertEqual(money._load(out)[4], tail)
