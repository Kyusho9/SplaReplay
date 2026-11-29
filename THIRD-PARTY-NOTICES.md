# 第三方许可与素材说明

SplaReplay 是九霄不乐制作的非官方回放工具。根目录的 MIT 许可证适用于项目原创源代码和文档。wheel 许可元数据中的 `LicenseRef-Third-Party-Materials` 指本文件列出的第三方材料，相关权利和许可由各自的权利人决定。

## 游戏素材

本软件的发行包不包含游戏素材。

## 随安装包提供的软件

| 组件 | 许可依据 |
| --- | --- |
| CPython | PSF 许可证及随附第三方声明。 [Python 许可](https://docs.python.org/3/license.html) · [Python Build Standalone](https://github.com/astral-sh/python-build-standalone) |
| PySide6、Shiboken6、Qt 和 Qt WebEngine | 适用 Qt 对应模块的许可证及 Chromium 等组件的声明。应核对发行包实含模块，按对应许可提供许可文本、对应源码和适当的替换或重新链接方式。 [Qt for Python](https://doc.qt.io/qtforpython-6/) · [Qt 发布义务](https://www.qt.io/development/open-source-lgpl-obligations) · [Qt WebEngine 许可](https://doc.qt.io/qt-6/qtwebengine-licensing.html) |
| imageio-ffmpeg 与独立 FFmpeg 可执行文件 | Python 包和其中的 FFmpeg 二进制分别适用各自说明。随包 FFmpeg 启用了 GPL 构建选项。 [imageio-ffmpeg](https://github.com/imageio/imageio-ffmpeg) · [FFmpeg 许可](https://ffmpeg.org/legal.html) |
| OpenCV、NumPy、packaging、websockets 等 | 以各 wheel 随附的许可和第三方说明为准。锁定版本见 `uv.lock`。 |

安装包包含依赖原包附带的许可声明以及 `OpenSourceLicenses` 中的 GPL、LGPL 原文。
