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

- The user-facing default is now **四版标准**. After new clips are uploaded,
  "按四版标准做并发 Release" (or "按四版标准做并上传 GitHub") means: review transcription, propose a coherent
  order when inserts are apparent, trim only confirmed silent intervals, preserve
  audio/pitch, and use `profiles/four-versions.json`. Keep source background and
  speed for version 1 (white cards/black text just below the mouth); versions
  2–4 use office/comic/0.97, study/bubble/0.93, plants/electric/0.88. Do not mirror.
  Check actual face position and adjust the profile per batch when necessary.
- Use `make_four.py` with an edit manifest for multi-clip work. Background launch:
  `.venv/bin/python scripts/video_job.py start --entry four inputs/BATCH/edit.json
  --mode preview --output-dir outputs/BATCH-preview`. Then full with an approved
  preview. Cuts are specified in 30 fps frames, end exclusive. Reviewed source
  SRTs stay unchanged; the assembler generates the new timeline.
- If speech contains citations, verify them against primary sources and use
  actual official-document screenshots. Preserve the page's text, typography
  and aspect ratio; crop only for focus. Never substitute typeset summaries,
  source-note cards, generated screenshots or extra labels. Record the URL,
  capture time and image SHA-256 in provenance JSON outside the picture.
  If a screenshot cannot be obtained, report that specific blocker instead of
  silently substituting a card. Omit citation images when there is no citation.
- For new uploads, keep raw clips and working edit files local/ignored unless
  explicitly authorized for source upload. This user's standing preference is
  **upload finished videos and workflow code only**. Do not upload the six
  video-08 raw clips. Finished ZIPs can be uploaded as GitHub blobs and exposed
  through `four-video-delivery.yml`; the Git tree stores a manifest, not videos.
  Deliver all four MP4s and a complete ZIP as **GitHub Release assets**. Actions
  artifacts are for diagnostics only, not a substitute for the final Release.
  The publisher verifies downloaded attachments before publishing its draft.
  Do not call a local path a delivered download.

- Originals and source-timeline SRTs are in `examples/video-01` to `video-05`.
- Read README.md and docs/云端操作指南.md. Preserve existing source media and
  reviewed subtitles. Use a fresh `outputs/` directory for every render.
- For cloud rendering, start a detached job with `.venv/bin/python
  scripts/video_job.py start` followed by the same `make_video.py` arguments.
  Query `scripts/video_job.py status OUTPUT_DIR` after reconnecting; wait for
  `completed` and check the report before claiming success or packaging.
  `starting`/`running` is not completion, and `stale` needs inspection of the
  log/heartbeat. A connection closing does not stop this background job while
  the machine remains alive; a cloud machine shutdown still interrupts it.
  Do not launch duplicate renders merely because the UI has disconnected.
- For a new source/background pair, create an 8-second preview, show it, and
  check motion and edges before a full render. If already approved by the user,
  use `--mode full --approve-preview` without asking again.
- Preserve original audio. Mirroring applies to footage, not the subtitles.
  `source.srt` uses source timing; `video.srt` uses rendered timing.
- Do not claim ASR is fully correct from segmentation tests. Do not claim visual
  approval from a successful decode. Distinguish a preview from a complete video.
- Package successful deliverables using `scripts/package_result.py`. Return an
  actual downloadable MP4/ZIP when the session supports attachments. A remote
  filesystem path alone does not deliver a file to the user's Mac.
- Use `four-video-delivery.yml` to publish finished exports to Releases. GitHub
  access in a connector is not proof of authenticated gh access. Its same-repo
  PR trigger can deliver an approved manifest when manual dispatch is unavailable.
  Legacy single-video Actions artifacts remain available for previews only.
- Do not commit outputs, model weights, venvs, caches, credentials or tokens.

The original folder backup is stored in the repository's private Releases, with
its inventory in docs/backup-inventory.json. It is an archive, not the runnable
cloud layout. Respect upstream notices in THIRD_PARTY.md.
