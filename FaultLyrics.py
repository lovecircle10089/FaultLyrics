import sys, re, time, asyncio, threading, bisect, json, math
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.parse import urlencode
from PySide6.QtCore import Qt, QTimer, QPointF, QRectF, Signal
from PySide6.QtWidgets import (
    QApplication,
    QWidget,
    QVBoxLayout,
    QLabel,
    QPushButton,
    QCheckBox,
    QSpinBox,
    QFileDialog,
    QMessageBox,
)
from PySide6.QtGui import QPainter, QFont, QFontMetricsF, QPainterPath, QColor, QPen
from winrt.windows.media.control import (
    GlobalSystemMediaTransportControlsSessionManager as Manager,
    GlobalSystemMediaTransportControlsSessionPlaybackStatus as Status,
)

clock = time.monotonic


def parse(raw):
    out = {}
    offset = re.search(r"\[offset:([+-]?\d+)\]", raw, re.I)
    for row in raw.splitlines():
        stamps = list(re.finditer(r"\[(\d+):(\d+(?:\.\d+)?)\]", row))
        for s in stamps:
            t = int(s[1]) * 60 + float(s[2]) - (int(offset[1]) / 1000 if offset else 0)
            text = row[stamps[-1].end() :].strip()
            if not out.get(t):
                out[t] = text
    return sorted(out.items()) if any(out.values()) else []


def title_key():
    import ctypes as c

    user = c.windll.user32
    buf = c.create_unicode_buffer(1024)
    h = 0
    while True:
        h = user.FindWindowExW(0, h, "OrpheusBrowserHost", None)
        if not h:
            return None
        user.GetWindowTextW(h, buf, len(buf))
        if " - " in buf.value:
            return tuple(buf.value.rsplit(" - ", 1))


def identify(app):
    name = norm(app)
    if any(x in name for x in ("qqmusic", "qq音乐", "tencentmusic")):
        return 1
    if any(x in name for x in ("cloudmusic", "neteasemusic", "网易云音乐")):
        return 2
    if any(
        x in name
        for x in (
            "spotify",
            "kugou",
            "kuwo",
            "applemusic",
            "zunemusic",
            "foobar2000",
            "musicbee",
            "aimp",
            "酷狗",
            "酷我",
        )
    ):
        return 3
    return 0


def qq_title():
    import ctypes as c, psutil

    u = c.windll.user32
    ids = {
        p.pid
        for p in psutil.process_iter(["name"])
        if (p.info["name"] or "").lower() in ("qqmusic.exe", "qqmusicplayer.exe")
    }
    if not ids:
        return None
    hits = []

    @c.WINFUNCTYPE(c.c_int, c.c_void_p, c.c_void_p)
    def visit(hwnd, _):
        h = c.c_void_p(hwnd)
        pid = c.c_ulong()
        u.GetWindowThreadProcessId(h, c.byref(pid))
        if pid.value not in ids:
            return 1
        buf = c.create_unicode_buffer(512)
        u.GetWindowTextW(h, buf, len(buf))
        text = re.sub(
            r"^(?:QQ音乐|QQMusic)\s*[-|:]\s*|\s*[-|]\s*(?:QQ音乐|QQMusic)$", "", buf.value.strip(), flags=re.I
        )
        if " - " in text:
            parts = tuple(s.strip() for s in text.rsplit(" - ", 1))
            if all(parts):
                hits.append(parts)
        return 1

    u.EnumWindows(visit, 0)
    return hits[0] if hits else None


def title_watch(ui):
    while True:
        mode = ui.playerMode
        try:
            qq = qq_title() if mode in (0, 1) else None
            net = title_key() if mode in (0, 2) else None
            ui.titleSignal.emit((mode, qq, net))
        except Exception:
            pass
        time.sleep(0.35 if mode != 3 and clock() >= ui.sessionUntil else 0.85)


def select_session(manager, mode):
    current = manager.get_current_session()
    if mode == 3:
        return current
    ranked = []
    for s in manager.get_sessions():
        try:
            app = s.source_app_user_model_id
            kind = identify(app)
            if not kind or mode and kind != mode:
                continue
            ranked.append(
                (
                    (
                        s.get_playback_info().playback_status == Status.PLAYING,
                        bool(current and current.source_app_user_model_id == app),
                    ),
                    s,
                )
            )
        except Exception:
            pass
    return max(ranked, key=lambda pair: pair[0])[1] if ranked else None


async def watch(ui):
    import winrt.runtime

    winrt.runtime.init_apartment(winrt.runtime.ApartmentType.MULTI_THREADED)
    while True:
        try:
            manager = await Manager.request_async()
            while True:
                mode = ui.playerMode
                session = select_session(manager, mode)
                if session:
                    m = await session.try_get_media_properties_async()
                    info = session.get_playback_info()
                    playing = info.playback_status == Status.PLAYING
                    rate = info.playback_rate or 1
                    pos = end = 0
                    try:
                        tl = session.get_timeline_properties()
                        pos = tl.position.total_seconds()
                        end = tl.end_time.total_seconds()
                        if playing and tl.last_updated_time.year > 2000:
                            delta = time.time() - tl.last_updated_time.timestamp()
                            if 0 < delta < end:
                                pos += delta * rate
                    except Exception:
                        pass
                    if m and m.title:
                        ui.media.emit(
                            (
                                mode,
                                session.source_app_user_model_id,
                                (
                                    (m.title.strip(), (m.artist or "").strip()),
                                    max(0, min(pos, end)),
                                    end,
                                    playing,
                                    rate,
                                ),
                            )
                        )
                await asyncio.sleep(0.32)
        except Exception as e:
            ui.media.emit("媒体会话不可用：" + str(e)[:70])
            await asyncio.sleep(3)


def norm(s):
    import unicodedata

    return "".join(c for c in unicodedata.normalize("NFKC", s or "").casefold() if c.isalnum())


def singers(s):
    return {
        norm(x) for x in re.split(r"[/,，、;；&]|\s+(?:feat\.?|ft\.?|and)\s+", s or "", flags=re.I) if norm(x)
    }


def candidates(key, alive):
    from urllib.error import HTTPError

    title, artist = key
    base = re.sub(r"\s*[（(【\[].*?[）)】\]]", "", title).strip() or title
    names = [v.strip() for v in re.split(r"[/、,，;；]", artist) if v.strip()]
    queries = [dict(track_name=title, artist_name=artist)]
    queries.extend(dict(track_name=base, artist_name=v) for v in names[:2])
    queries.append(dict(track_name=base))
    found = []
    seen = set()
    plain = False
    failed = False
    instrumental = False
    for query in dict.fromkeys(urlencode(q) for q in queries):
        if not alive():
            break
        try:
            req = Request(
                "https://lrclib.net/api/search?" + query,
                headers={"User-Agent": "FaultLyrics/11 (Windows desktop lyrics)"},
            )
            with urlopen(req, timeout=6) as r:
                items = json.load(r)
            if not isinstance(items, list):
                raise ValueError()
        except HTTPError as e:
            failed = e.code != 404
            if e.code == 429:
                break
            continue
        except Exception:
            failed = True
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            name = item.get("trackName") or ""
            who = item.get("artistName") or ""
            exact = norm(title) == norm(name)
            if not exact and not norm(name).startswith(norm(base)):
                continue
            same = bool(norm(artist) and (norm(artist) == norm(who) or singers(artist) & singers(who)))
            if not same and not exact:
                continue
            rows = parse(item.get("syncedLyrics") or "")
            if not rows:
                if same and exact:
                    plain |= bool(item.get("plainLyrics"))
                    instrumental |= bool(item.get("instrumental"))
                continue
            try:
                duration = int(float(item.get("duration") or 0))
            except (ValueError, TypeError, OverflowError):
                continue
            mark = (name, who, duration, tuple(rows))
            if mark in seen:
                continue
            seen.add(mark)
            found.append((exact and same, duration, name, who, item.get("albumName") or "", rows))
        if any(x[0] for x in found):
            break
    reason = (
        "网络或歌词服务异常，请重试"
        if failed
        else "仅找到纯文本，无时间戳"
        if plain
        else "曲库标记为纯音乐"
        if instrumental
        else "未找到同步歌词，可载入本地 LRC"
    )
    return found, reason


if __package__:
    from . import FastLyrics as fast
else:
    import FastLyrics as fast


def ncm_candidates(key, alive, preview=lambda rows: None, direct=None):
    def get(path, **params):
        with urlopen(
            "https://music.163.com/api/" + path + "?" + urlencode(params),
            timeout=3 if path == "song/lyric" else 5,
        ) as response:
            obj = json.load(response)
        if obj.get("code") != 200:
            raise OSError("服务未返回数据")
        return obj

    def load(sid, meta):
        if not alive():
            return None
        data = get("song/lyric", id=sid, lv=1, kv=1, tv=-1)
        rows = parse((data.get("lrc") or {}).get("lyric") or "")
        if len(rows) > 1 and not data.get("nolyric"):
            return (*meta, rows)

    if direct and alive():
        try:
            picked = load(*direct)
            if picked:
                return [picked], "direct"
        except Exception:
            pass
    title, artist = key
    matches = {}
    found = []
    failed = False
    for query in dict.fromkeys([(title + " " + artist.split("/")[0]).strip(), title]):
        if not alive():
            return [], ""
        try:
            songs = (get("search/get/web", s=query, type=1, limit=20, offset=0).get("result") or {}).get(
                "songs"
            ) or []
        except Exception:
            failed = True
            continue
        for song in songs:
            name = song.get("name") or ""
            who = "/".join(a["name"] for a in song.get("artists", []))
            same = bool(singers(artist) & singers(who) or (norm(artist) and norm(artist) == norm(who)))
            exact = norm(name) == norm(title)
            if not exact and not (same and norm(name).startswith(norm(title))):
                continue
            sid = int(song["id"])
            album = (song.get("album") or {}).get("name", "")
            matches[sid] = (
                same and exact,
                (song.get("duration") or 0) / 1000,
                name,
                who,
                f"{album} · 网易云 {sid}",
            )
        if any(x[0] for x in matches.values()):
            break
    from concurrent.futures import as_completed

    jobs = [
        workers.submit(load, sid, meta)
        for sid, meta in sorted(matches.items(), key=lambda pair: not pair[1][0])[:4]
        if alive()
    ]
    for job in as_completed(jobs):
        if not alive():
            break
        try:
            item = job.result()
        except Exception:
            failed = True
            continue
        if not item:
            continue
        found.append(item)
        if len(found) == 1:
            preview(found.copy())
    reason = (
        "网易云请求异常，请重试"
        if failed
        else "网易云未提供同步歌词，可切换 LRCLIB"
        if matches
        else "网易云未找到对应歌曲，可切换 LRCLIB"
    )
    return found, reason


from concurrent.futures import ThreadPoolExecutor

workers = ThreadPoolExecutor(max_workers=4)


def fetch(ui, key, token, source, end=0, retry=False):
    def alive():
        return ui.token == token

    def preview(rows):
        if alive():
            ui.result.emit(token, (rows, "preview"))

    try:
        cached = fast.read(source, key, end) if not retry else None
        if not alive():
            return
        if cached:
            result = (cached, "disk")
        else:
            direct = fast.direct(key, norm, singers, end) if source == 0 and not retry else None
            if not alive():
                return
            result = ncm_candidates(key, alive, preview, direct) if source == 0 else candidates(key, alive)
    except Exception:
        result = ([], "歌词数据解析失败，请重试")
    if alive():
        ui.result.emit(token, result)
        if result[0] and result[1] != "disk":
            fast.save(source, key, result[0])


from PySide6.QtCore import QRect
from PySide6.QtWidgets import QDialog


