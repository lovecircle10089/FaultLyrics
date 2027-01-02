"""Read-only desktop track lookup and bounded, local timed-text cache."""

import json, os, sqlite3, time, math, hashlib, threading
from pathlib import Path
from contextlib import closing

base = Path(os.environ.get("LOCALAPPDATA", Path.home()))
library = base / "NetEase/CloudMusic/Library/webdb.dat"
store = base / "FaultLyrics/lyrics-v1.sqlite"
lock = threading.Lock()


def direct(key, norm, singers, end=0):
    if not library.is_file() or not key[1]:
        return
    title, artist = key
    target = norm(title)
    who = norm(artist)
    names = singers(artist)
    deadline = time.monotonic() + 0.08
    try:
        with closing(sqlite3.connect(library.as_uri() + "?mode=ro", uri=True, timeout=0.04)) as db:
            db.execute("pragma query_only=on")
            db.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
            for sql in (
                "select jsonStr from historyTracks order by playtime desc limit 48",
                "select jsonStr from dbTrack order by rowid desc limit 300",
            ):
                try:
                    for (raw,) in db.execute(sql):
                        if time.monotonic() > deadline:
                            return
                        try:
                            obj = json.loads(raw)
                            name = obj["name"]
                            if norm(name) != target:
                                continue
                            by = "/".join(a["name"] for a in obj["artists"])
                            duration = float(obj["duration"]) / 1000
                            sid = int(obj["id"])
                            if not (0 < duration < 86400 and sid > 0) or (end and abs(duration - end) > 5):
                                continue
                            if not who or (norm(by) != who and names != singers(by)):
                                continue
                            album = (obj.get("album") or {}).get("name", "")
                            return sid, (True, duration, name, by, f"{album} · 网易云 {sid}")
                        except (KeyError, ValueError, AttributeError, TypeError, OverflowError):
                            continue
                except sqlite3.Error:
                    continue
    except (OSError, sqlite3.Error):
        pass


def cachekey(source, key):
    return hashlib.sha256(json.dumps([source, *key], ensure_ascii=False).encode()).hexdigest()


def read(source, key, end):
    if not store.is_file():
        return
    try:
        with closing(sqlite3.connect(store.as_uri() + "?mode=ro", uri=True, timeout=0.08)) as db:
            row = db.execute(
                "select data from lyrics where id=? and stamp>?",
                (cachekey(source, key), time.time() - 30 * 86400),
            ).fetchone()
            if not row:
                return
            data = json.loads(row[0])
            out = []
            for ok, duration, name, artist, album, rows in data:
                if (
                    type(ok) != bool
                    or not all(isinstance(x, str) for x in (name, artist, album))
                    or not 0 <= duration < 86400
                    or not rows
                ):
                    return
                if not all(math.isfinite(t) and isinstance(text, str) for t, text in rows):
                    return
                out.append((ok, duration, name, artist, album, [(t, text) for t, text in rows]))
            if any(x[0] and (not end or not x[1] or abs(x[1] - end) <= 5) for x in out):
                return out
    except Exception:
        return


def save(source, key, items):
    if not any(i[0] for i in items):
        return
    try:
        raw = json.dumps(items, ensure_ascii=False, allow_nan=False)
        if len(raw) > 500000:
            return
        with lock:
            store.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(store, timeout=0.3)) as db, db:
                db.execute("create table if not exists lyrics(id text primary key, stamp real, data text)")
                db.execute(
                    "insert or replace into lyrics values(?,?,?)", (cachekey(source, key), time.time(), raw)
                )
                db.execute(
                    "delete from lyrics where stamp<? or id in (select id from lyrics order by stamp desc limit -1 offset 160)",
                    (time.time() - 30 * 86400,),
                )
    except Exception:
        pass
