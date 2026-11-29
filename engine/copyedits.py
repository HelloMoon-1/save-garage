# Save Garage - Copyright (C) 2026 NotHGM - GNU GPL v3 with the additional terms in NOTICE; see LICENSE.
"""Copy the edits made on one save to other saves (GitHub issue #27).

An edit names a place in its own save: a money row, an ammo row, a stat's row and table indices. The same thing sits
somewhere else in another save, so each edit is matched by what it is, not where it was:

  * money: the same account or wallet (bank, Family Savings, a character's cash), set to the same amount, at most what
    that save allows. The bank's extra stacks and the BuckMe limit fix go along only where that save has them.
  * ammo: the same ammo type for the same character, at most its full load in that save. A type the character doesn't
    carry there is left out.
  * stats: the same stat (its base, qualifier and owner hashes), set to the same value.
  * World and Completion choices ("12:00", "full", "all", a level) and guns the other save can still take (by id) are
    copied as they are; a part that save can't take is left out.
  * Save data browser edits (raw) are not copied: they name one save's own structure.

Before returning, each save's edits are applied to a copy of it (savedit.apply, nothing written). If that fails, every
part is tried on its own and the parts that fail are left out, each with the reason.
"""
import copy

import money
import savedit

PARTS = ('money', 'ammo', 'stats', 'world', 'completion', 'guns')


def _stat_index(b):
    groups, tables = savedit.stat_rows(savedit.section(b, money.SEC_STAT))
    where = {}
    for g, G in groups.items():
        for r in range(len(G['value'])):
            key = (g, tables['base'][G['base'][r]], tables['qual'][G['qual'][r]], tables['owner'][G['owner'][r]])
            where[key] = r
    return groups, tables, where


def _label(ch, fallback):
    return (ch.get('label') if isinstance(ch, dict) else None) or fallback


def _money(src, dst, changes, skipped):
    s_items, d_items = money.scan(src)['items'], money.scan(dst)['items']
    out = []
    for ch in changes or []:
        it = next((x for x in s_items if x['inv'] == ch.get('inv') and x['idx'] == ch.get('idx')), None)
        if not it or it['kind'] == 'other':
            skipped.append({'part': 'money', 'label': _label(ch, 'Money'), 'why': 'not_found'})
            continue
        dt = next((x for x in d_items if x['kind'] == it['kind'] and x['inv'] == it['inv']), None)
        if not dt:
            skipped.append({'part': 'money', 'label': _label(ch, 'Money'), 'why': 'not_in_save'})
            continue
        nc = {'inv': dt['inv'], 'idx': dt['idx'], 'value': dt['value'], 'newValue': int(round(ch['newValue'])),
              'label': _label(ch, '')}
        if ch.get('stacks') and dt.get('maxStacks', 0) > dt.get('max', 0):
            nc['stacks'] = True
        if ch.get('repair') and dt.get('foreignBoxes'):
            nc['repair'] = True
        lim = dt.get('maxStacks') if nc.get('stacks') else dt.get('max')
        if lim is not None:
            nc['newValue'] = min(nc['newValue'], lim)
        if nc['newValue'] == dt['value'] and not nc.get('repair') and not dt.get('stuck'):
            continue                                            # that save already has this amount
        out.append(nc)
    return out


def _ammo(src, dst, changes, skipped):
    s_rows = savedit.ammo(savedit.section(src, money.SEC_INV))
    d_rows = savedit.ammo(savedit.section(dst, money.SEC_INV))
    out = []
    for ch in changes or []:
        a = next((x for x in s_rows if x['inv'] == ch.get('inv') and x['idx'] == ch.get('idx')), None)
        d = a and next((x for x in d_rows if x['inv'] == a['inv'] and x['type'] == a['type']), None)
        if not d:
            skipped.append({'part': 'ammo', 'label': _label(ch, 'Ammo'), 'why': 'not_carried'})
            continue
        nv = min(int(round(ch['newValue'])), d['max'])
        if nv == d['value']:
            continue
        out.append({'inv': d['inv'], 'idx': d['idx'], 'value': d['value'], 'newValue': nv, 'label': _label(ch, d['label'])})
    return out


