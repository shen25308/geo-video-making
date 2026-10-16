# Video production project

Use `make_four_videos.py` as the fixed cloud/Linux production entry point.
`make_video.py` is an optional single-video experimentation tool.
`studio/workflow.py` and `.command` launchers under `studio/` are legacy macOS
entry points requiring MLX and local digital-human model files; do not use them
as cloud startup commands.

## Setup and validation

- Python 3.12 is recommended. Run `bash scripts/setup_cloud.sh` to install
  FFmpeg, Chinese fonts, a project venv and RVM. The fixed pipeline requires
  reviewed SRTs and does not need ASR. Add `--with-asr` only for separate subtitle
  preparation using faster-whisper small.
- Always invoke `.venv/bin/python` explicitly; setup shell activation may not
  persist into a later task. The standard-library-only download helper may use
  `python3` on a Mac that does not have the rendering environment installed.
- Run `.venv/bin/python -m unittest discover -s tests -v`.
- Model downloads require network access during setup. Never assume CUDA or a
  GPU exists. Default ASR and RVM use CPU.

## Fixed production contract

- Read README.md and docs/云端操作指南.md. Preserve existing source media and
  reviewed subtitles in `examples/video-01` through `video-07`.
- Accept ordered source paths, each with a same-stem source-timeline `.srt`
  sidecar. Stitch once before rendering variants. Remove only confirmed long
  silence while protecting speech boundaries and keeping subtitles synchronized.
- Produce exactly four complete videos from the shared stitched master:
  - `01-original.mp4`: original background and audio, 1.00 speed, no mirror;
    black text on white caption boxes just below the mouth, using face estimates.
  - `02-office-comic-088.mp4`: existing office background and comic style,
    0.88 speed, mirrored footage, original voice with pitch preserved.
  - `03-study-bubble-093.mp4`: existing study background and bubble style,
    0.93 speed, mirrored footage, original voice with pitch preserved.
  - `04-plants-electric-096.mp4`: existing plants background and electric style,
    0.96 speed, mirrored footage, original voice with pitch preserved.
- Mirroring applies to footage, never subtitle text. Update captions for both
  the shared edit and each variant's speed. Preserve original voice.
- Use a fresh output directory for each render. Keep all intermediate media,
  subtitles, technical reports and logs outside the final four-MP4 directory.
- Do not expose alternate backgrounds, styles, speeds or preview/full choices in
  the fixed workflow. The local `--caption-y` override is for recovering from an
  incorrect automatic caption position on unusual footage.
- The user has authorized the full automatic fixed pipeline through Release
  publication. Do not add a preview approval gate or request repeated permission.
  Optional single-video experiments may still use previews for visual inspection.
- Technical tests do not establish subtitle correctness or visual approval.
  Distinguish successful decode, actual visual inspection and upload completion.

## Delivery

- Use `scripts/publish_release.py` to package and publish the fixed result.
  Each production Release must have exactly one uploaded asset: `videos.zip`.
  Its root must contain exactly the four named MP4 files above, with no folders,
  subtitles, reports, manifests, previews or other files.
- `cloud-video.yml` is manual-only, accepts only ordered `sources`, defaults to
  video-06 followed by video-07, and makes full videos automatically. Deliver
  through GitHub Releases, not Actions Artifacts.
- GitHub automatically provides Source code download links on Releases; these
  are not uploaded deliverables and cannot be removed by changing the ZIP.
  Do not promise that the GitHub page itself shows only one download link.
- `scripts/download_results.py` retrieves the finished Release ZIP into
  `downloads/`. A remote filesystem path alone does not deliver a file to a Mac.
- A repository connection is not proof of authenticated `gh` access. If upload
  is blocked, report that limitation accurately and preserve completed work.
  Do not claim an Actions run, Release or upload exists without confirming it.
- Do not commit outputs, model weights, venvs, caches, credentials or tokens.

The original folder backup is stored in the repository's private Releases, with
its inventory in docs/backup-inventory.json. It is an archive, not the runnable
cloud layout. Do not alter those archive Releases when publishing new videos.
Respect upstream notices in THIRD_PARTY.md.
