# Save Garage - Copyright (C) 2026 NotHGM & contributors - GNU GPL v3 with the additional terms in NOTICE; see LICENSE.
# Adapted from ViceHex (GPL-3.0, https://github.com/spk-c/ViceHex) and Neon Tide (GPL-3.0, https://github.com/NeonTideVI/neon-tide).
"""Vehicle record inspection, CRC32-verified edits (license plates, lights, condition, fuel) and adding stock vehicles.

Vehicles live in CodeSaveBlock section 0x7e56d644 (Vehicles): each record has id, version (1), crc (standard unsigned
zlib.crc32 over the raw char_array bytes), and bytes. Inventory list 2 ($0x6ebbccb1) links owned vehicles by SaveKey.
"""
import json
import re
import struct
import zlib
from collections import Counter
from copy import deepcopy

import featurelib as fl
import jsonedit as je
import money
import vehicle_blocks as vb
import vehicledata

FEATURE = 'vehicles'
SEC = 0x7e56d644
PATH = (fl.CODE, fl.key(SEC), fl.key('vehicles'))
ID, VERSION, CRC, BYTES = (fl.key(k) for k in ('id', 'version', 'crc', 'bytes'))
MARKER = struct.pack('<III', 7, 8, 0)
PLATE = re.compile(rb'[A-Z0-9 ]{8}')
OLD_PLATE = re.compile(rb'[A-Z0-9 ]{7}[A-Z0-9 \x00]')
MAX_RECORD = 1024 * 1024
VEHICLE_LIMIT = 40

# Inventory list 2 ($0x6ebbccb1) 19-column layout for adding street/deliverable stock vehicles (Neon Tide / SaveRift)
K_INVS = '$0x789bdd41'
K_VEHICLES_LIST = money.K_SUBLISTS[0]                       # '$0x6ebbccb1'
SLOT_VEHICLE_0 = money.joaat('slotid_vehicle_0')
H_VEHICLE_POOL = 0xd74179c5
VEHICLE_COLUMNS = (
    '$0xb4bfeab1',  # Guids
    '$0xc5730137',  # ParentGuidIndices
    '$0xbe8e255c',  # ItemIds
    '$0x12ae4287',  # SlotIds
    '$0xe3fead7a',  # Quantities
    '$0x63b44f39',  # EquippedFlags (true = out of garage / street list)
    '$0x3ac987de',  # ModShops
    '$0xc63eb2eb',  # ParkingSpots
    '$0x851442d9',  # SerialNumbers (config hash)
    '$0xb3d46c50',  # Nickname1
    '$0xa5a2cfed',  # Nickname2
    '$0xd65b1f97',  # SaveKeys
    '$0x28ce0fff',  # VehicleBitSets (48)
    '$0xfb1eff6a',  # Owners
    '$0xb4ca9f4d',  # Properties
    '$0xa0481ea1',  # RepairCosts
    '$0xcba9e511',  # OriginalPresets
    '$0x953769aa',  # bool (true)
    '$0x6a775761',  # LastRadioStations
)
BOOL_COLS = {'$0x63b44f39', '$0x953769aa'}
U32 = 0xffffffff


def _s32(v):
    v &= U32
    return v - (1 << 32) if v & 0x80000000 else v


