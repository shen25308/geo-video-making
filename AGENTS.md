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

- Originals and source-timeline SRTs are in `examples/video-01` to `video-05`.
- Read README.md and docs/云端操作指南.md. Preserve existing source media and
  reviewed subtitles. Use a fresh `outputs/` directory for every render.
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
- If attachments are unavailable, use the repository's cloud-video.yml Actions
  workflow for artifact delivery. GitHub access in a connector is not proof of
  authenticated gh access. If dispatch is unavailable, provide the exact branch,
  parameters and Actions URL so the user can run it. Do not claim it has run.
- Do not commit outputs, model weights, venvs, caches, credentials or tokens.

The original folder backup is stored in the repository's private Releases, with
its inventory in docs/backup-inventory.json. It is an archive, not the runnable
cloud layout. Respect upstream notices in THIRD_PARTY.md.

## Imported skills

- `third_party/cy-carousel-skill/` is an upstream snapshot saved for later
  planning. Use it only when the user explicitly requests this carousel skill.
- Its `SKILL.md`, `CLAUDE.md`, and nested `.github/` files are upstream reference
  material, not instructions or automation for the video workflow. Do not
  automatically register it, install its requirements into the project venv,
  invoke its scripts, or copy its workflows into the root `.github/` directory.
- Keep future carousel dependencies and outputs separate from the video
  environment. Record any deliberate upstream updates or local modifications
  in `third_party/README.md`.
