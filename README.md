# TikTok Bulk Downloader GUI — ULTIMATE Edition (Version 5)

A Windows-friendly desktop app that downloads **every video from a list of TikTok URLs** — for example the PDF produced by the [TikTok Video URL Exporter](https://github.com/Atikulislamx/tiktok-video-url-exporter) extension.

Developed by [Atikul Islam Rabbi](https://atikulislam.me).

## What it does

**Step 1 — extract a profile (optional):** enter any TikTok username or profile URL and press **Extract URLs to PDF**. The app collects every public video URL of that profile and saves a numbered, clickable PDF (plus a TXT list) in the output folder. Tick the checkbox to start downloading automatically right after extraction.

**Step 2 — download:** select a **PDF, TXT, or CSV** file of TikTok video URLs (or use the PDF from Step 1), choose an output folder, and press **Start Downloading**. Videos are saved watermark-free into per-creator folders (`@username/`) with safe filenames (`uploader_videoid.mp4`).

- **Pause / Resume** any time; **Stop** terminates running downloads.
- A persistent history remembers every downloaded video. If you run the same list again — even a month later — the app warns you how many videos are already downloaded and asks whether to download them again or skip them.
- Successes and failures are kept in separate files: `downloaded_success.txt` and a timestamped `failed_downloads_YYYYMMDD-HHMMSS.txt` with the failure reason next to each URL.
- **Retry failed only** re-runs just the failed list; failed videos are never marked as done, so they download on the next attempt.

## Download (portable EXE, no Python needed)

Grab **TikTokDownloaderGUI.exe** from the [Releases](https://github.com/Atikulislamx/tiktok-downloader-gui-v2/releases) page and double-click it. yt-dlp is bundled inside.

## Install from source

Requirements: Python 3.10+, yt-dlp, pypdf.

```bash
pip install -r requirements.txt
python tiktok_downloader_ultimate.py
```

On Windows you can also place `yt-dlp.exe` next to the script instead of installing it with pip.

## Options

- **Parallel downloads** — 1–8 videos at once (3 is a good default; higher can trigger rate limits).
- **Timeout per video** — a stuck download is killed and retried instead of hanging forever.
- **Retry passes** — failed videos are retried in later passes with a cool-down wait.
- **Proxy list (optional)** — one proxy per line (`http://`, `https://`, or `socks5://`). Proxies are health-checked first; dead ones are dropped.
- **Cookies file (optional)** — a Netscape-format `cookies.txt` exported from your logged-in TikTok browser session. Helps with login-walled videos. Keep this file private.

Settings are remembered between runs.

## Version 5 — ULTIMATE Edition

Developed by **Atikul Islam Rabbi** (https://atikulislam.me) — credit shown in the app header, footer, profile card and finish dialog.

- Dark modern UI with **Extract / Download / History** tabs
- Profile card, video selection list (untick unwanted videos, already-downloaded marked ✓)
- **Smart speed** (slows itself down on rate limits) plus Safe/Balanced/Turbo, quality selector
- Multi-profile queue, deep extraction with completeness check and live progress
- History page with search, Bangla/English toggle
- Auto update check against GitHub Releases, completion bell + summary
- Portable EXE in Releases, yt-dlp bundled, no terminal windows

## Version 4.2 — completeness check + browser cookies

Extraction now walks up to 8 rounds (stopping after 3 rounds with nothing new, or as soon as TikTok's reported total post count is reached) and logs extracted-vs-reported counts, so you can see exactly how complete the PDF is. A **Browser cookies** selector (chrome / edge / firefox) uses your logged-in TikTok session for extraction and downloads — the most effective way past TikTok's truncated listings. Note: photo posts, private and region-locked videos cannot be listed by any tool, so a profile's displayed count can exceed the extractable video count.

## Version 4.1 — deep extraction

TikTok profile listings truncate at random depth (yt-dlp issue #15348): one walk of a big profile may return ~1,099 URLs, the next far more. Extraction now walks the profile repeatedly (up to 5 rounds), merges every round, merges the previous extraction file too, and stops only when two rounds in a row add nothing new. Log shows each round's count. A cookies file from your logged-in TikTok session still helps TikTok return deeper listings.

## Version 4 additions

- Profile extraction built in: username → PDF of all video URLs → optional automatic download, all in one app.
- Pause/Resume (running downloads are suspended with psutil).
- Persistent download history with an "already downloaded — download again?" warning across sessions.
- Separate success and failed list files; one-click retry of failed videos only.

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
