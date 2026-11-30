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
        model = 0xB39B0AE6
        suffixes = v.PHONE_SUFFIXES
        inventories = [inventory(v._s32(model), 0), inventory(v._s32(model), suffixes[2]),
                       inventory(0, suffixes[1])]
        payload = {v.fl.CODE: {v.fl.key(v.money.SEC_INV): {v.K_INVS: inventories}}}
        items, names = v.phone_list(json.dumps(payload))
        self.assertEqual(items, {0xffffffff})
        self.assertEqual(v.reserve_phone_name(names, model), (model, suffixes[1]))
        self.assertEqual(v.reserve_phone_name(names, model), (model, suffixes[3]))

    def test_numbers_are_per_model(self):
        names = Counter()
        model = 0x8316534F
        label = 0xD88841AB
        self.assertEqual([v.reserve_phone_name(names, model) for _ in v.PHONE_SUFFIXES],
                         [(label, suffix) for suffix in v.PHONE_SUFFIXES])
        with self.assertRaisesRegex(v.fl.FeatureError, 'vehicle_names_full'):
            v.reserve_phone_name(names, model)
        self.assertEqual(v.reserve_phone_name(names, 0xB39B0AE6), (0xB39B0AE6, 0))

    def test_bike_registrations_are_distinct_and_skip_owned_ids(self):
        bikes = {b[2] for h, b in v.vehicledata.STOCK_BUILDS.items()
                 if v.vehicledata.MODELS[h][2] == 'Motorcycle' and b[4]}
        occupied = set()
        self.assertEqual(v.bike_registration(occupied), v.vehicledata.STOCK_BUILDS[v.vehicledata.MODEL_BY_ID['carbonrs']][2])
        for _ in range(len(bikes) - 1):
            previous = occupied.copy()
            self.assertIn(v.bike_registration(occupied), bikes - previous)
        with self.assertRaisesRegex(v.fl.FeatureError, 'vehicle_bike_ids_full'):
            v.bike_registration(occupied)
