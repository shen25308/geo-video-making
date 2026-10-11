# Video production project

Use `make_video.py` as the portable cloud/Linux entry point. `studio/workflow.py`
and `.command` launchers are legacy macOS entry points requiring MLX and local
digital-human model files; do not use them as cloud startup commands.

## Setup and validation

- Python 3.12 is recommended. Run `bash scripts/setup_cloud.sh --with-asr` to
  install FFmpeg, Chinese fonts, a project venv, RVM and faster-whisper small.
  Omit `--with-asr` when all inputs already have reviewed SRTs.
- Always invoke `.venv/bin/python` explicitly; setup shell activation may not
  persist into a later task.
- Run `.venv/bin/python -m unittest discover -s tests -v`.
- Model downloads require network access in the environment setup. Never assume
  CUDA or a GPU exists. Default ASR and RVM use CPU.

## Production

- Originals and source-timeline SRTs are in `examples/video-01` to `video-08`.
- The video-09 compilation keeps seven original MOV clips and two supplied
  screenshots in `examples/video-09`. Join its reviewed `clips-tight.json` frame ranges with
  `scripts/concat_clips.py`, then pass `--inserts-json` to `make_video.py`.
  Screenshots must appear after footage mirroring and before the caption layer.
  Deliver the five full variants with `--batch compilation`, MP4 files only.
  Use `source-tight.srt` and `inserts-tight.json` for the edited timeline.
  Keep the speaker visible: the screenshots are transparent lower-screen
  overlays below the captions. See docs/video-09-compilation.md for details.
- Read README.md and docs/云端操作指南.md. Preserve existing source media and
  reviewed subtitles. Use a fresh `outputs/` directory for every render.
- For a new source/background pair, create an 8-second preview, show it, and
  check motion and edges before a full render. If already approved by the user,
  use `--mode full --approve-preview` without asking again.
- Preserve original audio. Mirroring applies to footage, not the subtitles.
  `source.srt` uses source timing; `video.srt` uses rendered timing.
- For multi-clip talking-head edits, review and remove silent lead-ins, tails,
  and long hesitation gaps before joining. Inspect audio and picture around
  cuts; ASR word times alone can include silence. Retime captions and inserts
  through the same edit map. Keep reference screenshots below captions with
  the speaker visible unless the user specifically requests a full-frame card.
- Do not claim ASR is fully correct from segmentation tests. Do not claim visual
  approval from a successful decode. Distinguish a preview from a complete video.
- Package successful deliverables using `scripts/package_result.py`. Return an
  actual downloadable MP4/ZIP when the session supports attachments. A remote
  filesystem path alone does not deliver a file to the user's Mac.
- For a multi-variant delivery, group completed videos by source with
  `scripts/package_video_group.py`: one ZIP per source, containing only the
  full MP4 variants at the ZIP root. Keep subtitles, reports, previews, and
  nested ZIPs out of these download packages. The video-06/07 Actions run
  publishes two artifacts, each with three MP4s; the video-08 run publishes
  one artifact with three MP4s.
- The additional batch for video-02 through video-08 adds two new full videos
  per source: `blue-neon-095` and `cafe-sticker-090`. Use the source-timeline
  `additional.srt` (only line breaks differ from `source.srt`) and the matching
  style JSONs. Package with `--batch additional`: seven ZIPs, each containing
  only that source's two newly added MP4s. See docs/video-02-08-additions.md.
- If attachments are unavailable, use the repository's cloud-video.yml Actions
  workflow for artifact delivery. GitHub access in a connector is not proof of
  authenticated gh access. If dispatch is unavailable, provide the exact branch,
  parameters and Actions URL so the user can run it. Do not claim it has run.
- Do not commit outputs, model weights, venvs, caches, credentials or tokens.

The original folder backup is stored in the repository's private Releases, with
its inventory in docs/backup-inventory.json. It is an archive, not the runnable
cloud layout. Respect upstream notices in THIRD_PARTY.md.
