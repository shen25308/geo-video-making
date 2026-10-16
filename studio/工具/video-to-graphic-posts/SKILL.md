---
name: video-to-graphic-posts
description: 将本仓库已制作视频及校对字幕提炼成小红书竖版图文；每视频一个主题、四套原创内容角度，生成实际图片、发布文案和可核对来源，经检查后用 GitHub ZIP 交付。
---

# 视频转小红书图文

以用户的视频和校对字幕为依据，把每条视频转成一个清楚的主题，再写四套可独立阅读的图文。四套的切入问题、内容顺序、具体操作、例子和视觉编排都应有区别；不把简单换词、换色描述为原创，也不承诺绕过平台查重。

## 原有 Skill 与本次适配

本流程参考仓库 `codex/import-cy-carousel-skill` 分支的 [cy-carousel 原始 Skill（固定提交）](https://github.com/shen25308/geo-video-making/blob/9957ca4851f8454bb128333d8bc913f81e66f788/third_party/cy-carousel-skill/SKILL.md)。沿用事实可回溯、来源不挤占图片、置顶评论与来源单独交付、技术检查与视觉检查分开记录的要求。

原 Skill 面向封面加 10 张内页、1440 × 1920 的 AI 学习笔记。本次按用户“每个视频一个主题、每主题四个版本”的要求做短篇适配：每套 4 张、1080 × 1440，每版一个主标题，四版分别设计内容和版式。使用本仓库轻量渲染器，不需要把原分支的示例与素材快照复制进当前工作分支。

原 Skill 的“不发布：脚本只出文件，不上传”在本次由用户明确授权的 GitHub 打包交付要求覆盖；成品上传到私有仓库 Actions / Release，不自动发布小红书。

## 执行流程

1. 读取仓库根目录 `AGENTS.md`、`content/graphic-posts/SCHEMA.md` 和输入视频目录中的 `source.srt`。清点真正不同的原视频，不把同一视频的换背景版本重复计为主题。核对字幕上下文与时间段，必要时查看原视频。
2. 每条视频提炼一个主题，为 A/B/C/D 四套分别确定读者问题和可执行收获，例如操作清单、判断误区、排查步骤、可填写模板。按内容需要选角度，避免四套复述同一套要点。每个主题至少两套包含具体操作或可填写模板。
3. 核对事实。区分视频原话、可核实事实和编辑建议；数字、引文、日期回溯官方文档或一手材料，记录原句、页码或链接、能支持的说法及核对状态。不虚构收入、流量、客户案例、采访或名人原话；不明来源的数字和保证性措辞删去或明确其证据局限。举例写明“示例”，不把建议包装成已发生的经历。
4. 按 schema 编写 `content/graphic-posts/video-XX.json`。每套包含独立标题、正文、话题、4 张卡片和来源说明。四张有递进关系，信息要具体，封面能说明读者获得什么。来源资料放单独文件，不用大段免责声明挤满图片。
5. 用 `scripts/render_graphic_posts.py` 生成真实图片。当前四套风格是蓝白工具书、暖纸编辑手记、深色技术排查、绿色执行清单；文案、结构和图片同时有区别。使用 Noto CJK 中文字体，不提交成品或临时输出。
6. 检查每主题预览和各视觉风格的完整图片，重点看中文缺字、截断、文字溢出、标题换行、密度与对比度。报告通过只代表相应的技术检查，不等于肉眼已经检查；只能如实说明已经查看的范围。发现问题后调整输入或排版并输出到新目录。
7. 复核数量、来源、编辑备注和发布文案，再调用 `scripts/package_result.py` 打包。通过 GitHub Actions Artifact 或 Release 提供确实生成的 ZIP。既有用户已授权 GitHub 打包时继续执行；只在发布成功后返回真实下载链接。此流程不替用户发布社交平台内容。

## 命令

从仓库根目录执行，使用 Python 3.12 环境。Linux 安装 `fonts-noto-cjk`，缺少虚拟环境时先用 `python3 -m venv .venv` 创建。

```bash
.venv/bin/python -m pip install -r requirements-graphics.txt
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python scripts/render_graphic_posts.py --input-dir content/graphic-posts/prompt-tracking-20261016 --output-dir outputs/本次图文
.venv/bin/python scripts/package_result.py outputs/本次图文
```

`--input-dir` 默认是 `content/graphic-posts`。独立批次应显式传入子目录；本次输入为 `content/graphic-posts/prompt-tracking-20261016`。输出目录和 ZIP 都不能覆盖；失败后检查原因，再换新目录重做。不要把已存在目录当作续跑目标。

## 交付约定

- 默认每主题 4 套，每套 4 张竖版图片，正文和话题可直接复制；用户有明确要求时以其要求为准，并同步修改数量校验。每套的 `标题.txt`、`正文.txt`、`置顶评论.txt`、`来源.md` 分开交付，置顶评论列明一手出处与必要说明。
- 保留原字幕位置、引用时间段、编辑删改原因和来源可支持的范围。来源核对状态必须真实，不能只写一个链接就标作已核实。
- 图文 `report.json` 用 `kind: graphic_posts`，`status: completed`，`counts` 记录主题/套数/图片数，`deliverables` 显式列出相对路径。打包仅收录该清单和报告，拒绝越界、符号链接、隐藏文件或缺失文件；不会把工作目录里的任意文件一起打包。
- GitHub 工作流与下载方式见 `docs/小红书图文交付.md`。工作流从报告读取实际主题数，并检查每主题四套、每套四张；复用于其他批次时同步检查名称和触发分支。
