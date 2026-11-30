"""The vest on the World tab (engine/player.py), on a small synthetic save shaped as the game writes the two characters'
saved outfits and inventories (nothing here comes from a real save). The game records a worn vest twice: EquippedFlags
on the vest's wardrobe row and the vest among the kits of the outfit the character has on. Its armour is kept while the
vest is off too, and shows in the game only while the vest is worn. So: worn needs both marks, armour with neither is
stored, half a worn vest is unknown, and the vest edit gives a bare character's vest its armour without putting it on."""
import pathlib
import sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # synth.py, when run on its own

import json
import re
import unittest

import synth
import featurelib as fl
import money as M
import player as P

J = M.joaat
OUTFIT, OTHER_OUTFIT = 0x9d26590d, 0x1116fccb               # the outfit a character has on, and another saved one
BASE = 0x44e21c90                                          # the state a worn garment's kit has
SHIRT = {'lucia': J('garment_s01_tanktopcasual_fr1_000_028'), 'jason': J('garment_s01_tanktopcasual_mr1_001_044')}
LOCKER = J('slotid_locker_armor_01')


def character(who, armour=0.0, top=0.0, cached=False, outfit=(), other=(), active=OUTFIT):
    """One PlayerSavedOutfits entry: armour on part 1, the kits of the outfit it has on and of one other saved outfit."""
    kits = lambda xs: [{'$0x65121749': {'$data': '0x%08x' % k}, '$0x3eaddcd7': {'$data': '0x%08x' % BASE}} for k in xs]
    parts = [{P.K_ARMOUR: '@%f' % (armour if i == P.VEST_PART else 0.0), P.K_MAX: '@%f' % (top if i == P.VEST_PART else 0.0),
              P.K_PART_FLAG: False} for i in range(P.N_PARTS)]
    return {'$key': '0x%08x' % P.OUTFIT_KEY[who],
            P.K_SAVED: [{'$key': '0x%08x' % OTHER_OUTFIT, P.K_KITS: kits(other), '$0x890aca98': [], '$0xce95106e': {'$data': '0x00000000'}, '$0xd690d968': 0},
                        {'$key': '0x%08x' % OUTFIT, P.K_KITS: kits((SHIRT[who],) + tuple(outfit)), '$0x890aca98': [], '$0xce95106e': {'$data': '0x00000000'}, '$0xd690d968': 0}],
            P.K_ACTIVE: {'$data': '0x%08x' % active}, '$0x8272bc03': {'$data': '0x%08x' % active},
            P.K_PARTS: parts, P.K_CACHED: cached, '$0xcabbe057': [], '$0xfb82c1d0': False}


def inventory(who, rows):
    """One character's inventory with its wardrobe list: rows [(item, slot, EquippedFlags)]."""
    col = lambda kind, vals: {'$content': kind, '$data': vals} if vals else {'$content': kind}
    wardrobe = {M.K_GUID: col('int64_array', [1000 + i for i in range(len(rows))]), M.K_PARENT: col('int_array', [0] * len(rows)),
                M.K_ITEM: col('int_array', [r[0] for r in rows]), M.K_SLOT: col('int_array', [r[1] for r in rows]),
                M.K_QTY: col('int64_array', [1] * len(rows)), M.K_FLAG: [r[2] for r in rows]}
    return {P.K_INVENTORY_ID: P.INVENTORY_ID[who] - (1 << 32), P.K_WARDROBE: wardrobe}


def save(lucia, jason, lucia_rows, jason_rows):
    """A save from each character's outfit entry (character()) and wardrobe rows (inventory()), Jason's entry first as
    in every game save; floats written as the game writes them, with six decimals."""
    looks = synth.code_section(P.LOOKS, {P.K_OUTFITS: [jason, lucia]})
    looks = re.sub(rb'"@(-?[0-9]+\.[0-9]+)"', rb'\1', looks)
    inv = synth.code_section(M.SEC_INV, {P.K_INVENTORIES: [inventory('lucia', lucia_rows), inventory('jason', jason_rows)]})
    return synth.container([(P.CHAR, synth.code_section(P.CHAR, {})), (P.LOOKS, looks), (M.SEC_INV, inv)])


def vest_row(who, equipped=False):
    return (P.VEST[who], P.VEST_SLOT, equipped)


WORN = dict(armour=150.0, top=150.0, cached=True)


def states(b):
    return {c['key']: c['vest'] for c in P.read(b)['characters']}


