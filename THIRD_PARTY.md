# 依赖与素材来源

- 字幕分段、渲染、工作流和漫画卡片代码来自本地“geo视频”项目。本次为云端使用添加了 Linux 字体查找、无窗口入口和环境安装脚本。
- 三张背景图、示例视频及校对字幕来自本地项目，仅随本私有仓库保存。
- [Robust Video Matting](https://github.com/PeterL1n/RobustVideoMatting)：上游仓库采用 GPL-3.0；模型由安装脚本从官方 v1.0.0 Release 下载，不提交权重。原使用说明、校验值和参考记录保留在 `studio/工具/rvm-background-replace/`。如对外分发集成产品或模型，需遵守相应上游许可。
- [faster-whisper](https://github.com/SYSTRAN/faster-whisper)：MIT，使用 CTranslate2 推理；只在自动识别时需要。
- [ONNX Runtime](https://github.com/microsoft/onnxruntime)：MIT。
- [OpenCV](https://github.com/opencv/opencv)（opencv-python-headless）：Apache-2.0；用于增强人物合成的模糊与缩放。
- 增强人物合成的前景色估计按论文方法实现：M. Forte, F. Pitié, "Approximate Fast Foreground Colour Estimation", ICIP 2021；未复制其代码。
- [Pillow](https://github.com/python-pillow/Pillow)：HPND。
- [Noto CJK](https://github.com/notofonts/noto-cjk)：SIL Open Font License，由 Linux 系统包安装。
- [FFmpeg](https://ffmpeg.org/legal.html)：许可证取决于构建配置；本项目调用系统 FFmpeg，不分发其二进制文件。

`studio/requirements*.lock.txt` 是原 Mac 环境记录。Linux 使用根目录依赖文件，不复制或重新分发 Mac 系统字体。
