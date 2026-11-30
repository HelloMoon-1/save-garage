import json
import pathlib
import struct
import sys
import unittest
import zlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'engine'))
import vehicle_editor as garage


class GarageTest(unittest.TestCase):
    def test_plate_roundtrip_and_stale_crc(self):
        mh = garage.vehicledata.MODEL_BY_ID['lazer']
        spec, _, _, _, _, _, parts = garage.vehicledata.STOCK_BUILDS[mh]
        raw = garage.vb.build_stock_record(spec, mh, parts, 'GARAGE', 2)
        rows = [{garage.ID: 123, garage.VERSION: 1, garage.CRC: zlib.crc32(raw),
                 garage.BYTES: {'$content': 'char_array', '$data': list(raw)}}]
        obj = rows
        for key in reversed(garage.PATH):
            obj = {key: obj}
        text = json.dumps(obj, separators=(',', ':')).encode()
        data = b'JSAV' + struct.pack('<8I', 3, 1, 0, garage.SEC, 1, 0, 36, len(text)) + text
        original = garage.read_text(text)['records'][0]
        change = {k: original[k] for k in ('id', 'row', 'crc')}
        change.update(value='GARAGE', newValue='PLATE1')
        updated, _ = garage.apply(data, {'edits': [change]})
        record = garage.read_text(garage.fl.Save(updated).text(garage.SEC))['records'][0]
        self.assertEqual(record['plate'], 'PLATE1')
        self.assertTrue(record['crcValid'])
        with self.assertRaises(garage.fl.FeatureError):
            garage.apply(updated, {'edits': [change]})

    def test_special_models_reserve_distinct_passenger_car_items(self):
        models = garage.vehicledata
        for model in ('lazer', 'rhino', 'shamal'):
            self.assertTrue(garage.uses_car_registration(models.MODEL_BY_ID[model]))
        sedans = {build[2] for mh, build in models.STOCK_BUILDS.items()
                  if models.MODELS[mh][2] == 'Sedan' and build[4]}
        occupied = set()
        for _ in range(len(sedans)):
            before = occupied.copy()
            item = garage.car_registration(occupied)
            self.assertIn(item, sedans - before)
        with self.assertRaises(garage.fl.FeatureError):
            garage.car_registration(occupied)
