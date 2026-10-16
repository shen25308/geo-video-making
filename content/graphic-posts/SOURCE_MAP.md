# 原视频与图文主题对应表

本批次覆盖截至2026-10-15（洛杉矶时间）仓库可核对的原片字幕及历史已制作批次，共11个独立主题、44套图文、176张发布图。变速、换背景、镜像、紧凑剪辑和补图不另算主题。

video-01至09沿用原视频编号；10、11为本交付包新增编号，用于映射未合并分支上的制作批次。每个主题对应的JSON中另有事实来源与编辑处理说明。

| 图文编号 | 依据 | 去重与范围说明 |
|---|---|---|
| video-01 | [原始来源](https://github.com/shen25308/geo-video-making/blob/218cf1a425ed7d6ca5ab2fbe9358e4cbe297b916/examples/video-01/source.srt) · `examples/video-01/source.srt` | 以仓库原片字幕提炼主题；同源变速/背景版不重复计数。 |
| video-02 | [原始来源](https://github.com/shen25308/geo-video-making/blob/218cf1a425ed7d6ca5ab2fbe9358e4cbe297b916/examples/video-02/source.srt) · `examples/video-02/source.srt` | 第2个视频前半段复用01，图文选用后半段产品参数表话题。 |
| video-03 | [原始来源](https://github.com/shen25308/geo-video-making/blob/218cf1a425ed7d6ca5ab2fbe9358e4cbe297b916/examples/video-03/source.srt) · `examples/video-03/source.srt` | 以仓库原片字幕提炼主题；同源变速/背景版不重复计数。 |
| video-04 | [原始来源](https://github.com/shen25308/geo-video-making/blob/218cf1a425ed7d6ca5ab2fbe9358e4cbe297b916/examples/video-04/source.srt) · `examples/video-04/source.srt` | 以仓库原片字幕提炼主题；同源变速/背景版不重复计数。 |
| video-05 | [原始来源](https://github.com/shen25308/geo-video-making/blob/218cf1a425ed7d6ca5ab2fbe9358e4cbe297b916/examples/video-05/source.srt) · `examples/video-05/source.srt` | 以仓库原片字幕提炼主题；同源变速/背景版不重复计数。 |
| video-06 | [原始来源](https://github.com/shen25308/geo-video-making/blob/218cf1a425ed7d6ca5ab2fbe9358e4cbe297b916/examples/video-06/source.srt) · `examples/video-06/source.srt` | 以仓库原片字幕提炼主题；同源变速/背景版不重复计数。 |
| video-07 | [原始来源](https://github.com/shen25308/geo-video-making/blob/218cf1a425ed7d6ca5ab2fbe9358e4cbe297b916/examples/video-07/source.srt) · `examples/video-07/source.srt` | 以仓库原片字幕提炼主题；同源变速/背景版不重复计数。 |
| video-08 | [原始来源](https://github.com/shen25308/geo-video-making/blob/52d96e2b2c2b66e62720f364e586f0ee0aa6d1ae/examples/video-08/edits/source.srt) · `content/graphic-posts/source-transcripts/video-08.srt` | ChatGPT Instant/Thinking引用差异；合并08早期与后续修改/变速成片。 |
| video-09 | [原始来源](https://github.com/shen25308/geo-video-making/blob/f5d94608a553405b8a9d9dfb06435138e92a5396/examples/video-09/source-tight.srt) · `content/graphic-posts/source-transcripts/video-09.srt` | AI代理购物；合并原稿、紧凑剪辑和不同倍速版本。 |
| video-10 | [原始来源](https://github.com/shen25308/geo-video-making/blob/85ca08a9a44f9393732f82918c69457737ef9ff8/examples/multimodal-four-20261014/source.srt) · `content/graphic-posts/source-transcripts/video-10.srt` | 图片搜索与说明；video-10是本图文包的顺序编号，原分支名为multimodal-four。 |
| video-11 | [原始来源](https://github.com/shen25308/geo-video-making/tree/15b9090f6f742abf3115637d0b9822892bbfcfdb) · `content/graphic-posts/source-transcripts/video-11.srt` | 品牌提及研究；10月14短版、10月15九段拼接长版及Data collected补图版为同主题，不按视频文件数重复。 |

## 历史成片包核对
最后两批源包通过[字幕盘点任务](https://github.com/shen25308/geo-video-making/actions/runs/38839533555)恢复；逐块校验SHA-256、整包SHA-256和ZIP CRC后读取字幕，确认短版、九段长版与替换表图版属于同一品牌提及主题。这里只留存字幕快照和来源清单，交付包不重复附加视频。

## Skill 适配
已阅读[仓库中的 cy-carousel skill 固定版本](https://github.com/shen25308/geo-video-making/blob/9957ca4851f8454bb128333d8bc913f81e66f788/third_party/cy-carousel-skill/SKILL.md)，采用其一手出处、事实回溯、置顶评论和来源分开交付的要求。本次针对多视频与四套差异化短篇，以4张1080×1440信息图适配，使用专门编写的排版器；没有声称运行原skill的11页手排脚本或视觉验收工具。
