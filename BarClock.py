import asyncio, ctypes as c, re, time
from PIL import ImageGrab, ImageOps
from winrt.windows.media.ocr import OcrEngine
from winrt.windows.graphics.imaging import SoftwareBitmap, BitmapPixelFormat, BitmapAlphaMode
from winrt.windows.storage.streams import DataWriter


class WindowHidden(Exception):
    pass


def capture(key):
    u = c.windll.user32
    h = 0
    buf = c.create_unicode_buffer(1024)
    while True:
        h = u.FindWindowExW(0, h, "OrpheusBrowserHost", None)
        if not h:
            return None
        u.GetWindowTextW(h, buf, len(buf))
        if buf.value == " - ".join(key):
            if u.IsIconic(h) or not u.IsWindowVisible(h):
                stop()
                raise WindowHidden()
            break
    global stream
    if stream is None or stream.h != h or time.monotonic() - stream.latest[0] > 3:
        stop()
        stream = Stream(h)
    stamp, im = stream.latest
    return im if time.monotonic() - stamp < 1.2 else None


stream = None


class Stream:
    def __init__(self, h):
        from windows_capture import WindowsCapture
        from PIL import Image

        self.h = h
        self.latest = (time.monotonic(), None)
        depth = round(106 * c.windll.user32.GetDpiForWindow(h) / 96)
        cap = WindowsCapture(window_hwnd=h, cursor_capture=False)
        ready = __import__("threading").Event()

        @cap.event
        def on_frame_arrived(frame, control):
            now = time.monotonic()
            if self.latest[1] is not None and now - self.latest[0] < 0.1:
                return
            area = frame.frame_buffer[-min(depth, frame.height // 4) :, :, :3]
            self.latest = (now, Image.fromarray(area[:, :, ::-1].copy()))
            ready.set()

        @cap.event
        def on_closed():
            ready.set()

        self.control = cap.start_free_threaded()
        ready.wait(1)


def stop():
    global stream
    if stream:
        old, stream = stream, None
        try:
            old.control.stop()
        except Exception:
            pass


def fraction(im):
    import numpy as np

    w, h = im.size
    a = np.asarray(im, dtype=np.int16)[: int(h * 0.44)]
    if w >= 300 and len(a) > 10:
        stride = max(1, w // 200)
        top = np.max(np.abs(np.diff(a[:, ::stride], axis=0)), axis=2) >= 4
        pad = max(8, round(h * 0.09))
        for y in np.flatnonzero(top.mean(1) > 0.84) + 1:
            if y + 2 >= len(a):
                continue
            line = np.median(a[y : y + 3], axis=0)
            delta = np.max(abs(line - a[y - 1]), axis=1)
            track = np.flatnonzero(delta >= 4)
            if len(track) < w * 0.85:
                continue
            start, end = int(track[0]), int(track[-1]) + 1
            cuts = np.flatnonzero(np.max(abs(np.diff(line, axis=0)), axis=1) >= 12) + 1
            if len(cuts) > 80:
                continue
            candidates = []
            for x in cuts:
                if not start + pad < x < end - pad:
                    continue
                left = line[x - pad : x]
                right = line[x : x + pad]
                l = np.median(left, axis=0)
                r = np.median(right, axis=0)
                if np.max(abs(l - r)) < 16:
                    continue

                if np.max(abs(line[x - 3] - l)) > 12 or np.max(abs(line[x + 2] - r)) > 12:
                    continue
                if np.median(delta[x - pad : x]) < np.median(delta[x : x + pad]) + 8:
                    continue
                candidates.append(x)
            if candidates and candidates[-1] - candidates[0] <= 4:
                return float((np.mean(candidates) - start) / (end - start))
    red = (a[:, :, 0] - a[:, :, 1] > 48) & (a[:, :, 0] - a[:, :, 2] > 32) & (a[:, :, 0] > 135)
    rows = np.flatnonzero(red[:, : max(3, w // 250)].mean(1) > 0.6)
    edges = []
    for y in rows:
        line = red[y]
        idx = int(line.sum())
        if 3 < idx < w - 2 and line[:idx].mean() > 0.97 and not line[idx + 10 :].any():
            edges.append((y, idx))
    for group in np.split(
        np.array(edges), [i for i in range(1, len(edges)) if edges[i][0] != edges[i - 1][0] + 1]
    ):
        if 2 <= len(group) <= max(12, h // 10) and np.ptp(group[:, 1]) < 12:
            return float(np.median(group[:, 1]) / w)
    return None


async def read(engine, key):
    im = capture(key)
    if im is None:
        if stream and c.windll.user32.IsIconic(stream.h):
            stop()
        return None
    ratio = fraction(im)
    if ratio is not None:
        return ("bar", ratio)
    im = ImageOps.autocontrast(im.convert("L"))
    scale = min(3, 4000 / im.width)
    im = im.resize((int(im.width * scale), int(im.height * scale)))
    writer = DataWriter()
    writer.write_bytes(im.convert("RGBA").tobytes())
    bmp = SoftwareBitmap.create_copy_from_buffer(
        writer.detach_buffer(), BitmapPixelFormat.BGRA8, im.width, im.height, BitmapAlphaMode.IGNORE
    )
    result = await engine.recognize_async(bmp)
    bmp.close()
    writer.close()
    matches = re.findall(r"(?<!\d)(\d(?:[ \t]*\d)?)[ \t]*[:：][ \t]*([0-5][ \t]*\d)(?!\d)", result.text)
    if len(matches) == 2:
        pos, end = [60 * int("".join(m.split())) + int("".join(s.split())) for m, s in matches]
        if 0 <= pos <= end and end > 0:
            return pos, end
    return None
