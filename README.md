# TikTok Bulk Downloader GUI — Version 2

A Windows-friendly desktop app that downloads **every video from a list of TikTok URLs** — for example the PDF produced by the [TikTok Video URL Exporter](https://github.com/Atikulislamx/tiktok-video-url-exporter) extension.

Developed by [Atikul Islam Rabbi](https://atikulislam.me).

## What it does

1. Select a **PDF, TXT, or CSV** file containing TikTok video URLs.
2. Choose an output folder.
3. Press **Start Downloading**. Videos are saved into per-creator folders (`@username/`) with safe filenames (`uploader_videoid.mp4`).
4. Already-downloaded videos are skipped, so you can stop and resume any time.
5. Anything that still fails after all retry passes is saved to a timestamped `failed_downloads_YYYYMMDD-HHMMSS.txt` in the output folder, with the failure reason next to each URL.

## Install

Requirements: Python 3.10+, yt-dlp, pypdf.

```bash
pip install -r requirements.txt
python tiktok_downloader_gui.py
```

On Windows you can also place `yt-dlp.exe` next to the script instead of installing it with pip.

## Options

- **Parallel downloads** — 1–8 videos at once (3 is a good default; higher can trigger rate limits).
- **Timeout per video** — a stuck download is killed and retried instead of hanging forever.
- **Retry passes** — failed videos are retried in later passes with a cool-down wait.
- **Proxy list (optional)** — one proxy per line (`http://`, `https://`, or `socks5://`). Proxies are health-checked first; dead ones are dropped.
- **Cookies file (optional)** — a Netscape-format `cookies.txt` exported from your logged-in TikTok browser session. Helps with login-walled videos. Keep this file private.

Settings are remembered between runs.

## Version 2 improvements

- Stop button actually terminates running downloads.
- Correct progress/statistics across retry passes (no double counting, never over 100%).
- Thread-safe GUI — no freezes while downloading.
- Failed log written once at the end with reasons; never overwrites earlier logs.
- True resume: per-creator download archive plus skip-existing by video ID.
- Per-video timeout, error categorisation (private / deleted / rate limited / region blocked…).
- Speed and ETA display, safe filename template, format selection.
- Recognises short links (`vm.tiktok.com`, `vt.tiktok.com`) and TXT/CSV input, not just PDF.
- Dependency check on startup, cookies picker, open-output-folder button.

## Notes

- Only download videos you have the right to download, and respect TikTok's terms and creators' rights.
- Private or deleted videos cannot be downloaded; they will appear in the failed log with the reason.
