# 失序频段 / Fault Lyrics

一款 Windows 桌面歌词特效程序，视觉参考《脑叶公司》核心抑制期间的文字演出：逐字出现、逐字消失、倾斜错位、震颤收缩。它不是普通底部字幕，而是独立的透明置顶窗口，鼠标穿透、不抢焦点、不修改播放器本身。

> 当前版本：**V22 · 详情页对时**

## 功能

**外观与动画**
- 逐字出现、逐字消失，支持震颤收缩与逐字淡化两种退场
- 可调字号、颜色、不透明度、最大倾角、不整齐度、字形错位、动态抖动、退场时长、提前消失
- 短句放大可开关并调节幅度
- 逗号分句（中英文逗号），最多 8 句同屏；上一句可续留
- 系统字体、加粗，支持导入 TTF / OTF / TTC / OTC 本地字体

**选区与布局**
- 拖动框选多个矩形显示区域，框间留白，可撤销上框或恢复全屏
- 字体路径与选区设置保存在本机 `FaultLyrics/settings.ini`

**播放与歌词**
- 四种播放器模式：自动识别、仅 QQ 音乐、仅网易云音乐、通用系统媒体（含浏览器）
- 歌词来源与播放器选择独立：网易云音乐、LRCLIB、本地 LRC
- 多个候选先自动展示第一份，再后台补充版本；允许手选版本、重试、手动校时与偏移调节
- 歌词缓存最多 40 首，减少重复请求

**自定义文本**
- 每行一句，可独立播放或叠加在歌词上
- 出句间隔与单句显示时长独立调节，配合同屏上限可形成多句同屏
- 支持循环、暂停、停止、重播

**对时**
- 优先使用 Windows SMTC 系统媒体时间轴
- 无系统时间轴时，网易云通过窗口画面识别播放进度条：兼容普通页红条与歌曲详情页的渐变色进度条，并辅以备用 OCR 和音频活动检测
- 支持手动填总时长、按秒校时、暂停/继续计时

## 运行

环境：Windows 11，Python 3.13，PySide6 Essentials。

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt
.venv/Scripts/python FaultLyrics.py
```

打包为单文件程序：

```bash
.venv/Scripts/python -m PyInstaller --log-level ERROR --onefile --windowed --name FaultLyrics22 --exclude-module cv2 --exclude-module PIL.AvifImagePlugin --exclude-module PIL._avif --collect-all winrt --collect-all pycaw --collect-all windows_capture FaultLyrics.py
```

自检（无界面依赖播放器窗口）：

```bash
.venv/Scripts/python FaultLyrics.py --test
```

### 打包注意事项

原开发环境的 `windows_capture/__init__.py` 把顶层 `import cv2` 移到了图片另存方法内，以便打包时排除 OpenCV。新环境或重装依赖后需检查这一点，否则程序可能启动正常而采集子进程导入失败。

## 目录

- `FaultLyrics.py`：程序入口。`Layer` 负责绘制，`AreaPicker` 负责框选，`Panel` 与 `LivePanel` 管理设置、时间轴、播放状态与自定义文本。
- `BarClock.py`：网易云窗口采集、进度条识别与备用 OCR。由主程序的 `bar_worker()` 在独立进程中调用，不是独立启动入口。
- `docs/失序频段-v22-项目交接.md`：第 22 版开发交接与排查记录。

## 已知限制

- 窗口最小化后画面采集会跳过；没有系统时间轴时只能估时，恢复窗口后需重新校准，不能视为精确同步。
- QQ 音乐已有系统会话与窗口标题识别逻辑，但尚未实机验证，不保证所有播放器都能精确同步。
- 字体保存的是文件路径，移动字体文件后可能需要重新导入。

## 关于本仓库源码

原开发目录意外丢失，本仓库的 V22 源码以早期源码为底稿，结合已发布的 `FaultLyrics22.exe` 中 V22 字节码逐函数复原，并经过编译与逐指令比对校验。功能逻辑与 V22 一致，但注释与部分等价写法可能与原始开发稿不同。

## 许可

MIT
