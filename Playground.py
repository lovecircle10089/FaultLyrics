"""Local input and visual effects for the opt-in lyric playground."""

from math import hypot, sin, cos, exp, pi
from random import Random
from time import monotonic as now
from PySide6.QtCore import Qt, QObject, QEvent, QPointF, QRectF, QTimer
from PySide6.QtGui import (
    QTransform,
    QPainterPathStroker,
    QPainterPath,
    QPolygonF,
    QCursor,
    QPainter,
    QColor,
    QPen,
    QFont,
    QRegion,
)
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QCheckBox,
    QComboBox,
    QSpinBox,
    QLineEdit,
    QApplication,
)

CYAN = "#64f3e7"
PINK = "#ff789a"
LILAC = "#c3b5ff"
LEFT = Qt.LeftButton
RIGHT = Qt.RightButton


class Playground(QObject):
    modes = [
        ("cut", "碎字", "左键点碎，按住划切"),
        ("beat", "节奏共鸣", "敲击键盘，整屏歌词随之震动"),
        ("aim", "歌词狙击", "光圈收拢到白环时点击目标"),
        ("field", "磁场", "左吸右斥，拖住文字后松手甩出"),
        ("keys", "演奏", "按文字上方的字母，点亮对应目标"),
    ]
    defaults = dict(
        bladeWidth=14,
        pieceMin=12,
        scatterMs=420,
        beatGap=0,
        beatStyle=0,
        beatPower=100,
        beatMs=360,
        blade=CYAN,
        bladeRandom=False,
        waveColor=CYAN,
        waveRandom=False,
        waveShape=0,
        cutMode=0,
        cut=True,
        beat=True,
        aim=True,
        field=True,
        keys=True,
        force=100,
        radius=220,
        pullPower=100,
        pushPower=100,
        hoverField=0,
        density=14,
        window=900,
        unit=0,
        trigger=0,
        letters="ASDFJKL",
        hud=True,
    )

    def __init__(self, ui):
        super().__init__(ui)
        self.ui = ui
        self.layer = ui.layer
        self.widgets = {}
        self.rand = Random()
        box = ui.pages["游乐场"]

        def row():
            r = QHBoxLayout()
            box.addLayout(r)
            return r

        def label(text, kind=""):
            w = QLabel(text)
            w.setWordWrap(True)
            w.setObjectName(kind)
            box.addWidget(w)
            return w

        def button(r, text, fn):
            w = QPushButton(text)
            w.clicked.connect(lambda checked=False: fn())
            r.addWidget(w)
            return w

        def number(row, name, title, low, high, step, suffix):
            w = QSpinBox()
            w.setRange(low, high)
            w.setSingleStep(step)
            w.setSuffix(suffix)
            self.widgets[name] = w
            row.addWidget(QLabel(title))
            row.addWidget(w, 1)

        label("桌面互动", "section")
        self.desktop = False
        self.switch = QCheckBox("桌面共存")
        self.switch.setToolTip("让互动直接出现在桌面字幕上，不拦截鼠标。")
        self.switch.toggled.connect(self.toggleDesktop)
        label("左侧开启桌面共存后，鼠标仍会操作下方窗口。仅悬停时，经过文字即可触发。", "hint")
        self.bgSpace = QCheckBox("跨窗口共鸣 · 仅本次运行有效")
        box.addWidget(self.bgSpace)
        self.bgSpace.setToolTip("在其他窗口中也能触发动画。不拦截、保存或发送输入，关闭共存后自动取消。")
        self.beatStatus = label("后台共鸣未开启", "hint")
        r = row()
        self.pad = button(r, "点击这里，聚焦后演奏", lambda: self.pad.setFocus())
        self.pad.installEventFilter(self)
        self.pad.setEnabled(False)
        self.hover = QCheckBox("仅悬停互动")
        self.hover.setToolTip("只改变鼠标触发方式，不影响键盘共鸣。")
        r.addWidget(self.hover)
        label("左键碎字或狙击，右键排斥，中键拖拽。键盘演奏需聚焦演奏区。", "hint")
        r = row()
        button(r, "沉浸试玩 · 循环演示", lambda: self.start(True))
        button(r, "沉浸模式 · 当前字幕", lambda: self.start(False))
        label("沉浸时接管字幕区域，按 Esc、点击退出或切换窗口返回。")
        self.report = label("未开启  ·  不改变普通字幕，可自由混搭五种玩法。", "now")
        r = row()
        r.addWidget(QLabel("玩法组合"))
        r.addStretch()
        for title, ids in [("全部", "11111"), ("鼠标", "10110"), ("键盘", "01001"), ("清空", "00000")]:
            button(r, title, lambda ids=ids: self.select(ids))
        for k, title, desc in self.modes:
            r = row()
            w = QCheckBox(title)
            w.setMinimumWidth(128)
            self.widgets[k] = w
            r.addWidget(w)
            h = QLabel(desc)
            h.setWordWrap(True)
            r.addWidget(h, 1)
        label("沉浸混搭时：左键优先狙击并碎字，Shift + 左键切换为吸引 / 拖拽。右键始终用于排斥。")
        label("碎字与划切", "section")
        r = row()
        r.addWidget(QLabel("碎字效果"))
        mode = QComboBox()
        mode.addItems(["粒子碎裂", "切开散去 · 可再切", "切开留字 · 可再切"])
        self.widgets["cutMode"] = mode
        r.addWidget(mode, 1)
        r = row()
        self.bladeButton = button(r, "刀光颜色", self.chooseBlade)
        self.widgets['bladeRandom'] = QCheckBox('炫彩随机')
        r.addWidget(self.widgets['bladeRandom'])
        self.colorRand = Random()
        self.wavePaths = {}
        for index, sides in ((2, 4), (3, 6), (4, 10)):
            outline = QPainterPath()
            for i in range(sides):
                angle = 2 * pi * i / sides - pi / 2
                radius = 0.46 if index == 4 and i % 2 else 1.0
                (outline.lineTo if i else outline.moveTo)(radius * cos(angle), radius * sin(angle))
            outline.closeSubpath()
            self.wavePaths[index] = outline
        heart = QPainterPath(QPointF(0, 0.94))
        heart.cubicTo(-0.25, 0.65, -1, 0.13, -1, -0.35)
        heart.cubicTo(-1, -1.03, -0.32, -1.12, 0, -0.60)
        heart.cubicTo(0.32, -1.12, 1, -1.03, 1, -0.35)
        heart.cubicTo(1, 0.13, 0.25, 0.65, 0, 0.94)
        heart.closeSubpath()
        self.wavePaths[5] = heart
        button(r, "默认色", lambda: self.setBlade(CYAN))
        r = row()
        for key, title, low, high, step, suffix in [
            ("pieceMin", "最小切块", 4, 100, 2, " px"),
            ("scatterMs", "散去时间", 150, 1200, 30, " ms"),
        ]:
            number(r, key, title, low, high, step, suffix)
        r = row()
        number(r, "bladeWidth", "判定宽度", 2, 40, 1, " px")
        number(r, "density", "碎片数量", 4, 36, 1, "")
        label("判定宽度不影响刀光外观。细长字按长边限切一次，其余按短边限制，每字最多 8 块。")
        label("节奏共鸣 · 键盘", "section")
        r = row()
        r.addWidget(QLabel("震动效果"))
        style = QComboBox()
        style.addItems(["经典脉冲", "左右震动", "上下震动", "四向震动", "仅波纹"])
        self.widgets["beatStyle"] = style
        r.addWidget(style, 1)
        number(r, "beatPower", "震动强度", 0, 200, 5, "%")
        r = row()
        number(r, "beatGap", "最小间隔", 0, 2000, 10, " ms")
        number(r, "beatMs", "持续时间", 50, 1500, 10, " ms")
        r = row()
        self.waveButton = button(r, "波纹颜色", self.chooseWave)
        self.widgets['waveRandom'] = QCheckBox('每次随机')
        r.addWidget(self.widgets['waveRandom'])
        button(r, '默认色', lambda: self.setWave(CYAN))
        r = row()
        r.addWidget(QLabel("波纹形状"))
        shape = QComboBox()
        shape.addItems(["圆形", "双圆环", "菱形", "六边形", "五角星", "爱心", "每次随机"])
        self.widgets['waveShape'] = shape
        r.addWidget(shape, 1)
        r = row()
        r.addWidget(QLabel("共鸣键位"))
        trigger = QComboBox()
        trigger.addItems(["任意普通键", "仅空格", "仅演奏键"])
        self.widgets["trigger"] = trigger
        r.addWidget(trigger, 1)
        label("磁场", "section")
        r = row()
        number(r, "pullPower", "吸引强度", 0, 300, 5, "%")
        number(r, "pushPower", "排斥强度", 0, 300, 5, "%")
        r = row()
        number(r, "radius", "磁场半径", 60, 600, 10, " px")
        r.addWidget(QLabel("悬停方向"))
        direction = QComboBox()
        direction.addItems(["排斥", "吸引"])
        self.widgets["hoverField"] = direction
        r.addWidget(direction, 1)
        label("桌面共存开启「仅悬停互动」后，悬停使用所选方向和对应强度。100% 为原力度，0% 关闭该方向的磁力。", "hint")
        label("手感与提示", "section")
        r = row()
        number(r, "force", "反馈强度", 10, 200, 10, "%")
        r = row()
        number(r, "window", "收圈时长", 350, 2000, 50, " ms")
        r.addWidget(QLabel("目标"))
        unit = QComboBox()
        unit.addItems(["每句一个", "逐字"])
        self.widgets["unit"] = unit
        r.addWidget(unit, 1)
        r = row()
        r.addWidget(QLabel("演奏键位"))
        w = QLineEdit()
        w.setMaxLength(26)
        self.widgets["letters"] = w
        r.addWidget(w, 1)
        w.editingFinished.connect(self.normalize)
        self.widgets["hud"] = QCheckBox("显示连击")
        r.addWidget(self.widgets["hud"])
        button(r, "恢复默认", lambda: self.restore({}))
        box.addStretch()

        def cutControls(i):
            self.widgets["density"].setEnabled(i == 0)
            self.widgets["pieceMin"].setEnabled(i != 0)
            self.widgets["scatterMs"].setEnabled(i == 1)

        mode.currentIndexChanged.connect(cutControls)
        cutControls(0)
        self.restore({})
        self.layer.installEventFilter(self)
        for w in self.widgets.values():
            signal = (
                w.toggled
                if isinstance(w, QCheckBox)
                else w.valueChanged
                if isinstance(w, QSpinBox)
                else w.currentIndexChanged
                if isinstance(w, QComboBox)
                else w.editingFinished
            )
            signal.connect(self.refresh)
        self.samples = []
        self.sampleTimer = QTimer(self)
        self.sampleTimer.setTimerType(Qt.PreciseTimer)
        self.sampleTimer.setInterval(8)
        self.sampleTimer.timeout.connect(self.samplePointer)
        self.hover.toggled.connect(self.refresh)
        self.hover.toggled.connect(self.focusBeat)
        self.beatCount = 0
        self.downMask = None
        self.hoverLocks = set()
        self.hoverPaths = {}
        self.beatTimer = QTimer(self)
        self.beatTimer.setTimerType(Qt.PreciseTimer)
        self.beatTimer.setInterval(8)
        self.beatTimer.timeout.connect(self.backgroundBeat)
        self.bgSpace.toggled.connect(self.syncBeat)

    def syncBeat(self, *args):
        self.beatTimer.stop()
        self.downMask = None
        if self.desktop:
            self.report.setText(
                f"桌面共存 · 共鸣 {self.beatCount} 次 · "
                + (
                    "未启用节奏共鸣"
                    if not self.o["beat"]
                    else "跨窗口开启"
                    if self.bgSpace.isChecked()
                    else "仅本窗口"
                )
            )
        if not self.desktop or not self.bgSpace.isChecked():
            self.beatStatus.setText(
                "跨窗口待启动 · 请开启桌面共存"
                if self.bgSpace.isChecked()
                else "仅本窗口 · 要在其他软件里触发请勾选跨窗口共鸣"
            )
            return
        if not self.o["beat"]:
            self.beatStatus.setText("请先勾选「节奏共鸣」")
            return
        ordinary = (32, *range(48, 58), *range(65, 91), *range(96, 112), *range(186, 193), *range(219, 223))
        self.beatKeys = (ordinary, (32,), tuple(map(ord, self.o["letters"])))[self.o["trigger"]]
        self.beatStatus.setText(
            "后台共鸣已开启 · " + self.widgets["trigger"].currentText() + " · 关闭桌面共存即停止"
        )
        self.beatTimer.start()
        self.backgroundBeat()

    def focusBeat(self, *args):
        if self.desktop and self.o["beat"] and self.pad.isVisible():
            self.pad.setFocus()

    def backgroundBeat(self):
        if (
            not self.desktop
            or not self.bgSpace.isChecked()
            or not self.o["beat"]
            or not self.layer.isVisible()
            or not self.ages
            or QApplication.activeModalWidget()
        ):
            self.downMask = None
            return
        from ctypes import windll

        # Use the foreground HWND rather than Qt's last active window, which can be stale.
        if self.ui.isActiveWindow() and windll.user32.GetForegroundWindow() == int(self.ui.winId()):
            self.downMask = None
            return
        from ctypes import windll

        self.beatEdge(windll.user32.GetAsyncKeyState)

    def beatEdge(self, state):
        # Only current button state is retained between ticks. No input text or event history.
        mask = 0
        for i, vk in enumerate(self.beatKeys):
            if state(vk) & 0x8000:
                mask |= 1 << i
        old, self.downMask = self.downMask, mask
        if old is not None and mask & ~old and not any(state(v) & 0x8000 for v in (17, 18, 91, 92)):
            self.resonate()

    def chooseWave(self):
        from PySide6.QtWidgets import QColorDialog
        color = QColorDialog.getColor(QColor(self.waveColor), self.ui, '波纹颜色')
        if color.isValid():
            self.setWave(color.name())

    def setWave(self, value):
        col = QColor(value) if isinstance(value, str) else QColor()
        self.waveColor = col.name() if col.isValid() else CYAN
        self.waveButton.setText('波纹颜色  ' + self.waveColor.upper())
        self.waveButton.setStyleSheet('border-bottom:4px solid ' + self.waveColor + ';')
        self.widgets['waveRandom'].setChecked(False)
        if self.desktop:
            self.o['waveColor'] = self.waveColor

    def vivid(self, channel):
        hue = (getattr(self, channel, 0) + self.colorRand.randrange(55, 306)) % 360
        setattr(self, channel, hue)
        return QColor.fromHsv(hue, 174, 255).name()

    def trace(self, a, b):
        color = self.vivid('bladeHue') if self.o['bladeRandom'] else self.o['blade']
        self.traces.append((now(), a, b, color))
        if len(self.traces) > 36:
            del self.traces[:-36]

    def chooseBlade(self):
        from PySide6.QtWidgets import QColorDialog

        color = QColorDialog.getColor(QColor(self.blade), self.ui, "刀光颜色")
        if color.isValid():
            self.setBlade(color.name())

    def setBlade(self, value):
        col = QColor(value) if isinstance(value, str) else QColor()
        self.blade = col.name() if col.isValid() else CYAN
        self.widgets['bladeRandom'].setChecked(False)
        self.bladeButton.setText("刀光颜色  " + self.blade.upper())
        self.bladeButton.setStyleSheet("border-bottom:4px solid " + self.blade + ";")
        if self.desktop:
            self.o["blade"] = self.blade

    def refresh(self, *args):
        if not self.desktop:
            return
        previous = self.o
        self.o = self.options()
        self.mult = self.o["force"] / 100
        if any(previous[k] != self.o[k] for k in ("pullPower", "pushPower", "hoverField")):
            self.pointerChanged = now()
            self.layer.update()
        if not self.o["beat"]:
            self.pulse = -100.0
        self.syncBeat()
        self.syncPointer()
        if (
            any(
                previous[k] != self.o[k]
                for k in self.o
                if k not in ("beatGap", "beatStyle", "beatPower", "beatMs", "trigger", "bladeRandom", "waveRandom", "waveShape", "waveColor", "blade",
                             "pullPower", "pushPower", "hoverField")
            )
            or self.sender() is self.hover
        ):
            self.idle()

    def idle(self):
        self.samples.clear()
        self.hoverLocks.clear()
        self.hoverPaths.clear()
        self.lastPointer = None
        self.prevButtons = None
        self.hot = None
        self.action = ""
        self.drag = None
        self.mouse = QPointF(-5000, -5000)
        for name in (
            "shapes",
            "pieces",
            "vanishing",
            "spreads",
            "stroke",
            "body",
            "notes",
            "cells",
            "targets",
            "traces",
            "waves",
            "particles",
            "ages",
            "flashes",
            "broken",
            "scored",
        ):
            getattr(self, name).clear()

    def select(self, bits):
        for (k, _, _), b in zip(self.modes, bits):
            self.widgets[k].setChecked(b == "1")

    def normalize(self):
        w = self.widgets["letters"]
        w.setText(
            "".join(dict.fromkeys(c for c in w.text().upper() if "A" <= c <= "Z")) or self.defaults["letters"]
        )

    def restore(self, data):
        if not isinstance(data, dict):
            data = {}
        self.setBlade(data.get("blade", CYAN))
        self.setWave(data.get('waveColor', CYAN))
        for k, w in self.widgets.items():
            d = self.defaults[k]
            v = data.get(k, d)
            if type(v) != type(d):
                v = d
            if isinstance(w, QCheckBox):
                w.setChecked(v)
            elif isinstance(w, QSpinBox):
                w.setValue(max(w.minimum(), min(w.maximum(), v)))
            elif isinstance(w, QComboBox):
                w.setCurrentIndex(v if 0 <= v < w.count() else d)
            else:
                w.setText(v)
        self.normalize()
        self.refresh()

    def options(self):
        return {
            k: (
                w.isChecked()
                if isinstance(w, QCheckBox)
                else w.value()
                if isinstance(w, QSpinBox)
                else w.currentIndex()
                if isinstance(w, QComboBox)
                else w.text()
            )
            for k, w in self.widgets.items()
        } | dict(blade=self.blade, waveColor=self.waveColor)

    def toggleDesktop(self, on):
        if on:
            self.start(False, True)
        elif self.desktop:
            self.stop()

    def start(self, practice, desktop=False):
        l = self.layer
        if l.game and self.desktop and not desktop:
            self.stop(False)
        if l.game:
            return
        self.normalize()
        self.o = self.options()
        if not any(self.o[k] for k, _, _ in self.modes):
            self.switch.setChecked(False)
            self.report.setText("先勾选至少一种玩法。")
            return
        self.practice = practice
        self.started = self.t = now()
        self.mult = self.o["force"] / 100
        self.hoverLocks.clear()
        self.beatCount = 0
        self.hits = self.combo = self.best = 0
        self.last = self.pulse = -100.0
        self.particles = []
        self.waves = []
        self.flashes = {}
        self.broken = set()
        self.scored = set()
        self.body = {}
        self.ages = {}
        self.notes = {}
        self.targets = {}
        self.cells = {}
        self.traces = []
        self.shapes = {}
        self.pieces = {}
        self.vanishing = {}
        self.spreads = {}
        self.stroke = set()
        self.pendingCut = None
        self.mouse = QPointF(-5000, -5000)
        self.action = ""
        self.drag = None
        self.exitRect = QRectF()
        self.ready = False
        if desktop:
            self.desktop = True
            self.bgSpace.setEnabled(True)
            QApplication.instance().installEventFilter(self)
            self.pad.setEnabled(True)
            self.prevButtons = None
            self.hot = None
            self.report.setText("桌面共存中  ·  鼠标穿透，关闭左侧开关即可停止。")
            l.game = self
            self.ready = True
            self.ui.tick()
            self.syncBeat()
            self.syncPointer()
            self.focusBeat()
            return
        self.flags = l.windowFlags()
        l.hide()
        l.setWindowFlags(Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        l.setAttribute(Qt.WA_ShowWithoutActivating, False)
        l.setFocusPolicy(Qt.StrongFocus)
        l.setMouseTracking(True)
        l.setCursor(Qt.CrossCursor)
        l.setWindowOpacity(self.ui.alpha.value() / 100)
        self.ui.hide()
        l.game = self
        self.ui.tick()
        l.raise_()
        l.activateWindow()
        l.setFocus()
        self.ready = True

    def stop(self, show=True):
        l = self.layer
        if not l.game:
            return
        if self.desktop:
            self.sampleTimer.stop()
            self.samples.clear()
            QApplication.instance().removeEventFilter(self)
            self.bgSpace.setChecked(False)
            self.beatTimer.stop()
            self.downMask = None
            self.desktop = False
            self.ready = False
            l.game = None
            self.pad.setEnabled(False)
            self.switch.setChecked(False)
            self.report.setText(f"桌面互动已关闭  ·  互动 {self.hits} 次")
            self.idle()
            self.ui.paintKey = None
            if show:
                self.ui.tick()
                l.update()
            return
        self.ready = False
        l.game = None
        l.hide()
        l.setWindowFlags(self.flags)
        l.setAttribute(Qt.WA_ShowWithoutActivating, True)
        l.setFocusPolicy(Qt.NoFocus)
        l.setMouseTracking(False)
        l.unsetCursor()
        l.setWindowOpacity(self.ui.alpha.value() / 100)
        self.report.setText(
            f"已退出  ·  互动 {self.hits} 次    最高连击 {self.best}    用时 {int(now() - self.started)} 秒"
        )
        self.cells.clear()
        self.body.clear()
        self.particles.clear()
        self.ui.paintKey = None
        if show:
            self.ui.show()
            self.ui.tick()
            self.ui.raise_()
            self.ui.activateWindow()

    def eventFilter(self, obj, e):
        if self.desktop and obj is not self.pad:
            if (
                e.type() == QEvent.KeyPress
                and isinstance(obj, QWidget)
                and obj.window() is self.ui
                and self.cells
                and self.o["beat"]
            ):
                from PySide6.QtWidgets import QAbstractSpinBox, QTextEdit, QPlainTextEdit

                if (
                    obj is not QApplication.focusWidget()
                    or isinstance(obj, (QLineEdit, QAbstractSpinBox, QTextEdit, QPlainTextEdit, QComboBox))
                    or QApplication.activeModalWidget()
                    or QApplication.activePopupWidget()
                ):
                    return False
                if (
                    not e.isAutoRepeat()
                    and not e.modifiers() & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier)
                    and 32 <= e.key() <= 126
                ):
                    if self.acceptBeat(chr(e.key()).upper()):
                        self.resonate()
                        return e.key() != Qt.Key_Space or not isinstance(obj, (QPushButton, QCheckBox))
            return False
        if obj is self.pad:
            if e.type() in (QEvent.FocusIn, QEvent.FocusOut):
                self.pad.setText(
                    "演奏中 · Esc 结束" if e.type() == QEvent.FocusIn else "点击这里，聚焦后演奏"
                )
                return False
            if self.desktop and e.type() == QEvent.KeyPress:
                if e.key() == Qt.Key_Escape:
                    self.pad.clearFocus()
                    return True
                if 32 <= e.key() <= 126 and not e.modifiers() & (
                    Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier
                ):
                    if not e.isAutoRepeat() and self.cells:
                        self.key(e.key())
                    return True
            return False
        if self.desktop or not getattr(obj, "game", None):
            return False
        t = e.type()
        if t in (QEvent.WindowDeactivate, QEvent.Close):
            if self.ready:
                QTimer.singleShot(0, self.stop)
            return t == QEvent.Close
        if t == QEvent.KeyPress:
            if e.key() == Qt.Key_Escape:
                self.stop()
            elif not e.isAutoRepeat() and not e.modifiers() & (
                Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier
            ):
                self.key(e.key())
            return True
        if t in (
            QEvent.MouseButtonPress,
            QEvent.MouseButtonDblClick,
            QEvent.MouseMove,
            QEvent.MouseButtonRelease,
        ):
            pos = e.position()
            prev = self.mouse
            self.mouse = pos
            if t == QEvent.MouseMove:
                if self.action == "cut":
                    self.slice(prev, pos)
            elif t == QEvent.MouseButtonRelease:
                if e.button() == getattr(self, "button", e.button()):
                    self.drag = None
                    self.action = ""
            else:
                if self.exitRect.contains(pos):
                    self.stop()
                    return True
                self.button = e.button()
                self.press(pos, e.button(), bool(e.modifiers() & Qt.ShiftModifier))
            return True
        return False

    def begin(self, frames):
        t = now()
        self.dt = min(0.042, max(0.001, t - self.t))
        self.t = t
        ages = {f[:2]: f[2] for f in frames}
        alive = {line for line, a in ages.items() if a + 0.12 >= self.ages.get(line, -1)}
        self.ages = ages
        for name in ("broken", "scored"):
            setattr(self, name, {k for k in getattr(self, name) if k[:2] in alive})
        for name in ("body", "flashes", "notes", "pieces", "vanishing", "spreads"):
            setattr(self, name, {k: v for k, v in getattr(self, name).items() if k[:2] in alive})
        for k, (start, duration) in list(self.vanishing.items()):
            if t - start >= duration:
                self.broken.add(k)
                self.pieces.pop(k, None)
                self.spreads.pop(k, None)
                self.vanishing.pop(k, None)
        self.hoverPaths.clear()
        self.cells = {}
        self.targets = {}
        self.shapes = {}
        self.region = QRegion()
        for zone in self.layer.zones:
            self.region = self.region.united(QRegion(zone))
        from PySide6.QtCore import QRect

        for h in self.layer.spatial[-1]:
            self.region = self.region.subtracted(QRegion(QRect(*h)))
        if self.desktop:
            return
        p = QPainter(self.layer)
        p.setClipRegion(self.region)
        p.fillRect(self.layer.rect(), QColor(7, 9, 24, 46))
        p.end()

    def motion(self, k, center):
        x, y, vx, vy = self.body.get(k, (0.0, 0.0, 0.0, 0.0))
        dt = self.dt
        dx = self.mouse.x() - center.x()
        dy = self.mouse.y() - center.y()
        dist = hypot(dx, dy)
        radius = self.o["radius"]
        weight = max(0, 1 - dist / radius) ** 2
        tx = ty = 0.0
        if self.drag == k:
            tx, ty = dx, dy
        elif weight:
            if self.action == "pull":
                force = 1.55 * self.o["pullPower"]
            elif self.action == "push":
                force = -1.8 * self.o["pushPower"]
            elif self.desktop and self.hover.isChecked() and self.o["hoverField"] == 1:
                force = 0.19 * self.o["pullPower"]
            else:
                force = -0.19 * self.o["pushPower"]
            strength = force * 0.01 * weight * self.mult
            tx, ty = dx * strength, dy * strength
        steps = max(1, int(dt / 0.008) + 1)
        h = dt / steps
        for _ in range(steps):
            spring, damp = (490, 30) if self.drag == k else (96, 9)
            vx += (spring * (tx - x) - damp * vx) * h
            vy += (spring * (ty - y) - damp * vy) * h
            x += vx * h
            y += vy * h
        self.body[k] = (x, y, vx, vy)
        return x, y

    def currentParts(self, k, draw=None):
        parts = self.pieces[k]
        if k in self.vanishing and self.o["cutMode"] == 1:
            # Pieces move continuously along their own normals; recutting never resets the fade.
            result = []
            for path, v, born, spin, drag, drift in parts:
                dt = max(0, self.t - born)
                u = min(1, dt / self.vanishing[k][1])
                travel = (1 - exp(-drag * u)) / drag * self.vanishing[k][1] * 1.65
                center = path.boundingRect().center()
                shift = v * travel + drift * (u * u)
                tr = QTransform()
                tr.translate(center.x() + shift.x(), center.y() + shift.y())
                tr.rotate(spin * (1 - exp(-2.5 * u)))
                tr.translate(-center.x(), -center.y())
                if draw is not None:
                    draw.append((path, tr))
                result.append(tr.map(path))
            return result
        moving = k in self.spreads
        if moving:
            stamp, offset = self.spreads[k]
            u = max(0, min(1, (self.t - stamp) / 0.28))
            if u >= 1:
                self.spreads.pop(k, None)
                moving = False
        if draw is not None:
            draw.extend((piece, None) for piece in (parts[:-2] if moving else parts))
        if not moving:
            return parts
        back = offset * ((1 - u) ** 3)
        if draw is not None:
            draw.append((parts[-2], QTransform.fromTranslate(back.x(), back.y())))
            draw.append((parts[-1], QTransform.fromTranslate(-back.x(), -back.y())))
        return parts[:-2] + [parts[-2].translated(back), parts[-1].translated(-back)]

    def visualPath(self, k, original, draw=None):
        if k not in self.pieces:
            return original
        path = QPainterPath()
        for piece in self.currentParts(k, draw):
            path.addPath(piece)
        return path

    def glyph(self, p, path, item, j, remaining, clip, ink, visiblePath):
        k = (*item[:2], j)
        if k in self.broken:
            return False
        if path.isEmpty():
            return True
        if k in self.vanishing:
            start, duration = self.vanishing[k]
            p.setOpacity(p.opacity() * max(0, min(1, 1 - (self.t - start) / duration)))
        tr = p.worldTransform()
        rect = tr.mapRect(visiblePath.boundingRect())
        base = rect.center()
        x = y = 0
        if self.o["field"] and (
            k in self.body
            or (
                abs(self.mouse.x() - base.x()) < self.o["radius"]
                and abs(self.mouse.y() - base.y()) < self.o["radius"]
            )
        ):
            x, y = self.motion(k, base)
        hit = max(0, 1 - (self.t - self.flashes.get(k, -100)) / 0.38)
        beat = max(0, min(1, 1 - (self.t - self.pulse) * 1000 / self.o["beatMs"]))
        style = self.o["beatStyle"]
        power = self.o["beatPower"] / 100
        if style == 4 or not power:
            beat = 0
        if beat and style in (1, 2, 3):
            phase = (1 - beat) * 20
            strength = beat * power * 12 * self.mult
            if style != 2:
                x += strength * sin(phase + 1.2)
            if style != 1:
                y += strength * sin(phase * 1.37 + 0.8)
            beat = 0
        a = (hit + beat * power * min(1.6, 1 + self.combo * 0.025)) * self.mult
        if x or y or a:
            c = path.boundingRect().center()
            inv = tr.inverted()[0]
            p.translate(inv.map(base + QPointF(x, y)) - c)
            p.translate(c)
            p.rotate(max(-32, min(32, x * 0.16)) + hit * 12 * sin(hit * 5))
            s = 1 + a * 0.19
            p.scale(s, s)
            p.translate(-c)
            p.translate(a * 3 * sin(beat * 19 + j), -a * 6)
            if a > 0.03:
                for sign, col in [(-1, PINK), (1, CYAN)]:
                    p.save()
                    p.translate(sign * 8 * a, 0)
                    p.setOpacity(p.opacity() * min(0.82, a))
                    p.fillPath(visiblePath, QColor(col))
                    p.restore()
            rect = p.worldTransform().mapRect(visiblePath.boundingRect())
        if p.opacity() > 0.05 and clip.intersects(rect.toAlignedRect()):
            box = rect.toAlignedRect()
            if clip.rectCount() == 1 and clip.boundingRect().contains(box):
                center = QPointF(box.center())
            else:
                center = QPointF(clip.intersected(QRegion(box)).boundingRect().center())
            if clip.contains(center.toPoint()):
                self.cells[k] = (center, rect, remaining, clip, ink)
                if self.desktop and self.hover.isChecked() and (self.o["cut"] or self.o["aim"]):
                    self.hoverPaths[k] = (visiblePath, p.worldTransform())
                if self.o["cutMode"] and self.o["cut"]:
                    self.shapes[k] = (path, p.worldTransform())
        return True

    def register(self):
        t = now()
        self.combo = self.combo + 1 if t - self.last < 1.65 else 1
        self.last = t
        self.best = max(self.best, self.combo)
        self.hits += 1

    def wave(self, pos, color, text="", size=90, shape=0):
        if shape == 6:
            shape = self.colorRand.randrange(6)
        self.waves.append((now(), pos, color, text, size, shape))
        self.waves = self.waves[-32:]

    def acceptBeat(self, ch):
        trigger = self.o["trigger"]
        return self.o["beat"] and (
            not trigger or trigger == 1 and ch == " " or trigger == 2 and ch in self.o["letters"]
        )

    def resonate(self, count=True):
        stamp = now()
        if not self.o["beat"] or (stamp - self.pulse) * 1000 < self.o["beatGap"]:
            return False
        self.pulse = stamp
        self.beatCount += 1
        if self.desktop:
            self.report.setText(
                f"桌面共存 · 共鸣 {self.beatCount} 次 · "
                + ("跨窗口开启" if self.bgSpace.isChecked() else "仅本窗口")
            )
            self.layer.update()
        self.wave(
            self.cells[next(reversed(self.cells))][0]
            if self.cells
            else QPointF(self.layer.zones[0].center()),
            self.vivid('waveHue') if self.o['waveRandom'] else self.o['waveColor'],
            "",
            210,
            self.o['waveShape'],
        )
        if count:
            self.register()
        return True

    def key(self, code):
        if not 32 <= code <= 126:
            return
        ch = chr(code).upper()
        played = False
        if self.o["keys"]:
            for k, note in self.notes.items():
                if note == ch and k in self.targets:
                    self.flash(k)
                    self.wave(self.cells[k][0], LILAC, ch)
                    played = True
                    if len(self.targets) > len(self.notes):
                        self.notes.pop(k)
                    break
        if self.acceptBeat(ch):
            played = self.resonate(False) or played
        if played:
            self.register()

    def flash(self, k):
        for g in self.cells:
            if g == k or not self.o["unit"] and g[:2] == k[:2]:
                self.flashes[g] = now()

    def nearest(self, pos, targets=False):
        choices = []
        for k, (c, r, left, clip, ink) in self.cells.items():
            if k in self.broken or not clip.contains(pos.toPoint()):
                continue
            if targets and (k not in self.targets or not self.targets[k]):
                continue
            d = hypot(pos.x() - c.x(), pos.y() - c.y())
            if r.adjusted(-6, -6, 6, 6).contains(pos) or d < 23:
                choices.append((d, k))
        return min(choices)[1] if choices else None

    def press(self, pos, button, shift):
        self.action = ""
        self.drag = None
        if not self.region.contains(pos.toPoint()):
            return
        if button == RIGHT and self.o["field"]:
            self.action = "push"
            self.wave(pos, PINK)
            return
        if button != LEFT:
            return
        if self.o["field"] and (shift or not (self.o["cut"] or self.o["aim"])):
            self.drag = self.nearest(pos)
            self.action = "pull"
            self.wave(pos, CYAN)
            self.register()
            return
        aimed = self.nearest(pos, True) if self.o["aim"] else None
        if aimed:
            self.scored.add(aimed if self.o["unit"] else aimed[:2])
            self.targets[aimed] = False
            self.flash(aimed)
            err = abs(self.cells[aimed][2] - self.goal(aimed))
            self.wave(pos, CYAN if err < 0.12 else LILAC, "PERFECT" if err < 0.12 else "HIT")
            self.register()
        if self.o["cut"]:
            self.stroke.clear()
            self.pendingCut = None
            self.action = "cut"
            k = aimed or self.nearest(pos)
            if k:
                d = self.hoverDir if self.desktop and self.hover.isChecked() else QPointF(0.8, -0.6)
                self.breakup(k, d.x(), d.y(), not aimed, True, pos)
        elif not aimed and self.o["field"]:
            self.action = "pull"
            self.drag = self.nearest(pos)

    def slice(self, a, b):
        dx = b.x() - a.x()
        dy = b.y() - a.y()
        length = max(1, hypot(dx, dy))
        if not self.desktop or self.nearest(b):
            self.trace(a, b)
        # A drag may start on the first character before its direction is known.
        if self.pendingCut and length >= 2:
            key, stamp, parts, point = self.pendingCut
            self.pendingCut = None
            if key in self.shapes and now() - stamp < 0.18 and (self.o["cutMode"] != 1 or len(parts) == 1):
                self.divide(key, parts, point, QPointF(dx / length, dy / length))
        for k, (c, r, _, clip, _) in self.cells.items():
            if k in self.broken:
                continue
            u = min(1, max(0, ((c.x() - a.x()) * dx + (c.y() - a.y()) * dy) / length**2))
            q = a + (b - a) * u
            radius = self.o["bladeWidth"] / 2
            if clip.contains(q.toPoint()) and r.adjusted(-radius, -radius, radius, radius).contains(q):
                self.breakup(k, dx / length, dy / length, point=q)

    def breakup(self, k, dx, dy, count=True, tap=False, point=None):
        if k in self.broken:
            return
        c, r, _, clip, ink = self.cells[k]
        direction = QPointF(dx, dy)
        if self.o["cutMode"]:
            if k not in self.shapes or k in self.stroke:
                return
            parts = self.currentParts(k) if k in self.pieces else [self.shapes[k][0]]
            if len(parts) >= 8:
                return
            if point is None:
                point = c
            if not self.divide(k, parts, point, direction):
                return
            self.stroke.add(k)
            if tap:
                self.pendingCut = (k, now(), parts, point)
            if count:
                self.register()
            return
        if count:
            self.register()
        self.broken.add(k)
        self.targets.pop(k, None)
        if tap:
            extent = direction * max(26, min(100, r.width() * 0.7))
            self.trace(c - extent, c + extent)
            dx, dy = 0, -1
        self.wave(c, PINK, "", 46)
        for i in range(self.o["density"]):
            th = self.rand.random() * 2 * pi
            v = self.rand.uniform(65, 310) * self.mult
            self.particles.append(
                (
                    now(),
                    c,
                    (cos(th) + dx * 0.65) * v,
                    (sin(th) + dy * 0.65) * v,
                    self.rand.choice([ink, QColor(CYAN), QColor(PINK)]),
                    self.rand.uniform(2, 7),
                )
            )
        self.particles = self.particles[-420:]

    def divide(self, k, parts, point, direction):
        original, tr = self.shapes[k]
        inv, ok = tr.inverted()
        if not ok:
            return False
        pos = inv.map(point)
        d = inv.map(point + direction) - pos
        scale = hypot(d.x(), d.y())
        if scale < 1e-7:
            return False
        d /= scale
        n = QPointF(-d.y(), d.x())

        def distance(piece):
            r = piece.boundingRect()
            delta = r.center() - pos
            return (
                not piece.contains(pos),
                not r.contains(pos),
                hypot(delta.x(), delta.y()),
                -r.width() * r.height(),
            )

        for piece in sorted(parts, key=distance):
            r = piece.boundingRect()
            size = hypot(r.width(), r.height())
            c = r.center()
            minimum = self.o["pieceMin"] * scale
            thin = min(r.width(), r.height()) < minimum
            if thin:
                if len(parts) != 1 or max(r.width(), r.height()) < 2.5 * minimum:
                    continue
                d = QPointF(0, 1) if r.width() > r.height() else QPointF(1, 0)
                n = QPointF(-d.y(), d.x())
            elif r.width() * r.height() < 2 * minimum**2:
                continue
            # Bisect the touched piece, not the original letter, on every new stroke.
            # Allow for both sides of the 13-unit outline before adding visible space.
            if self.o["cutMode"] == 1:
                # Follow the blade, with an off-centre split constrained by the minimum size.
                delta = pos - c
                bias = (delta.x() * n.x() + delta.y() * n.y()) * 0.46
                limit = min(r.width(), r.height()) * 0.14
                c += n * max(-limit, min(limit, bias + self.rand.uniform(-0.045, 0.045) * size))
            clearance = max(4 * scale, min(size * 0.085, 14 * scale))
            gap = 6.5 + clearance * min(1.6, max(0.6, self.mult))
            # Retry a centred cut, then a small angular correction, never lower the minimum.
            baseD = d
            center = r.center()
            pair = []
            attempts = [(c, 0)]
            if c != center:
                attempts.append((center, 0))
            attempts.extend(((center, 0.25), (center, -0.25)))
            for pivot, angle in attempts:
                d = QPointF(
                    baseD.x() * cos(angle) - baseD.y() * sin(angle),
                    baseD.y() * cos(angle) + baseD.x() * sin(angle),
                )
                n = QPointF(-d.y(), d.x())
                line = d * (size + 4)
                pair = []
                for sign in (-1, 1):
                    edge = n * (sign * (size + 4))
                    plane = QPainterPath()
                    plane.addPolygon(
                        QPolygonF(
                            [
                                pivot - line,
                                pivot + line,
                                pivot + line + edge,
                                pivot - line + edge,
                                pivot - line,
                            ]
                        )
                    )
                    half = piece.intersected(plane)
                    bounds = half.boundingRect()
                    extent = (
                        (bounds.width() if r.width() > r.height() else bounds.height())
                        if thin
                        else min(bounds.width(), bounds.height())
                    )
                    if half.isEmpty() or extent < minimum:
                        break
                    pair.append(half if self.o["cutMode"] == 1 else half.translated(n * (sign * gap)))
                if len(pair) == 2:
                    c = pivot
                    break
            if len(pair) != 2:
                d = baseD
                n = QPointF(-d.y(), d.x())
                continue
            if self.o["cutMode"] == 1:
                stamp = now()
                duration = self.o["scatterMs"] / 1000
                start, duration = self.vanishing.setdefault(k, (stamp, duration))
                if stamp - start >= duration:
                    return False
                speed = (
                    max(30 * scale, min(105 * scale, size * 0.66)) * min(1.6, max(0.6, self.mult)) / duration
                )
                previous = self.pieces.get(k, [])
                idx = next(i for i, v in enumerate(parts) if v is piece)
                carry = previous[idx][1] if len(parts) > 1 and idx < len(previous) else QPointF()
                keep = [v for i, v in enumerate(previous) if i != idx and i < len(parts)]
                for part, sign in zip(pair, (-1, 1)):
                    velocity = (
                        carry * 0.55
                        + n * (speed * sign * self.rand.uniform(0.58, 1.18))
                        + d * (speed * self.rand.uniform(-0.32, 0.43))
                    )
                    spin = sign * self.rand.uniform(-21, 28)
                    drag = self.rand.uniform(1.1, 2.65)
                    drift = d * (size * self.rand.uniform(-0.14, 0.14)) + n * (
                        size * self.rand.uniform(-0.08, 0.08)
                    )
                    keep.append((part, velocity, stamp, spin, drag, drift))
                self.pieces[k] = keep
            else:
                stamp = now()
                if k not in self.vanishing:
                    # Hold the split silhouette, then fade it in place.
                    self.vanishing[k] = (stamp + 0.90, 0.70)
                else:
                    start, duration = self.vanishing[k]
                    if stamp >= start + duration:
                        return False
                    # Direction correction replaces a split; only a new piece speeds it up.
                    if len(parts) >= len(self.pieces[k]):
                        factor = 0.72  # At most six recuts before the eight-piece limit.
                        self.vanishing[k] = (stamp + (start - stamp) * factor, duration * factor)
                self.pieces[k] = [v for v in parts if v is not piece] + pair
                self.spreads[k] = (stamp, n * gap)
            span = d * (size * 0.57)
            self.trace(tr.map(c - span), tr.map(c + span))
            return True
        return False

    def goal(self, k):
        return min(0.32, (self.cells[k][2] + self.ages[k[:2]]) * 0.18)

    def buildTargets(self):
        if not (self.o["keys"] or self.o["aim"]):
            return
        lines = {}
        for k in self.cells:
            lines.setdefault(k[:2], []).append(k)
        for line, group in lines.items():
            # The final glyph survives the original staggered fade longest.
            for k in group if self.o["unit"] else [group[-1]]:
                mark = k if self.o["unit"] else line
                self.targets[k] = (
                    self.o["aim"]
                    and mark not in self.scored
                    and self.cells[k][2] <= self.o["window"] / 1000 + self.goal(k)
                )
        # Keep a phrase's binding stable as the next character enters.
        old = {k[:2]: v for k, v in self.notes.items()}
        if self.o["unit"]:
            self.notes = {k: v for k, v in self.notes.items() if k in self.targets}
        else:
            self.notes = {k: old[k[:2]] for k in self.targets if k[:2] in old}
        if self.desktop and not self.pad.hasFocus():
            self.notes.clear()
        if self.o["keys"] and (not self.desktop or self.pad.hasFocus()):
            free = [c for c in self.o["letters"] if c not in self.notes.values()]
            self.rand.shuffle(free)
            for k in sorted(self.targets, key=lambda k: self.flashes.get(k, -100)):
                if free and k not in self.notes:
                    self.notes[k] = free.pop()

    def needsPaint(self, t, frames):
        if (
            self.samples
            or not self.ages
            or self.traces
            or self.particles
            or self.waves
            or self.spreads
            or any(t >= start for start, _ in self.vanishing.values())
        ):
            return True
        if t - self.pulse < self.o["beatMs"] / 1000 + 0.06 or t - self.last < 0.45:
            return True
        if self.o["aim"] and any(
            left <= self.o["window"] / 1000 + 0.35 + self.layer.gap for _, _, _, left in frames
        ):
            return True
        if self.o["field"] and (
            any(abs(vx) + abs(vy) > 0.08 for x, y, vx, vy in self.body.values())
            or t - getattr(self, "pointerChanged", -100) < 0.12
        ):
            return True
        if self.o["keys"] and self.pad.hasFocus() != bool(self.notes):
            return True
        return self.pointerState() != getattr(self, "lastPointer", None)

    def pointerState(self):
        # Observe pointer state only; never register system hooks or intercept input.
        pos = QCursor.pos()
        local = QPointF(self.layer.mapFromGlobal(pos))
        if (
            (
                self.ui.isVisible()
                and not self.ui.isMinimized()
                and self.ui.isActiveWindow()
                and self.ui.frameGeometry().contains(pos)
            )
            or QApplication.activeModalWidget()
            or QApplication.activePopupWidget()
        ):
            local = QPointF(-5000, -5000)
        buttons = 0
        if not self.hover.isChecked() and self.region.contains(local.toPoint()):
            from ctypes import windll

            for vk in (1, 2, 4):
                if windll.user32.GetAsyncKeyState(vk) & 0x8000:
                    buttons |= vk
        return local, buttons

    def syncPointer(self):
        self.sampleTimer.stop()
        self.samples.clear()
        if self.desktop and self.hover.isChecked() and (self.o["cut"] or self.o["aim"]):
            self.sampleTimer.start()

    def samplePointer(self):
        if not self.desktop or not self.layer.isVisible() or not self.ages:
            return
        state = self.pointerState()
        if state != (self.samples[-1] if self.samples else getattr(self, "lastPointer", None)):
            self.samples.append(state)
            if len(self.samples) > 24:
                self.samples = self.samples[::2]

    def desktopInput(self):
        pending, self.samples = self.samples, []
        for sample in pending:
            self.pointer(*sample)
            self.pointerChanged = self.t
        state = self.pointerState()
        if state != getattr(self, "lastPointer", None):
            self.pointerChanged = self.t
        self.lastPointer = state
        self.pointer(*state)

    def sweep(self, a, b, first=False):
        delta = b - a
        length = hypot(delta.x(), delta.y())
        if first or length < 0.75:
            return
        if not (self.o["cut"] or self.o["aim"]):
            return
        direction = delta / length if length > 1 else QPointF(0.8, -0.6)
        corridor = QPainterPath()
        corridor.moveTo(a)
        corridor.lineTo(b if length else b + QPointF(0.1, 0))
        stroker = QPainterPathStroker()
        stroker.setWidth(self.o["bladeWidth"])
        swept = stroker.createStroke(corridor)
        near = set()
        self.stroke.clear()
        self.pendingCut = None
        radius = self.o["bladeWidth"] * 0.5
        area = swept.boundingRect()
        probe = QRectF(b.x() - radius, b.y() - radius, 2 * radius, 2 * radius)
        for k, (c, r, left, clip, _) in self.cells.items():
            if k not in self.hoverPaths or k in self.broken:
                continue
            if not r.intersects(area):
                continue
            path, tr = self.hoverPaths[k]
            actual = tr.map(path)
            if actual.intersects(probe) and clip.contains(b.toPoint()):
                near.add(k)
            if k in self.hoverLocks or not actual.intersects(swept):
                continue
            contact = actual.intersected(swept)
            if contact.isEmpty():
                continue
            if not (
                clip.rectCount() == 1 and clip.boundingRect().contains(contact.boundingRect().toAlignedRect())
            ):
                mask = QPainterPath()
                mask.addRegion(clip)
                contact = contact.intersected(mask)
                if contact.isEmpty():
                    continue
            point = contact.boundingRect().center()
            if not clip.contains(point.toPoint()):
                point = contact.pointAtPercent(0.01)
            aim = self.o["aim"] and self.targets.get(k, False)
            if aim:
                self.scored.add(k if self.o["unit"] else k[:2])
                self.targets[k] = False
                self.flash(k)
                self.register()
                precise = abs(left - self.goal(k)) < 0.12
                self.wave(point, CYAN if precise else LILAC, "PERFECT" if precise else "HIT")
            if self.o["cut"]:
                self.breakup(k, direction.x(), direction.y(), not aim, False, point)
                if k in self.broken:
                    span = direction * min(42, r.width() * 0.55)
                    self.trace(point - span, point + span)
            if aim or k in self.broken or k in self.stroke:
                self.hoverLocks.add(k)
        self.hoverLocks.intersection_update(near)

    def pointer(self, pos, buttons):
        prev = self.mouse
        self.mouse = pos
        old = self.prevButtons
        self.prevButtons = buttons
        if self.hover.isChecked() and pos != QPointF(-5000, -5000):
            self.sweep(prev if old is not None else pos, pos, old is None)
            return
        if not self.region.contains(pos.toPoint()):
            self.hoverLocks.clear()
            self.hot = None
            self.action = ""
            self.drag = None
            self.prevButtons = None
            return
        if old is None:
            return
        down = buttons & ~old
        if not buttons:
            self.action = ""
            self.drag = None
        if down & 4 and self.o["field"]:
            self.press(pos, LEFT, True)
        elif down & 2 and self.o["field"]:
            self.press(pos, RIGHT, False)
        elif down & 1:
            self.press(pos, LEFT, False)
        elif buttons & 1 and self.action == "cut" and prev != pos:
            self.slice(prev, pos)

    def finish(self):
        self.buildTargets()
        if self.desktop:
            self.desktopInput()
        p = QPainter(self.layer)
        p.setRenderHint(QPainter.Antialiasing)
        p.setClipRegion(self.region)
        t = self.t

        def text(rect, s, col="white", size=10):
            p.setPen(QColor(col))
            p.setFont(QFont("Microsoft YaHei UI", size, QFont.Bold))
            p.drawText(rect, Qt.AlignCenter, s)

        def tile(r, s, col):
            p.setPen(QPen(QColor(col), 1))
            p.setBrush(QColor(16, 15, 37, 235))
            p.drawRoundedRect(r, 9, 9)
            text(r, s, col)

        def ring(c, r, col, width=2):
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor(col), width))
            p.drawEllipse(c, r, r)

        for k, aim in self.targets.items():
            if not aim and k not in self.notes:
                continue
            c, r, left, clip, _ = self.cells[k]
            p.save()
            p.setClipRegion(clip, Qt.IntersectClip)
            rad = max(18, min(65, max(r.width(), r.height()) * 0.52))
            if aim:
                d = (left - self.goal(k)) / (self.o["window"] / 1000)
                ring(c, rad, "white", 1)
                ring(c, rad + max(0, d) * 44, CYAN if abs(left - self.goal(k)) < 0.12 else PINK, 3)
            if k in self.notes:
                y = r.top() - 28
                if not clip.contains(QPointF(c.x(), y + 12).toPoint()):
                    y = c.y() + 5
                tile(QRectF(c.x() - 12, y, 24, 24), self.notes[k], LILAC)
            p.restore()
        self.traces = [v for v in self.traces if t - v[0] < 0.18]
        for start, a, b, color in self.traces:
            p.setPen(
                QPen(QColor(color), max(1, 5 * (1 - (t - start) / 0.18)), Qt.SolidLine, Qt.RoundCap)
            )
            p.drawLine(a, b)
        self.particles = [v for v in self.particles if t - v[0] < 0.62]
        for start, c, vx, vy, color, w in self.particles:
            age = max(0, t - start)
            p.setOpacity(1 - age / 0.62)
            q = c + QPointF(vx * age, vy * age + 245 * age * age)
            p.setPen(QPen(color, w))
            p.drawLine(q, q + QPointF(vx * 0.036, vy * 0.036))
        self.waves = [v for v in self.waves if t - v[0] < 0.54]
        for start, c, col, s, size, shape in self.waves:
            u = max(0, t - start) / 0.54
            p.setOpacity(1 - u)
            radius = 9 + size * (1 - (1 - u) ** 3)
            width = 3 - u * 2
            if shape in self.wavePaths:
                transform = QTransform().translate(c.x(), c.y()).scale(radius, radius)
                p.strokePath(transform.map(self.wavePaths[shape]), QPen(QColor(col), width))
            else:
                ring(c, radius, col, width)
                if shape == 1:
                    ring(c, radius * 0.74, col, width * 0.7)
            if s:
                text(QRectF(c.x() - 75, c.y() - 40 - u * 64, 150, 40), s, col, 15)
        p.setOpacity(1)
        if self.action in ("push", "pull"):
            ring(self.mouse, self.o["radius"], PINK if self.action == "push" else CYAN, 1)
        if self.desktop:
            p.end()
            return
        p.setClipping(False)
        z = self.layer.zones[0]
        self.exitRect = QRectF(z.right() - 94, z.top() + 8, 88, 30)
        tile(self.exitRect, "退出  Esc", PINK)
        if self.o["hud"] and z.width() > 300:
            tile(
                QRectF(z.left() + 8, z.top() + 8, 170, 30),
                f"{self.hits}  HIT   /   {self.combo if t - self.last < 1.65 else 0}  COMBO",
                CYAN,
            )
        if not self.ages and not self.practice:
            text(QRectF(z), "等待字幕  ·  Esc 返回试玩", LILAC, 12)
        p.end()
