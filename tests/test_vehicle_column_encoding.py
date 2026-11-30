import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'engine'))
import vehicle_editor as vehicles


class VehicleColumnEncodingTest(unittest.TestCase):
    def test_mixed_inventory_does_not_sign_item_ids_from_save_keys(self):
        item, key = (vehicles.VEHICLE_COLUMNS[i] for i in (2, 11))
        table = {
            item: {'$content': 'int_array', '$data': [1999577976, 4287870210]},
            key: {'$content': 'int_array', '$data': [618326106, -1708208781]},
        }
        signed = vehicles._signed_vehicle_columns(table)
        self.assertEqual(vehicles._fmt_int(4231045800, item in signed), b'4231045800')
        self.assertEqual(vehicles._fmt_int(4231045800, key in signed), b'-63921496')
