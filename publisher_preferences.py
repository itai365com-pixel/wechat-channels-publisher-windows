"""Local publishing preferences; never write to a source table."""
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile


COLLECTION_HISTORY_LIMIT = 3


def write_local_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, suffix='.tmp', delete=False) as stream:
        temp = Path(stream.name)
    try:
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _recent_collection_names(values):
    names = []
    for value in values:
        if isinstance(value, str):
            name = value.strip()
            if name and name not in names:
                names.append(name)
                if len(names) == COLLECTION_HISTORY_LIMIT:
                    break
    return names


def _batch_collection_names(folder):
    def last_updated(path):
        try:
            return path.stat().st_mtime_ns
        except OSError:
            return 0

    for path in sorted(folder.glob('*.json'), key=last_updated, reverse=True):
        try:
            batch = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        if isinstance(batch, dict) and isinstance(batch.get('options'), dict):
            yield batch['options'].get('collection')


def load_collection_history(path):
    try:
        history = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return _recent_collection_names(_batch_collection_names(path.parent / 'batches'))
    except (OSError, ValueError):
        return []
    return _recent_collection_names(history) if isinstance(history, list) else []


def remember_collection_name(path, name):
    previous = load_collection_history(path)
    history = _recent_collection_names([name, *previous])
    if history != previous or not path.exists():
        write_local_json(path, history)
    return history


def load_batch_paths(path):
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    return {k: raw[k] for k in ('folder', 'table', 'table_dir', 'sheet')
            if isinstance(raw.get(k), str)}


def remember_batch_paths(path, folder, table, sheet):
    old = load_batch_paths(path)
    data = dict(old)
    if folder and Path(folder).is_dir():
        data['folder'] = str(Path(folder).resolve())
    if table and Path(table).is_file():
        table = Path(table).resolve()
        data.update(table=str(table), table_dir=str(table.parent), sheet=sheet)
    elif not table:
        data.update(table='', sheet='')
    if data != old:
        write_local_json(path, data)
    return data


def first_directory(*paths):
    return next((str(Path(p)) for p in paths if p and Path(p).is_dir()), str(Path.home()))
