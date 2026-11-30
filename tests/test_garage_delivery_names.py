import json
import pathlib
import sys
import unittest
from collections import Counter

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'engine'))
import vehicle_editor as v


class GarageDeliveryNamesTest(unittest.TestCase):
    def test_find_hole_across_inventories_and_signed_hashes(self):
        def inventory(prefix, word):
            cols = v.VEHICLE_COLUMNS
            return {v.K_VEHICLES_LIST: {
                cols[2]: {'$data': [-1]}, cols[9]: {'$data': [prefix]}, cols[10]: {'$data': [word]}}}
        words = v.FLYING_WORDS
        inventories = [inventory(v.FLYING, words[0]), inventory(v.FLYING, v._s32(words[2])),
                       inventory(0, words[1])]
        payload = {v.fl.CODE: {v.fl.key(v.money.SEC_INV): {v.K_INVS: inventories}}}
        items, names = v.phone_list(json.dumps(payload))
        self.assertEqual(items, {0xffffffff})
        self.assertEqual(v.reserve_phone_name(names), (v.FLYING, words[1]))
        self.assertEqual(v.reserve_phone_name(names), (v.FLYING, words[3]))

    def test_exhaustion_never_wraps_to_an_existing_name(self):
        names = Counter()
        self.assertEqual([v.reserve_phone_name(names)[1] for _ in v.FLYING_WORDS], list(v.FLYING_WORDS))
        with self.assertRaisesRegex(v.fl.FeatureError, 'vehicle_names_full'):
            v.reserve_phone_name(names)
