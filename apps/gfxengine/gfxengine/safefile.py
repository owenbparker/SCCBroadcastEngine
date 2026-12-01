"""Saving and reading the engine's JSON files so that a crash, a power cut or a
full disk can't stop the engine from starting, and nothing is ever lost.

write_json / write_text: written to <file>.tmp, flushed to the disk, then put
in place, so the file is always either the old one or the new one (never an
empty or half-written one, which is what a power cut used to leave behind:
"JSONDecodeError: Expecting value: line 1 column 1").

read_json: when the file is empty or broken, it's copied aside first
(<file>.broken-<date>, never deleted) and the newest good copy is put back:
<file>.tmp (a save that didn't finish), <file>.bak (the copy kept when it was
last read fine), then the same file in the newest data/_backups/ folder.
"""

import json
import os
import shutil
import threading
import time

from .log import log


def _sync(f):
    f.flush()
    try:
        os.fsync(f.fileno())
    except OSError:
        pass


_locks = {}
_locks_lock = threading.Lock()


def _lock_for(path):
    key = os.path.normcase(os.path.abspath(path))
    with _locks_lock:
        return _locks.setdefault(key, threading.Lock())


def write_text(path, text, newline=None, sync=False):
    """sync: flushed all the way to the disk first (slow on Windows: only for
    the files that hold the user's work - graphics, teams, settings)."""
    # (one save of a file at a time: two at once shared <file>.tmp, and one
    # could put the other's half-written file in place - an empty project.json)
    with _lock_for(path):
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline=newline) as f:
            f.write(text)
            if sync:
                _sync(f)
        os.replace(tmp, path)


def write_json(path, data, sync=False, **dumps):
    write_text(path, json.dumps(data, **dumps), sync=sync)


def _text(path):
    try:
        with open(path, encoding="utf-8-sig", newline="") as f:
            text = f.read()
    except (OSError, UnicodeDecodeError):
        return None
    # (a power cut can leave a file of nothing but zero bytes)
    return text if text.replace("\x00", "").strip() else None


def _json_parser(want):
    def parse(text):
        data = json.loads(text)
        return data if want is None or isinstance(data, want) else None
    return parse


def _parse(path, parser):
    """parser(the file's text), or None when it's missing, empty or broken."""
    text = _text(path)
    if text is None:
        return None
    try:
        return parser(text)
    except Exception:
        return None


def _backup_copies(path):
    """The same file in data/_backups/<newest first>/... (SCC Broadcast Engine)."""
    data_dir = os.environ.get("SCCBE_DATA")
    if not data_dir:
        return []
    try:
        rel = os.path.relpath(os.path.abspath(path), os.path.abspath(data_dir))
    except ValueError:
        return []
    if rel.startswith(".."):
        return []
    root = os.path.join(data_dir, "_backups")
    try:
        folders = [os.path.join(root, d) for d in os.listdir(root) if os.path.isdir(os.path.join(root, d))]
    except OSError:
        return []
    folders.sort(key=lambda d: os.path.getmtime(d), reverse=True)
    return [os.path.join(d, rel) for d in folders]


def _set_aside(path):
    """Copies a broken file to <file>.broken-<date> (once per broken version)."""
    try:
        stamp = time.strftime("%Y-%m-%d_%H%M%S", time.localtime(os.path.getmtime(path)))
        dest = f"{path}.broken-{stamp}"
        if not os.path.exists(dest):
            shutil.copy2(path, dest)
        return dest
    except OSError:
        return None


def keep_good_copy(path):
    """<file>.bak: a copy of a file that was just read fine."""
    try:
        shutil.copy2(path, path + ".bak")
    except OSError:
        pass


def read_file(path, parser, default=None, keep_copy=False, write_back=None, what=None):
    """parser(text) of the file at path. A missing file gives default. An
    empty or broken one (parser raises or returns None) is set aside and the
    newest good copy is put back with write_back(path, data) (see the top of
    the file); when there's none, default (the broken file stays as it is)."""
    if not os.path.exists(path):
        return default
    data = _parse(path, parser)
    if data is not None:
        if keep_copy:
            keep_good_copy(path)
        return data
    aside = _set_aside(path)
    name = what or os.path.basename(path)
    for cand in [path + ".tmp", path + ".bak"] + _backup_copies(path):
        data = _parse(cand, parser)
        if data is None:
            continue
        try:
            if write_back:
                write_back(path, data)
            else:
                shutil.copyfile(cand, path)
        except OSError:
            pass
        log(f"{name} was empty or broken, so it was put back from {cand}"
            + (f" (the broken one is kept as {aside})" if aside else ""), "error")
        return data
    log(f"{name} ({path}) is empty or broken and there's no good copy to put back"
        + (f"; it's kept as {aside}" if aside else ""), "error")
    return default


def read_json(path, default=None, want=dict, keep_copy=False, check=None, what=None):
    """The JSON in path (see read_file). check(data) -> bool can turn down a
    copy that reads but isn't right."""
    base = _json_parser(want)

    def parser(text):
        data = base(text)
        return data if data is not None and (check is None or check(data)) else None
    return read_file(path, parser, default, keep_copy,
                     lambda p, d: write_json(p, d, sync=True, indent=1), what)


def is_broken(path, want=dict):
    """True when the file is there but isn't readable JSON."""
    return os.path.exists(path) and _parse(path, _json_parser(want)) is None