def _unique(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError('duplicate key')
        out[key] = value
    return out


def _records(text):
    obj = json.loads(text, object_pairs_hook=_unique)
    rows = obj
    for key in PATH:
        rows = rows[key]
    if not isinstance(rows, list) or len(rows) > 4096:
        raise ValueError('vehicle layout')
    return obj, rows


def _uint(v):
    return type(v) is int and -(1 << 31) <= v <= U32


def _u32(v):
    return v & U32


def _payload(row):
    if (not isinstance(row, dict) or set(row) != {ID, VERSION, CRC, BYTES}
            or not all(_uint(row[k]) for k in (ID, VERSION, CRC))
            or row[VERSION] != 1):
        return None
    data = row[BYTES]
    if (not isinstance(data, dict) or set(data) != {'$content', '$data'}
            or data['$content'] != 'char_array' or not isinstance(data['$data'], list)
            or not 44 <= len(data['$data']) <= MAX_RECORD
            or any(type(v) is not int or not 0 <= v <= 255 for v in data['$data'])):
        return None
    return bytes(data['$data'])


def _header(data):
    return len(data) >= 70 and struct.unpack_from('<IIII', data) == (len(data), 0, 10, 1)


def _plate(data):
    if not _header(data):
        return None
    hits = [m.end() for m in re.finditer(re.escape(MARKER), data)]
    if len(hits) != 1:
        return None
    pos = hits[0]
    value = data[pos:pos + 8]
    if not OLD_PLATE.fullmatch(value) or not any(65 <= c <= 90 for c in value):
        return None
    return pos, value


def _find_vehicle_pool(inv_text):
    """Locate the inventory holding the street vehicle list (19-column $0x6ebbccb1) and a valid pool parent index.
    Returns dict or None if the save has no supported vehicle pool."""
    invs = json.loads(inv_text)[fl.CODE][fl.key(money.SEC_INV)][K_INVS]
    for nth, inv in enumerate(invs):
        sub = inv.get(K_VEHICLES_LIST)
        if not isinstance(sub, dict) or tuple(sub) != VEHICLE_COLUMNS:
            continue
        cols = {}
        ok = True
        for k, v in sub.items():
            if k in BOOL_COLS:
                if not isinstance(v, list):
                    ok = False; break
                cols[k] = v
            elif isinstance(v, dict) and isinstance(v.get('$data', []), list):
                cols[k] = v.get('$data', [])
            else:
                ok = False; break
        if not ok:
            continue
        nrows = len(cols[VEHICLE_COLUMNS[0]])
        if any(len(c) != nrows for c in cols.values()):
            continue
        v = money._inventory(inv_text, nth)
        # Prefer the parent index used by an existing street vehicle (EquippedFlags == True), else H_VEHICLE_POOL row
        parent_idx = None
        for r in range(nrows):
            if cols['$0x63b44f39'][r] is True:
                parent_idx = cols['$0xc5730137'][r]
                break
        if parent_idx is None:
            pool_rows = [r for r, it in enumerate(v['item']) if (it & U32) == H_VEHICLE_POOL]
            if len(pool_rows) == 1 and v['guid'][pool_rows[0]] in v['parents']:
                parent_idx = v['parents'].index(v['guid'][pool_rows[0]])
        if parent_idx is None:
            continue
        radios = [x for x in cols['$0x6a775761'] if isinstance(x, int)]
        radio = radios[0] if radios else 0
        existing_items = {_u32(x) for x in cols['$0xbe8e255c'] if isinstance(x, int)}
        existing_keys = {_u32(x) for x in cols['$0xd65b1f97'] if isinstance(x, int) and x != 0}
        return {
            'nth': nth, 'rows': nrows, 'parent_idx': parent_idx, 'radio': radio,
            'items_n': v['items_n'], 'existing_items': existing_items, 'existing_keys': existing_keys,
            'free_slots': max(0, VEHICLE_LIMIT - nrows),
            'items_free': max(0, money.ITEM_LIMIT - money.ITEM_RESERVE - v['items_n']),
        }
    return None


def read_text(text):
    _, rows = _records(text)
    counts = Counter(_u32(r[ID]) for r in rows if isinstance(r, dict) and ID in r and _uint(r[ID]))
    out = []
    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            continue
        data = _payload(row)
        ident = _u32(row[ID]) if ID in row and _uint(row[ID]) else None
        crc = _u32(row[CRC]) if CRC in row and _uint(row[CRC]) else None
        entry = {'row': i, 'id': f'{ident:08x}' if ident is not None else None,
                 'version': row.get(VERSION) if _uint(row.get(VERSION)) else None,
                 'bytes': len(data) if data is not None else None,
                 'crc': f'{crc:08x}' if crc is not None else None, 'crcValid': False,
                 'model': None, 'modelHash': None, 'label': None, 'class': None, 'plate': None, 'editable': False}
        if data is not None:
            entry['crcValid'] = (zlib.crc32(data) & U32) == crc
            if _header(data):
                model = struct.unpack_from('<I', data, 20)[0]
                info = vehicledata.MODELS.get(model)
                entry['modelHash'] = f'{model:08x}'
                if info:
                    entry['model'], entry['label'], entry['class'] = info[0], info[1], info[2]
            try:
                blocks = vb.parse(data)
            except ValueError:
                blocks = None
            if blocks is not None and entry['crcValid']:
                entry.update(vb.inspect(blocks))
                entry['repairable'] = counts[ident] == 1 and bool(entry['lightCandidates'])
                entry['conditionResettable'] = counts[ident] == 1 and bool(entry['model']) and entry['conditionCandidate']
                entry['normalizedResettable'] = counts[ident] == 1 and bool(entry['model']) and entry['normalizedState'] is not None
            plate = _plate(data)
            if plate is not None:
                pos, value = plate
                entry['plate'] = value.decode('ascii').rstrip(' \x00')
                entry['editable'] = (entry['crcValid'] and counts[ident] == 1
                                     and blocks is not None and blocks[7][0] == pos
                                     and PLATE.fullmatch(value) is not None)
        out.append(entry)
    return {'feature': FEATURE, 'records': out, 'risk': 'experimental'}


# Garage objects are nested under a container and its property in the main inventory.
GARAGE_TYPES = {money.joaat(name): (name, count) for name, count in
                [('garage_01', 1), ('garage_02', 2), ('garage_03', 3),
                 ('garage_impound_01', 1), ('garage_impound_02', 2)]}
PARKING_IDS = [money.joaat(f'slotid_vehicle_{i}') for i in range(40)]


def garages(inv_text):
    import itemnames
    labels = {money.joaat(name): name for name in itemnames.ITEM_NAMES}
    inventories = json.loads(inv_text)[fl.CODE][fl.key(money.SEC_INV)][K_INVS]
    result = []
    for nth, inventory in enumerate(inventories):
        table = inventory.get(K_VEHICLES_LIST) or {}
        if tuple(table) != VEHICLE_COLUMNS:
            continue
        v = money._inventory(inv_text, nth)
        by_guid = {g: i for i, g in enumerate(v['guid'])}
        def parent(row):
            p = v['parent'][row]
            return by_guid.get(v['parents'][p]) if 0 <= p < len(v['parents']) else None
        parent_ids = money._data(table[VEHICLE_COLUMNS[1]])
        positions = money._data(table[VEHICLE_COLUMNS[3]])
        for row, h in enumerate(v['item']):
            kind = GARAGE_TYPES.get(_u32(h))
            if not kind or _u32(v['slot'][row]) != money.joaat('slotid_garage'):
                continue
            container = parent(row)
            prop = parent(container) if container is not None else None
            if prop is None:
                continue
            guid = v['guid'][row]
            occupied = [i for i,p in enumerate(parent_ids)
                        if 0 <= p < len(v['parents']) and v['parents'][p] == guid]
            used = {_u32(positions[i]) for i in occupied}
            prop_hash = _u32(v['item'][prop])
            label = labels.get(prop_hash, f'0x{prop_hash:08x}').removeprefix('property_').replace('_', ' ')
            impound = 'impound' in kind[0]
            ambient = _u32(v['slot'][container]) != money.joaat('slotid_garage_container')
            limit = max([kind[1], *(PARKING_IDS.index(x)+1 for x in used if x in PARKING_IDS)])
            result.append(dict(id=f'{nth}:{guid}', inventory=nth, guid=str(guid), label=label,
                               ambient=ambient, impound=impound, occupied=occupied, property=prop_hash,
                               positions={i: PARKING_IDS.index(_u32(positions[i])) for i in occupied
                                          if _u32(positions[i]) in PARKING_IDS},
                               free=[i for i in range(limit) if PARKING_IDS[i] not in used]
                               if used.issubset(PARKING_IDS) else []))
    return result


def garage_slots(inv, records):
    """Join parked inventory rows to their saved vehicle by SaveKey, not by list order."""
    inventories = json.loads(inv)[fl.CODE][fl.key(money.SEC_INV)][K_INVS]
    by_key = {r['id']: r for r in records if r.get('crcValid') and r.get('layout')}
    slots = []
    references = Counter()
    for n, inventory in enumerate(inventories):
        table = inventory.get(K_VEHICLES_LIST, {})
        cols = {k: a if isinstance(a, list) else a.get('$data', []) for k, a in table.items()}
        keys = cols.get(VEHICLE_COLUMNS[11], [])
        references.update(f'{_u32(k):08x}' for k in keys)
        if set(cols) != set(VEHICLE_COLUMNS) or any(len(c) != len(keys) for c in cols.values()):
            continue
        for row, key in enumerate(keys):
            ident = f'{_u32(key):08x}'
            rec = by_key.get(ident)
            if rec and cols[VEHICLE_COLUMNS[5]][row] is False:
                slots.append(dict(inventory=n, row=row, key=ident, crc=rec['crc'], record=rec['row'],
                                  label=rec['label'] or ident, model=rec['model'], guid=str(cols[VEHICLE_COLUMNS[0]][row])))
    return [slot for slot in slots if references[slot['key']] == 1
            and sum(r['id'] == slot['key'] for r in records) == 1]


# Resolved in the game's core/0898 text table, alongside the original phone nickname words.
# Most vehicle name labels are their model hash. These two use different labels.
PHONE_MODEL_LABELS = {0x2A54C47D: 0x881B4B5A, 0x8316534F: 0xD88841AB}
# The second nickname field is a text label, not a literal integer. Zero leaves it blank.
PHONE_SUFFIXES = (0, 0x71223CDD, 0x3498C3BB, 0xE640A70C, 0x182B0AE0, 0x49ECEE63,
                 0x919FFDC8, 0x7B5ED146, 0x3483A25F, 0xB3775D4C)


def phone_list(inv):
    inventories = json.loads(inv)[fl.CODE][fl.key(money.SEC_INV)][K_INVS]
    items = set()
    names = Counter()
    for inventory in inventories:
        rows = inventory.get(K_VEHICLES_LIST) or {}
        items.update(_u32(v) for v in money._data(rows.get(VEHICLE_COLUMNS[2])))
        first = money._data(rows.get(VEHICLE_COLUMNS[9]))
        second = money._data(rows.get(VEHICLE_COLUMNS[10]))
        if len(first) != len(second):
            raise fl.FeatureError('vehicle_layout')
        names.update((_u32(prefix), _u32(word)) for prefix, word in zip(first, second) if prefix)
    return items, names


def reserve_phone_name(names, model_hash):
    label = PHONE_MODEL_LABELS.get(model_hash, model_hash)
    for suffix in PHONE_SUFFIXES:
        pair = (label, suffix)
        if not names[pair]:
            names[pair] += 1
            return pair
    raise fl.FeatureError('vehicle_names_full')


def uses_bike_registration(model_hash):
    return (vehicledata.STOCK_BUILDS[model_hash][3]
            or vehicledata.MODELS[model_hash][2] in {'Military', 'Plane', 'Helicopter'})


def bike_registration(occupied):
    for mh, build in vehicledata.STOCK_BUILDS.items():
        if (vehicledata.MODELS[mh][2] == 'Motorcycle' and vehicledata.MODELS[mh][3]
                and build[4] and not build[3] and build[2] not in occupied):
            occupied.add(build[2])
            return build[2]
    raise fl.FeatureError('vehicle_bike_ids_full')


def replace_slots(b, choices, reserved_items=()):
    if not isinstance(choices, list) or not choices or len(choices) > VEHICLE_LIMIT:
        raise fl.FeatureError('bad_request')
    save = fl.Save(b)
    inv = save.text(money.SEC_INV)
    text = save.text(SEC)
    records = read_text(text)['records']
    slots = {s['key']: s for s in garage_slots(inv, records)}
    used = {r['model'] for r in records}
    _, rows = _records(text)
    spans = list(fl.elements(text, fl.walk(text, *PATH)[0]))
    inventory_array, _ = fl.walk(inv, fl.CODE, fl.key(money.SEC_INV), K_INVS)
    inventory_spans = list(fl.elements(inv, inventory_array))
    used_keys = {_u32(row[ID]) for row in rows}
    original_items, names = phone_list(inv)
    occupied_items = original_items.union(reserved_items)
    for choice in choices:
        if not isinstance(choice, dict) or not isinstance(choice.get('model'), str):
            raise fl.FeatureError('bad_request')
        build = vehicledata.STOCK_BUILDS.get(vehicledata.MODEL_BY_ID.get(choice['model']))
        if build and not uses_bike_registration(vehicledata.MODEL_BY_ID[choice['model']]):
            if build[2] in original_items:
                raise fl.FeatureError('unknown_vehicle')
            occupied_items.add(build[2])  # Reserve ground models also requested in this batch.
    for start, _ in inventory_spans:
        for col, pos, _ in fl.members(inv, start):
            if col == K_VEHICLES_LIST:
                for field, array, _ in fl.members(inv, pos):
                    if field == VEHICLE_COLUMNS[11]:
                        used_keys.update(_u32(int(k)) for k in fl.typed_values(inv, array)[1])
    inventory_tables = json.loads(inv)[fl.CODE][fl.key(money.SEC_INV)][K_INVS]
    result_keys = {}
    inv_patches, rec_patches, logs = [], [], []
    used_plates = {r['plate'] for r in records if r.get('plate')}
    for choice in choices:
        if not isinstance(choice, dict) or not all(isinstance(choice.get(k), str) for k in ('key', 'crc', 'guid', 'model')):
            raise fl.FeatureError('bad_request')
        slot = slots.pop(choice['key'], None)
        if not slot or (slot['crc'], slot['guid']) != (choice['crc'], choice['guid']):
            raise fl.FeatureError('stale_item')
        model = choice['model']
        mh = vehicledata.MODEL_BY_ID.get(model)
        if mh not in vehicledata.STOCK_BUILDS or model in used:
            raise fl.FeatureError('unknown_vehicle')
        used.add(model)
        spec, cfg, item, air, _, preset, parts = vehicledata.STOCK_BUILDS[mh]
        nick1, nick2 = 0, 0
        # A replacement frees this row's old name. Other rows may still share it.
        source_table = inventory_tables[slot['inventory']][K_VEHICLES_LIST]
        old_name = tuple(_u32(money._data(source_table[VEHICLE_COLUMNS[c]])[slot['row']]) for c in (9, 10))
        if old_name[0]:
            names[old_name] -= 1
        if uses_bike_registration(mh):
            item = bike_registration(occupied_items)
            nick1, nick2 = reserve_phone_name(names, mh)
        idx = slot['record']
        old = _payload(rows[idx])
        footer = struct.unpack_from('<I', old, len(old) - 8)[0]
        key = money.joaat(f"{slot['key']}:{model}")
        while not key or key in used_keys:
            key = (key + 1) & U32
        used_keys.add(key)
        result_keys[slot['key']] = f'{key:08x}'
        plate = _derive_plate(key, used_plates)
        data = vb.build_stock_record(spec, mh, parts, plate, footer)
        record = dict(rows[idx])
        record[ID] = _s32(key) if record[ID] < 0 else key
        record[CRC] = _s32(zlib.crc32(data)) if record[CRC] < 0 else zlib.crc32(data)
        record[BYTES] = {'$content': 'char_array', '$data': list(data)}
        rec_patches.append((*spans[idx], json.dumps(record, separators=(',', ':')).encode()))
        # Update both ends of the SaveKey link. Preserve the slot GUID and parking metadata.
        table = next(a for col, a, _ in fl.members(inv, inventory_spans[slot['inventory']][0])
                     if col == K_VEHICLES_LIST)
        values = dict(zip((VEHICLE_COLUMNS[i] for i in (2, 8, 9, 10, 11, 16)), (item, cfg, nick1, nick2, key, preset)))
        signed_columns = _signed_vehicle_columns(inventory_tables[slot['inventory']][K_VEHICLES_LIST])
        for col, start, _ in fl.members(inv, table):
            if col in values:
                arr, _ = next((a,z) for k,a,z in fl.members(inv,start) if k == '$data')
                a,z = list(fl.elements(inv, arr))[slot['row']]
                inv_patches.append((a,z,_fmt_int(values[col], col in signed_columns)))
        logs.append({'what':'vehicle', 'label':'Garage slot ' + str(slot['row'] + 1), 'from':slot['label'], 'to':vehicledata.MODELS[mh][1]})
    replaced = {r['row'] for r in records if r['id'] in result_keys}
    for rec in records:
        idx = rec['row']
        if idx in replaced or not rec.get('normalizedResettable'):
            continue
        raw = bytearray(_payload(rows[idx]))
        offset, _ = vb.normalized_candidate(vb.parse(raw))
        struct.pack_into('<f', raw, offset, 1.0)
        record = dict(rows[idx])
        crc = zlib.crc32(raw)
        record[CRC] = _s32(crc) if record[CRC] < 0 else crc
        record[BYTES] = {'$content': 'char_array', '$data': list(raw)}
        rec_patches.append((*spans[idx], json.dumps(record, separators=(',', ':')).encode()))
    for section, original, patches in ((SEC,text,rec_patches),(money.SEC_INV,inv,inv_patches)):
        for a,z,value in sorted(patches, reverse=True):
            original = original[:a] + value + original[z:]
        save.set_text(section, original)
    out = save.build()
    actual = {s['key']:s for s in read(out)['garageSlots']}
    if any(actual.get(result_keys[c['key']], {}).get('model') != c['model'] for c in choices):
        raise fl.FeatureError('verify_failed')
    return out, logs


def read(b):
    try:
        save = fl.Save(b)
        report = read_text(save.text(SEC))
        report['garages'] = garages(save.text(money.SEC_INV))
        report['garageSlots'] = garage_slots(save.text(money.SEC_INV), report['records'])
        pool = None
        try:
            pool = _find_vehicle_pool(save.text(money.SEC_INV))
        except Exception:
            pool = None
        if pool or report['garageSlots'] or report['garages']:
            owned_models = {int(r['modelHash'], 16) for r in report['records'] if r.get('modelHash')}
            registered, _ = phone_list(save.text(money.SEC_INV))
            catalog = []
            for mh, (spec, cfg, item, air, sure, preset, _parts) in vehicledata.STOCK_BUILDS.items():
                info = vehicledata.MODELS.get(mh)
                if not info:
                    continue
                mid, name, cls, road = info
                catalog.append({
                    'id': mid, 'modelHash': f'{mh:08x}', 'label': name, 'class': cls,
                    'air': air, 'sure': sure, 'owned': mh in owned_models or (not uses_bike_registration(mh) and item in registered),
                })
            catalog.sort(key=lambda x: (x['class'], x['label']))
            report['canAdd'] = pool is not None and pool['free_slots'] > 0 and pool['items_free'] > 0
            report['pool'] = {'count': pool['rows'], 'limit': VEHICLE_LIMIT, 'free': pool['free_slots']} if pool else None
            report['catalog'] = catalog
        else:
            report['canAdd'] = False
            report['catalog'] = []
        return report
    except (money.SaveError, ValueError, KeyError, TypeError, IndexError, struct.error):
        return {'feature': FEATURE, 'records': [], 'canAdd': False, 'catalog': [], 'problem': 'vehicle_layout'}


def _signed_vehicle_columns(table):
    # Item IDs can be unsigned while SaveKeys in the same row are signed.
    return {col for col, values in table.items() if col not in BOOL_COLS
            and any(n < 0 for n in money._data(values))}


def _fmt_int(v, signed):
    return str(_s32(v) if signed else _u32(v)).encode('ascii')


def _append_vehicle_row(inv_text, nth, values):
    """Append one 19-column row to list 2 ($0x6ebbccb1) and register (row << 4) | 2 in Items."""
    k = b'"%s":' % K_VEHICLES_LIST.encode()
    pos = inv_text.index(k, money._main(inv_text, nth)) + len(k)
    mem = fl.members(inv_text, pos)
    if tuple(mk for mk, _, _ in mem) != VEHICLE_COLUMNS:
        raise fl.FeatureError('vehicle_layout')
    row = len(fl.typed_values(inv_text, mem[0][1])[1])
    for mk, vs, ve in reversed(mem):
        tok = values[mk]
        if inv_text[vs] == ord('['):
            inv_text = inv_text[:ve - 1] + (b',' if ve - vs > 2 else b'') + tok + inv_text[ve - 1:]
        else:
            inv_text = fl.typed_append(inv_text, vs, [tok])
    return money._append(inv_text, nth, money.K_ITEMS, b'%d' % ((row << 4) | 2)), row


def _derive_plate(key, used_plates):
    chars = '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ'
    seed = key
    while True:
        v = seed
        buf = []
        for _ in range(6):
            buf.append(chars[v % 36])
            v //= 36
        plate = 'SG' + ''.join(reversed(buf))
        if plate not in used_plates:
            used_plates.add(plate)
            return plate
        seed = (seed + 1) & U32


def apply(b, changes, *, parking=None, reserved_items=()):
    """changes: list of record edits OR {'edits': [...], 'add': ['carbonrs', ...]} -> (new bytes, log)."""
    if isinstance(changes, dict) and ('park' in changes or 'replace' in changes) and ('edits' in changes or 'add' in changes):
        # Both stages operate on in-memory bytes. A stale target rejects the whole batch.
        record_changes = {k: changes[k] for k in ('edits', 'add') if k in changes}
        staged, log = apply(b, record_changes)
        result, parked = apply(staged, {k: v for k, v in changes.items() if k not in record_changes})
        return result, log + parked
    if isinstance(changes, dict) and 'park' in changes:
        parks = changes['park']
        if (set(changes) - {'park', 'replace'} or not isinstance(parks, list)
                or not parks or len(parks) > VEHICLE_LIMIT):
            raise fl.FeatureError('bad_request')
        if 'replace' in changes and not isinstance(changes['replace'], list):
            raise fl.FeatureError('bad_request')
        reserved = set()
        for c in parks:
            if not isinstance(c, dict) or not isinstance(c.get('model'), str):
                raise fl.FeatureError('bad_request')
            recipe = vehicledata.STOCK_BUILDS.get(vehicledata.MODEL_BY_ID.get(c['model']))
            if not recipe:
                raise fl.FeatureError('unknown_vehicle')
            if not uses_bike_registration(vehicledata.MODEL_BY_ID[c['model']]):
                reserved.add(recipe[2])
        result, log = replace_slots(b, changes['replace'], reserved) if changes.get('replace') else (b, [])
        for c in parks:
            if not isinstance(c.get('garage'), str) or type(c.get('position')) is not int:
                raise fl.FeatureError('bad_request')
            dest = next((g for g in garages(fl.Save(result).text(money.SEC_INV)) if g['id'] == c['garage']), None)
            if not dest or c['position'] not in dest['free']:
                raise fl.FeatureError('stale_item')
            dest['position'] = c['position']
            result, added = apply(result, {'add': [c['model']]}, parking=dest, reserved_items=reserved)
            if not added:
                raise fl.FeatureError('unknown_vehicle')
            report = read(result)
            group = next((g for g in report.get('garages', []) if g['id'] == dest['id']), None)
            if not group or not any(s['inventory'] == group['inventory'] and s['model'] == c['model']
                                    and group['positions'].get(s['row']) == c['position']
                                    for s in report['garageSlots']):
                raise fl.FeatureError('verify_failed')
            log.extend(added)
        return result, log
    if isinstance(changes, dict) and 'replace' in changes:
        if any(changes.get(k) for k in ('add', 'edits')) or set(changes) - {'replace','edits','add'}:
            raise fl.FeatureError('bad_request')
        return replace_slots(b, changes['replace'])
    if isinstance(changes, list):
        edits, adds = changes, []
    elif isinstance(changes, dict):
        if set(changes) - {'edits', 'add'}:
            raise fl.FeatureError('bad_request')
        edits = changes.get('edits') or []
        adds = changes.get('add') or []
        if not isinstance(edits, list) or not isinstance(adds, list):
            raise fl.FeatureError('bad_request')
    else:
        raise fl.FeatureError('bad_request')
    if len(edits) > 128 or len(adds) > VEHICLE_LIMIT:
        raise fl.FeatureError('bad_request')
    if not edits and not adds:
        return b, []
    try:
        save = fl.Save(b)
        original = save.text(SEC)
        obj, rows = _records(original)
        info = {r['row']: r for r in read_text(original)['records']}
        expected = deepcopy(obj)
        expected_rows = expected
        for key in PATH:
            expected_rows = expected_rows[key]
        text = original
        log = []
        seen = set()
        for change in edits:
            if not isinstance(change, dict) or type(change.get('row')) is not int:
                raise fl.FeatureError('bad_request')
            i = change['row']
            if i in seen:
                raise fl.FeatureError('bad_request')
            seen.add(i)
            row = info.get(i)
            if not row or any(change.get(k) != row[k] for k in ('id', 'crc')) or change.get('value') != row['plate']:
                raise fl.FeatureError('stale_item')
            repair = change.get('repairLights', False)
            condition = change.get('resetCondition', False)
            normalized = change.get('resetNormalized', False)
            if any(type(x) is not bool for x in (repair, condition, normalized)) or sum((repair, condition, normalized)) > 1:
                raise fl.FeatureError('bad_request')
            if (condition and not row.get('conditionResettable')) or (normalized and not row.get('normalizedResettable')):
                raise fl.FeatureError('read_only')
            reset = repair or condition or normalized
            new = change.get('newValue', row['plate'])
            if not row['editable'] and not (reset and new == row['plate']):
                raise fl.FeatureError('read_only')
            if repair and not row.get('repairable'):
                raise fl.FeatureError('read_only')
            if new != row['plate'] and (not isinstance(new, str) or not re.fullmatch(r'[A-Z0-9 ]{1,8}', new) or not re.search(r'[A-Z]', new)):
                raise fl.FeatureError('bad_value')
            if isinstance(new, str):
                new = new.rstrip(' ')
            if new == row['plate'] and not reset:
                continue
            if not row['crcValid'] or not row.get('layout'):
                raise fl.FeatureError('read_only')
            data = _payload(rows[i])
            blocks = vb.parse(data)
            edited = bytearray(data)
            name = row.get('label') or row['id']
            if new != row['plate']:
                pos = blocks[7][0]
                edited[pos:pos + 8] = new.ljust(8).encode('ascii')
                log.append({'what': 'vehicle', 'label': 'License plate (%s)' % name, 'from': row['plate'], 'to': new})
            if repair:
                for h, old, pos in vb.light_candidates(blocks):
                    struct.pack_into('<f', edited, pos, 4.0)
                    log.append({'what': 'vehicle', 'label': '%s (%s)' % (vb.NAMES[h], name), 'from': old, 'to': 4.0})
            if condition:
                edited = bytearray(vb.reset_condition(bytes(edited)))
                log.append({'what': 'vehicle', 'label': 'Condition reset (%s)' % name, 'from': 'stored', 'to': 'clean'})
            if normalized:
                pos, old = vb.normalized_candidate(blocks)
                struct.pack_into('<f', edited, pos, 1.0)
                log.append({'what': 'vehicle', 'label': 'Fuel / block 5 state (%s)' % name, 'from': old, 'to': 1.0})
            if bytes(edited) == data:
                continue
            crc = zlib.crc32(edited) & U32
            signed_crc = rows[i][CRC] < 0
            crc_val = _s32(crc) if signed_crc else crc
            if len(data) != len(edited):
                text = je.put(text, PATH + (i, BYTES, '$data'),
                              json.dumps(list(edited), separators=(',', ':')).encode('ascii'))
            else:
                for pos, (before, after) in enumerate(zip(data, edited)):
                    if before != after:
                        text = je.put(text, PATH + (i, BYTES, '$data', pos), str(after).encode('ascii'))
            text = je.put(text, PATH + (i, CRC), str(crc_val).encode('ascii'))
            expected_rows[i][BYTES]['$data'] = list(edited)
            expected_rows[i][CRC] = crc_val
        inv_text = None
        if adds:
            if not all(isinstance(x, str) for x in adds):
                raise fl.FeatureError('bad_request')
            inv_text = save.text(money.SEC_INV)
            registered, names = phone_list(inv_text)
            inventories = json.loads(inv_text)[fl.CODE][fl.key(money.SEC_INV)][K_INVS]
            if parking is None:
                pool = _find_vehicle_pool(inv_text)
            else:
                nth = parking['inventory']
                inv_text, parent = money._parent_index(inv_text, nth, int(parking['guid']))
                inventory = inventories[nth]
                table = inventory[K_VEHICLES_LIST]
                keys = money._data(table[VEHICLE_COLUMNS[11]])
                pool = dict(nth=nth, parent_idx=parent, rows=len(keys), existing_keys={_u32(k) for k in keys},
                            existing_items=registered, free_slots=VEHICLE_LIMIT-len(keys),
                            items_free=money.ITEM_LIMIT-money.ITEM_RESERVE-money._inventory(inv_text,nth)['items_n'],
                            radio=0)
            if not pool:
                raise fl.FeatureError('vehicle_layout')
            table = inventories[pool['nth']][K_VEHICLES_LIST]
            signed_columns = _signed_vehicle_columns(table)
            want_models = []
            for x in adds:
                mh = vehicledata.MODEL_BY_ID.get(x)
                if mh is None:
                    try:
                        mh = int(x, 16)
                    except ValueError:
                        raise fl.FeatureError('unknown_vehicle')
                if mh not in vehicledata.STOCK_BUILDS or mh not in vehicledata.MODELS:
                    raise fl.FeatureError('unknown_vehicle')
                if mh not in want_models:
                    want_models.append(mh)
            owned_models = {int(r['modelHash'], 16) for r in info.values() if r.get('modelHash')}
            to_add = [mh for mh in want_models if mh not in owned_models and
                      (uses_bike_registration(mh) or vehicledata.STOCK_BUILDS[mh][2] not in registered)]
            occupied = registered.union(reserved_items, (vehicledata.STOCK_BUILDS[mh][2]
                                        for mh in to_add if not uses_bike_registration(mh)))
            if len(to_add) > pool['free_slots']:
                raise fl.FeatureError('vehicle_limit')
            if len(to_add) > pool['items_free']:
                raise fl.FeatureError('item_limit')
            used_keys = set(pool['existing_keys']) | {int(r['id'], 16) for r in info.values() if r.get('id')}
            used_plates = {r['plate'] for r in info.values() if r.get('plate')}
            footer = 2
            for row_obj in reversed(rows):
                d = _payload(row_obj)
                if d and len(d) >= 12 and d[-12:-8] == b'\xff\xff\xff\xff':
                    footer = struct.unpack_from('<I', d, len(d) - 8)[0]
                    break
            signed_rec = any(isinstance(r, dict) and (r.get(ID, 0) < 0 or r.get(CRC, 0) < 0) for r in rows)
            vs_arr, ve_arr = fl.walk(text, *PATH)
            new_rec_chunks = []
            for k_idx, mh in enumerate(to_add):
                spec, cfg, item, air, _sure, preset, parts = vehicledata.STOCK_BUILDS[mh]
                mid, name, _cls, _road = vehicledata.MODELS[mh]
                key = money.joaat(f'{mid}:{pool["rows"] + k_idx}:{len(b)}')
                while key == 0 or key in used_keys:
                    key = ((key * 0x9e3779b1) + 1) & U32
                used_keys.add(key)
                plate = _derive_plate(key, used_plates)
                rec_bytes = vb.build_stock_record(spec, mh, parts, plate, footer)
                crc = zlib.crc32(rec_bytes) & U32
                key_num = _s32(key) if signed_rec else key
                crc_num = _s32(crc) if signed_rec else crc
                rec_dict = {ID: key_num, VERSION: 1, CRC: crc_num, BYTES: {'$content': 'char_array', '$data': list(rec_bytes)}}
                expected_rows.append(rec_dict)
                new_rec_chunks.append(json.dumps(rec_dict, separators=(',', ':')).encode('ascii'))
                v_inv = money._inventory(inv_text, pool['nth'])
                guid = money._fresh_guid(v_inv)
                row_vals = {
                    '$0xb4bfeab1': b'%d' % guid,
                    '$0xc5730137': b'%d' % pool['parent_idx'],
                    '$0xbe8e255c': _fmt_int(item, VEHICLE_COLUMNS[2] in signed_columns),
                    '$0x12ae4287': _fmt_int(SLOT_VEHICLE_0, VEHICLE_COLUMNS[3] in signed_columns),
                    '$0xe3fead7a': b'1',
                    '$0x63b44f39': b'true',
                    '$0x3ac987de': b'0',
                    '$0xc63eb2eb': b'0',
                    '$0x851442d9': _fmt_int(cfg, VEHICLE_COLUMNS[8] in signed_columns),
                    '$0xb3d46c50': b'0',
                    '$0xa5a2cfed': b'0',
                    '$0xd65b1f97': _fmt_int(key, VEHICLE_COLUMNS[11] in signed_columns),
                    '$0x28ce0fff': b'48',
                    '$0xfb1eff6a': b'0',
                    '$0xb4ca9f4d': b'0',
                    '$0xa0481ea1': b'0',
                    '$0xcba9e511': _fmt_int(preset, VEHICLE_COLUMNS[16] in signed_columns),
                    '$0x953769aa': b'true',
                    '$0x6a775761': _fmt_int(pool['radio'], VEHICLE_COLUMNS[18] in signed_columns),
                }
                if uses_bike_registration(mh):
                    row_vals[VEHICLE_COLUMNS[2]] = _fmt_int(bike_registration(occupied), VEHICLE_COLUMNS[2] in signed_columns)
                    first, second = reserve_phone_name(names, mh)
                    row_vals[VEHICLE_COLUMNS[9]] = _fmt_int(first, VEHICLE_COLUMNS[9] in signed_columns)
                    row_vals[VEHICLE_COLUMNS[10]] = _fmt_int(second, VEHICLE_COLUMNS[10] in signed_columns)
                if parking:
                    spot = PARKING_IDS[parking['position']]
                    row_vals[VEHICLE_COLUMNS[3]] = _fmt_int(spot, VEHICLE_COLUMNS[3] in signed_columns)
                    row_vals[VEHICLE_COLUMNS[5]] = b'false'
                    if not parking['impound']:
                        row_vals[VEHICLE_COLUMNS[7]] = _fmt_int(spot, VEHICLE_COLUMNS[7] in signed_columns)
                        row_vals[VEHICLE_COLUMNS[14]] = _fmt_int(parking['property'], VEHICLE_COLUMNS[14] in signed_columns)
                inv_text, _ = _append_vehicle_row(inv_text, pool['nth'], row_vals)
                log.append({'what': 'vehicle', 'label': 'Vehicle added (%s)' % name, 'from': '', 'to': plate})
            if new_rec_chunks:
                prefix = b',' if rows else b''
                text = text[:ve_arr - 1] + prefix + b','.join(new_rec_chunks) + text[ve_arr - 1:]
        if not log:
            return b, []
        actual, _ = _records(text)
        if actual != expected:
            raise fl.FeatureError('verify_failed')
        reread = {r['row']: r for r in read_text(text)['records']}
        if any(not reread[i]['crcValid'] or not reread[i].get('layout') for i in seen):
            raise fl.FeatureError('verify_failed')
        if any(not reread[i]['crcValid'] or not reread[i].get('layout') for i in range(len(rows), len(reread))):
            raise fl.FeatureError('verify_failed')
        save.set_text(SEC, text)
        if inv_text is not None:
            json.loads(inv_text)
            save.set_text(money.SEC_INV, inv_text)
        result = save.build()
        check = fl.Save(result)
        if check.text(SEC) != text or (inv_text is not None and check.text(money.SEC_INV) != inv_text):
            raise fl.FeatureError('verify_failed')
        return result, log
    except fl.FeatureError:
        raise
    except (money.SaveError, ValueError, KeyError, TypeError, IndexError, struct.error, je.PathError) as e:
        raise fl.FeatureError('vehicle_layout') from e
