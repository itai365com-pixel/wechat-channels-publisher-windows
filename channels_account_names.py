"""Store a video's channel nickname separately from its publishing account key."""
from collections import Counter
import hashlib
import json
from pathlib import Path
import re

from publisher_lock import AccountLock
from publisher_preferences import write_local_json


ADD_ACCOUNT_ACTION = "添加账号"


def session_username(state):
    usernames = {
        entry["value"]
        for origin in state.get("origins", [])
        if origin.get("origin") == "https://channels.weixin.qq.com"
        for entry in origin.get("localStorage", [])
        if entry.get("name") == "finder_username" and isinstance(entry.get("value"), str) and entry["value"]
    }
    return next(iter(usernames)) if len(usernames) == 1 else ""


def _session_identity(account_file):
    raw = account_file.read_bytes()
    username = session_username(json.loads(raw))
    if username:
        return username, "finder:" + hashlib.sha256(username.encode("utf-8")).hexdigest()
    return "", "session:" + hashlib.sha256(raw).hexdigest()


def embedded_binding(root, alias):
    key = hashlib.sha256(alias.encode("utf-8")).hexdigest()
    return root / ".local/gui/webview2" / key / "account.json"


def embedded_username(root, alias):
    try:
        username = json.loads(embedded_binding(root, alias).read_text(encoding="utf-8"))["finder_username"]
        return username if isinstance(username, str) else ""
    except (OSError, ValueError, KeyError, TypeError):
        return ""


def saved_account_aliases(root):
    cookies = root / "cookies"
    aliases = {p.stem[len("tencent_"):] for p in cookies.glob("tencent_*.json") if p.is_file()}
    if embedded_username(root, "creator"):
        aliases.add("creator")
    return sorted(aliases)


def save_new_account(root, alias, state, nickname):
    if not re.fullmatch(r"channel-[0-9a-f]{32}", alias):
        raise ValueError("添加账号需要新的本地账号编号。")
    username = session_username(state)
    if not username:
        raise RuntimeError("未能识别扫码登录的视频号，未保存新账号。")
    cookies = root / "cookies"
    account_file = cookies / f"tencent_{alias}.json"
    lock = AccountLock(root / ".local/gui/account-locks", "wechat-channels-account-registration").acquire()
    try:
        if account_file.exists():
            raise RuntimeError("本地账号编号已存在，请重新添加。")
        for existing in saved_account_aliases(root):
            existing_file = cookies / f"tencent_{existing}.json"
            try:
                external, _ = _session_identity(existing_file)
            except (OSError, ValueError, AttributeError, TypeError):
                external = ""
            if username == (external or embedded_username(root, existing)):
                raise RuntimeError("这个视频号已经添加，请从账号下拉框切换。")
        name = _clean_name(nickname)
        if name:
            identity = "finder:" + hashlib.sha256(username.encode("utf-8")).hexdigest()
            write_local_json(account_file.with_suffix(".profile"), {"nickname": name, "session_key": identity})
        write_local_json(account_file, state)
        return account_file
    finally:
        lock.release()


def _clean_name(value):
    name = " ".join(value.split()) if isinstance(value, str) else ""
    return name if len(name) <= 128 else ""


def read_account_name(account_file):
    account_file = Path(account_file)
    try:
        profile = json.loads(account_file.with_suffix(".profile").read_text(encoding="utf-8"))
        _, session_key = _session_identity(account_file)
        if profile.get("session_key") == session_key:
            return _clean_name(profile.get("nickname"))
    except (OSError, ValueError, AttributeError, TypeError):
        pass
    return ""


def remember_account_name(account_file, nickname, *, finder_username=""):
    name = _clean_name(nickname)
    if not name:
        return False
    account_file = Path(account_file)
    username, session_key = _session_identity(account_file)
    if username and finder_username and username != finder_username:
        return False
    write_local_json(account_file.with_suffix(".profile"), {"nickname": name, "session_key": session_key})
    return True


def name_from_auth_data(payload):
    if not isinstance(payload, dict) or payload.get("errCode") != 0:
        return "", ""
    data = payload.get("data")
    profile = data.get("finderUser") if isinstance(data, dict) else None
    if not isinstance(profile, dict):
        return "", ""
    username = profile.get("finderUsername")
    return _clean_name(profile.get("nickname")), username if isinstance(username, str) else ""


def account_labels(aliases, cookies):
    names = {alias: read_account_name(cookies / f"tencent_{alias}.json") or alias for alias in aliases}
    counts = Counter(names.values())
    labels = {}
    for alias, name in names.items():
        label = f"{name}（{alias}）" if counts[name] > 1 else name
        while label in labels.values():
            label = f"{label}（{alias}）"
        labels[alias] = label
    return labels
