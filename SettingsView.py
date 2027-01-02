"""Control panel layout. Each page owns one scroll area for its entire lifetime."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QShortcut, QKeySequence
from PySide6.QtWidgets import (
    QWidget,
    QLabel,
    QPushButton,
    QCheckBox,
    QSpinBox,
    QDoubleSpinBox,
    QComboBox,
    QFontComboBox,
    QColorDialog,
    QHBoxLayout,
    QVBoxLayout,
    QStackedWidget,
    QFrame,
    QScrollArea,
    QButtonGroup,
    QSizePolicy,
    QTimeEdit,
    QPlainTextEdit,
)

PAGES = (
    ("内容", "播放", "播放与同步"),
    ("内容", "文本", "自定义文本"),
    ("字幕", "外观", "文字与分句"),
    ("字幕", "布局", "空间布局"),
    ("字幕", "随机", "倾角与随机"),
    ("字幕", "动画", "动画与特效"),
    ("字幕", "预设", "风格预设"),
    ("互动", "游乐场", "失序游乐场"),
)


def spin(low, high, default, suffix="", step=1):
    field = QDoubleSpinBox() if isinstance(step, float) else QSpinBox()
    if isinstance(field, QDoubleSpinBox):
        field.setDecimals(1)
    field.setRange(low, high)
    field.setSingleStep(step)
    field.setValue(default)
    field.setSuffix(suffix)
    return field


def note(layout, text, kind="section"):
    label = QLabel(text)
    label.setObjectName(kind)
    label.setWordWrap(True)
    layout.addWidget(label)


def row(layout, label, field):
    line = QHBoxLayout()
    layout.addLayout(line)
    line.addWidget(QLabel(label))
    line.addStretch()
    field.setFixedWidth(138)
    field.setAlignment(Qt.AlignCenter)
    line.addWidget(field)


def select(self, layout, name, label, options):
    line = QHBoxLayout()
    layout.addLayout(line)
    line.addWidget(QLabel(label))
    line.addStretch()
    field = QComboBox()
    field.addItems(options)
    field.setMinimumWidth(190)
    line.addWidget(field)
    setattr(self, name, field)


class SettingsView:
    def buildView(self):
        self.setWindowTitle("失序频段  /  31.7")
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 14)
        root.setSpacing(9)
        header = QHBoxLayout()
        root.addLayout(header)
        self.brandMark = QLabel()
        header.addWidget(self.brandMark)
        title = QLabel("失序频段")
        title.setStyleSheet("font-size:22px;font-weight:700")
        header.addWidget(title)
        header.addStretch()
        self.demo = QCheckBox("循环演示")
        header.addWidget(self.demo)
        self.themeButton = QPushButton("界面")
        self.themeButton.clicked.connect(self.editAppearance)
        header.addWidget(self.themeButton)
        self.saveButton = QPushButton("保存设置")
        header.addWidget(self.saveButton)
        self.saveButton.setObjectName("primary")
        self.saveButton.setMinimumWidth(106)
        self.saveShortcut = QShortcut(QKeySequence("Ctrl+S"), self)
        self.saveShortcut.activated.connect(self.savePrefs)
        self.profileRow = QHBoxLayout()
        root.addLayout(self.profileRow)
        self.label = QLabel()
        self.label.setWordWrap(True)
        self.label.setTextFormat(Qt.PlainText)
        root.addWidget(self.label)
        self.label.setObjectName("now")
        self.label.setFixedHeight(48)
        self.label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.tabs = QStackedWidget()
        self.tabs.setObjectName("pages")
        self.pages = {}
        main = QHBoxLayout()
        root.addLayout(main, 1)
        main.setSpacing(12)
        rail = QWidget()
        rail.setObjectName("rail")
        rail.setFixedWidth(144)
        nav = QVBoxLayout(rail)
        nav.setContentsMargins(7, 4, 7, 6)
        nav.setSpacing(3)
        main.addWidget(rail)
        main.addWidget(self.tabs, 1)
        self.navGroup = QButtonGroup(self)
        self.navGroup.setExclusive(True)
        group = None
        for idx, (category, key, name) in enumerate(PAGES):
            if category != group:
                group = category
                caption = QLabel(group)
                caption.setObjectName("group")
                nav.addWidget(caption)
            button = QPushButton(name)
            button.setCheckable(True)
            button.setObjectName("nav")
            button.setCursor(Qt.PointingHandCursor)
            self.navGroup.addButton(button, idx)
            nav.addWidget(button)
            button.setChecked(idx == 0)
            body = QWidget()
            layout = QVBoxLayout(body)
            layout.setContentsMargins(20, 12, 20, 16)
            layout.setSpacing(8)
            scroll = QScrollArea()
            scroll.setFrameShape(QFrame.NoFrame)
            scroll.setWidgetResizable(True)
            scroll.setWidget(body)
            scroll.viewport().setAutoFillBackground(False)
            body.setAutoFillBackground(False)
            self.tabs.addWidget(scroll)
            self.pages[key] = layout
        self.navGroup.idClicked.connect(self.tabs.setCurrentIndex)
        self.tabs.currentChanged.connect(
            lambda i: self.navGroup.button(i).setChecked(True) if self.navGroup.button(i) else None
        )
        self.nav = nav
        self.buildPlayback()
        self.buildText()
        self.buildAppearance()
        self.buildLayout()
        self.buildRandom()
        self.buildMotion()
        self.setToolTip("最小化后继续运行，关闭窗口退出。Ctrl+S 保存设置。")
        available = self.screen().availableGeometry()
        self.resize(min(860, available.width() - 36), min(760, available.height() - 60))

    def buildPlayback(self):
        playback = self.pages["播放"]
        note(playback, "播放器")
        self.player = QComboBox()
        self.player.addItems(
            ["自动识别音乐播放器", "仅 QQ 音乐", "仅网易云音乐", "通用 · 系统当前媒体（含浏览器）"]
        )
        self.player.setMinimumHeight(32)
        playback.addWidget(self.player)
        self.player.currentIndexChanged.connect(self.changePlayer)
        self.net = QCheckBox("自动匹配歌词")
        self.net.toggled.connect(self.lookup)
        self.shift = spin(-30000, 30000, 0, " ms", 100)
        b = QPushButton("载入本地 LRC")
        b.clicked.connect(self.load)
        note(playback, "歌词来源")
        sources = QHBoxLayout()
        playback.addLayout(sources)
        sources.addWidget(self.net)
        sources.addStretch()
        self.source = QComboBox()
        self.source.addItems(["网易云音乐", "LRCLIB"])
        self.source.setMinimumSize(138, 32)
        sources.addWidget(self.source)
        self.source.currentIndexChanged.connect(self.changeSource)
        note(playback, "优先匹配本机缓存及网易云曲目 ID，未命中时按歌名和歌手联网搜索。", "hint")
        buttons = QHBoxLayout()
        playback.addLayout(buttons)
        self.versions = QPushButton("换版本")
        self.versions.setEnabled(False)
        self.versions.clicked.connect(self.chooseVersion)
        buttons.addWidget(b)
        buttons.addWidget(self.versions)
        again = QPushButton("重试匹配")
        buttons.addWidget(again)
        again.clicked.connect(self.retry)
        again.setToolTip("跳过缓存并查找更多版本")
        self.optionsFound = []
        note(playback, "时间校准")
        self.auto = QCheckBox("自动对时 · 本机识别网易云播放栏")
        self.auto.setChecked(True)
        playback.addWidget(self.auto)
        self.indicator = QLabel()
        self.indicator.setWordWrap(True)
        self.indicator.setObjectName("hint")
        playback.addWidget(self.indicator)
        bar = QHBoxLayout()
        playback.addLayout(bar)
        self.syncTime = QTimeEdit()
        self.syncTime.setDisplayFormat("mm:ss")
        bar.addWidget(self.syncTime)
        self.adjust = QPushButton("按此时间校准")
        self.adjust.clicked.connect(self.align)
        bar.addWidget(self.adjust)
        self.hold = QPushButton("暂停计时")
        self.hold.clicked.connect(self.toggle)
        bar.addWidget(self.hold)
        durationRow = QHBoxLayout()
        playback.addLayout(durationRow)
        durationRow.addWidget(QLabel("歌曲总时长（00:00 自动）"))
        self.songLength = QTimeEdit()
        self.songLength.setDisplayFormat("mm:ss")
        durationRow.addWidget(self.songLength)
        self.songLength.timeChanged.connect(lambda _: setattr(self, "barLast", None))
        row(playback, "歌词提前量", self.shift)
        playback.addStretch()

    def buildText(self):
        layout = self.pages["文本"]
        note(layout, "文本播放")
        self.textMode = QComboBox()
        self.textMode.addItems(["独立播放 · 只显示自定义文本", "叠加播放 · 保留歌曲歌词"])
        self.textMode.setMinimumHeight(32)
        layout.addWidget(self.textMode)
        self.editor = QPlainTextEdit()
        self.editor.setPlaceholderText("在这里输入或粘贴文字，每行一句。\n空行会跳过，句内逗号保留。")
        self.editor.setMinimumHeight(160)
        layout.addWidget(self.editor, 1)
        settings = QHBoxLayout()
        layout.addLayout(settings)
        self.lineTime = spin(1, 120, 5, " 秒", 0.5)
        self.lineTime.setPrefix("每句 ")
        settings.addWidget(self.lineTime)
        self.intervalText = spin(0.2, 120, 2, " 秒", 0.1)
        self.intervalText.setPrefix("出句间隔 ")
        settings.addWidget(self.intervalText)
        self.repeatText = QCheckBox("循环播放")
        self.repeatText.setChecked(True)
        settings.addWidget(self.repeatText)
        self.textInfo = QLabel("编辑后点「开始 / 重播」。间隔越短，同屏句子越多。自定义文本不会发给歌词源。")
        self.textInfo.setWordWrap(True)
        layout.addWidget(self.textInfo)
        controls = QHBoxLayout()
        layout.addLayout(controls)
        self.script = []
        self.frozen = None
        start = QPushButton("开始 / 重播")
        self.pauseText = QPushButton("暂停")
        self.endText = QPushButton("停止")
        for button in (start, self.pauseText, self.endText):
            controls.addWidget(button)
        start.clicked.connect(self.startText)
        self.pauseText.clicked.connect(self.toggleText)
        self.endText.clicked.connect(self.stopText)
        self.pauseText.setEnabled(False)
        self.endText.setEnabled(False)
        self.demo.toggled.connect(lambda on: self.stopText() if on and self.script else None)

    def buildAppearance(self):
        appearance = self.pages["外观"]
        note(appearance, "字体与尺寸")
        self.zoom = spin(30, 220, 80, "%", 5)
        self.rough = spin(0, 100, 60, "%", 5)
        self.alpha = spin(10, 100, 60, "%", 5)
        self.alpha.valueChanged.connect(lambda v: self.layer.setWindowOpacity(v / 100))
        self.layer.setWindowOpacity(self.alpha.value() / 100)
        pick = QPushButton("选择颜色")
        reset = QPushButton("恢复轮换色")

        def apply_color(color):
            self.layer.ink = color
            pick.setText(color.name() if color else "选择颜色")
            pick.setStyleSheet("border-bottom:4px solid " + color.name() if color else "")

        def choose():
            color = QColorDialog.getColor(
                getattr(self.layer, "ink", None) or QColor("#fff2df"), self, "歌词颜色"
            )
            if color.isValid():
                apply_color(color)

        pick.clicked.connect(choose)
        reset.clicked.connect(lambda: apply_color(None))
        self.applyColor = apply_color
        fontRow = QHBoxLayout()
        appearance.addLayout(fontRow)
        fontRow.addWidget(QLabel("字幕字体"))
        self.fontChoice = QFontComboBox()
        self.fontChoice.setFontFilters(QFontComboBox.ScalableFonts)
        self.fontChoice.setCurrentFont(QFont("SimSun"))
        self.fontChoice.setMinimumHeight(32)
        fontRow.addWidget(self.fontChoice, 1)
        self.boldText = QCheckBox("加粗")
        self.boldText.setChecked(True)
        fontRow.addWidget(self.boldText)
        self.regions = []
        self.picking = False
        self.fontFiles = {}
        addFont = QPushButton("添加字体")
        fontRow.addWidget(addFont)
        addFont.clicked.connect(self.importFonts)
        palette = QHBoxLayout()
        appearance.addLayout(palette)
        palette.addWidget(pick)
        palette.addWidget(reset)
        for name, field in [("字幕大小", self.zoom), ("不透明度", self.alpha), ("不整齐度", self.rough)]:
            row(appearance, name, field)
        shortLine = QHBoxLayout()
        appearance.addLayout(shortLine)
        self.short = QCheckBox("短句放大")
        self.short.setChecked(True)
        shortLine.addWidget(self.short)
        shortLine.addStretch()
        self.strength = QSpinBox()
        self.strength.setRange(0, 200)
        self.strength.setSingleStep(5)
        self.strength.setValue(60)
        self.strength.setPrefix("最大 +")
        self.strength.setSuffix("%")
        self.strength.setFixedWidth(138)
        shortLine.addWidget(self.strength)
        self.short.toggled.connect(self.strength.setEnabled)
        self.short.setToolTip("忽略空格和标点，1 个字放大最多，13 个字及以上保持基础字号")
        self.shrink = QSpinBox()
        self.shrink.setRange(0, 100)
        self.shrink.setSuffix("%")
        self.shrink.setSingleStep(5)
        self.shrink.setToolTip("0% 保持字号，超出部分被裁切；100% 自动缩进屏幕或选区（V22）")
        row(appearance, "超长时最多缩小", self.shrink)
        self.split = QCheckBox("逗号分句")
        self.split.setChecked(True)
        self.count = spin(1, 8, 3, " 句")
        self.tail = spin(0, 8, 4, " 秒", 0.1)
        self.count.valueChanged.connect(lambda v: self.tail.setEnabled(v > 1))
        note(appearance, "分句与同屏")
        appearance.addWidget(self.split)
        row(appearance, "同屏上限", self.count)
        row(appearance, "上一句续留", self.tail)
        appearance.addStretch()

    def buildLayout(self):
        layoutPage = self.pages["布局"]
        note(layoutPage, "显示区域")
        line = QHBoxLayout()
        layoutPage.addLayout(line)
        self.selectArea = QPushButton("添加选区")
        self.undoArea = QPushButton("撤销上框")
        resetArea = QPushButton("恢复全屏")
        line.addWidget(self.selectArea)
        line.addWidget(self.undoArea)
        line.addWidget(resetArea)
        self.selectArea.clicked.connect(lambda: self.pickArea(False))
        resetArea.clicked.connect(lambda: self.setAreas([]))
        self.undoArea.clicked.connect(lambda: self.setAreas(self.regions[:-1]))
        self.setAreas([])
        note(layoutPage, "排除区域 · 始终留空")
        line = QHBoxLayout()
        layoutPage.addLayout(line)
        self.blocked = []
        self.addBlock = QPushButton("添加禁区")
        self.undoBlock = QPushButton("撤销上框")
        self.clearBlock = QPushButton("清空禁区")
        for button in (self.addBlock, self.undoBlock, self.clearBlock):
            line.addWidget(button)
        self.addBlock.clicked.connect(lambda: self.pickArea(True))
        self.undoBlock.clicked.connect(lambda: self.setBlocks(self.blocked[:-1]))
        self.clearBlock.clicked.connect(lambda: self.setBlocks([]))
        self.setBlocks([])
        note(layoutPage, "文字方向")
        self.flow = QComboBox()
        self.flow.addItems(["横排 · 原版", "竖排 · 从上往下", "混排 · 按句随机"])
        self.flow.setMinimumHeight(32)
        layoutPage.addWidget(self.flow)
        self.spread = spin(0, 100, 90, " %")
        row(layoutPage, "框内分布范围", self.spread)

        def control(name, label, high, initial, suffix="%"):
            field = QSpinBox()
            field.setRange(0, high)
            field.setValue(initial)
            field.setSuffix(suffix)
            setattr(self, name, field)
            row(layoutPage, label, field)

        control("verticalChance", "混排时竖排概率", 100, 35)
        self.verticalChance.setEnabled(False)
        self.flow.currentIndexChanged.connect(lambda n: self.verticalChance.setEnabled(n == 2))
        note(layoutPage, "边缘与避让")
        self.edgeControl = QCheckBox("限制出屏比例")
        layoutPage.addWidget(self.edgeControl)
        control("edgeLimit", "每轴最多出屏", 90, 20)
        control("edgeChance", "主动贴边概率", 100, 30)
        sides = QHBoxLayout()
        layoutPage.addLayout(sides)
        sides.addWidget(QLabel("允许出屏"))
        self.edgeFields = []
        for name, label in zip(("edgeL", "edgeR", "edgeT", "edgeB"), "左右上下"):
            field = QCheckBox(label)
            field.setChecked(True)
            setattr(self, name, field)
            sides.addWidget(field)
            self.edgeFields.append(field)
        note(layoutPage, "按旋转后的文字外框计算。启用后优先保证可见比例，必要时会进一步缩小。", "hint")
        self.avoid = QCheckBox("同屏字幕自动避让")
        layoutPage.addWidget(self.avoid)
        control("overlap", "最大重叠目标", 100, 0)
        control("distance", "最小间距目标", 200, 12, " px")
        note(layoutPage, "空间不足时优先保留句子，选择遮挡较少的位置。", "hint")
        for checkbox, fields in (
            (self.edgeControl, [self.edgeLimit, self.edgeChance, *self.edgeFields]),
            (self.avoid, [self.overlap, self.distance]),
        ):
            for field in fields:
                field.setEnabled(False)
                checkbox.toggled.connect(field.setEnabled)
        resetLayout = QPushButton("关闭新布局 · 恢复 V26")
        layoutPage.addWidget(resetLayout)

        def original():
            self.flow.setCurrentIndex(0)
            self.avoid.setChecked(False)
            self.edgeControl.setChecked(False)
            self.setBlocks([])

        resetLayout.clicked.connect(original)
        layoutPage.addStretch()

    def buildRandom(self):
        randomPage = self.pages["随机"]
        note(randomPage, "倾斜方向")
        self.tilt = spin(0, 55, 30, " °")
        row(randomPage, "最大倾角", self.tilt)
        line = QHBoxLayout()
        randomPage.addLayout(line)
        line.addWidget(QLabel("最小倾角"))
        line.addStretch()
        self.minMode = QComboBox()
        self.minMode.addItems(["按最大值比例", "固定度数"])
        line.addWidget(self.minMode)
        self.minPercent = QSpinBox()
        self.minPercent.setRange(0, 100)
        self.minPercent.setSuffix("%")
        self.minPercent.setValue(57)
        self.minDegrees = QDoubleSpinBox()
        self.minDegrees.setDecimals(1)
        self.minDegrees.setRange(0, self.tilt.value())
        self.minDegrees.setSuffix(" °")
        self.tilt.valueChanged.connect(lambda v: self.minDegrees.setMaximum(v))
        stack = QStackedWidget()
        stack.setFixedWidth(138)
        line.addWidget(stack)
        for field in (self.minPercent, self.minDegrees):
            field.setAlignment(Qt.AlignCenter)
            stack.addWidget(field)
        self.minMode.currentIndexChanged.connect(stack.setCurrentIndex)
        self.alternate = QCheckBox("左右交替")
        self.alternate.setChecked(True)
        randomPage.addWidget(self.alternate)
        self.alternate.setToolTip("关闭后方向独立随机。最小倾角设为 0 时可出现水平字幕。")

        def number(name, label, low, high, value, suffix="%"):
            field = QSpinBox()
            field.setRange(low, high)
            field.setValue(value)
            field.setSuffix(suffix)
            setattr(self, name, field)
            row(randomPage, label, field)

        number("flatChance", "强制水平概率", 0, 100, 15)
        note(randomPage, "强制水平优先于最小倾角，只调整整行方向。", "hint")
        note(randomPage, "整句布局")
        line = QHBoxLayout()
        randomPage.addLayout(line)
        line.addWidget(QLabel("位置模式"))
        line.addStretch()
        self.layoutMode = QComboBox()
        self.layoutMode.addItems(["经典 · 八方向", "完全随机", "均衡 · 四象限", "对角 · 成对"])
        self.layoutMode.setMinimumSize(168, 32)
        line.addWidget(self.layoutMode)
        self.layoutMode.setCurrentIndex(2)
        self.layoutSeed = 0
        number("swing", "整句大小额外波动 ±", 0, 80, 12)
        note(randomPage, "单字变化")
        self.separate = QCheckBox("独立调整单字（替代「文字与分句」中的不整齐度）")
        randomPage.addWidget(self.separate)
        number("letterTurn", "单字旋转 ±", 0, 45, 6, " °")
        number("letterY", "上下偏移 ±", 0, 100, 8)
        number("letterX", "左右偏移 ±", 0, 100, 3)
        number("letterSize", "单字大小 ±", 0, 80, 5)
        number("tracking", "额外字距（相对字号）", -50, 200, 0)
        self.detailInputs = (self.letterTurn, self.letterY, self.letterX, self.letterSize, self.tracking)
        for field in self.detailInputs:
            field.setEnabled(False)
            self.separate.toggled.connect(field.setEnabled)
        self.separate.toggled.connect(self.rough.setDisabled)
        line = QHBoxLayout()
        randomPage.addLayout(line)

        def reroll():
            self.layoutSeed += 1

        def classic():
            self.layoutMode.setCurrentIndex(0)
            self.flatChance.setValue(0)
            self.swing.setValue(0)
            self.separate.setChecked(False)

        for name, callback in [("重新随机布局", reroll), ("恢复 V25 随机规则", classic)]:
            button = QPushButton(name)
            button.clicked.connect(callback)
            line.addWidget(button)
        randomPage.addStretch()

    def buildMotion(self):
        motion = self.pages["动画"]
        self.shake = spin(0, 10, 0, " px")
        self.enhance = QCheckBox("强化逐字消失")
        self.enhance.toggled.connect(lambda on: setattr(self.layer, "enhanced", on))
        self.enhance.setChecked(True)
        self.durationField = spin(0, 10, 1.8, " 秒", 0.1)
        self.gapField = spin(0, 10, 0, " 秒", 0.1)
        for attr, field in [("duration", self.durationField), ("gap", self.gapField)]:
            setattr(self.layer, attr, field.value())
            field.valueChanged.connect(lambda v, k=attr: setattr(self.layer, k, v))
        note(motion, "入场与退场")
        select(
            self,
            motion,
            "entry",
            "入场方式",
            ["经典逐字", "随机逐字", "爆炸聚合", "冲击放大", "整句瞬现", "按句随机"],
        )
        self.enterMs = QSpinBox()
        self.enterMs.setRange(100, 3000)
        self.enterMs.setSingleStep(50)
        self.enterMs.setValue(750)
        self.enterMs.setSuffix(" ms")
        row(motion, "入场时长上限", self.enterMs)
        self.entry.currentIndexChanged.connect(lambda n: self.enterMs.setEnabled(n not in (0, 4)))
        self.enterMs.setEnabled(False)
        select(
            self,
            motion,
            "exitMode",
            "退场方式",
            ["经典 · 使用下方选项", "逐字坠落", "向外飞散", "逐字淡化", "按句随机"],
        )
        row(motion, "抖动幅度", self.shake)
        effects = QHBoxLayout()
        motion.addLayout(effects)
        effects.addWidget(self.enhance)
        effects.addStretch()
        self.effect = QComboBox()
        self.effect.addItems(["震颤收缩", "逐字淡化"])
        self.effect.setMinimumSize(138, 32)
        effects.addWidget(self.effect)
        self.layer.soft = False
        self.effect.currentIndexChanged.connect(lambda i: setattr(self.layer, "soft", i == 1))
        row(motion, "逐字消失时长", self.durationField)
        row(motion, "提前消失", self.gapField)

        def updateExit(*args):
            classic = self.exitMode.currentIndex() in (0, 4)
            self.enhance.setEnabled(classic)
            self.effect.setEnabled(classic and self.enhance.isChecked())

        self.exitMode.currentIndexChanged.connect(updateExit)
        self.enhance.toggled.connect(updateExit)
        note(motion, "叠加效果")
        checks = QHBoxLayout()
        motion.addLayout(checks)
        for name, titleText, helpText in [
            ("rgb", "RGB 色差", "红青两层随时间错位，保留文字主体。"),
            ("glitch", "故障切片", "间歇移动文字的局部横向切片。"),
            ("trail", "残影拖尾", "叠加三层渐弱的文字轮廓。"),
        ]:
            field = QCheckBox(titleText)
            setattr(self, name, field)
            checks.addWidget(field)
            field.setToolTip(helpText)
        for name, text, initial in [("chance", "每句触发概率", 100), ("power", "叠加强度", 55)]:
            field = QSpinBox()
            field.setRange(0, 100)
            field.setValue(initial)
            field.setSuffix("%")
            field.setSingleStep(5)
            row(motion, text, field)
            setattr(self, name, field)
        note(motion, "三种效果可以叠加，共用一次概率判定。开启循环演示即可试看。", "hint")
        clearFx = QPushButton("关闭全部叠加效果")
        clearFx.clicked.connect(lambda: [f.setChecked(False) for f in (self.rgb, self.trail, self.glitch)])
        motion.addWidget(clearFx)
        motion.addStretch()