class AreaPicker(QDialog):
    def __init__(self, screen):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setCursor(Qt.CrossCursor)
        self.setGeometry(screen.geometry())
        self.anchor = None
        self.selection = QRect()

    def mousePressEvent(self, e):
        if e.button() == Qt.RightButton:
            self.reject()
            return
        self.anchor = e.position().toPoint()
        self.selection = QRect()
        self.update()

    def mouseMoveEvent(self, e):
        if self.anchor is not None:
            a, b = self.anchor, e.position().toPoint()
            self.selection = QRect(
                min(a.x(), b.x()), min(a.y(), b.y()), abs(a.x() - b.x()) + 1, abs(a.y() - b.y()) + 1
            ).intersected(self.rect())
            self.update()

    def mouseReleaseEvent(self, e):
        if self.anchor is None or e.button() != Qt.LeftButton:
            return
        self.mouseMoveEvent(e)
        self.anchor = None
        if self.selection.width() >= 100 and self.selection.height() >= 60:
            self.accept()

    def paintEvent(self, e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(8, 10, 20, 115))
        r = self.selection
        for num, old in enumerate(getattr(self, "existing", []), 1):
            p.setPen(QPen(QColor("#77ddd5"), 2))
            p.drawRect(old)
            p.drawText(old, Qt.AlignCenter, str(num))
        if r.isValid():
            p.setCompositionMode(QPainter.CompositionMode_Source)
            p.fillRect(r, QColor(10, 10, 20, 12))
            p.setPen(QPen(QColor("#ff7777"), 2))
            p.drawRect(r)
        label = f"拖动框选 · 至少 100 × 60 · Esc 取消     {r.width()} × {r.height()}"
        box = QRect((self.width() - 440) // 2, 18, 440, 40)
        p.fillRect(box, QColor("#191921"))
        p.setPen(Qt.white)
        p.drawText(box, Qt.AlignCenter, label)
        p.end()


if __package__:
    from .Playground import Playground
else:
    from Playground import Playground


class Layer(QWidget):
    game = None

    def __init__(self):
        super().__init__(
            None,
            Qt.Tool
            | Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.WindowTransparentForInput
            | Qt.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.frame = None

    def paintEvent(self, event):
        if self.game:
            self.game.begin(self.frames)
        elif not self.frame:
            return
        items = self.frames if self.game else (getattr(self, "frames", None) or [self.frame])
        self.spriteBudget = 8
        self.fragmentBudget = 32
        self.occupied = []
        old = getattr(self, "placements", {})
        self.placements = {}
        self.previous = old
        # 同屏已显示的句子优先保留原位置，新句再避让。
        for item in sorted(items, key=lambda a: (a[0], a[1]) not in old):
            self.drawLine(item)
        if self.game:
            self.game.finish()

    def place(self, item, key, zone, origin, width, height, random):
        _, _, edges, avoid, holes = self.spatial
        if not (edges or avoid or holes):
            return origin
        ident = item[:2]
        stamp = (key, zone.getRect(), self.spatial)
        w, h = zone.width(), zone.height()
        u, v = width / 2, height / 2
        last = self.previous.get(ident)
        if last and last[0] == stamp:
            self.placements[ident] = last
            self.occupied.append(last[2])
            return last[1]
        ax, bx = min(u, w / 2), max(w - u, w / 2)
        ay, by = min(v, h / 2), max(h - v, h / 2)
        if edges:
            limit, chance, (left, right, top, bottom) = edges

            def limits(size, length, before, after):
                # 两端合计也不超过比例上限。
                low = length / 2 - (limit * length if before else 0)
                high = size - length / 2 + (limit * length if after else 0)
                return low, max(low, high)

            ax, bx = limits(w, width, left, right)
            ay, by = limits(h, height, top, bottom)
            sides = [i for i, ok in enumerate((left, right, top, bottom)) if ok]
            if sides and limit and random.randrange(100) < chance:
                side = random.choice(sides)
                t = random.uniform(0.35, 1) * limit
                origin = QPointF(origin)
                if side == 0:
                    origin.setX(u - t * width)
                if side == 1:
                    origin.setX(w - u + t * width)
                if side == 2:
                    origin.setY(v - t * height)
                if side == 3:
                    origin.setY(h - v + t * height)
        x = max(ax, min(bx, origin.x()))
        y = max(ay, min(by, origin.y()))
        obstacles = [QRectF(*r) for r in holes]
        allowed, gap = avoid or (1, 0)

        def area(rect):
            return max(0, rect.width()) * max(0, rect.height())

        def options():
            yield x, y
            for obj in obstacles + (self.occupied if avoid else []):
                for xx in (obj.left() - zone.x() - u - gap, obj.right() - zone.x() + u + gap):
                    yield xx, y
                for yy in (obj.top() - zone.y() - v - gap, obj.bottom() - zone.y() + v + gap):
                    yield x, yy
            for _ in range(48):
                yield random.uniform(ax, bx), random.uniform(ay, by)
            for xx in (ax, bx):
                for yy in (ay, by):
                    yield xx, yy

        best = None
        for xx, yy in options():
            if not (ax <= xx <= bx and ay <= yy <= by):
                continue
            box = QRectF(zone.x() + xx - u, zone.y() + yy - v, width, height).intersected(QRectF(zone))
            hidden = sum(area(box.intersected(b)) for b in obstacles) / max(1, area(box))
            conflict = 0
            if avoid:
                for other in self.occupied:
                    enlarged = other.adjusted(-gap, -gap, gap, gap)
                    conflict += max(
                        0, area(box.intersected(enlarged)) / max(1, min(area(box), area(other))) - allowed
                    )
            score = (hidden, conflict, (xx - x) ** 2 + (yy - y) ** 2)
            if best is None or score < best[0]:
                best = (score, QPointF(xx, yy), box)
            if not hidden and not conflict:
                break
        _, point, box = best
        self.occupied.append(box)
        self.placements[ident] = (stamp, point, box)
        return point

    def drawCachedGlyph(self, p, path, key, j, ink, base=None, fragment=False):
        # Cache the resting glyph; apply transient beat transforms only at blit time.
        from PySide6.QtGui import QImage, QTransform
        from collections import OrderedDict

        if not hasattr(self, "sprites"):
            self.sprites = OrderedDict()
            self.spriteBytes = 0
        tr = base if base is not None else p.worldTransform()
        dpi = self.devicePixelRatioF()
        ident = (key, j, ink.rgba(), dpi, tr.m11(), tr.m12(), tr.m21(), tr.m22())
        hit = self.sprites.get(ident)
        if hit is None:
            if (self.fragmentBudget if fragment else self.spriteBudget) <= 0:
                return False
            matrix = QTransform(tr.m11(), tr.m12(), tr.m21(), tr.m22(), 0, 0)
            r = matrix.mapRect(path.boundingRect().adjusted(-9, -9, 9, 9)).toAlignedRect()
            w, h = math.ceil(r.width() * dpi), math.ceil(r.height() * dpi)
            if w * h > 450000 or min(w, h) <= 0:
                return False
            if fragment:
                self.fragmentBudget -= 1
            else:
                self.spriteBudget -= 1
            image = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
            image.setDevicePixelRatio(dpi)
            image.fill(0)
            q = QPainter(image)
            q.setRenderHint(QPainter.Antialiasing)
            q.setWorldTransform(QTransform(tr.m11(), tr.m12(), tr.m21(), tr.m22(), -r.x(), -r.y()))
            outer, inner, shadow = self.outlinePens
            q.strokePath(path, outer)
            q.strokePath(path, inner)
            q.save()
            q.translate(2, 2)
            q.fillPath(path, shadow)
            q.restore()
            q.fillPath(path, ink)
            q.end()
            # Hold the cut path while its id is used as a cache key.
            hit = (image, r.x(), r.y(), path if fragment else None)
            self.sprites[ident] = hit
            self.spriteBytes += image.sizeInBytes()
            while self.spriteBytes > 48 * 1024 * 1024 or len(self.sprites) > 512:
                self.spriteBytes -= self.sprites.popitem(last=False)[1][0].sizeInBytes()
        else:
            self.sprites.move_to_end(ident)
        image, x, y, _ = hit
        p.save()
        if base is not None and base != p.worldTransform():
            inverse, valid = base.inverted()
            if not valid:
                p.restore()
                return False
            p.setWorldTransform(inverse * p.worldTransform())
            p.setRenderHint(QPainter.SmoothPixmapTransform)
        else:
            p.resetTransform()
        p.drawImage(QPointF(tr.dx() + x, tr.dy() + y), image)
        p.restore()
        return True

    def drawFragments(self, p, fragments, path, ink, base):
        from PySide6.QtGui import QImage, QTransform

        # Fade the composed character once, not each overlapping edge separately.
        grouped = p.opacity() < 1
        if grouped:
            tr = p.worldTransform()
            bounds = tr.mapRect(path.boundingRect().adjusted(-10, -10, 10, 10)).toAlignedRect()
            dpi = self.devicePixelRatioF()
            w, h = math.ceil(bounds.width() * dpi), math.ceil(bounds.height() * dpi)
            if min(w, h) <= 0 or w * h > 800000:
                return False
            image = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
            if image.isNull():
                return False
            image.setDevicePixelRatio(dpi)
            image.fill(0)
            q = QPainter(image)
            q.setRenderHint(QPainter.Antialiasing)
            q.setWorldTransform(tr * QTransform.fromTranslate(-bounds.x(), -bounds.y()))
        else:
            q = p
        outer, inner, shadow = self.outlinePens
        for piece, motion in fragments:
            q.save()
            if motion is not None:
                q.setWorldTransform(motion, True)
            if not self.drawCachedGlyph(q, piece, 'fragment', id(piece), ink, base, True):
                q.strokePath(piece, outer)
                q.strokePath(piece, inner)
                q.save()
                q.translate(2, 2)
                q.fillPath(piece, shadow)
                q.restore()
                q.fillPath(piece, ink)
            q.restore()
        if grouped:
            q.end()
            p.save()
            p.resetTransform()
            p.drawImage(bounds.topLeft(), image)
            p.restore()
        return True

    def drawLine(self, item):
        text, i, age, left = item
        from random import Random

        zone = self.zones[((i - 10000) // 9 if i >= 10000 else i) % len(self.zones)]
        w, h = zone.width(), zone.height()
        tilt, spread, shake, shrink, minimum, alternate, mode, flat, swing, details, seed = self.controls
        serial = (i - 10000) // 9 if i >= 10000 else i

        def stream(name):
            return Random(hash((name, text, i, seed)))

        rough = self.rough
        zoom = self.zoom
        boost = getattr(self, "boost", 0)
        flow, probability, edges, avoid, holes = self.spatial
        vertical = flow == 1 or (flow == 2 and stream("vertical").randrange(100) < probability)
        key = (
            text,
            i,
            w,
            h,
            vertical,
            edges,
            len(self.zones),
            self.controls,
            rough,
            zoom,
            boost,
            self.typeface,
        )
        if not hasattr(self, "cache"):
            self.cache = {}
        if key in self.cache:
            self.origin, self.glyphs, _, _ = self.cache[key]
        else:
            rng = Random(i * 937 + len(text))
            # 保持 V22 的字形随机序列，并让方向开关只改变符号。
            magnitude = tilt * rng.uniform(minimum, 1)
            rotation = Random(hash((text, i)))
            if minimum == 0:
                angle = rotation.randint(-tilt, tilt)
            else:
                angle = magnitude * rotation.choice((-1, 1))
            if alternate:
                angle = abs(angle) * (-1 if i % 2 == 0 else 1)
            if flat and stream("horizontal").randrange(100) < flat:
                angle = 0
            c, s = abs(math.cos(math.radians(angle))), abs(math.sin(math.radians(angle)))
            f = QFont(self.typeface[0])
            f.setBold(self.typeface[1])
            f.setPixelSize(72)
            fm = QFontMetricsF(f)
            from PySide6.QtGui import QTransform

            widths = [fm.horizontalAdvance(ch) + 5 + (rng.uniform(3, 10) - 5) * rough for ch in text]
            x = -sum(widths) / 2
            if details:
                turn, vertical, horizontal, letter, tracking = details
                widths = [max(1, fm.horizontalAdvance(ch) + 5 + 72 * tracking / 100) for ch in text]
                x = -sum(widths) / 2
                jitter = stream("glyph")
            if vertical:
                widths = [
                    max(1, 77 + (0.72 * tracking if details else (rng.uniform(3, 10) - 5) * rough))
                    for ch in text
                ]
                x = -sum(widths) / 2
            paths = []
            bounds = QRectF()
            for ch, step in zip(text, widths):
                path = QPainterPath()
                path.addText(QPointF(-fm.horizontalAdvance(ch) / 2, (fm.ascent() - fm.descent()) / 2), f, ch)
                px = x + step / 2
                py = rng.uniform(-9, 9) * rough
                deg = rng.uniform(-9, 9) * rough
                size = 1 + rng.uniform(-0.07, 0.06) * rough
                if details:
                    px += jitter.uniform(-1, 1) * 0.72 * horizontal
                    py = jitter.uniform(-1, 1) * 0.72 * vertical
                    deg = jitter.uniform(-1, 1) * turn
                    size = 1 + jitter.uniform(-1, 1) * letter / 100
                if vertical:
                    axis = x + step / 2
                    px, py = (px - axis, axis + py) if details else (py, axis)
                tr = QTransform()
                tr.translate(px, py)
                tr.rotate(deg)
                tr.scale(size, size)
                path = tr.map(path)
                x += step
                if path.isEmpty():
                    continue
                bounds = bounds.united(path.boundingRect())
                paths.append(path)
            bw, bh = bounds.width(), bounds.height()
            rw = c * bw + s * bh
            rh = s * bw + c * bh
            factor = rng.uniform(0.056, 0.088)
            if boost:
                length = max(1, sum(ch.isalnum() for ch in text))
                factor = 0.072 * (1 + boost * max(0, 13 - length) / 12)
            margin = 30 if boost else 0
            pad = min(42 + 2 * shake, 0.15 * min(w, h))
            baseHeight = max(h, self.screen().availableGeometry().height())
            if swing:
                factor *= 1 + stream("scale").uniform(-1, 1) * swing / 100
            natural = zoom * baseHeight * factor / 72
            fit = min(natural, (w - 2 * pad) / max(1, rw + margin), (h - 2 * pad) / max(1, rh + margin))
            scale = max(natural * (1 - shrink / 100), fit)
            if edges:
                cap, _, (left, right, top, bottom) = edges
                scale = min(
                    scale,
                    w / max(1, rw * (1 - cap * (left or right))),
                    h / max(1, rh * (1 - cap * (top or bottom))),
                )
            dx, dy = [(-1, -1), (1, 1), (-1, 1), (1, -1), (0, -1), (1, 0), (-1, 0), (0, 1)][i % 8]

            def loc(side, room):
                return (
                    max(0, room)
                    * spread
                    * 0.005
                    * (side * rng.uniform(0.56, 0.99) if side else rng.uniform(-0.22, 0.22))
                )

            if mode:
                pos = stream("position")
                k = serial // len(self.zones)
                if mode == 1:
                    ax, ay = pos.uniform(-1, 1), pos.uniform(-1, 1)
                elif mode == 2:
                    # 每四句覆盖四象限，跨组首尾也不连续重复。
                    blocks = [(-1, -1), (1, -1), (-1, 1), (1, 1)]
                    cycle = Random(hash(("cycle", seed, serial % len(self.zones), i >= 10000)))
                    cycle.shuffle(blocks)
                    first = blocks[0]
                    tail = blocks[1:]
                    Random(hash((seed, k // 4, "balance"))).shuffle(tail)
                    sx, sy = ([first] + tail)[k % 4]
                    ax, ay = sx * pos.uniform(0.22, 1), sy * pos.uniform(0.22, 1)
                else:
                    pair = Random(hash(("pair", seed, k // 2, serial % len(self.zones))))
                    sign = 1 if k % 2 == 0 else -1
                    ax = sign * pair.choice((-1, 1)) * pos.uniform(0.48, 1)
                    ay = sign * pair.choice((-1, 1)) * pos.uniform(0.48, 1)

                def loc(side, room):
                    return max(0, room) * spread * 0.005 * side

                dx, dy = ax, ay
            self.origin = QPointF(
                w / 2 + loc(dx, w - 2 * pad - rw * scale), h / 2 + loc(dy, h - 2 * pad - rh * scale)
            )
            self.glyphs = paths, angle, scale, bounds.center()
            if len(self.cache) >= 36:
                self.cache.pop(next(iter(self.cache)))
            self.cache[key] = self.origin, self.glyphs, rw * scale, rh * scale
        paths, angle, scale, center = self.glyphs
        if edges or avoid or holes:
            self.origin = self.place(item, key, zone, self.origin, *self.cache[key][2:], stream("placement"))
        from PySide6.QtGui import QRegion

        clip = QRegion(zone)
        for hole in holes:
            clip = clip.subtracted(QRegion(QRect(*hole)))
        if clip.isEmpty():
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setClipRegion(clip)
        p.translate(zone.topLeft())
        p.translate(self.origin)
        p.rotate(angle)
        p.scale(scale, scale)
        p.translate(-center)
        noise = Random(i * 773 + int(age * 18))
        ink = getattr(self, "ink", None) or QColor(["#fff2df", "#f35448", "#ffd8c5", "#fff2df"][i % 4])
        n = len(paths)
        step = min(0.115, 0.34 * (age + left) / max(1, n))
        fade = max(0.001, step * 0.95)
        total = age + left
        remaining = left - min(self.gap, total * 0.5)
        interval = min(self.duration, max(0, total * 0.6 - (left - remaining))) / max(1, n)
        entry, exitMode, enterTime, rgb, glitch, trail, chance, power = self.fx
        if entry == 5:
            entry = stream("entry").randrange(5)
        if exitMode == 4:
            exitMode = stream("exit").randrange(4)
        order = list(range(n))
        if entry == 1:
            stream("order").shuffle(order)
        if entry in (1, 2, 3):
            window = min(enterTime, total * 0.40)
            step = window / (max(1, n - 1) + 3)
            fade = max(0.001, step * 3)
        enabled = (rgb or glitch or trail) and power > 0 and stream("chance").randrange(100) < chance
        sliceTick = int(age * 6)
        if not hasattr(self, "outlinePens"):
            self.outlinePens = (
                QPen(QColor(24, 0, 0, 115), 13, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin),
                QPen(QColor("#100708"), 7, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin),
                QColor("#9c151b"),
            )
        outerPen, innerPen, shadow = self.outlinePens
        for j, path in enumerate(paths):
            if remaining <= 0:
                break
            outgoing = (remaining - interval * (n - 1 - j)) / interval if interval else 1
            # Consume the same jitter samples even after a letter has vanished.
            nx, ny = noise.uniform(-1, 1), noise.uniform(-1, 1)
            soft = exitMode == 3 or (exitMode == 0 and self.enhanced and self.soft)
            if exitMode in (1, 2) and interval:
                span = interval * n
                outgoing = (remaining / span - 0.5 * (n - 1 - j) / max(1, n - 1)) * 2
            if soft and interval:
                blend = min(4, n)
                stride = interval * n / (n - 1 + blend)
                outgoing = (remaining / stride - (n - 1 - j)) / blend
            if outgoing <= 0:
                continue
            progress = max(0, 1 - outgoing) if not exitMode and self.enhanced and not soft else 0
            cut = max(0, min(1, (progress - 0.27) / 0.63))
            enter = 1 if entry == 4 else max(0, min(1, (age - step * order[j]) / fade))
            falling = max(0, 1 - outgoing) if exitMode in (1, 2) else 0
            a = min(enter, 1 - cut**3 if not exitMode and self.enhanced and not soft else outgoing)
            d = 1 - enter if soft else 1 - a
            if not a or path.isEmpty():
                continue
            amp = shake * (0.78 + 0.22 * math.sin(age * 11 + j) + d * 0.45)
            p.save()
            p.setOpacity(a * a * (3 - 2 * a))
            p.translate(
                (nx * amp + math.sin(j * 23) * d * 9) / scale, (ny * amp + d * math.cos(j * 11) * 12) / scale
            )
            if entry in (2, 3) and enter < 1:
                t = (1 - enter) ** 2
                if entry == 2:
                    theta = j * 2.39996 + i * 1.7
                    p.translate(185 * t * math.cos(theta), 145 * t * math.sin(theta))
                else:
                    p.translate(center)
                    p.scale(1 + 1.9 * t, 1 + 1.9 * t)
                    p.translate(-center)
            if falling:
                pivot = path.boundingRect().center()
                p.translate(pivot)
                if exitMode == 1:
                    p.translate(18 * math.sin(j * 5) * falling, 200 * falling**2)
                    p.rotate(34 * falling * math.cos(j))
                else:
                    theta = j * 2.39996 + i
                    p.translate(165 * falling**2 * math.cos(theta), 155 * falling**2 * math.sin(theta))
                    p.rotate(45 * falling)
                p.translate(-pivot)
            fragments = None
            beatBase = None
            if self.game:
                if self.game.t - self.game.pulse < self.game.o['beatMs'] / 1000:
                    beatBase = p.worldTransform()
                # Match each target to its own staggered exit, not the end of the line.
                life = remaining
                if interval:
                    life = outgoing * (stride if soft else span / 2 if exitMode in (1, 2) else interval)
                glyphKey = (*item[:2], j)
                if glyphKey in self.game.pieces and not (d or progress or falling):
                    fragments = []
                    beatBase = p.worldTransform()
                visiblePath = self.game.visualPath(glyphKey, path, fragments)
                if not self.game.glyph(p, path, item, j, life, clip, ink, visiblePath):
                    p.restore()
                    continue
                path = visiblePath
            if progress > 0:
                pivot = path.boundingRect().center()
                pulse = math.sin(min(1, progress / 0.55) * math.pi)
                p.translate(pivot)
                p.translate(6 * pulse * math.sin(progress * 19), -4 * pulse)
                p.scale(1 + 0.12 * pulse - 0.9 * cut, 1 + 0.08 * pulse - 0.45 * cut)
                p.translate(-pivot)
                p.save()
                p.translate(-8 * pulse, 2)
                p.fillPath(path, QColor(192, 32, 38, 165))
                p.restore()
            if enabled:
                if trail:
                    # 沿入场、退场的运动反方向绘出渐弱的三层残像。
                    dx, dy = -12, -4
                    if entry == 2 and enter < 1:
                        dx, dy = 22 * math.cos(j * 2.39996 + i * 1.7), 22 * math.sin(j * 2.39996 + i * 1.7)
                    if falling:
                        dx, dy = (
                            (0, -22)
                            if exitMode == 1
                            else (-22 * math.cos(j * 2.39996 + i), -22 * math.sin(j * 2.39996 + i))
                        )
                    for depth in (3, 2, 1):
                        p.save()
                        p.setOpacity(p.opacity() * 0.26 / depth)
                        p.translate(dx * depth * power, dy * depth * power)
                        p.fillPath(path, ink)
                        p.restore()
                if rgb:
                    offset = power * (6 + 2 * math.sin(6 * age + j * 0.3))
            stable = (
                not d
                and not progress
                and not falling
                and p.opacity() == 1
                and not (
                    self.game
                    and (
                        (*item[:2], j) in self.game.pieces
                        or self.game.t - self.game.flashes.get((*item[:2], j), -100) < 0.38
                        or (*item[:2], j) in self.game.body
                    )
                )
            )
            if fragments and self.drawFragments(p, fragments, path, ink, beatBase):
                pass
            elif not stable or not self.drawCachedGlyph(p, path, key, j, ink, beatBase):
                p.strokePath(path, outerPen)
                p.strokePath(path, innerPen)
                p.save()
                p.translate(2 + d * 5, 2)
                p.fillPath(path, shadow)
                p.restore()
                p.fillPath(path, ink)
            if enabled and rgb:
                for shift, color in (
                    (-offset, QColor(255, 45, 87, 145)),
                    (offset, QColor(23, 233, 255, 145)),
                ):
                    p.save()
                    p.translate(shift, 0)
                    p.fillPath(path, color)
                    p.restore()
                p.fillPath(path, ink)
            if enabled and glitch and (sliceTick + i) % 5 in (0, 1):
                rect = path.boundingRect()
                band = rect.height() * 0.16
                y = rect.top() + (0.2 + 0.45 * abs(math.sin(sliceTick * 11 + j * 0.2))) * rect.height()
                p.save()
                p.setClipRect(QRectF(rect.left() - 32, y, rect.width() + 64, band), Qt.IntersectClip)
                p.setCompositionMode(QPainter.CompositionMode_DestinationOut)
                p.fillPath(path, QColor("black"))
                p.setCompositionMode(QPainter.CompositionMode_SourceOver)
                p.translate((1 if sliceTick % 2 else -1) * 24 * power, 0)
                p.fillPath(path, ink)
                p.restore()
            p.restore()
        p.end()


if __package__:
    from .SettingsView import SettingsView
else:
    from SettingsView import SettingsView


class Panel(SettingsView, QWidget):
    media = Signal(object)
    result = Signal(int, object)

    def __init__(self):
        super().__init__()
        self.layer = Layer()
        self.key = None
        self.rows = []
        self.token = 0
        self.data = None
        self.note = ""
        self.demoStart = clock()
        self.error = "等待音乐播放器提供曲目信息"
        self.manual = False
        self.nativeUntil = 0
        self.lyricCache = {}
        self.rectCache = None
        self.playerMode = 0
        self.originName = ""
        self.isNcm = False
        self.sessionUntil = 0
        self.heldKey = None
        self.buildView()
        self.media.connect(self.receive)
        self.result.connect(self.done)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(25)

    def receive(self, data):
        if isinstance(data, str):
            self.data = None
            self.error = data
            return
        if data[0] != self.key:
            self.heldKey = None
        self.data = data
        self.stamp = clock()
        if data[0] != self.key:
            self.songLength.setTime(self.songLength.minimumTime())
            self.barLast = None
            self.sample = None
            self.mode = "估时"
            self.key = data[0]
            self.manual = False
            self.rows = []
            self.lookup()
        elif self.optionsFound and not self.manual and data[2] > 0 and abs(data[2] - self.scoredEnd) > 1:
            self.rankVersions()

    def changeSource(self, *args):
        if self.net.isChecked():
            self.manual = False
        self.lookup()

    def retry(self):
        if not self.key or not self.net.isChecked():
            QMessageBox.information(self, "重试匹配", "请先播放歌曲并开启自动匹配歌词。")
            return
        self.lyricCache.pop((self.source.currentIndex(), self.key), None)
        self.manual = False
        self.lookup(retry=True)

    def lookup(self, *args, retry=False):
        self.token += 1
        self.optionsFound = []
        self.versions.setEnabled(False)
        if self.manual:
            return
        self.rows = []
        self.note = "请选择 LRC 或开启自动匹配"
        if self.net.isChecked() and self.key and self.key[0]:
            cached = self.lyricCache.get((self.source.currentIndex(), self.key))
            if cached:
                self.done(self.token, (cached.copy(), "cached"))
                return
            self.note = "已识别歌曲 · 正在查找歌词…"
            threading.Thread(
                target=fetch,
                args=(
                    self,
                    self.key,
                    self.token,
                    self.source.currentIndex(),
                    self.data[2] if self.data else 0,
                    retry,
                ),
                daemon=True,
            ).start()

    def done(self, n, result):
        if n != self.token:
            return
        # An explicit version search may finish while local lyrics remain selected.
        if n == getattr(self, "expandedToken", None):
            if result[1] == "preview":
                return
            self.versions.setEnabled(True)
            for item in result[0]:
                if not any(v[4] == item[4] for v in self.optionsFound):
                    self.optionsFound.append(item)
            self.note = (
                "已补充版本 · 点击换版本" if len(self.optionsFound) > 1 else "暂无其他版本 · 保留当前歌词"
            )
            if len(self.optionsFound) > 1:
                self.chooseVersion()
            return
        if self.manual:
            return
        self.optionsFound, self.note = result
        self.versions.setEnabled(bool(self.optionsFound))
        if self.optionsFound:
            self.rankVersions()
            if result[1] == "preview":
                self.note += " · 补充版本中"
                return
            if result[1] == "cached":
                self.note += " · 内存缓存"
                return
            if result[1] == "direct":
                self.note += " · 本地 ID 直读"
            if result[1] == "disk":
                self.note += " · 本机缓存"

            if len(self.lyricCache) >= 40:
                self.lyricCache.pop(next(iter(self.lyricCache)))
            self.lyricCache[(self.source.currentIndex(), self.key)] = self.optionsFound.copy()

    def rankVersions(self):
        end = self.data[2] if self.data else 0
        self.scoredEnd = end
        self.optionsFound.sort(
            key=lambda x: (not x[0], abs(x[1] - end) if x[1] and end else (6 if not x[1] else 0))
        )
        ok, duration, name, artist, album, rows = self.optionsFound[0]
        if not ok or (duration and end and abs(duration - end) > 6):
            self.rows = rows
            self.note = f"已暂选 {name} · {artist}（可换版本）"
            return
        self.rows = rows
        source = album.rsplit(" · ", 1)[-1] if self.source.currentIndex() == 0 else "LRCLIB"
        self.note = f"{source} · 已匹配 {len(rows)} 行 · {len(self.optionsFound)} 个版本"

    def chooseVersion(self):
        if (
            len(self.optionsFound) == 1
            and self.source.currentIndex() == 0
            and self.net.isChecked()
            and self.key
            and not getattr(self, "expandedToken", None) == self.token
        ):
            self.token += 1
            self.expandedToken = self.token
            self.note = "正在查找更多版本…"
            self.versions.setEnabled(False)
            threading.Thread(
                target=fetch,
                args=(self, self.key, self.token, 0, self.data[2] if self.data else 0, True),
                daemon=True,
            ).start()
            return
        from PySide6.QtWidgets import QInputDialog

        token = self.token
        items = list(self.optionsFound)
        labels = []
        for i, (_, duration, name, artist, album, rows) in enumerate(items):
            length = "%02d:%02d" % divmod(duration, 60) if duration else "--:--"
            labels.append(f"{i + 1}. {length}  {name} — {artist}  {album}  ({len(rows)} 行)")
        selected, ok = QInputDialog.getItem(self, "换版本", "选择带时间戳的歌词", labels, 0, False)
        if ok and token == self.token:
            i = labels.index(selected)
            self.rows = items[i][-1]
            self.manual = True
            self.note = "已手选 · " + labels[i][:48]

    def load(self):
        if not self.data:
            QMessageBox.information(self, "提示", self.error)
            return
        path = QFileDialog.getOpenFileName(self, "选择歌词", "", "Lyrics (*.lrc)")[0]
        if not path:
            return
        try:
            raw = Path(path).read_bytes()
            try:
                rows = parse(raw.decode("utf-8-sig"))
            except UnicodeError:
                rows = parse(raw.decode("gb18030"))
            if not rows:
                raise ValueError("找不到带时间戳的歌词")
        except Exception as e:
            QMessageBox.warning(self, "读取失败", str(e))
            return
        self.token += 1
        self.manual = True
        self.versions.setEnabled(bool(self.optionsFound))
        self.rows = rows
        self.note = "本地歌词"
        self.demo.setChecked(False)

    demoRows = [
        (0, "信号中断，仍有回声"),
        (3, "ECHO FADES"),
        (6, "在裂缝里，灯光依然亮着"),
        (9, "下一秒，噪声归零。"),
    ]

    def visibleLines(self, rows, t, end):
        options = (self.split.isChecked(), end, self.count.value(), self.tail.value())
        if getattr(self, "sourceRows", None) is not rows or self.options != options:
            parts = []
            for i, (start, text) in enumerate(rows):
                stop = min(
                    start + 12, rows[i + 1][0] if i + 1 < len(rows) else (end if end > start else start + 6)
                )
                chunks = [s.strip() for s in re.split(r"[,，]", text) if s.strip()] if options[0] else [text]
                total = sum(map(len, chunks))
                cursor = start
                for chunk in chunks:
                    if not chunk:
                        continue
                    finish = cursor + (stop - start) * len(chunk) / total
                    parts.append((cursor, finish, chunk))
                    cursor = finish
            self.timeline = []
            limit = options[2]
            for j, (start, finish, chunk) in enumerate(parts):
                stop = finish + (options[3] if limit > 1 else 0)
                if j + limit < len(parts):
                    stop = min(stop, parts[j + limit][0])
                if end > start:
                    stop = min(stop, end)
                self.timeline.append((start, stop, chunk))
            self.sourceRows = rows
            self.options = options
        idx = bisect.bisect_right(self.timeline, t, key=lambda r: r[0])
        frames = []
        for j in range(max(0, idx - options[2]), idx):
            start, stop, chunk = self.timeline[j]
            if t < stop:
                speed = max(1, 1 / max(0.01, stop - start))
                frames.append((chunk, j, (t - start) * speed, (stop - t) * speed))
        return frames

    def tick(self):
        frames = []
        now = clock()
        if self.demo.isChecked():
            frames = self.visibleLines(self.demoRows, (now - self.demoStart) % 12, 12)
            status = "演示中  /  切换到跟随模式以显示真实歌词"
        elif self.data:
            key, t, end, playing, rate = self.data
            t += (now - self.stamp) * rate if playing else 0
            t += self.shift.value() / 1000
            status = " · ".join(key) + "\n" + self.note + ("  /  暂停" if not playing else "")
            if end <= 0:
                status += "  /  未报告时长，请检查进度同步"
            frames = self.visibleLines(self.rows, t, end)
        else:
            status = self.error
        frames, status = self.composeText(frames, status, now)
        if self.layer.game and self.play.practice:
            frames = self.visibleLines(self.demoRows, (now - self.play.started) % 12, 12)
            status = "游乐场 · 试玩"
        if status != self.label.text():
            self.label.setText(status)
        if not frames and (not self.layer.game or self.play.desktop):
            if self.layer.game:
                self.play.idle()
            if self.layer.isVisible():
                self.layer.hide()
            if self.timer.interval() != 100:
                self.timer.setInterval(100)
            return
        self.layer.boost = self.strength.value() / 100 if self.short.isChecked() else 0
        self.layer.zoom = self.zoom.value() / 100
        self.layer.rough = self.rough.value() / 100
        tilt = self.tilt.value()
        minimum = (
            self.minPercent.value() / 100
            if self.minMode.currentIndex() == 0
            else self.minDegrees.value() / max(1, tilt)
        )
        details = tuple(f.value() for f in self.detailInputs) if self.separate.isChecked() else None
        self.layer.controls = (
            tilt,
            self.spread.value(),
            self.shake.value(),
            self.shrink.value(),
            minimum,
            self.alternate.isChecked(),
            self.layoutMode.currentIndex(),
            self.flatChance.value(),
            self.swing.value(),
            details,
            self.layoutSeed,
        )
        if self.picking:
            return
        layer = self.layer
        rect = self.displayRect()
        holes = tuple(r.translated(-rect.x(), -rect.y()).getRect() for r in self.blocked)
        edges = (
            (
                self.edgeLimit.value() / 100,
                self.edgeChance.value(),
                tuple(f.isChecked() for f in self.edgeFields),
            )
            if self.edgeControl.isChecked()
            else None
        )
        avoid = (self.overlap.value() / 100, self.distance.value()) if self.avoid.isChecked() else None
        layer.spatial = (self.flow.currentIndex(), self.verticalChance.value(), edges, avoid, holes)
        layer.fx = (
            self.entry.currentIndex(),
            self.exitMode.currentIndex(),
            self.enterMs.value() / 1000,
            self.rgb.isChecked(),
            self.glitch.isChecked(),
            self.trail.isChecked(),
            self.chance.value(),
            self.power.value() / 100,
        )
        layer.frames = frames
        layer.frame = frames[-1] if frames else None
        phases = []
        moving = False
        for text, i, age, left in frames:
            total = age + left
            dynamic = (
                layer.controls[2] > 0
                or age < min(0.115 * len(text), 0.34 * total)
                or left <= min(0.6 * total, layer.duration + min(layer.gap, 0.5 * total))
            )
            dynamic |= (layer.fx[0] in (1, 2, 3, 5) and age < layer.fx[2]) or (
                any(layer.fx[3:5]) and layer.fx[6] > 0 and layer.fx[7] > 0
            )
            moving |= dynamic
            phases.append((text, i, (age, left) if dynamic else None))
        interval = (25 if self.play.desktop else 16) if layer.game else (25 if moving else 65)
        if self.timer.interval() != interval:
            self.timer.setInterval(interval)
        layer.typeface = (self.fontChoice.currentFont().family(), self.boldText.isChecked())
        signature = (
            rect,
            layer.zones,
            layer.spatial,
            layer.fx,
            phases,
            layer.controls,
            layer.zoom,
            layer.rough,
            layer.boost,
            getattr(layer, "ink", None),
            layer.windowOpacity(),
            layer.duration,
            layer.gap,
            layer.enhanced,
            layer.soft,
            layer.typeface,
        )
        redraw = signature != getattr(self, "paintKey", None) or not layer.isVisible()
        if layer.game and not redraw:
            redraw = not self.play.desktop or self.play.needsPaint(now, frames)
        if (
            layer.game
            and self.play.desktop
            and self.play.o["aim"]
            and any(
                left
                <= min((age + left) * 0.6, layer.duration) + layer.gap + self.play.o["window"] / 1000 + 0.35
                for _, _, age, left in frames
            )
        ):
            redraw = True
        if redraw:
            self.paintKey = signature
            if layer.geometry() != rect:
                layer.setGeometry(rect)
            if not layer.isVisible():
                layer.show()
            layer.update()

    def closeEvent(self, event):
        self.timer.stop()
        self.layer.close()
        QApplication.quit()


def bar_worker(pipe):
    import BarClock as bar

    async def run():
        engine = bar.OcrEngine.try_create_from_user_profile_languages()
        while True:
            key = pipe.recv()
            now = clock()
            if key is None:
                from PIL import Image, ImageDraw, ImageFont

                im = Image.new("RGB", (900, 100))
                ImageDraw.Draw(im).text(
                    (200, 25), "01:23   /   03:45", font=ImageFont.truetype("arial.ttf", 20), fill="white"
                )
                bar.capture = lambda _: im
            reason = ""
            try:
                result = await bar.read(engine, key)
            except bar.WindowHidden:
                result = None
                reason = "请还原网易云窗口 · 暂用估时"
            except Exception as exc:
                result = None
                reason = "播放栏读取失败 · " + type(exc).__name__
            active = None
            if key and not result:
                try:
                    from pycaw.pycaw import AudioUtilities

                    states = [
                        s.State
                        for s in AudioUtilities.GetAllSessions()
                        if s.Process and s.Process.name().lower() == "cloudmusic.exe"
                    ]
                    if states:
                        active = 1 in states
                except Exception:
                    pass
            pipe.send((key, now, result, active, reason))

    try:
        asyncio.run(run())
    except (EOFError, BrokenPipeError):
        pass


class LivePanel(Panel):
    titleSignal = Signal(object)

    def __init__(self):
        super().__init__()
        self.titleSignal.connect(self.windowSong)
        self.reader = None
        self.sample = None
        self.mode = "估时"
        self.pending = False
        self.scan = QTimer(self)
        self.scan.timeout.connect(self.pollBar)
        self.scan.start(550)
        self.auto.toggled.connect(self.resetClock)
        self.adjust.clicked.connect(lambda: self.auto.setChecked(False))
        self.hold.clicked.connect(lambda: self.auto.setChecked(False))
        self.initSettings()
        self.initStyles()
        self.play = Playground(self)
        self.nav.addWidget(self.play.switch)
        self.nav.addStretch()
        self.saveButton.clicked.connect(self.savePrefs)
        if "--test" not in sys.argv:
            self.restorePrefs()
        self.initProfiles("--test" not in sys.argv)
        self.initAppearance()
        from PySide6.QtWidgets import QAbstractSpinBox

        for field in self.findChildren(QAbstractSpinBox):
            # WheelFocus would focus the field before the wheel event arrives.
            field.setFocusPolicy(Qt.StrongFocus)
            field.installEventFilter(self)

    def eventFilter(self, obj, event):
        from PySide6.QtCore import QEvent

        if event.type() == QEvent.Wheel and not obj.hasFocus():
            event.ignore()  # Let the enclosing scroll area handle it.
            return True
        return super().eventFilter(obj, event)

    def initSettings(self):
        from PySide6.QtCore import QSettings, QStandardPaths

        folder = (
            Path(QStandardPaths.writableLocation(QStandardPaths.AppLocalDataLocation)).parent / "FaultLyrics"
        )
        self.config = QSettings(str(folder / "settings31_7.ini"), QSettings.IniFormat)
        self.settingsHistory = [
            QSettings(str(folder / f"settings{v}.ini"), QSettings.IniFormat)
            for v in ("31_6", "31_5", "31_4", "31_3", "31_2", "31_1", "31", "30", "29_2", "29_1", "29", "28", "27", "26", "25", "")
        ]

    def settingsSource(self, key):
        # Resolve each key separately: saving a new theme must not mask older profiles.
        return next((db for db in (self.config, *self.settingsHistory) if db.contains(key)), self.config)

    def setting(self, key):
        return self.settingsSource(key).value(key, "{}")

    themes = [
        ("星云紫", "#b9afff", "#423477", "#173662"),
        ("落日珊瑚", "#ffab9f", "#79354e", "#48244e"),
        ("深海薄荷", "#72e2d0", "#105963", "#163968"),
        ("石墨灰", "#d2d9e5", "#323947", "#202837"),
    ]

    def initAppearance(self):
        from PySide6.QtGui import QPixmap, QIcon

        self.wall = QPixmap()
        self.wallPath = ""
        self.paletteIndex = 0
        self.dim = 42
        self.panelTransparency = 24
        self.bgCache = None
        if "--test" not in sys.argv:
            try:
                opts = json.loads(self.setting("appearance"))
                self.paletteIndex = max(0, min(len(self.themes) - 1, int(opts.get("theme", 0))))
                self.dim = max(0, min(90, int(opts.get("dim", 42))))
                self.panelTransparency = max(0, min(100, int(opts.get('panelTransparency', 24))))
                path = opts.get("path", "")
                if isinstance(path, str) and path and not self.setWallpaper(path):
                    self.themeButton.setToolTip("背景文件无法读取，已显示内置背景。")
            except (ValueError, TypeError, AttributeError, OverflowError):
                pass
        self.applyTheme()

    def setWallpaper(self, path):
        from PySide6.QtGui import QPixmap, QImageReader

        if not path:
            self.wall = QPixmap()
        else:
            reader = QImageReader(path)
            reader.setAutoTransform(True)
            size = reader.size()
            if not size.isValid() or size.width() * size.height() > 80000000:
                return False
            if max(size.width(), size.height()) > 3200:
                reader.setScaledSize(size.scaled(3200, 3200, Qt.KeepAspectRatio))
            image = reader.read()
            if image.isNull():
                return False
            self.wall = QPixmap.fromImage(image)
        self.wallPath = path
        self.bgCache = None
        self.update()
        return True

    def paintEvent(self, event):
        from PySide6.QtGui import QPixmap, QLinearGradient, QRadialGradient

        if not hasattr(self, "bgCache"):
            return super().paintEvent(event)
        w, h = self.width(), self.height()
        ratio = self.devicePixelRatioF()
        key = (w, h, ratio, self.paletteIndex, self.dim, self.wall.cacheKey())
        if not self.bgCache or self.bgCache[0] != key:
            image = QPixmap(round(w * ratio), round(h * ratio))
            image.setDevicePixelRatio(ratio)
            image.fill(QColor("#0c101b"))
            p = QPainter(image)
            p.setRenderHint(QPainter.Antialiasing)
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            _, accent, first, second = self.themes[self.paletteIndex]
            if not self.wall.isNull():
                factor = max(w / self.wall.width(), h / self.wall.height())
                sw, sh = w / factor, h / factor
                p.drawPixmap(
                    QRectF(0, 0, w, h),
                    self.wall,
                    QRectF((self.wall.width() - sw) / 2, (self.wall.height() - sh) / 2, sw, sh),
                )
            else:
                for x, y, r, color in ((0.83, 0.03, 0.74, first), (0.03, 0.75, 0.72, second)):
                    gradient = QRadialGradient(QPointF(x * w, y * h), r * w)
                    gradient.setColorAt(0, QColor(color))
                    gradient.setColorAt(1, QColor(0, 0, 0, 0))
                    p.fillRect(self.rect(), gradient)
                for j in range(27):
                    path = QPainterPath(QPointF(-8, h * (0.32 + j * 0.012)))
                    path.cubicTo(
                        w * 0.36,
                        h * (0.03 + j * 0.022),
                        w * 0.6,
                        h * (0.58 - j * 0.019),
                        w + 8,
                        h * (0.065 + j * 0.009),
                    )
                    line = QColor(accent)
                    line.setAlpha(32)
                    p.setPen(QPen(line, 0.8))
                    p.drawPath(path)
            p.fillRect(self.rect(), QColor(6, 9, 18, int(self.dim * 2.55)))
            grad = QLinearGradient(0, 0, 0, 145)
            grad.setColorAt(0, QColor(5, 8, 15, 135))
            grad.setColorAt(1, QColor(5, 8, 15, 0))
            p.fillRect(self.rect(), grad)
            p.end()
            self.bgCache = (key, image)
        painter = QPainter(self)
        painter.drawPixmap(0, 0, self.bgCache[1])
        painter.end()

    def applyTheme(self):
        from PySide6.QtGui import QPixmap, QIcon

        accent = self.themes[self.paletteIndex][1]
        icon = QPixmap(64, 64)
        icon.fill(Qt.transparent)
        p = QPainter(icon)
        p.setRenderHint(QPainter.Antialiasing)
        p.setBrush(QColor(accent))
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(2, 2, 60, 60, 16, 16)
        p.setPen(QPen(QColor("#151525"), 5, Qt.SolidLine, Qt.RoundCap))
        for j, height in enumerate((10, 25, 39, 21, 13)):
            p.drawLine(14 + j * 9, 32 - height // 2, 14 + j * 9, 32 + height // 2)
        p.end()
        self.setWindowIcon(QIcon(icon))
        self.brandMark.setPixmap(icon.scaled(31, 31, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        def surface(alpha):
            n = self.panelTransparency
            return str(round(alpha * (100 - n) / 76 if n >= 24 else 255 - (255 - alpha) * n / 24))

        self.setStyleSheet(
            """
        QWidget{color:#f2f3fb;font:14px 'Microsoft YaHei UI';selection-background-color:ACC;selection-color:#141823}
        QLabel,QCheckBox,QStackedWidget,QScrollArea,QScrollArea>QWidget>QWidget{background:transparent;border:none}
        QWidget#rail,QStackedWidget#pages{background:rgba(13,17,30,193);border:1px solid rgba(210,219,255,38);border-radius:14px}
        QLabel#group{color:#b1b9d2;font-size:12px;font-weight:600;padding:8px 0 3px 12px}
        QLabel#section{color:ACC;font-weight:700;font-size:15px;padding:6px 0;border-bottom:1px solid rgba(196,202,234,40)}
        QLabel#hint{color:#bdc6df;font-size:13px;padding-bottom:3px}
        QLabel#now{background:rgba(11,15,28,175);color:#e9ebff;padding:3px 15px;border-radius:9px;border-left:3px solid ACC}
        QPushButton,QComboBox,QAbstractSpinBox,QPlainTextEdit{background:rgba(36,42,61,222);border:1px solid rgba(190,201,244,50);border-radius:8px;min-height:29px;padding:2px 10px}
        QPlainTextEdit{padding:12px;background:rgba(10,13,24,190)}
        QPushButton:hover,QComboBox:hover,QAbstractSpinBox:focus,QPlainTextEdit:focus{border-color:ACC;background:#343a50}
        QPushButton:pressed{background:#171c2e}
        QPushButton#nav{background:transparent;text-align:left;border:0;padding:2px 12px;min-height:31px;color:#d3d9eb}
        QPushButton#nav:hover{background:rgba(182,190,235,32)}
        QPushButton#nav:checked{background:rgba(182,190,235,40);color:ACC;border-left:3px solid ACC;font-weight:bold}
        QPushButton#primary{background:ACC;color:#141524;border:none;font-weight:bold;padding:4px 16px}
        QPushButton#primary:hover{background:#f3f1ff}
        QDialog,QMenu,QComboBox QAbstractItemView,QToolTip{background:#191f31;color:#f2f5ff}
        QMenu::item{padding:8px 22px}QMenu::item:selected{background:#3b435d}
        QCheckBox{spacing:9px;min-height:24px}QCheckBox::indicator{width:15px;height:15px;border:1px solid #858fae;background:#171b2b;border-radius:5px}
        QCheckBox::indicator:checked{background:ACC;border:3px solid #47516b;width:11px;height:11px}
        QWidget:disabled{color:#8b94a9}QCheckBox::indicator:disabled{border-color:#434859}
        QScrollBar:vertical{width:9px;background:transparent}QScrollBar::handle:vertical{background:#515c79;border-radius:4px;min-height:34px}
        QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0}
        """.replace("ACC", accent)
            .replace("13,17,30,193", "13,17,30," + surface(193))
            .replace("11,15,28,175", "11,15,28," + surface(175))
            .replace("36,42,61,222", "36,42,61," + surface(222))
            .replace("10,13,24,190", "10,13,24," + surface(190))
        )
        self.bgCache = None
        self.update()

    def editAppearance(self):
        from PySide6.QtWidgets import QDialog, QHBoxLayout, QComboBox, QSlider, QDialogButtonBox

        old = (self.paletteIndex, self.dim, self.wallPath, self.wall, self.panelTransparency)
        dialog = QDialog(self)
        dialog.setWindowTitle("界面外观")
        dialog.setMinimumWidth(365)
        box = QVBoxLayout(dialog)
        box.setContentsMargins(20, 18, 20, 18)
        box.setSpacing(13)
        box.addWidget(QLabel("配色主题"))
        combo = QComboBox()
        combo.addItems([v[0] for v in self.themes])
        combo.setCurrentIndex(self.paletteIndex)
        box.addWidget(combo)

        def recolor(n):
            self.paletteIndex = n
            self.applyTheme()

        combo.currentIndexChanged.connect(recolor)
        caption = QLabel()
        caption.setTextFormat(Qt.PlainText)
        caption.setWordWrap(True)
        box.addWidget(caption)

        def describe():
            caption.setText("背景：" + (Path(self.wallPath).name if self.wallPath else "内置声波渐变"))

        describe()
        line = QHBoxLayout()
        box.addLayout(line)
        choose = QPushButton("选择本地图片")
        reset = QPushButton("恢复内置背景")
        line.addWidget(choose)
        line.addWidget(reset)

        def load():
            path, _ = QFileDialog.getOpenFileName(
                dialog, "选择背景", "", "图片 (*.png *.jpg *.jpeg *.webp *.bmp)"
            )
            if path and not self.setWallpaper(path):
                QMessageBox.warning(dialog, "无法载入", "图片过大或格式不支持，请换一张图片。")
            describe()

        choose.clicked.connect(load)
        reset.clicked.connect(lambda: (self.setWallpaper(""), describe()))
        label = QLabel()
        box.addWidget(label)
        slider = QSlider(Qt.Horizontal)
        slider.setRange(0, 90)
        box.addWidget(slider)

        def shade(n):
            self.dim = n
            label.setText(f"背景压暗   {n}%")
            self.update()

        slider.valueChanged.connect(shade)
        slider.setValue(self.dim)
        shade(slider.value())
        opacityLabel = QLabel(f"界面透明度   {self.panelTransparency}%")
        box.addWidget(opacityLabel)
        opacity = QSlider(Qt.Horizontal)
        opacity.setRange(0, 100)
        opacity.setValue(self.panelTransparency)
        box.addWidget(opacity)

        def preview(value):
            self.panelTransparency = value
            opacityLabel.setText(f"界面透明度   {value}%")
            self.applyTheme()

        opacity.valueChanged.connect(preview)
        hint = QLabel("透明度越高，背景越清晰。仅调整面板底色，不改变文字和桌面歌词。所有配置共用，背景图片请保留在原处。")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        box.addWidget(hint)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("应用")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        box.addWidget(buttons)
        if dialog.exec() == QDialog.Accepted:
            self.config.setValue(
                "appearance",
                json.dumps(
                    dict(theme=self.paletteIndex, dim=self.dim, path=self.wallPath, panelTransparency=self.panelTransparency), ensure_ascii=False
                ),
            )
            self.config.sync()
            if self.config.status().value:
                QMessageBox.warning(self, "保存失败", "本次外观未能写入配置。")
            else:
                self.themeButton.setToolTip("调整配色和背景图片")
        else:
            self.paletteIndex, self.dim, self.wallPath, self.wall, self.panelTransparency = old
            self.applyTheme()
        dialog.deleteLater()

    def initStyles(self):
        from PySide6.QtWidgets import QComboBox, QHBoxLayout, QGridLayout

        self.styleFields = {
            k: (getter, setter)
            for names, getter, setter in self.prefs()
            for k in names.split()
            if k
            not in "shift split lineTime intervalText repeatText auto net player source textMode editor".split()
        }
        base = self.captureStyle()
        self.factory = {
            "经典失序": dict(base, layoutMode=0, flatChance=0, swing=0),
            "极简留白": dict(
                base,
                zoom=65,
                alpha=86,
                tilt=0,
                shake=0,
                rough=0,
                short=False,
                layoutMode=1,
                swing=0,
                avoid=True,
                effect=1,
                color="#ffffff",
            ),
            "巨型切边": dict(
                base, zoom=168, tilt=15, edgeControl=True, edgeLimit=28, edgeChance=90, shake=2, count=2
            ),
            "竖排墨迹": dict(
                base, flow=1, shake=0, tilt=5, alpha=90, avoid=True, shrink=100, color="#fff2df", effect=1
            ),
            "散落霓虹": dict(
                base,
                flow=2,
                verticalChance=30,
                layoutMode=1,
                alternate=False,
                tilt=45,
                separate=True,
                letterTurn=24,
                letterY=22,
                letterX=8,
                letterSize=30,
                swing=28,
                color="#77eee0",
            ),
            "游戏轻量": dict(
                base,
                zoom=56,
                alpha=68,
                count=1,
                tilt=0,
                rough=0,
                shake=0,
                shrink=100,
                short=False,
                effect=1,
                swing=0,
            ),
        }
        self.fxDefaults = {k: base[k] for k in "entry exitMode enterMs chance power rgb glitch trail".split()}
        self.factory.update(
            {
                "霓虹裂变": dict(
                    base, entry=2, exitMode=2, rgb=True, glitch=True, power=64, chance=95, alpha=88
                ),
                "流星坠落": dict(
                    base, entry=3, exitMode=1, trail=True, shake=0, power=45, alpha=86, color="#ffeac7"
                ),
            }
        )
        self.history = []
        self.custom = {}
        self.locks = {}
        box = self.pages["预设"]

        def label(text, kind="hint"):
            obj = QLabel(text)
            obj.setWordWrap(True)
            obj.setObjectName(kind)
            box.addWidget(obj)
            return obj

        def actions(*entries):
            line = QHBoxLayout()
            box.addLayout(line)
            for title, fn in entries:
                btn = QPushButton(title)
                btn.clicked.connect(lambda checked=False, fn=fn: fn())
                line.addWidget(btn)

        label("风格库", "section")
        self.styles = QComboBox()
        self.styles.setMinimumHeight(34)
        box.addWidget(self.styles)
        actions(("应用所选", self.useStyle), ("当前另存为", self.storeStyle), ("删除所选", self.dropStyle))
        actions(("导入预设", self.importStyle), ("导出当前效果", self.exportStyle))
        label("预设只保存视觉效果，不含自定义文本、播放器、选区、禁区或字体文件。")
        label("随机生成 · 勾选要锁定的参数", "section")
        grid = QGridLayout()
        box.addLayout(grid)
        self.groups = [
            ("字号", "zoom short strength shrink"),
            ("颜色", "color"),
            ("不透明度", "alpha"),
            ("倾角", "tilt minMode minDegrees minPercent alternate flatChance"),
            ("位置", "layoutMode spread"),
            ("单字形态", "rough separate letterTurn letterX letterY letterSize tracking"),
            ("大小波动", "swing"),
            ("文字方向", "flow verticalChance"),
            ("动画", "shake effect enhance durationField entry exitMode enterMs"),
            ("特效", "rgb glitch trail chance power"),
        ]
        for i, (title, keys) in enumerate(self.groups):
            field = QCheckBox(title)
            grid.addWidget(field, i // 3, i % 3)
            self.locks[keys] = field
        actions(
            ("随机一套", self.rollStyle),
            ("撤销上一步", self.undoStyle),
            ("清除锁定", lambda: [f.setChecked(False) for f in self.locks.values()]),
        )
        self.styleStatus = label("可勾选顶部「循环演示」预览。点「保存设置」记住当前效果和锁定。")
        box.addStretch()
        if "--test" not in sys.argv:
            self.loadLibrary()
        else:
            self.refreshStyles()

    def captureStyle(self):
        data = {k: getattr(getattr(self, k), getter)() for k, (getter, _) in self.styleFields.items()}
        ink = getattr(self.layer, "ink", None)
        return dict(
            data,
            color=ink.name() if ink else "",
            fontFamily=self.fontChoice.currentFont().family(),
            fontBold=self.boldText.isChecked(),
        )

    def validateStyle(self, data):
        if isinstance(data, dict):
            data = self.fxDefaults | data
        if not isinstance(data, dict) or set(data) != set(self.styleFields) | {
            "fontBold",
            "fontFamily",
            "color",
        }:
            raise ValueError("预设字段不匹配")
        for k, (getter, _) in self.styleFields.items():
            field = getattr(self, k)
            v = data[k]
            if type(v) is not type(getattr(field, getter)()):
                raise ValueError("类型错误：" + k)
            if getter == "currentIndex" and not 0 <= v < field.count():
                raise ValueError(k)
            if getter == "value" and not field.minimum() <= v <= (
                data["tilt"] if k == "minDegrees" else field.maximum()
            ):
                raise ValueError("数值越界：" + k)
        if (
            type(data["fontBold"]) is not bool
            or not isinstance(data["fontFamily"], str)
            or len(data["fontFamily"]) > 256
        ):
            raise ValueError("字体格式错误")
        if not isinstance(data["color"], str) or not re.fullmatch(r"(?:#[0-9a-fA-F]{6})?", data["color"]):
            raise ValueError("颜色格式错误")
        return data

    def applyStyleData(self, data, remember=True):
        data = self.validateStyle(data)
        if remember:
            self.history = (self.history + [self.captureStyle()])[-20:]
        for k, (_, setter) in self.styleFields.items():
            getattr(getattr(self, k), setter)(data[k])
        self.applyColor(QColor(data["color"]) if data["color"] else None)
        self.boldText.setChecked(data["fontBold"])
        family = data["fontFamily"]
        if self.fontChoice.findText(family) >= 0:
            self.fontChoice.setCurrentFont(QFont(family))
        self.styleStatus.setText(
            "已应用，可撤销。"
            if self.fontChoice.currentFont().family() == family
            else "已应用；本机缺少指定字体，保留当前字体。"
        )

    def undoStyle(self):
        if self.history:
            self.applyStyleData(self.history.pop(), False)
        else:
            self.styleStatus.setText("没有可撤销的预设操作。")

    def rollStyle(self):
        import random as r

        data = self.captureStyle()
        pick = r.randint
        changes = dict(
            zoom=pick(55, 135),
            short=r.choice([True, False]),
            strength=pick(10, 85),
            shrink=r.choice([0, 30, 100]),
            color=r.choice(["", "#fff2df", "#ff7069", "#87e6df", "#ffcf74", "#cfbaff", "#ffffff"]),
            alpha=pick(55, 100),
            tilt=pick(0, 48),
            minMode=0,
            minDegrees=0.0,
            minPercent=pick(0, 70),
            alternate=r.choice([True, False]),
            flatChance=pick(0, 40),
            layoutMode=pick(0, 3),
            spread=pick(55, 100),
            rough=pick(0, 95),
            separate=True,
            letterTurn=pick(0, 22),
            letterX=pick(0, 9),
            letterY=pick(0, 22),
            letterSize=pick(0, 25),
            tracking=pick(-4, 18),
            swing=pick(0, 40),
            flow=r.choice([0, 0, 1, 2]),
            verticalChance=pick(10, 75),
            shake=pick(0, 5),
            effect=pick(0, 1),
            enhance=True,
            durationField=pick(5, 24) / 10,
            entry=pick(0, 5),
            exitMode=pick(0, 4),
            enterMs=pick(4, 14) * 100,
            rgb=r.choice([True, False]),
            trail=r.choice([True, False]),
            glitch=False,
            power=pick(25, 75),
            chance=pick(35, 100),
        )
        if all(f.isChecked() for f in self.locks.values()):
            self.styleStatus.setText("全部已锁定，请先解锁至少一项。")
            return
        for keys, field in self.locks.items():
            if not field.isChecked():
                for k in keys.split():
                    data[k] = changes[k]
        self.applyStyleData(data)

    def refreshStyles(self, selected=None):
        self.styles.clear()
        for prefix, group in [("内置", self.factory), ("我的", self.custom)]:
            for name in group:
                self.styles.addItem(prefix + "  /  " + name, name)
        if selected:
            self.styles.setCurrentIndex(self.styles.findData(selected))

    def loadLibrary(self):
        try:
            raw = json.loads(
                self.setting("styles29")
                if self.settingsSource("styles29").contains("styles29")
                else self.setting("styles28")
            )
            if not isinstance(raw, dict):
                raise ValueError()
            self.custom = {
                k: self.validateStyle(v) for k, v in raw.items() if k not in self.factory and 0 < len(k) <= 40
            }
        except (ValueError, TypeError, RecursionError):
            self.styleStatus.setText("预设库格式异常，已跳过读取。")
        self.refreshStyles()

    def writeLibrary(self, new, selected=None):
        self.config.setValue("styles29", json.dumps(new, ensure_ascii=False))
        self.config.sync()
        if self.config.status().value:
            self.styleStatus.setText("保存失败，请检查配置目录。")
            return
        self.custom = new
        self.refreshStyles(selected)
        self.styleStatus.setText("预设库已更新。")

    def useStyle(self):
        name = self.styles.currentData()
        self.applyStyleData((self.factory | self.custom)[name])

    def storeStyle(self, data=None, suggest=""):
        from PySide6.QtWidgets import QInputDialog

        name, ok = QInputDialog.getText(self, "保存视觉预设", "名称（最多 40 个字符）", text=suggest)
        name = name.strip()
        if not ok:
            return
        if not 0 < len(name) <= 40 or name in self.factory or not name.isprintable():
            self.styleStatus.setText("请输入有效名称，不能与内置预设重名。")
            return
        if (
            name in self.custom
            and QMessageBox.question(self, "覆盖预设", "确定替换同名预设？") != QMessageBox.Yes
        ):
            return
        self.writeLibrary({**self.custom, name: self.captureStyle() if data is None else data}, name)

    def dropStyle(self):
        name = self.styles.currentData()
        if name not in self.custom:
            self.styleStatus.setText("内置预设不能删除。")
            return
        if QMessageBox.question(self, "删除预设", "确定删除当前选中的自定义预设？") == QMessageBox.Yes:
            self.writeLibrary({k: v for k, v in self.custom.items() if k != name})

    def exportStyle(self):
        from PySide6.QtCore import QSaveFile, QIODevice

        path, _ = QFileDialog.getSaveFileName(
            self, "导出当前视觉预设", "FaultLyrics-style.json", "JSON (*.json)"
        )
        if not path:
            return
        if not path.lower().endswith(".json"):
            self.styleStatus.setText("文件名请以 .json 结尾。")
            return
        payload = json.dumps(
            {"format": "FaultLyrics.style.1", "style": self.captureStyle()}, ensure_ascii=False, indent=2
        ).encode("utf8")
        out = QSaveFile(path)
        if not out.open(QIODevice.WriteOnly) or out.write(payload) != len(payload) or not out.commit():
            self.styleStatus.setText("导出失败：" + out.errorString())
            return
        self.styleStatus.setText("已导出当前视觉效果。")

    def importStyle(self):
        path, _ = QFileDialog.getOpenFileName(self, "导入视觉预设", "", "JSON (*.json)")
        if not path:
            return
        try:
            with open(path, "rb") as stream:
                raw = stream.read(65537)
            if len(raw) > 65536:
                raise ValueError("文件超过 64 KB")
            obj = json.loads(raw.decode("utf-8-sig"))
            if not isinstance(obj, dict) or obj.get("format") != "FaultLyrics.style.1":
                raise ValueError("不是支持的视觉预设")
            data = self.validateStyle(obj.get("style"))
        except (ValueError, OSError, TypeError, RecursionError) as e:
            self.styleStatus.setText("导入失败：" + str(e)[:70])
            return
        self.storeStyle(data, Path(path).stem[:40])

    def prefs(self):
        return [
            (
                "zoom alpha rough tilt spread shake shift count tail durationField gapField strength lineTime intervalText shrink minPercent minDegrees flatChance swing letterTurn letterY letterX letterSize tracking verticalChance edgeLimit edgeChance overlap distance enterMs chance power",
                "value",
                "setValue",
            ),
            (
                "split enhance short repeatText auto net alternate separate edgeControl edgeL edgeR edgeT edgeB avoid rgb glitch trail",
                "isChecked",
                "setChecked",
            ),
            (
                "player source effect textMode minMode layoutMode flow entry exitMode",
                "currentIndex",
                "setCurrentIndex",
            ),
            ("editor", "toPlainText", "setPlainText"),
        ]

    def loadFontFile(self, path):
        from PySide6.QtGui import QFontDatabase

        if path in self.fontFiles:
            return self.fontFiles[path]
        if (
            not isinstance(path, str)
            or Path(path).suffix.lower() not in (".ttf", ".otf", ".ttc", ".otc")
            or not Path(path).is_file()
        ):
            return []
        families = QFontDatabase.applicationFontFamilies(QFontDatabase.addApplicationFont(path))
        if families:
            self.fontFiles[path] = families
        return families

    def importFonts(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "添加本地字体", "", "字体文件 (*.ttf *.otf *.ttc *.otc)"
        )
        missing = []
        for path in paths:
            families = self.loadFontFile(path)
            if families:
                self.fontChoice.setCurrentFont(QFont(families[0]))
            else:
                missing.append(Path(path).name)
        if missing:
            QMessageBox.warning(self, "字体无法载入", "、".join(missing))

    def setAreas(self, areas):
        self.regions = areas
        self.undoArea.setEnabled(bool(areas))
        self.selectArea.setText(f"添加选区（{len(areas)}）")

    def displayRect(self):
        screens = [s.geometry() for s in QApplication.screens()]
        stamp = (
            tuple(r.getRect() for r in self.regions),
            tuple(r.getRect() for r in screens),
            self.screen().availableGeometry().getRect(),
        )
        if self.rectCache and self.rectCache[0] == stamp:
            return self.rectCache[1]
        valid = [r for r in self.regions if any(s.contains(r) for s in screens)] or [
            self.screen().availableGeometry()
        ]
        outer = QRect(valid[0])
        for r in valid[1:]:
            outer = outer.united(r)
        self.layer.zones = [r.translated(-outer.x(), -outer.y()) for r in valid]
        self.rectCache = (stamp, outer)
        return outer

    def setBlocks(self, rects):
        self.blocked = rects
        self.addBlock.setText(f"添加禁区（{len(rects)}）")
        self.undoBlock.setEnabled(bool(rects))
        self.clearBlock.setEnabled(bool(rects))

    def pickArea(self, exclude=False):
        picker = AreaPicker(self.screen())
        self.picking = True
        self.layer.hide()
        self.hide()
        picker.existing = [
            r.translated(-picker.x(), -picker.y()) for r in (self.blocked if exclude else self.regions)
        ]
        try:
            if picker.exec() == QDialog.Accepted:
                area = picker.selection.translated(picker.geometry().topLeft())
                if exclude:
                    if area not in self.blocked:
                        self.setBlocks(self.blocked + [area])
                elif area not in self.regions:
                    self.setAreas(self.regions + [area])
        finally:
            self.picking = False
            self.show()
            self.activateWindow()
            self.tick()

    def snapshot(self):
        values = {
            name: getattr(getattr(self, name), getter)()
            for names, getter, _ in self.prefs()
            for name in names.split()
        }
        ink = getattr(self.layer, "ink", None)
        values["color"] = ink.name() if ink else ""
        values["playground"] = self.play.options()
        values["styleLocks"] = [k for k, f in self.locks.items() if f.isChecked()]
        values["blocked"] = [r.getRect() for r in self.blocked]
        values["areas"] = [r.getRect() for r in self.regions]
        values["fontFiles"] = list(self.fontFiles)
        values["fontFamily"] = self.fontChoice.currentFont().family()
        values["fontBold"] = self.boldText.isChecked()
        values["songLength"] = self.songLength.time().toString("mm:ss")
        return json.loads(json.dumps(values, ensure_ascii=False))

    def initProfiles(self, read=True):
        from PySide6.QtWidgets import QComboBox, QHBoxLayout, QMenu

        self.activeName = "我的原配置"
        self.profiles = {self.activeName: self.snapshot()}
        self.rollback = None
        line = self.profileRow
        line.addWidget(QLabel("整套配置"))
        self.profileBox = QComboBox()
        self.profileBox.setMinimumHeight(32)
        self.profileBox.setMinimumWidth(140)
        self.profileBox.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.profileBox.setToolTip("切换整套设置，包括自定义文本、播放器、选区和特效。")
        line.addWidget(self.profileBox, 1)
        self.profileBox.activated.connect(self.chooseProfile)
        add = QPushButton("另存为…")
        line.addWidget(add)
        add.clicked.connect(lambda: self.nameProfile(False))
        more = QPushButton("管理")
        menu = QMenu(more)
        more.setMenu(menu)
        line.addWidget(more)
        self.backAction = menu.addAction("撤销上次切换", self.undoProfile)
        self.backAction.setEnabled(False)
        menu.addAction("重命名当前配置", lambda: self.nameProfile(True))
        menu.addAction("删除当前配置", self.removeProfile)
        self.saveButton.setToolTip("Ctrl+S 更新当前整套配置。想保留旧版，请用另存为。")
        if read:
            self.readProfiles()
        self.showNames()

    def readProfiles(self):
        src = self.settingsSource("profileBook")
        if not src.contains("profileBook"):
            return
        try:
            book = json.loads(src.value("profileBook"))
            items = book["items"]
            active = book["active"]
            if (
                not isinstance(items, dict)
                or active not in items
                or not all(isinstance(v, dict) and isinstance(v.get("editor"), str) for v in items.values())
            ):
                raise ValueError()
            for record in items.values():
                prev = record.get("playground", {})
                record["playground"] = {**self.play.defaults, **(prev if isinstance(prev, dict) else {})}
            self.profiles = items
            self.activeName = active
            self.restorePrefs(items[active])
            self.showNames()
        except (TypeError, ValueError, KeyError, RecursionError):
            self.profileBox.setEnabled(False)
            self.saveButton.setEnabled(False)
            self.saveShortcut.setEnabled(False)
            QMessageBox.warning(
                self, "配置库异常", "已暂停保存，防止覆盖。请备份并检查：" + self.config.fileName()
            )

    def showNames(self):
        self.profileBox.clear()
        self.profileBox.addItems(list(self.profiles))
        self.profileBox.setCurrentText(self.activeName)
        self.backAction.setEnabled(self.rollback is not None)

    def commitProfiles(self, items, active):
        if not self.profileBox.isEnabled():
            return False
        book = {"items": items, "active": active}
        self.config.setValue("profileBook", json.dumps(book, ensure_ascii=False))
        self.config.sync()
        if self.config.status().value:
            QMessageBox.warning(self, "保存失败", "请检查配置目录是否可写：" + self.config.fileName())
            self.showNames()
            return False
        self.profiles = items
        self.activeName = active
        self.showNames()
        return True

    def savePrefs(self):
        if self.commitProfiles({**self.profiles, self.activeName: self.snapshot()}, self.activeName):
            self.saveButton.setText("已保存")
            QTimer.singleShot(1600, lambda: self.saveButton.setText("保存设置"))

    def nameProfile(self, rename):
        from PySide6.QtWidgets import QInputDialog

        name, ok = QInputDialog.getText(
            self,
            "重命名" if rename else "另存整套配置",
            "名称（最多 32 字，不可重名）",
            text=self.activeName if rename else "",
        )
        if not ok:
            return
        name = name.strip()
        if rename and name == self.activeName:
            return
        if not 0 < len(name) <= 32 or not name.isprintable() or name in self.profiles:
            QMessageBox.information(self, "名称不可用", "请换一个不重复的名称，长度 1～32 字。")
            return
        items = dict(self.profiles)
        if rename:
            items.pop(self.activeName)
        items[name] = self.snapshot()
        if self.commitProfiles(items, name):
            self.rollback = None
            self.showNames()

    def chooseProfile(self, index):
        target = self.profileBox.itemText(index)
        if target not in self.profiles or target == self.activeName:
            return
        last = (self.activeName, self.snapshot())
        self.showNames()
        if last[1] != self.profiles[self.activeName]:
            choice = QMessageBox.question(
                self,
                "切换配置",
                "当前有未保存的改动。保存到当前配置后再切换吗？",
                QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel,
                QMessageBox.Cancel,
            )
            if choice == QMessageBox.Cancel:
                return
            if choice == QMessageBox.Save and not self.commitProfiles(
                {**self.profiles, self.activeName: last[1]}, self.activeName
            ):
                return
        if self.commitProfiles(self.profiles, target):
            self.rollback = last
            self.loadSnapshot(self.profiles[target])

    def loadSnapshot(self, data):
        if self.script:
            self.stopText()
        self.history.clear()
        self.restorePrefs(data)
        self.showNames()
        self.tick()

    def undoProfile(self):
        if self.rollback is None:
            return
        name, data = self.rollback
        if (
            self.snapshot() != self.profiles[self.activeName]
            and QMessageBox.question(
                self,
                "撤销切换",
                "撤销会放弃当前未保存的修改，继续吗？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            != QMessageBox.Yes
        ):
            return
        if self.commitProfiles(self.profiles, name):
            self.rollback = None
            self.loadSnapshot(data)

    def removeProfile(self):
        if len(self.profiles) == 1:
            QMessageBox.information(self, "无法删除", "至少保留一套配置。")
            return
        if (
            QMessageBox.question(
                self,
                "删除整套配置",
                f"永久删除「{self.activeName}」及其保存的编辑框文字？当前未保存的修改也会丢失。",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            != QMessageBox.Yes
        ):
            return
        items = dict(self.profiles)
        items.pop(self.activeName)
        target = next(iter(items))
        if self.commitProfiles(items, target):
            self.rollback = None
            self.loadSnapshot(items[target])

    def restorePrefs(self, values=None):
        try:
            if values is None:
                if self.settingsSource("profileBook").contains("profileBook"):
                    return
                values = json.loads(self.setting("preferences"))
            if not isinstance(values, dict):
                return
            self.play.restore(values.get("playground", {}))
            for names, getter, setter in self.prefs():
                for name in names.split():
                    field = getattr(self, name)
                    v = values.get(name)
                    if type(v) is type(getattr(field, getter)()):
                        if setter == "setCurrentIndex" and not 0 <= v < field.count():
                            continue
                        getattr(field, setter)(v)
            locked = values.get("styleLocks", [])
            for k, field in self.locks.items():
                field.setChecked(
                    k in locked or (k.startswith("shake ") and "shake effect enhance durationField" in locked)
                )
            from PySide6.QtCore import QTime

            length = QTime.fromString(values.get("songLength", "00:00"), "mm:ss")
            if length.isValid():
                self.songLength.setTime(length)
            for file in values.get("fontFiles", []):
                self.loadFontFile(file)
            family = values.get("fontFamily")
            if isinstance(family, str) and self.fontChoice.findText(family) >= 0:
                self.fontChoice.setCurrentFont(QFont(family))
            if isinstance(values.get("fontBold"), bool):
                self.boldText.setChecked(values["fontBold"])
            self.setBlocks(
                [
                    QRect(*r)
                    for r in values.get("blocked", [])
                    if isinstance(r, list)
                    and len(r) == 4
                    and all(type(x) == int for x in r)
                    and r[2] >= 100
                    and r[3] >= 60
                ]
            )
            areas = values.get("areas", [values.get("area")])
            self.setAreas(
                [
                    QRect(*r)
                    for r in areas
                    if isinstance(r, list)
                    and len(r) == 4
                    and all(type(x) == int for x in r)
                    and r[2] >= 100
                    and r[3] >= 60
                ]
            )
            ink = QColor(values.get("color", ""))
            self.applyColor(ink if ink.isValid() else None)
        except (ValueError, TypeError, OverflowError):
            self.textInfo.setText("设置文件异常，请重新保存。")

    def startText(self):
        lines = [s.strip() for s in self.editor.toPlainText().splitlines() if s.strip()]
        if not lines:
            self.textInfo.setText("请先输入至少一行文字。")
            return
        self.demo.setChecked(False)
        self.script = lines
        self.frozen = None
        self.textStarted = clock()
        self.seconds = self.lineTime.value()
        self.spacing = self.intervalText.value()
        self.slotsByLine = {}
        self.pauseText.setText("暂停")
        self.pauseText.setEnabled(True)
        self.endText.setEnabled(True)
        self.tick()

    def toggleText(self):
        if not self.script:
            return
        if self.frozen is None:
            self.frozen = clock()
            self.pauseText.setText("继续")
        else:
            self.textStarted += clock() - self.frozen
            self.frozen = None
            self.pauseText.setText("暂停")

    def stopText(self):
        self.script = []
        self.frozen = None
        self.pauseText.setText("暂停")
        self.pauseText.setEnabled(False)
        self.endText.setEnabled(False)
        self.textInfo.setText("已停止 · 编辑后点击开始。")

    def composeText(self, frames, status, now):
        if not self.script:
            return frames, status
        elapsed = max(0, (self.frozen if self.frozen is not None else now) - self.textStarted)
        n = len(self.script)
        repeat = self.repeatText.isChecked()
        limit = self.count.value()
        if not repeat and elapsed >= (n - 1) * self.spacing + self.seconds:
            self.stopText()
            self.textInfo.setText("播放完毕")
            return frames, status
        serial = int((elapsed + 1e-9) / self.spacing)
        if not repeat:
            serial = min(serial, n - 1)
        overlay = self.textMode.currentIndex() == 1
        if not overlay:
            frames = []
        visible = []
        for j in range(max(0, serial - limit + 1), serial + 1):
            age = max(0, elapsed - j * self.spacing)
            life = min(self.seconds, limit * self.spacing) if repeat or j + limit < n else self.seconds
            if age < life:
                visible.append((j, age, life - age))
        self.slotsByLine = {j: self.slotsByLine[j] for j, _, _ in visible if j in self.slotsByLine}
        occupied = {i % 8 for _, i, _, _ in frames}
        occupied.update(i % 8 for i in self.slotsByLine.values())
        custom = []
        for j, age, left in visible:
            if j not in self.slotsByLine:
                slot = 10000 + j * 9
                slot = next((s for s in range(slot, slot + 8) if s % 8 not in occupied), slot)
                self.slotsByLine[j] = slot
                occupied.add(slot % 8)
            custom.append((self.script[j % n], self.slotsByLine[j], age, left))
        info = (
            "已暂停" if self.frozen is not None else "播放中"
        ) + f" · 第 {serial % n + 1}/{n} 行 · 每隔 {self.spacing:g} 秒 · 同屏 {len(custom)} 句"
        if self.textInfo.text() != info:
            self.textInfo.setText(info)
        return frames + custom, status if overlay and self.data else "自定义文本  /  " + info

    def resetClock(self, *args):
        self.sample = self.barLast = self.lastClock = None
        self.relock = True
        self.mode = "估时"
        self.pending = False
        if self.reader:
            self.pipe.close()
            self.reader.terminate()
            self.reader = None

    def closeEvent(self, event):
        self.play.stop(False)
        self.scan.stop()
        self.resetClock()
        super().closeEvent(event)

    def pollBar(self):
        if (
            not self.isNcm
            or not self.auto.isChecked()
            or not self.data
            or self.demo.isChecked()
            or clock() < self.nativeUntil
        ):
            return
        import multiprocessing as mp

        try:
            if not self.reader:
                self.pipe, child = mp.Pipe()
                self.reader = mp.Process(target=bar_worker, args=(child,), daemon=True)
                self.reader.start()
                child.close()
            if not self.reader.is_alive():
                raise RuntimeError()
            if self.pending:
                if not self.pipe.poll():
                    if clock() - self.sent > 8:
                        raise TimeoutError()
                    return
                key, now, result, active, reason = self.pipe.recv()
                self.pending = False
                if key == self.key and clock() - now < 2:
                    self.observe(key, now, result, active)
                    if reason:
                        self.mode = reason
            self.pipe.send(self.key)
            self.sent = clock()
            self.pending = True
        except Exception:
            self.auto.setChecked(False)
            self.mode = "识别不可用 · 估时"

    def observe(self, key, now, result, active=None):
        if result and result[0] == "bar":
            value = self.songLength.time()
            duration = value.minute() * 60 + value.second()
            if not duration and self.optionsFound:
                duration = next((item[1] for item in self.optionsFound if item[-1] is self.rows), 0)
            if not duration:
                self.mode = "进度 %.1f%% · 缺少曲目时长，估时" % (result[1] * 100)
                return
            pos = duration * result[1]
            last = getattr(self, "barLast", None)
            self.barLast = (key, now, pos, duration)
            self.sample = None
            self.relock = True
            if (
                not last
                or key != last[0]
                or last[3] != duration
                or not 0 < now - last[1] < 2
                or not -0.15 <= pos - last[2] < (now - last[1]) * 2 + 0.5
            ):
                self.barMotion = now
                self.mode = "核对进度条"
                return
            if pos > last[2] + 0.02:
                self.barMotion = now
            playing = now - self.barMotion < 1.25
            if playing and self.data and self.data[0] == key and self.data[3] and self.data[2] == duration:
                predicted = self.data[1] + max(0, now - self.stamp) * self.data[4]
                if abs(predicted - pos) < 1.15:
                    pos = min(duration, predicted if pos == last[2] else 0.65 * predicted + 0.35 * pos)
            super().receive((key, pos, duration, playing, 1))
            self.stamp = now
            self.mode = "进度条估算" if playing else "进度条暂停"
            return
        self.barLast = None
        if not result:
            self.sample = None
            self.lastClock = None
            self.relock = True
            self.mode = (
                "后台估时" if active else ("音频暂停 · 估时" if active is False else "未读到时间 · 估时")
            )
            if active is not None and self.data and self.key == key:
                k, t, end, on, r = self.data
                if on != active:
                    t += max(0, now - self.stamp) * r if on else 0
                    super().receive((key, t, end, active, r))
                    self.stamp = now
            return
        pos, end = result
        prev = self.sample
        self.sample = (key, now, pos, end)
        self.mode = "核对中"
        if (
            not prev
            or prev[0] != key
            or prev[3] != end
            or not 0 < now - prev[1] < 2.5
            or not 0 <= pos - prev[2] <= now - prev[1] + 1
        ):
            return
        if pos != prev[2]:
            self.changed = now
            playing = True
        else:
            if getattr(self, "lastClock", None) != (key, pos, end):
                self.changed = prev[1]
            playing = now - self.changed < 1.35
        self.lastClock = (key, pos, end)
        predicted = self.data[1] + (now - self.stamp if self.data[3] else 0)
        target = pos + 0.35 if playing else pos
        relock = getattr(self, "relock", True) or not self.data[3]
        if playing and pos == prev[2] and not relock and abs(predicted - target) < 0.65:
            target = predicted
        elif playing and pos == prev[2] + 1 and now - prev[1] < 1:
            edge = pos + (now - prev[1]) / 2
            target = edge if relock or abs(predicted - edge) > 0.55 else 0.75 * predicted + 0.25 * edge
        self.relock = False
        super().receive((key, target, end, playing, 1))
        self.stamp = now
        self.mode = "播放栏对时" if playing else "播放栏暂停"

    def changePlayer(self, index):
        self.playerMode = index
        self.heldKey = None
        self.nativeUntil = self.sessionUntil = 0
        self.token += 1
        self.data = self.key = None
        self.rows = []
        self.optionsFound = []
        self.versions.setEnabled(False)
        self.originName = ""
        self.isNcm = False
        self.resetClock()
        self.error = [
            "等待音乐播放器提供曲目信息",
            "等待 QQ 音乐提供曲目或窗口标题",
            "等待网易云音乐播放",
            "等待 Windows 当前媒体会话",
        ][index]

    def receive(self, data):
        if isinstance(data, str):
            return
        if len(data) == 3:
            mode, app, data = data
            if mode != self.playerMode:
                return
            kind = identify(app)
            name = {1: "QQ 音乐", 2: "网易云音乐"}.get(kind, app[:32])
            if kind == 2 and not data[2] and self.auto.isChecked():
                return
            if self.reader:
                self.resetClock()
            self.originName = name
            self.isNcm = False
            self.sessionUntil = clock() + 2
            if data[2] <= 0:
                self.nativeUntil = 0
                self.mode = "系统估时"
                key, _, _, playing, rate = data
                t = end = 0
                if self.key == key and self.data:
                    if self.heldKey == key:
                        return
                    t = self.data[1] + ((clock() - self.stamp) * self.data[4] if self.data[3] else 0)
                    end = self.data[2]
                    if self.data[3] == playing and self.data[4] == rate:
                        return
                super().receive((key, t, end, playing, rate))
                self.mode = "系统估时"
                return
        self.heldKey = None
        self.nativeUntil = clock() + 2
        super().receive(data)

    def windowSong(self, key):
        if clock() < max(self.nativeUntil, self.sessionUntil):
            return
        if key and len(key) == 3:
            mode, qq, net = key
            if mode != self.playerMode:
                return
            key = qq or net
            self.originName = "QQ 音乐" if qq else "网易云音乐" if net else ""
            self.isNcm = bool(net and not qq)
            if not self.isNcm and self.reader:
                self.resetClock()
        if not key:
            self.heldKey = None
            self.data = None
            return
        if not self.data or self.key != key:
            self.syncTime.setTime(self.syncTime.minimumTime())
            super().receive((key, 0, 0, True, 1))

    def align(self):
        if self.data and clock() >= self.nativeUntil:
            t = self.syncTime.time()
            self.heldKey = None
            super().receive((self.key, t.minute() * 60 + t.second(), self.data[2], True, self.data[4]))
            self.demo.setChecked(False)

    def toggle(self):
        if self.data and clock() >= self.nativeUntil:
            k, t, end, on, r = self.data
            self.heldKey = k if on else None
            super().receive((k, t + ((clock() - self.stamp) * r if on else 0), end, not on, r))

    def tick(self):
        super().tick()
        active = bool(self.data) and clock() >= self.nativeUntil
        for b in (self.syncTime, self.adjust, self.hold):
            b.setEnabled(active)
        if active:
            k, t, end, on, r = self.data
            t = int(t + ((clock() - self.stamp) * r if on else 0))
            self.hold.setText("暂停计时" if on else "继续计时")
            self.indicator.setText(self.originName + " · " + self.mode + "  %02d:%02d" % divmod(t, 60))
        elif self.data:
            _, pos, end, on, rate = self.data
            pos = int(min(end, pos + ((clock() - self.stamp) * rate if on else 0)))
            self.indicator.setText(self.originName + " · 系统进度同步  %02d:%02d" % divmod(pos, 60))
        else:
            self.indicator.setText("等待播放器提供曲目 · 可在上方切换播放器")
        self.auto.setVisible(self.playerMode in (0, 2))


if __name__ == "__main__":
    import multiprocessing as mp

    mp.freeze_support()
    app = QApplication(sys.argv)
    ui = LivePanel()
    ui.show()
    if "--test" not in sys.argv:
        threading.Thread(target=title_watch, args=(ui,), daemon=True).start()
    if "--test" in sys.argv:
        from windows_capture import WindowsCapture

        assert callable(WindowsCapture.start_free_threaded)
        parent, child = mp.Pipe()
        worker = mp.Process(target=bar_worker, args=(child,), daemon=True)
        worker.start()
        child.close()
        parent.send(None)
        assert parent.poll(15) and parent.recv()[2] == (83, 225)
        parent.close()
        worker.join(2)
        key = ("测试", "")
        ui.windowSong(key)
        base = clock()
        for j, pos in enumerate([82, 83, 83, 83, 83]):
            ui.observe(key, base + j * 0.55, (pos, 225))
        assert not ui.data[3]
        ui.observe(key, base + 3, (84, 225))
        assert ui.data[3]
        ui.observe(key, base + 4, (142, 225))
        ui.observe(key, base + 5, (143, 225))
        assert int(ui.data[1]) == 143
        assert parse("[00:01.25][00:02]A") == [(1.25, "A"), (2.0, "A")]
        ui.tick()
        ui.layer.grab()
        ui.receive((("测试", ""), 1.5, 10, True, 1))
        ui.rows = parse("[00:01]测试")
        ui.demo.setChecked(False)
        ui.tick()
        assert ui.layer.frame[0] == "测试"
        QTimer.singleShot(300, ui.close)
    else:
        threading.Thread(target=lambda: asyncio.run(watch(ui)), daemon=True).start()
    sys.exit(app.exec())
