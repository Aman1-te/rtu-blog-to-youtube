# RTU Blog → YouTube

Every 4 hours GitHub Actions checks ramatechultimate.com for newly published blog posts,
turns each one into a narrated video (presenter intro → slides with voiceover → presenter outro)
and uploads it to the Rama Tech Ultimate YouTube channel.

- `make_video.py` – the whole pipeline
- `assets/intro.mp4`, `assets/outro.mp4` – presenter clips
- `state.json` – posts already uploaded (updated automatically)
- Settings live in `.github/workflows/blog-to-youtube.yml` (`MAX_PER_RUN`, `MAKE_SHORTS`, `YT_PRIVACY`)

Secrets needed (Settings → Secrets and variables → Actions):
`YT_CLIENT_ID`, `YT_CLIENT_SECRET`, `YT_REFRESH_TOKEN`.

Test without uploading: Actions → Blog to YouTube → Run workflow → dry_run = 1.