def _stats(src, dst, changes, skipped):
    if not changes:
        return []
    sg, st, _ = _stat_index(src)
    dg, dt, dw = _stat_index(dst)
    out = []
    for ch in changes:
        g, r = ch.get('group'), int(ch.get('row', -1))
        G = sg.get(g)
        if not G or not 0 <= r < len(G['value']):
            skipped.append({'part': 'stats', 'label': _label(ch, 'Stat'), 'why': 'not_found'})
            continue
        key = (g, st['base'][G['base'][r]], st['qual'][G['qual'][r]], st['owner'][G['owner'][r]])
        dr = dw.get(key)
        if dr is None:
            skipped.append({'part': 'stats', 'label': _label(ch, 'Stat'), 'why': 'not_in_save'})
            continue
        D = dg[g]
        if savedit.is_protected(g, D['base'][dr]):
            continue
        if savedit._same(D['type'], D['value'][dr], savedit.coerce(D['type'], ch['newValue'])):
            continue
        out.append({'group': g, 'row': dr, 'base': D['base'][dr], 'qual': D['qual'][dr], 'owner': D['owner'][dr],
                    'value': D['value'][dr], 'newValue': ch['newValue'], 'label': _label(ch, '')})
    return out


def _guns(dst, choice, skipped):
    if not choice:
        return {}
    import guns
    offered = {c['key']: {g['id'] for g in c.get('offered') or []} for c in (guns.read(dst).get('characters') or [])}
    out = {}
    for who, ids in choice.items():
        keep = [i for i in (ids or []) if i in offered.get(who, set())]
        if len(keep) < len(ids or []):
            skipped.append({'part': 'guns', 'label': 'Guns (%s)' % who.capitalize(), 'why': 'not_offered',
                            'count': len(ids) - len(keep)})
        if keep:
            out[who] = keep
    return out


def _try(dst, edits):
    """None when savedit.apply takes these edits on that save, else the refusal's code."""
    try:
        savedit.apply(dst, edits)
        return None
    except money.SaveError as e:
        return str(e) or 'refused'
    except Exception as e:                                   # anything else: the part is left out, never the save broken
        return type(e).__name__


def translate(src, dst, edits):
    """edits as /api/patch takes them, made on the save `src` (bytes) -> (the same edits for the save `dst`, skipped).
    skipped: [{part, label, why}] for each edit or part left out."""
    skipped = []
    out = {'money': _money(src, dst, edits.get('money'), skipped),
           'ammo': _ammo(src, dst, edits.get('ammo'), skipped),
           'stats': _stats(src, dst, edits.get('stats'), skipped)}
    if edits.get('world'):
        out['world'] = copy.deepcopy(edits['world'])
    if edits.get('completion'):
        out['completion'] = copy.deepcopy(edits['completion'])
    g = _guns(dst, edits.get('guns'), skipped)
    if g:
        out['guns'] = g
    for c in edits.get('raw') or []:
        skipped.append({'part': 'raw', 'label': _label(c, 'Save data'), 'why': 'raw'})
    if _try(dst, out) is None:
        return out, skipped
    # something doesn't fit that save: try each part on its own and leave out the ones it refuses
    pieces = [('money', i) for i in range(len(out['money']))] + [('ammo', i) for i in range(len(out['ammo']))]
    pieces += [('stats', None)] if out['stats'] else []
    pieces += [('world', k) for k in (out.get('world') or {})] + [('completion', k) for k in (out.get('completion') or {})]
    pieces += [('guns', None)] if out.get('guns') else []
    bad = []
    for part, k in pieces:
        if part in ('money', 'ammo'):
            one = {part: [out[part][k]]}
        elif part in ('world', 'completion'):
            one = {part: {k: out[part][k]}}
        else:
            one = {part: out[part]}
        why = _try(dst, one)
        if why:
            bad.append((part, k, why))
    for part, k, why in sorted(bad, key=lambda x: (x[0], -(x[1] if isinstance(x[1], int) else 0))):
        if part in ('money', 'ammo'):
            ch = out[part].pop(k)
            skipped.append({'part': part, 'label': _label(ch, part.capitalize()), 'why': why})
        elif part in ('world', 'completion'):
            out[part].pop(k, None)
            skipped.append({'part': part, 'label': k, 'why': why})
        else:
            out.pop(part, None) if part == 'guns' else out.__setitem__(part, [])
            skipped.append({'part': part, 'label': part, 'why': why})
    for part in ('world', 'completion'):
        if part in out and not out[part]:
            out.pop(part)
    if _try(dst, out) is not None:
        raise money.SaveError('copy_failed')
    return out, skipped


def count(edits):
    """How many changes an edits dict holds, counted the way the page counts them."""
    n = len(edits.get('money') or []) + len(edits.get('ammo') or []) + len(edits.get('stats') or [])
    for k, v in (edits.get('world') or {}).items():
        n += sum(len(c or {}) for c in v.values()) if k in ('levels', 'growth') and isinstance(v, dict) else \
            len(v or {}) if k in ('lucia', 'jason') and isinstance(v, dict) else 1
    n += len(edits.get('completion') or {})
    n += sum(len(v or []) for v in (edits.get('guns') or {}).values())
    return n
