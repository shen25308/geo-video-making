# 外部资源（暂未启用）

这里保存后续可能使用的外部 skill，与现有视频制作流程分开。保存文件不代表安装、启用或接入。

## cy-carousel-skill

| 项目 | 记录 |
|---|---|
| 上游 | [chengyi-ai/cy-carousel-skill](https://github.com/chengyi-ai/cy-carousel-skill) |
| 保存日期 | 2026-10-11 |
| 上游分支 | `main` |
| 固定版本 | [`be1a9f1d35cf87b92fe34d172851060b1a4a35b1`](https://github.com/chengyi-ai/cy-carousel-skill/commit/be1a9f1d35cf87b92fe34d172851060b1a4a35b1) |
| 本地目录 | [`cy-carousel-skill/`](cy-carousel-skill/) |
| 状态 | 仅保存，使用方式待规划 |
| 许可 | 代码与文档 MIT；随附字体 SIL OFL 1.1；示例素材沿用上游各自许可 |

完整保留该版本的 Git 跟踪文件，包括 `SKILL.md`、脚本、依赖清单、字体及许可证、参考资料、示例和上游维护文件。未修改上游内容；不包含上游 `.git/`，本仓库直接跟踪这些文件，不依赖子模块或额外克隆。

### 与视频流程的边界

- 不放入 `.codex/skills/`、`.agents/skills/` 或 `.claude/skills/` 等自动发现目录；不自动注册 skill。
- 不把上游依赖合并到根目录 `requirements*.txt`，也不安装进现有视频 `.venv/`。
- 不接入 `make_video.py`、`studio/workflow.py`、`scripts/setup_cloud.sh` 或现有 Actions。
- 上游 `.github/` 保留在此快照内部，不是本仓库的 Actions 配置；`CLAUDE.md` 等维护说明也只作用于上游参考。
- 后续明确启用时，再规划独立运行环境、输入输出位置及与视频流程的衔接。

阅读入口：[上游介绍](cy-carousel-skill/README.md)、[skill 说明](cy-carousel-skill/SKILL.md)、[字体许可](cy-carousel-skill/assets/fonts/README.md)。

后续更新需明确选择上游版本，核对文件与许可，并更新这里的固定版本和修改记录；本目录不会自动同步上游。
