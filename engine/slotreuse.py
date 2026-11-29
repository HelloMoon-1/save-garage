"""Local save reuse. Pin the received originals separately from the editable library."""
import hashlib
import json
import os
import re
import shutil
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path


def digest(path):
    result = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            result.update(chunk)
    return result.hexdigest()


def tree_hash(folder):
    files = sorted(p for p in folder.rglob('*') if p.is_file())
    return hashlib.sha256(json.dumps([(p.relative_to(folder).as_posix(), digest(p)) for p in files]).encode()).hexdigest()


def identity(lib, entry, owner, title):
    with closing(sqlite3.connect((lib / 'Transfer-Metadata/metadata.db').resolve().as_uri() + '?mode=ro', uri=True)) as db:
        records = db.execute(
            'SELECT s.last_modified_time,s.size,s.bu_size,s.format_type,u.account_id,d.actual_size,d.transfer_size,d.path '
            'FROM users_savedata_tbl s JOIN user_info_tbl u ON u.user_id=s.user_id '
            'JOIN dir_entry_info_tbl d ON d.id=? WHERE s.user_id=? AND s.title_id=?',
            (entry, int(owner, 16), title)).fetchall()
    if len(records) == 1 and records[0][0] and records[0][0] > 0 and records[0][4] and records[0][-1].strip('/').split('/')[-1] == title:
        return list(records[0])
    return None


def remember_download(sess, entry, owner, title):
    lib = sess / 'lib'
    stamp = identity(lib, entry, owner, title)
    if stamp:
        manifest = json.loads((lib / 'Transfer-Metadata' / str(entry) / 'manifest.json').read_text('utf-8'))
        (sess / 'orig/download.json').write_text(json.dumps({'stamp': stamp, 'manifest': manifest}), 'utf-8')


def invalidate_group(sess, owner, title):
    marker = sess.parent.parent / 'slot-cache' / owner / title / 'transfer-started'
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.touch()


def reuse_entry(lib, entry, path):
    lib = Path(lib)
    parts = path.strip('/').split('/')
    if len(parts) != 5 or parts[:2] != ['user','home'] or parts[3] != 'savedata_prospero':
        return False
    owner, title = parts[2], parts[-1]
    if not re.fullmatch('[0-9a-fA-F]{8}', owner) or not re.fullmatch('PPSA[0-9]{5}', title):
        return False
    try:
        stamp = identity(lib, entry, owner, title)
    except (sqlite3.Error, OSError, ValueError):
        return False
    if not stamp:
        return False
    barrier = lib.parent.parent.parent / 'slot-cache' / owner / title / 'transfer-started'
    cutoff = barrier.stat().st_mtime_ns if barrier.exists() else 0
    for marker in sorted(lib.parent.parent.glob('????????-??????/orig/download.json'), reverse=True):
        try:
            if marker.stat().st_mtime_ns <= cutoff:
                continue
            snapshot = json.loads(marker.read_text('utf-8'))
            if snapshot['stamp'] != stamp:
                continue
            manifest = snapshot['manifest']
            rows = manifest[str(entry)]['files']
            names = {row['file'] for row in rows}
            if not names or len(names) != len(rows) or names != {p.name for p in marker.parent.glob('sdimg_*')}:
                continue
            with tempfile.TemporaryDirectory(dir=lib) as tmp:
                staged = Path(tmp) / title
                staged.mkdir()
                for row in rows:
                    name = row['file']
                    if not re.fullmatch(r'sdimg_[A-Za-z0-9_]+', name) or row['path'] != path.rstrip('/') + '/' + name:
                        break
                    cached = staged / name
                    shutil.copyfile(marker.parent / name, cached)
                    if cached.stat().st_size != row['size'] or digest(cached) != row['sha256']:
                        break
                else:
                    transfer = lib / 'Transfer-Metadata' / str(entry)
                    dest = lib / 'Saves' / owner / title
                    if dest.exists():
                        return False
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    transfer.mkdir(parents=True, exist_ok=True)
                    staged.rename(dest)
                    (transfer / 'manifest.json').write_text(json.dumps(manifest), 'utf-8')
                    return True
        except (ValueError, KeyError, OSError, TypeError):
            continue
    return False


def scope(sess, owner, title, name):
    if (not re.fullmatch('[0-9a-fA-F]{8}', owner) or not re.fullmatch('PPSA[0-9]{5}', title)
            or not re.fullmatch(r'sdimg_(?:SAVEDATASARC[0-9]+|sce_sdmemory)', name)):
        raise ValueError('invalid cache scope')
    return sess.parent.parent / 'slot-cache' / owner / title / name


def remember_pair(cache, image, folder, account):
    encrypted = digest(image)
    plain = tree_hash(folder)
    cache.mkdir(parents=True, exist_ok=True)
    dest = cache / encrypted
    with tempfile.TemporaryDirectory(dir=cache) as temp:
        valid = (dest / 'proof').is_file() and (dest / 'image').is_file() and (
            (dest / 'proof').read_text('ascii') == plain and tree_hash(dest / 'dec') == plain
            and digest(dest / 'image') == encrypted)
        if not valid:
            work = Path(temp) / 'pair'
            work.mkdir()
            shutil.copytree(folder, work / 'dec')
            shutil.copyfile(image, work / 'image')
            (work / 'proof').write_text(plain, 'ascii')
            if dest.exists():
                dest.rename(Path(temp) / 'stale')
            work.rename(dest)
        link = Path(temp) / 'index'
        link.write_text(encrypted, 'ascii')
        os.replace(link, cache / (account + '-' + plain))


def cached_dec(cache, image, dest):
    key = digest(image)
    folder = cache / key / 'dec'
    if not folder.is_dir() or dest.exists():
        return False
    if tree_hash(folder) != (folder.parent / 'proof').read_text('ascii'):
        return False
    dest.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        staged = Path(tmp) / 'dec'
        shutil.copytree(folder, staged)
        staged.rename(dest)
    return True


def cached_image(cache, folder, account):
    plain = tree_hash(folder)
    index = cache / (account + '-' + plain)
    if index.is_file():
        key = index.read_text('ascii')
        if re.fullmatch('[0-9a-f]{64}', key):
            image = cache / key / 'image'
            proof = image.parent / 'proof'
            if image.is_file() and proof.is_file() and proof.read_text('ascii') == plain and digest(image) == key:
                return image
    return None
