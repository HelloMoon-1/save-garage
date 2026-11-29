import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'engine'))
import money


class CheckingCapacityTests(unittest.TestCase):
    def test_unlocked_boxes_determine_the_limit_even_when_empty(self):
        limits = [15000, 100000, 500000, 2000000]
        boxes = []
        for (box, slot, capacity), expected in zip(money.CHECKING_BOXES, limits):
            boxes.append({'box': box, 'cap': capacity, 'qty': 0, 'first': 0, 'rows': [], 'foreign': False})
            with self.subTest(expected=expected):
                self.assertEqual(money._own_limit(boxes), expected)
                self.assertEqual(money._box_limit(boxes), expected)
        self.assertEqual(len(boxes), 4)

    def test_foreign_savings_boxes_do_not_raise_the_native_limit(self):
        box, _, cap = money.CHECKING_BOXES[0]
        boxes = [{'box': box, 'cap': cap, 'qty': 25, 'first': 25, 'foreign': False},
                 {'box': money.BIG_BOXES[0][0], 'cap': None, 'qty': 400000,
                  'first': 400000, 'foreign': True}]
        self.assertEqual(money._own_limit(boxes), 15000)