class Read(unittest.TestCase):
    def test_worn_needs_both_marks(self):
        b = save(character('lucia', outfit=[P.VEST['lucia']], **WORN), character('jason', outfit=[P.VEST['jason']], armour=41.0, top=150.0, cached=True),
                 [vest_row('lucia', True)], [vest_row('jason', True)])
        self.assertEqual(states(b), {'lucia': {'state': 'worn', 'armour': 150.0, 'max': 150.0, 'owned': True},
                                     'jason': {'state': 'worn', 'armour': 41.0, 'max': 150.0, 'owned': True}})

    def test_armour_with_the_vest_off_is_stored(self):
        # the 30 Nov PS5 test: armour kept for the vest, the vest off (its row not equipped, not in the outfit)
        b = save(character('lucia', armour=129.286865, top=150.0, cached=True), character('jason', **WORN),
                 [vest_row('lucia'), (P.VEST['lucia'], LOCKER, False)], [vest_row('jason')])
        self.assertEqual(states(b), {'lucia': {'state': 'stored', 'armour': 129.286865, 'max': 150.0, 'owned': True},
                                     'jason': {'state': 'stored', 'armour': 150.0, 'max': 150.0, 'owned': True}})

    def test_the_vest_in_another_saved_outfit_is_not_worn(self):
        b = save(character('lucia', other=[P.VEST['lucia']], **WORN), character('jason'), [vest_row('lucia')], [vest_row('jason')])
        self.assertEqual(states(b)['lucia']['state'], 'stored')

    def test_bare(self):
        # a vest in the wardrobe, one kept only in the locker (the engine counts it as owned, as before), and none
        b = save(character('lucia'), character('jason'), [vest_row('lucia')], [(P.VEST['jason'], LOCKER, False)])
        self.assertEqual(states(b), {'lucia': {'state': 'can_add', 'armour': 0.0, 'max': 0.0, 'owned': True},
                                     'jason': {'state': 'can_add', 'armour': 0.0, 'max': 0.0, 'owned': True}})
        b = save(character('lucia'), character('jason'), [(SHIRT['lucia'], J('slotid_wardrobe'), True)], [])
        self.assertEqual({k: v['state'] for k, v in states(b).items()}, {'lucia': 'no_vest', 'jason': 'no_vest'})
        self.assertEqual(states(b)['jason']['owned'], False)

    def test_states_no_save_has_shown_are_unknown(self):
        cases = {
            'equipped, not in the outfit': (character('lucia', **WORN), [vest_row('lucia', True)]),
            'in the outfit, not equipped': (character('lucia', outfit=[P.VEST['lucia']], **WORN), [vest_row('lucia')]),
            'worn with no armour record': (character('lucia', outfit=[P.VEST['lucia']]), [vest_row('lucia', True)]),
            'bare with the cache flag': (character('lucia', cached=True), [vest_row('lucia')]),
            'no record for the outfit it has on': (character('lucia', active=0x12345678, **WORN), [vest_row('lucia')]),
            'an EquippedFlags it can’t read': (character('lucia', **WORN), [(P.VEST['lucia'], P.VEST_SLOT, 1)]),
        }
        for what, (lucia, rows) in cases.items():
            with self.subTest(what):
                b = save(lucia, character('jason'), rows, [vest_row('jason')])
                got = states(b)
                self.assertEqual(got['lucia']['state'], 'unknown')
                self.assertEqual(got['jason']['state'], 'can_add')         # the other character is read on its own

    def test_an_inventory_it_cant_read(self):
        b = save(character('lucia', **WORN), character('jason'), [vest_row('lucia')], [vest_row('jason')])
        s = fl.Save(b)
        s.set_text(M.SEC_INV, synth.code_section(M.SEC_INV, {}))
        self.assertEqual({c['key']: (c['vest']['state'], c['vest']['owned']) for c in P.read(s.build())['characters']},
                         {'lucia': ('unknown', None), 'jason': ('unknown', None)})


class Apply(unittest.TestCase):
    def test_the_vest_edit_gives_the_vest_its_armour_and_leaves_it_off(self):
        b = save(character('lucia'), character('jason', armour=60.0, top=150.0, cached=True), [vest_row('lucia')], [vest_row('jason')])
        out, log = P.apply(b, {'lucia': {'vest': True}, 'jason': {'vest': True}})
        self.assertEqual(log, [{'what': 'world', 'label': 'Vest (Lucia)', 'from': 0.0, 'to': 150.0}])   # Jason's vest has armour already
        before, after = synth.sections(b), synth.sections(out)
        self.assertEqual(before[M.SEC_INV], after[M.SEC_INV])                     # EquippedFlags as it was
        self.assertEqual(before[P.CHAR], after[P.CHAR])
        old, new = (fl.payload(x[P.LOOKS], P.LOOKS)[P.K_OUTFITS] for x in (before, after))
        old[1][P.K_PARTS][1][P.K_ARMOUR] = old[1][P.K_PARTS][1][P.K_MAX] = 150.0
        old[1][P.K_CACHED] = True
        self.assertEqual(new, old)                                                # part 1 and the flag only: the outfit as it was
        self.assertIn(b'"$0x45b925e3":150.000000,"$0x9f8e2fa0":150.000000', after[P.LOOKS])
        self.assertEqual(states(out), {'lucia': {'state': 'stored', 'armour': 150.0, 'max': 150.0, 'owned': True},
                                       'jason': {'state': 'stored', 'armour': 60.0, 'max': 150.0, 'owned': True}})
        self.assertEqual(P.apply(out, {'lucia': {'vest': True}}), (out, []))        # the same edit again: nothing to do

    def test_nothing_to_do_for_a_vest_with_armour(self):
        b = save(character('lucia', outfit=[P.VEST['lucia']], **WORN), character('jason', armour=12.5, top=150.0, cached=True),
                 [vest_row('lucia', True)], [vest_row('jason')])
        self.assertEqual({k: v['state'] for k, v in states(b).items()}, {'lucia': 'worn', 'jason': 'stored'})
        self.assertEqual(P.apply(b, {'lucia': {'vest': True}, 'jason': {'vest': True}}), (b, []))

    def test_refusals_leave_the_save_alone(self):
        b = save(character('lucia'), character('jason', **WORN), [], [vest_row('jason', True)])   # Jason: equipped, not in the outfit
        for edit, code in (({'lucia': {'vest': True}}, 'no_vest'), ({'jason': {'vest': True}}, 'layout_changed')):
            with self.subTest(code), self.assertRaises(fl.FeatureError) as e:
                P.apply(b, edit)
            self.assertEqual(str(e.exception), code)


if __name__ == '__main__':
    unittest.main()
