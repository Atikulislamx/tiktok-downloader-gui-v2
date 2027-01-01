"""
TikTok Bulk Downloader GUI — Version 2
Developed by Atikul Islam Rabbi (https://atikulislam.me)

Reads TikTok video URLs from a PDF (for example the PDF produced by the
TikTok Video URL Exporter extension), a TXT file, or a CSV file, then
downloads every video with yt-dlp into per-creator folders.

Version 2 improvements over v1:
- Stop actually stops: running yt-dlp processes are terminated.
- Correct progress/statistics across retry passes (no double counting).
- Thread-safe GUI updates through a queue (no freezes/crashes).
- Failed URLs are logged once, at the end, with the failure reason,
  in a timestamped file inside the output folder (never overwritten).
- Per-creator download archive + skip-existing by video ID (true resume).
- Per-video timeout, error categorisation, speed/ETA display.
- Safe filename template, format selection, configurable concurrency.
- Short links (vm.tiktok.com / vt.tiktok.com) are recognised.
- Dependency check (yt-dlp, pypdf), cookies picker, settings memory,
  open-output-folder button.
"""

import concurrent.futures
import json
import os
import queue
import random
import re
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
from datetime import datetime, timedelta
from tkinter import filedialog, messagebox, scrolledtext, ttk

try:
    import psutil
except ImportError:  # pause then only takes effect between videos
    psutil = None

try:
    import pypdf
except ImportError:  # PDF input becomes unavailable, TXT/CSV still work
    pypdf = None

APP_NAME = "TikTok Bulk Downloader"
VERSION = "4.2.1"
SETTINGS_FILE = os.path.join(os.path.expanduser("~"), ".tiktok_downloader_gui.json")
HISTORY_FILE = os.path.join(os.path.expanduser("~"), ".tiktok_downloader_history.json")

URL_RE = re.compile(
    r"https?://(?:www\.|m\.)?tiktok\.com/@[\w.]+\/(?:video|photo)\/\d+"
    r"|https?://(?:vm|vt)\.tiktok\.com/[\w-]+/?"
)
VIDEO_ID_RE = re.compile(r"/(?:video|photo)/(\d+)")
CREATOR_RE = re.compile(r"tiktok\.com/(@[\w.]+)")




# On Windows, child console programs (yt-dlp.exe) would each pop open a
# terminal window; this flag keeps them hidden behind the GUI.
NO_WINDOW = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform.startswith("win") else {}

def ytdlp_path():
    """Locate yt-dlp: bundled inside the portable EXE first, then PATH."""
    bundled_dir = getattr(sys, "_MEIPASS", None)
    if bundled_dir:
        for name in ("yt-dlp.exe", "yt-dlp"):
            candidate = os.path.join(bundled_dir, name)
            if os.path.exists(candidate):
                return candidate
    return shutil.which("yt-dlp")


def extract_urls_from_text(text):
    if not text:
        return []
    found = [u.rstrip(").,;\"'") for u in URL_RE.findall(text)]
    return list(dict.fromkeys(found))


def extract_urls(path):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        if pypdf is None:
            raise RuntimeError(
                "pypdf is not installed, so PDF files cannot be read. "
                "Install it with: pip install pypdf"
            )
        urls = []
        reader = pypdf.PdfReader(path)
        for page in reader.pages:
            urls.extend(extract_urls_from_text(page.extract_text() or ""))
        return list(dict.fromkeys(urls))
    with open(path, "r", encoding="utf-8", errors="ignore") as handle:
        return extract_urls_from_text(handle.read())


def categorise_error(stderr_text):
    text = (stderr_text or "").lower()
    if "private" in text or "login" in text or "log in" in text:
        return "private/login required"
    if "404" in text or "not found" in text or "unavailable" in text or "removed" in text:
        return "deleted/unavailable"
    if "429" in text or "too many requests" in text or "rate" in text:
        return "rate limited"
    if "timed out" in text or "timeout" in text:
        return "timeout"
    if "geo" in text or "country" in text or "region" in text:
        return "region blocked"
    lines = [line.strip() for line in (stderr_text or "").splitlines() if line.strip()]
    return lines[-1][:160] if lines else "unknown error"



def load_history():
    """Persistent download history: {video_id_or_url: {url, status, date, path, reason}}."""
    try:
        with open(HISTORY_FILE, "r", encoding="utf-8") as handle:
            data = json.load(handle)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_history(history):
    try:
        tmp = HISTORY_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(history, handle, indent=1, ensure_ascii=False)
        os.replace(tmp, HISTORY_FILE)
    except Exception:
        pass


def history_key(url):
    match = VIDEO_ID_RE.search(url)
    return match.group(1) if match else url


def write_url_pdf(path, username, urls):
    """Write the same style of PDF the browser extension produces:
    title, total count, numbered table of clickable video URLs, page footer."""
    def esc(text):
        return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    per_page = 38
    pages = [urls[i:i + per_page] for i in range(0, len(urls), per_page)] or [[]]
    objects = []  # (body_bytes)
    # 1 catalog, 2 pages, 3 font regular, 4 font bold; page objects follow.
    page_ids = []
    next_id = 5
    page_objs = []
    for page_index, chunk in enumerate(pages):
        lines = []
        links = []
        if page_index == 0:
            lines.append(("BT /F2 20 Tf 0.05 0.05 0.08 rg 48 790 Td (TikTok Profile Video URLs) Tj ET"))
            lines.append(("BT /F1 11 Tf 0.35 0.35 0.4 rg 48 770 Td "
                          f"(Complete extracted list of video links for @{esc(username)}) Tj ET"))
            lines.append("0.98 0.17 0.33 rg 48 728 499 30 re f")
            lines.append(("BT /F2 12 Tf 1 1 1 rg 60 738 Td "
                          f"(Total Videos Exported: {len(urls)}) Tj ET"))
            y = 706
        else:
            y = 790
        lines.append(f"0.08 0.08 0.1 rg 48 {y - 4} 499 22 re f")
        lines.append(f"BT /F2 10 Tf 1 1 1 rg 58 {y + 3} Td (#) Tj ET")
        lines.append(f"BT /F2 10 Tf 1 1 1 rg 108 {y + 3} Td (VIDEO URL) Tj ET")
        y -= 22
        for offset, url in enumerate(chunk):
            number = page_index * per_page + offset + 1
            if offset % 2 == 1:
                lines.append(f"0.96 0.96 0.97 rg 48 {y - 4} 499 18 re f")
            lines.append(f"BT /F1 9 Tf 0.1 0.1 0.12 rg 58 {y + 1} Td ({number}) Tj ET")
            lines.append(f"BT /F1 9 Tf 0.05 0.3 0.75 rg 108 {y + 1} Td ({esc(url)}) Tj ET")
            links.append((108, y - 3, 540, y + 13, url))
            y -= 18
        lines.append(("BT /F1 8 Tf 0.5 0.5 0.55 rg 48 32 Td (TikTok Video URLs Export) Tj ET"))
        lines.append((f"BT /F1 8 Tf 0.5 0.5 0.55 rg 470 32 Td "
                      f"(Page {page_index + 1} of {len(pages)}) Tj ET"))
        content = "\n".join(lines).encode("latin-1", "replace")
        content_id = next_id; next_id += 1
        annot_ids = []
        annot_objs = []
        for x1, y1, x2, y2, url in links:
            annot_ids.append(next_id)
            annot_objs.append((next_id, (
                f"<< /Type /Annot /Subtype /Link /Rect [{x1} {y1} {x2} {y2}] "
                f"/Border [0 0 0] /A << /S /URI /URI ({esc(url)}) >> >>"
            ).encode("latin-1", "replace")))
            next_id += 1
        page_id = next_id; next_id += 1
        page_ids.append(page_id)
        annots = (" /Annots [" + " ".join(f"{i} 0 R" for i in annot_ids) + "]") if annot_ids else ""
        page_objs.append((content_id, b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"\nendstream"))
        page_objs.extend(annot_objs)
        page_objs.append((page_id, (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> "
            f"/Contents {content_id} 0 R{annots} >>"
        ).encode("latin-1")))

    kids = " ".join(f"{i} 0 R" for i in page_ids)
    all_objs = [
        (1, b"<< /Type /Catalog /Pages 2 0 R >>"),
        (2, f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode("latin-1")),
        (3, b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"),
        (4, b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>"),
    ] + page_objs

    out = bytearray(b"%PDF-1.4\n")
    offsets = {}
    for obj_id, body in sorted(all_objs):
        offsets[obj_id] = len(out)
        out += f"{obj_id} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    count = max(offsets) + 1
    out += f"xref\n0 {count}\n".encode()
    out += b"0000000000 65535 f \n"
    for obj_id in range(1, count):
        out += f"{offsets[obj_id]:010d} 00000 n \n".encode()
    out += (f"trailer\n<< /Size {count} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF").encode()
    with open(path, "wb") as handle:
        handle.write(out)


def extract_profile_urls(username, cookies_path="", proxy="", rounds=8, log=None, cookies_browser="", progress=None):
    """Collect every public video URL of a profile with yt-dlp flat extraction.

    TikTok profile listings truncate at random depth (yt-dlp issue #15348):
    one walk may return 270 posts, the next 1,125, the next 4,606, each set
    contained in the next. So we walk repeatedly and MERGE the results,
    stopping when two consecutive walks add nothing new.
    """
    merged, seen = [], set()
    empty_rounds = 0
    resolved = username
    total_reported = None
    for round_num in range(1, rounds + 1):
        resolved, urls, total = _extract_profile_once(
            username, cookies_path, proxy, cookies_browser
        )
        if total:
            total_reported = total
        new = [url for url in urls if url not in seen]
        for url in new:
            seen.add(url)
            merged.append(url)
        if log:
            target = f" / {total_reported} reported by TikTok" if total_reported else ""
            log(f"  extraction round {round_num}: {len(urls)} found, "
                f"{len(new)} new, total so far {len(merged)}{target}")
        if progress:
            progress(len(merged), total_reported, round_num, rounds)
        if total_reported and len(merged) >= total_reported:
            break
        if not new:
            empty_rounds += 1
            if empty_rounds >= 3:
                break
        else:
            empty_rounds = 0
    if log:
        if total_reported and len(merged) < total_reported:
            log(f"  [WARNING] Extracted {len(merged)} of {total_reported} posts TikTok reports. "
                "The rest may be photo posts, private/region-locked videos, or TikTok "
                "truncating the list. A cookies file / browser cookies usually gets more.")
        elif total_reported:
            videos = sum(1 for u in merged if "/video/" in u)
            photos = sum(1 for u in merged if "/photo/" in u)
            log(f"  Complete: {len(merged)} of {total_reported} reported posts extracted "
                f"({videos} videos, {photos} photo posts).")
    return resolved, merged


def _extract_profile_once(username, cookies_path="", proxy="", cookies_browser=""):
    username = username.strip().lstrip("@")
    match = re.search(r"tiktok\.com/@([\w.]+)", username)
    if match:
        username = match.group(1)
    if not re.fullmatch(r"[\w.]+", username):
        raise ValueError("Enter a valid TikTok username or profile URL.")
    command = [ytdlp_path() or "yt-dlp", "--flat-playlist", "--dump-single-json", "--no-warnings"]
    if cookies_path and os.path.exists(cookies_path):
        command += ["--cookies", cookies_path]
    elif cookies_browser:
        command += ["--cookies-from-browser", cookies_browser]
    if proxy:
        command += ["--proxy", proxy]
    command.append(f"https://www.tiktok.com/@{username}")
    proc = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, timeout=1800, **NO_WINDOW)
    if proc.returncode != 0 and cookies_browser and "cookie" in (proc.stderr or "").lower():
        # Chrome locks/encrypts its cookie database while running
        # (yt-dlp issue #7271). Retry once without browser cookies.
        command = [part for part in command
                   if part not in ("--cookies-from-browser", cookies_browser)]
        proc = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              text=True, timeout=1800, **NO_WINDOW)
    if proc.returncode != 0:
        raise RuntimeError(categorise_error(proc.stderr))
    data = json.loads(proc.stdout)
    total_reported = data.get("playlist_count") or data.get("n_entries")
    urls = []
    for entry in data.get("entries") or []:
        if not entry:
            continue
        url = entry.get("url") or entry.get("webpage_url") or ""
        video_id = entry.get("id")
        if "/video/" not in url and "/photo/" not in url and video_id and str(video_id).isdigit():
            url = f"https://www.tiktok.com/@{username}/video/{video_id}"
        if "/video/" in url or "/photo/" in url:
            urls.append(url.split("?")[0])
    return username, list(dict.fromkeys(urls)), total_reported


class TikTokDownloaderApp:
    def __init__(self, root):
        self.root = root
        self.root.title(f"{APP_NAME} v{VERSION}")
        self.root.geometry("880x860")
        self.root.minsize(760, 680)

        self.ui_queue = queue.Queue()
        self.stop_event = threading.Event()
        self.pause_event = threading.Event()
        self.history = load_history()
        self.force_redownload = set()
        self.last_failed_file = ""
        self.fragments = 4
        self.watch_stop = threading.Event()
        self.active_processes = set()
        self.process_lock = threading.Lock()
        self.worker_thread = None
        self.started_at = None

        # Statistics (unique URLs only; retries never double count)
        self.total = 0
        self.done_ok = set()
        self.done_skipped = set()
        self.failed_final = {}  # url -> reason

        self.settings = self.load_settings()
        self.build_ui()
        self.root.after(100, self.drain_ui_queue)
        self.check_dependencies()

    # ---------- settings ----------
    def load_settings(self):
        try:
            with open(SETTINGS_FILE, "r", encoding="utf-8") as handle:
                return json.load(handle)
        except Exception:
            return {}

    def save_settings(self):
        data = {
            "input": self.input_var.get(),
            "output": self.output_var.get(),
            "proxy": self.proxy_var.get(),
            "cookies": self.cookies_var.get(),
            "workers": self.workers_var.get(),
            "timeout": self.timeout_var.get(),
            "passes": self.passes_var.get(),
            "speed_mode": self.speed_mode_var.get(),
            "quality": self.quality_var.get(),
            "limit_rate": self.limit_rate_var.get(),
            "subtitles": self.subtitles_var.get(),
            "thumbnail": self.thumbnail_var.get(),
            "cookies_browser": self.cookies_browser_var.get(),
        }
        try:
            with open(SETTINGS_FILE, "w", encoding="utf-8") as handle:
                json.dump(data, handle, indent=2)
        except Exception:
            pass

    # ---------- UI ----------
    def build_ui(self):
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        header = tk.Frame(self.root, bg="#0f0f12")
        header.pack(fill=tk.X)
        tk.Label(
            header, text="TikTok Bulk Downloader", font=("Segoe UI", 16, "bold"),
            bg="#0f0f12", fg="#ffffff",
        ).pack(anchor="w", padx=18, pady=(14, 0))
        tk.Label(
            header,
            text="PDF / TXT / CSV থেকে সব TikTok video download করুন  ·  Developed by Atikul Islam Rabbi",
            font=("Segoe UI", 9), bg="#0f0f12", fg="#b9b9c4",
        ).pack(anchor="w", padx=18, pady=(2, 14))

        profile_frame = tk.LabelFrame(
            self.root, text=" Step 1 (optional): extract all video URLs from profiles (comma-separated for many) ",
            font=("Segoe UI", 10, "bold"), padx=10, pady=8,
        )
        profile_frame.pack(fill=tk.X, padx=18, pady=(12, 0))
        profile_frame.columnconfigure(1, weight=1)
        tk.Label(profile_frame, text="TikTok username / profile URL:").grid(
            row=0, column=0, sticky="w", padx=(0, 8)
        )
        self.profile_var = tk.StringVar()
        tk.Entry(profile_frame, textvariable=self.profile_var, font=("Segoe UI", 10)).grid(
            row=0, column=1, sticky="ew"
        )
        self.extract_btn = tk.Button(
            profile_frame, text="Extract URLs to PDF", font=("Segoe UI", 10, "bold"),
            bg="#16161c", fg="white", padx=14, pady=5, relief=tk.FLAT,
            command=self.start_extract,
        )
        self.extract_btn.grid(row=0, column=2, padx=(8, 0))
        self.extract_then_download_var = tk.BooleanVar(value=True)
        tk.Checkbutton(
            profile_frame,
            text="After extracting, automatically start downloading the videos (watermark-free)",
            variable=self.extract_then_download_var,
        ).grid(row=1, column=0, columnspan=3, sticky="w", pady=(6, 0))

        form = tk.Frame(self.root)
        form.pack(fill=tk.X, padx=18, pady=12)
        form.columnconfigure(1, weight=1)

        self.input_var = tk.StringVar(value=self.settings.get("input", ""))
        self.output_var = tk.StringVar(
            value=self.settings.get("output", os.path.join(os.getcwd(), "tiktok_downloads"))
        )
        self.proxy_var = tk.StringVar(value=self.settings.get("proxy", ""))
        self.cookies_var = tk.StringVar(value=self.settings.get("cookies", ""))

        rows = [
            ("URL file (PDF/TXT/CSV):", self.input_var, self.browse_input),
            ("Output folder:", self.output_var, self.browse_output),
            ("Proxy list (optional):", self.proxy_var, self.browse_proxy),
            ("Cookies file (optional):", self.cookies_var, self.browse_cookies),
        ]
        for row, (label, var, command) in enumerate(rows):
            tk.Label(form, text=label, font=("Segoe UI", 10)).grid(
                row=row, column=0, sticky="w", pady=4, padx=(0, 8)
            )
            tk.Entry(form, textvariable=var, font=("Segoe UI", 10)).grid(
                row=row, column=1, sticky="ew", pady=4
            )
            tk.Button(form, text="Browse…", command=command).grid(
                row=row, column=2, padx=(8, 0), pady=4
            )

        options = tk.Frame(self.root)
        options.pack(fill=tk.X, padx=18)
        self.workers_var = tk.IntVar(value=int(self.settings.get("workers", 3)))
        self.timeout_var = tk.IntVar(value=int(self.settings.get("timeout", 300)))
        self.passes_var = tk.IntVar(value=int(self.settings.get("passes", 3)))

        tk.Label(options, text="Parallel downloads:").pack(side=tk.LEFT)
        ttk.Spinbox(options, from_=1, to=8, width=4, textvariable=self.workers_var).pack(
            side=tk.LEFT, padx=(4, 16)
        )
        tk.Label(options, text="Timeout per video (sec):").pack(side=tk.LEFT)
        ttk.Spinbox(options, from_=30, to=3600, increment=30, width=6,
                    textvariable=self.timeout_var).pack(side=tk.LEFT, padx=(4, 16))
        tk.Label(options, text="Retry passes:").pack(side=tk.LEFT)
        ttk.Spinbox(options, from_=1, to=6, width=4, textvariable=self.passes_var).pack(
            side=tk.LEFT, padx=(4, 0)
        )

        options2 = tk.Frame(self.root)
        options2.pack(fill=tk.X, padx=18, pady=(8, 0))
        tk.Label(options2, text="Speed mode:").pack(side=tk.LEFT)
        self.speed_mode_var = tk.StringVar(value=self.settings.get("speed_mode", "Balanced"))
        speed_box = ttk.Combobox(
            options2, textvariable=self.speed_mode_var, width=11, state="readonly",
            values=["Safe", "Balanced", "Turbo"],
        )
        speed_box.pack(side=tk.LEFT, padx=(4, 14))
        speed_box.bind("<<ComboboxSelected>>", lambda _e: self.apply_speed_mode())
        tk.Label(options2, text="Quality:").pack(side=tk.LEFT)
        self.quality_var = tk.StringVar(value=self.settings.get("quality", "Original"))
        ttk.Combobox(
            options2, textvariable=self.quality_var, width=11, state="readonly",
            values=["Original", "720p", "480p"],
        ).pack(side=tk.LEFT, padx=(4, 14))
        tk.Label(options2, text="Speed limit (KB/s, 0=none):").pack(side=tk.LEFT)
        self.limit_rate_var = tk.IntVar(value=int(self.settings.get("limit_rate", 0)))
        ttk.Spinbox(options2, from_=0, to=100000, increment=100, width=8,
                    textvariable=self.limit_rate_var).pack(side=tk.LEFT, padx=(4, 14))
        self.subtitles_var = tk.BooleanVar(value=bool(self.settings.get("subtitles", False)))
        tk.Checkbutton(options2, text="Subtitles", variable=self.subtitles_var).pack(side=tk.LEFT)
        self.thumbnail_var = tk.BooleanVar(value=bool(self.settings.get("thumbnail", False)))
        tk.Checkbutton(options2, text="Thumbnail", variable=self.thumbnail_var).pack(side=tk.LEFT)

        options3 = tk.Frame(self.root)
        options3.pack(fill=tk.X, padx=18, pady=(6, 0))
        tk.Label(options3, text="Watch profiles every (min, 0=off):").pack(side=tk.LEFT)
        self.watch_minutes_var = tk.IntVar(value=0)
        ttk.Spinbox(options3, from_=0, to=1440, increment=5, width=6,
                    textvariable=self.watch_minutes_var).pack(side=tk.LEFT, padx=(4, 14))
        tk.Label(options3, text="Schedule download at (HH:MM, blank=now):").pack(side=tk.LEFT)
        self.schedule_var = tk.StringVar()
        tk.Entry(options3, textvariable=self.schedule_var, width=8).pack(side=tk.LEFT, padx=(4, 14))
        tk.Label(options3, text="Browser cookies:").pack(side=tk.LEFT, padx=(14, 0))
        self.cookies_browser_var = tk.StringVar(value=self.settings.get("cookies_browser", "None"))
        ttk.Combobox(
            options3, textvariable=self.cookies_browser_var, width=9, state="readonly",
            values=["None", "chrome", "edge", "firefox"],
        ).pack(side=tk.LEFT, padx=(4, 14))
        tk.Button(options3, text="Check / update yt-dlp", command=self.update_ytdlp).pack(side=tk.LEFT)

        buttons = tk.Frame(self.root)
        buttons.pack(pady=14)
        self.start_btn = tk.Button(
            buttons, text="▶  Start Downloading", font=("Segoe UI", 11, "bold"),
            bg="#fe2c55", fg="white", activebackground="#e8264c", activeforeground="white",
            padx=18, pady=7, relief=tk.FLAT, command=self.start,
        )
        self.start_btn.pack(side=tk.LEFT, padx=6)
        self.stop_btn = tk.Button(
            buttons, text="■  Stop", font=("Segoe UI", 11, "bold"),
            bg="#33333d", fg="white", padx=18, pady=7, relief=tk.FLAT,
            state=tk.DISABLED, command=self.stop,
        )
        self.stop_btn.pack(side=tk.LEFT, padx=6)
        self.pause_btn = tk.Button(
            buttons, text="⏸  Pause", font=("Segoe UI", 11, "bold"),
            bg="#f5a623", fg="white", padx=18, pady=7, relief=tk.FLAT,
            state=tk.DISABLED, command=self.toggle_pause,
        )
        self.pause_btn.pack(side=tk.LEFT, padx=6)
        self.retry_failed_btn = tk.Button(
            buttons, text="↻  Retry failed only", font=("Segoe UI", 10),
            padx=14, pady=7, relief=tk.FLAT, command=self.retry_failed,
        )
        self.retry_failed_btn.pack(side=tk.LEFT, padx=6)
        tk.Button(
            buttons, text="Open output folder", font=("Segoe UI", 10),
            padx=14, pady=7, relief=tk.FLAT, command=self.open_output,
        ).pack(side=tk.LEFT, padx=6)

        self.stats_label = tk.Label(
            self.root, text="Downloaded: 0  |  Skipped (already have): 0  |  Failed: 0  |  Remaining: 0",
            font=("Segoe UI", 10, "bold"), bg="#e8e8ee", pady=6,
        )
        self.stats_label.pack(fill=tk.X, padx=18)

        self.progress_label = tk.Label(
            self.root, text="Progress: 0 / 0 videos (0%)", font=("Segoe UI", 10)
        )
        self.progress_label.pack(anchor="w", padx=18, pady=(10, 2))
        self.progress_bar = ttk.Progressbar(self.root, orient="horizontal", mode="determinate")
        self.progress_bar.pack(fill=tk.X, padx=18)
        self.eta_label = tk.Label(self.root, text="", font=("Segoe UI", 9), fg="#555560")
        self.eta_label.pack(anchor="w", padx=18, pady=(2, 6))

        tk.Label(self.root, text="Log:", font=("Segoe UI", 10, "bold")).pack(
            anchor="w", padx=18
        )
        self.log_area = scrolledtext.ScrolledText(
            self.root, height=14, font=("Consolas", 9), state=tk.DISABLED
        )
        self.log_area.pack(fill=tk.BOTH, expand=True, padx=18, pady=(4, 16))

    # ---------- file pickers ----------
    def browse_input(self):
        path = filedialog.askopenfilename(
            filetypes=[("URL files", "*.pdf *.txt *.csv"), ("All files", "*.*")]
        )
        if path:
            self.input_var.set(path)

    def browse_output(self):
        path = filedialog.askdirectory()
        if path:
            self.output_var.set(path)

    def browse_proxy(self):
        path = filedialog.askopenfilename(filetypes=[("Text files", "*.txt"), ("All files", "*.*")])
        if path:
            self.proxy_var.set(path)

    def browse_cookies(self):
        path = filedialog.askopenfilename(filetypes=[("Text files", "*.txt"), ("All files", "*.*")])
        if path:
            self.cookies_var.set(path)

    def open_output(self):
        folder = self.output_var.get() or "."
        os.makedirs(folder, exist_ok=True)
        try:
            if sys.platform.startswith("win"):
                os.startfile(folder)  # noqa: S606 - user-chosen folder
            elif sys.platform == "darwin":
                subprocess.Popen(["open", folder])
            else:
                subprocess.Popen(["xdg-open", folder])
        except Exception as error:
            messagebox.showerror("Error", f"Could not open folder: {error}")

    # ---------- thread-safe UI ----------
    def post(self, kind, payload=None):
        self.ui_queue.put((kind, payload))

    def drain_ui_queue(self):
        try:
            while True:
                kind, payload = self.ui_queue.get_nowait()
                if kind == "log":
                    self._append_log(payload)
                elif kind == "progress":
                    self._refresh_progress()
                elif kind == "extract_progress":
                    self._on_extract_progress(payload)
                elif kind == "extracted":
                    self._on_extracted(payload)
                elif kind == "scheduled_start":
                    self.start()
                elif kind == "watch_new":
                    self.input_var.set(payload)
                    self.start()
                elif kind == "extract_failed":
                    self._stop_extract_progress()
                    self.progress_label.config(text="Extraction failed")
                    self.extract_btn.config(state=tk.NORMAL, text="Extract URLs to PDF")
                    messagebox.showerror("Extraction failed", payload)
                elif kind == "finished":
                    self._on_finished(payload)
        except queue.Empty:
            pass
        self.root.after(100, self.drain_ui_queue)

    def _append_log(self, message):
        self.log_area.config(state=tk.NORMAL)
        self.log_area.insert(tk.END, message + "\n")
        self.log_area.see(tk.END)
        self.log_area.config(state=tk.DISABLED)

    def log(self, message):
        self.post("log", message)

    def _refresh_progress(self):
        finished = len(self.done_ok) + len(self.done_skipped) + len(self.failed_final)
        percent = int(finished / self.total * 100) if self.total else 0
        self.progress_bar.config(mode="determinate", maximum=100)
        self.progress_bar["value"] = percent
        self.progress_label.config(
            text=f"Progress: {finished} / {self.total} videos ({percent}%)"
        )
        remaining = max(0, self.total - finished)
        self.stats_label.config(
            text=(
                f"Downloaded: {len(self.done_ok)}  |  Skipped (already have): "
                f"{len(self.done_skipped)}  |  Failed: {len(self.failed_final)}  |  "
                f"Remaining: {remaining}"
            )
        )
        if self.started_at and finished:
            elapsed = time.time() - self.started_at
            rate = finished / elapsed if elapsed else 0
            eta = remaining / rate if rate else 0
            self.eta_label.config(
                text=(
                    f"Elapsed {self._fmt_time(elapsed)}  ·  "
                    f"{rate * 60:.1f} videos/min  ·  ETA {self._fmt_time(eta)}"
                )
            )

    @staticmethod
    def _fmt_time(seconds):
        seconds = int(seconds)
        hours, rem = divmod(seconds, 3600)
        minutes, secs = divmod(rem, 60)
        if hours:
            return f"{hours}h {minutes}m"
        if minutes:
            return f"{minutes}m {secs}s"
        return f"{secs}s"

    def check_dependencies(self):
        if ytdlp_path() is None:
            self._append_log(
                "[WARNING] yt-dlp was not found on PATH. Install it first: "
                "pip install -U yt-dlp  (or download yt-dlp.exe next to this script)."
            )
        if pypdf is None:
            self._append_log(
                "[WARNING] pypdf is not installed — PDF input will not work. "
                "Install it with: pip install pypdf"
            )

    # ---------- speed / maintenance ----------
    def apply_speed_mode(self):
        presets = {
            # workers, timeout, passes, fragments
            "Safe": (2, 300, 3, 1),
            "Balanced": (4, 240, 2, 4),
            "Turbo": (8, 150, 1, 8),
        }
        workers, timeout, passes, fragments = presets.get(self.speed_mode_var.get(), presets["Balanced"])
        self.workers_var.set(workers)
        self.timeout_var.set(timeout)
        self.passes_var.set(passes)
        self.fragments = fragments
        self.log(
            f"Speed mode {self.speed_mode_var.get()}: {workers} parallel, "
            f"{fragments} fragments/video, timeout {timeout}s, {passes} pass(es)."
        )
        if self.speed_mode_var.get() == "Turbo":
            self.log("[WARNING] Turbo can trigger TikTok rate limits; if failures rise, drop to Balanced.")

    def update_ytdlp(self):
        def worker():
            try:
                version = subprocess.run([ytdlp_path() or "yt-dlp", "--version"], stdout=subprocess.PIPE,
                                         stderr=subprocess.PIPE, text=True, timeout=30, **NO_WINDOW)
                self.log(f"Current yt-dlp version: {version.stdout.strip() or 'unknown'} — updating…")
                result = subprocess.run(
                    [sys.executable, "-m", "pip", "install", "-U", "yt-dlp"],
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=600, **NO_WINDOW,
                )
                tail = "\n".join(result.stdout.splitlines()[-3:])
                self.log("yt-dlp update finished. " + tail)
            except Exception as error:
                self.log(f"[WARNING] yt-dlp update failed: {error}. Try manually: pip install -U yt-dlp")
        threading.Thread(target=worker, daemon=True).start()

    # ---------- profile extraction ----------
    def start_extract(self):
        profile = self.profile_var.get().strip()
        if not profile:
            messagebox.showerror("Error", "Enter a TikTok username or profile URL first.")
            return
        if ytdlp_path() is None:
            messagebox.showerror("yt-dlp not found", "yt-dlp is required. Install it with:\n\npip install -U yt-dlp")
            return
        self.save_settings()
        self.extract_btn.config(state=tk.DISABLED, text="Extracting… (big profiles take a while)")
        self.progress_bar.config(mode="indeterminate")
        self.progress_bar.start(12)
        self.progress_label.config(text="Extracting video links… starting")
        self.eta_label.config(text="")
        threading.Thread(target=self.run_extract, args=(profile,), daemon=True).start()

    def run_extract(self, profile):
        profiles = [item.strip() for item in re.split(r"[,\n;]+", profile) if item.strip()]
        output_dir = self.output_var.get().strip() or "tiktok_downloads"
        os.makedirs(output_dir, exist_ok=True)
        combined_urls, last_pdf, errors = [], "", []
        for item in profiles:
            try:
                self.log(f"Extracting all video URLs from profile: {item} …")
                browser = self.cookies_browser_var.get()
                username, urls = extract_profile_urls(
                    item, self.cookies_var.get().strip(), log=self.log,
                    cookies_browser="" if browser == "None" else browser,
                    progress=lambda found, total, rnd, rounds: self.post(
                        "extract_progress", (item, found, total, rnd, rounds)
                    ),
                )
                previous_txt = os.path.join(output_dir, f"tiktok_{username}_video_urls.txt")
                if os.path.exists(previous_txt):
                    before = len(urls)
                    urls = list(dict.fromkeys(urls + extract_urls(previous_txt)))
                    if len(urls) > before:
                        self.log(f"Merged {len(urls) - before} URL(s) from the previous extraction of @{username}.")
                if not urls:
                    raise RuntimeError("No public videos found (private profile, wrong username, or login required — try a cookies file).")
                pdf_path = os.path.join(output_dir, f"tiktok_{username}_video_urls.pdf")
                txt_path = os.path.join(output_dir, f"tiktok_{username}_video_urls.txt")
                write_url_pdf(pdf_path, username, urls)
                with open(txt_path, "w", encoding="utf-8") as handle:
                    handle.write("\n".join(urls) + "\n")
                self.log(f"Extracted {len(urls)} video URLs from @{username}. PDF: {pdf_path}")
                combined_urls.extend(urls)
                last_pdf = pdf_path
            except Exception as error:
                errors.append(f"{item}: {error}")
                self.log(f"[ERROR] Extraction failed for {item}: {error}")
        if not combined_urls:
            self.post("extract_failed", "\n".join(errors) or "No URLs extracted.")
            return
        if len(profiles) > 1:
            combined = list(dict.fromkeys(combined_urls))
            combined_pdf = os.path.join(output_dir, "tiktok_combined_profiles_video_urls.pdf")
            write_url_pdf(combined_pdf, "combined profiles", combined)
            self.log(f"Combined {len(combined)} URLs from {len(profiles)} profiles: {combined_pdf}")
            self.post("extracted", (combined_pdf, len(combined)))
        else:
            self.post("extracted", (last_pdf, len(combined_urls)))
        self.maybe_start_watch(profiles)

    def maybe_start_watch(self, profiles):
        minutes = int(self.watch_minutes_var.get() or 0)
        if minutes <= 0:
            return
        self.watch_stop.clear()
        self.log(f"Watch mode on: re-checking {len(profiles)} profile(s) every {minutes} min for new videos. Stop button ends watching.")

        def watcher():
            while not self.watch_stop.wait(minutes * 60):
                if self.stop_event.is_set():
                    break
                for item in profiles:
                    try:
                        username, urls = extract_profile_urls(item, self.cookies_var.get().strip(), rounds=2)
                        new_urls = [
                            url for url in urls
                            if self.history.get(history_key(url), {}).get("status") != "success"
                        ]
                        if new_urls:
                            self.log(f"Watch: {len(new_urls)} new video(s) on @{username}; downloading.")
                            output_dir = self.output_var.get().strip() or "tiktok_downloads"
                            new_file = os.path.join(output_dir, f"tiktok_{username}_new_urls.txt")
                            with open(new_file, "w", encoding="utf-8") as handle:
                                handle.write("\n".join(new_urls) + "\n")
                            self.post("watch_new", new_file)
                        else:
                            self.log(f"Watch: no new videos on @{username}.")
                    except Exception as error:
                        self.log(f"[WARNING] Watch check failed for {item}: {error}")
        threading.Thread(target=watcher, daemon=True).start()

    def _on_extract_progress(self, payload):
        item, found, total, round_num, rounds = payload
        if total:
            self.progress_bar.stop()
            self.progress_bar.config(mode="determinate", maximum=total, value=min(found, total))
            percent = int(min(found, total) / total * 100)
            self.progress_label.config(
                text=f"Extracting {item}: {found} / {total} video links ({percent}%) — round {round_num}/{rounds}"
            )
        else:
            self.progress_label.config(
                text=f"Extracting {item}: {found} video links so far — round {round_num}/{rounds}"
            )

    def _stop_extract_progress(self):
        self.progress_bar.stop()
        self.progress_bar.config(mode="determinate", maximum=100, value=0)

    def _on_extracted(self, payload):
        pdf_path, count = payload
        self._stop_extract_progress()
        self.progress_label.config(text=f"Extraction complete: {count} video links in PDF")
        self.extract_btn.config(state=tk.NORMAL, text="Extract URLs to PDF")
        self.input_var.set(pdf_path)
        self.save_settings()
        if self.extract_then_download_var.get():
            self.log(f"Starting download of {count} videos from the extracted PDF…")
            self.start()
        else:
            messagebox.showinfo("Extraction complete", f"{count} video URLs saved to:\n{pdf_path}")

    # ---------- pause / resume ----------
    def toggle_pause(self):
        if self.pause_event.is_set():
            self.pause_event.clear()
            self.pause_btn.config(text="⏸  Pause")
            self.log("[INFO] Resumed.")
            self._suspend_processes(False)
        else:
            self.pause_event.set()
            self.pause_btn.config(text="▶  Resume")
            self.log("[INFO] Paused. Running downloads are suspended; queued videos wait.")
            self._suspend_processes(True)

    def _suspend_processes(self, suspend):
        if psutil is None:
            if suspend:
                self.log("[INFO] Install psutil (pip install psutil) to suspend running downloads instantly; otherwise pause applies between videos.")
            return
        with self.process_lock:
            processes = list(self.active_processes)
        for proc in processes:
            try:
                handle = psutil.Process(proc.pid)
                if suspend:
                    handle.suspend()
                else:
                    handle.resume()
            except Exception:
                pass

    def wait_if_paused(self):
        while self.pause_event.is_set() and not self.stop_event.is_set():
            time.sleep(0.3)

    def retry_failed(self):
        candidate = self.last_failed_file
        if not candidate or not os.path.exists(candidate):
            output_dir = self.output_var.get().strip() or "tiktok_downloads"
            failed_files = []
            if os.path.isdir(output_dir):
                failed_files = sorted(
                    (os.path.join(output_dir, name) for name in os.listdir(output_dir)
                     if name.startswith("failed_downloads") and name.endswith(".txt")),
                    key=os.path.getmtime,
                )
            candidate = failed_files[-1] if failed_files else ""
        if not candidate:
            messagebox.showinfo("No failed list", "No failed_downloads file was found in the output folder yet.")
            return
        self.input_var.set(candidate)
        self.log(f"Retrying only the failed videos from: {candidate}")
        self.start()

    # ---------- control ----------
    def start(self):
        schedule_at = self.schedule_var.get().strip() if hasattr(self, "schedule_var") else ""
        if schedule_at and not getattr(self, "_schedule_fired", False):
            match = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", schedule_at)
            if not match:
                messagebox.showerror("Schedule", "Enter schedule time as HH:MM (24-hour), or leave blank.")
                return
            now = datetime.now()
            target = now.replace(hour=int(match.group(1)), minute=int(match.group(2)),
                                 second=0, microsecond=0)
            if target <= now:
                target = target + timedelta(days=1)
            delay = (target - now).total_seconds()
            self.log(f"Scheduled: download will start at {target.strftime('%Y-%m-%d %H:%M')}. Keep the app open.")
            def fire():
                self._schedule_fired = True
                self.schedule_var.set("")
                self.post("scheduled_start")
            threading.Timer(delay, fire).start()
            return
        self._schedule_fired = False
        input_path = self.input_var.get().strip()
        if not input_path or not os.path.exists(input_path):
            messagebox.showerror("Error", "Please select a valid PDF/TXT/CSV file with TikTok URLs.")
            return
        if ytdlp_path() is None:
            messagebox.showerror(
                "yt-dlp not found",
                "yt-dlp is required. Install it with:\n\npip install -U yt-dlp",
            )
            return
        self.save_settings()
        # Warn about videos downloaded in any earlier session (even a month ago).
        try:
            upcoming = extract_urls(input_path)
        except Exception:
            upcoming = []
        already = [
            url for url in upcoming
            if self.history.get(history_key(url), {}).get("status") == "success"
        ]
        self.force_redownload = set()
        if already:
            answer = messagebox.askyesnocancel(
                "Already downloaded",
                f"{len(already)} of {len(upcoming)} videos were already downloaded in an earlier session.\n\n"
                "Yes = download them again anyway\n"
                "No = skip them, download only the rest\n"
                "Cancel = do not start",
            )
            if answer is None:
                return
            if answer:
                self.force_redownload = set(already)
        self.stop_event.clear()
        self.pause_event.clear()
        self.done_ok, self.done_skipped, self.failed_final = set(), set(), {}
        self.total = 0
        self.started_at = time.time()
        self.start_btn.config(state=tk.DISABLED)
        self.stop_btn.config(state=tk.NORMAL)
        self.pause_btn.config(state=tk.NORMAL, text="⏸  Pause")
        self._refresh_progress()
        self.worker_thread = threading.Thread(target=self.run_downloader, daemon=True)
        self.worker_thread.start()

    def stop(self):
        self.stop_event.set()
        self.pause_event.clear()
        self.watch_stop.set()
        self._suspend_processes(False)
        self.log("[INFO] Stop requested — terminating running downloads…")
        with self.process_lock:
            processes = list(self.active_processes)
        for proc in processes:
            try:
                proc.terminate()
            except Exception:
                pass

    def _on_finished(self, summary):
        self.start_btn.config(state=tk.NORMAL)
        self.stop_btn.config(state=tk.DISABLED)
        self.pause_btn.config(state=tk.DISABLED, text="⏸  Pause")
        self.pause_event.clear()
        self._refresh_progress()
        title, message, is_error = summary
        if is_error:
            messagebox.showwarning(title, message)
        else:
            messagebox.showinfo(title, message)

    # ---------- proxies ----------
    def load_live_proxies(self, proxy_path):
        if not proxy_path or not os.path.exists(proxy_path):
            self.log("No proxy file selected. Using direct connection.")
            return []
        with open(proxy_path, "r", encoding="utf-8", errors="ignore") as handle:
            raw = [line.strip() for line in handle if line.strip()]
        valid = [p for p in raw if re.match(r"^(https?|socks5)://", p)]
        if len(valid) != len(raw):
            self.log(f"[WARNING] {len(raw) - len(valid)} proxy lines ignored (must start with http://, https:// or socks5://).")
        if not valid:
            return []
        self.log(f"Testing {len(valid)} proxies…")
        try:
            import requests
        except ImportError:
            self.log("[WARNING] requests is not installed; skipping proxy test, using proxies as-is.")
            return valid

        def alive(proxy):
            try:
                response = requests.get(
                    "https://www.tiktok.com",
                    proxies={"http": proxy, "https": proxy},
                    timeout=5,
                )
                return response.status_code < 500
            except Exception:
                return False

        live = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=10) as executor:
            for proxy, ok in zip(valid, executor.map(alive, valid)):
                if ok:
                    live.append(proxy)
        if live:
            self.log(f"Proxy check: {len(live)}/{len(valid)} alive.")
        else:
            self.log("[WARNING] All proxies failed. Falling back to direct connection.")
        return live

    # ---------- downloading ----------
    def already_have(self, folder, url):
        match = VIDEO_ID_RE.search(url)
        if not match or not os.path.isdir(folder):
            return False
        video_id = match.group(1)
        return any(video_id in name for name in os.listdir(folder))

    def download_one(self, url, base_output, proxies, cookies_path, timeout):
        """Returns (status, reason) where status is ok / skipped / failed."""
        self.wait_if_paused()
        if self.stop_event.is_set():
            return "failed", "stopped"
        creator = CREATOR_RE.search(url)
        folder = os.path.join(base_output, creator.group(1)) if creator else base_output
        os.makedirs(folder, exist_ok=True)
        if url not in self.force_redownload and self.already_have(folder, url):
            return "skipped", "already downloaded"

        last_reason = "unknown error"
        for attempt in range(1, 4):
            self.wait_if_paused()
            if self.stop_event.is_set():
                return "failed", "stopped"
            command = [
                ytdlp_path() or "yt-dlp",
                "-P", folder,
                "-o", "%(uploader)s_%(id)s.%(ext)s",
            ]
            if url in self.force_redownload:
                command.append("--force-overwrites")
            else:
                command += [
                    "--no-overwrites",
                    "--download-archive", os.path.join(folder, ".download-archive.txt"),
                ]
            command += [
                "-f", {
                    "Original": "bv*+ba/b",
                    "720p": "bv*[height<=720]+ba/b[height<=720]/b",
                    "480p": "bv*[height<=480]+ba/b[height<=480]/b",
                }.get(self.quality_var.get(), "bv*+ba/b"),
                "--merge-output-format", "mp4",
                "-N", str(max(1, int(getattr(self, "fragments", 4)))),
                "--retries", "3",
                "--fragment-retries", "3",
                "--socket-timeout", "30",
                "--geo-bypass",
                "--no-warnings",
            ]
            if shutil.which("aria2c"):
                command += ["--downloader", "aria2c",
                            "--downloader-args", "aria2c:-x 8 -s 8 -k 1M"]
            limit_rate = int(self.limit_rate_var.get() or 0)
            if limit_rate > 0:
                command += ["--limit-rate", f"{limit_rate}K"]
            if self.subtitles_var.get():
                command += ["--write-subs", "--write-auto-subs", "--sub-langs", "en.*,bn.*"]
            if self.thumbnail_var.get():
                command += ["--write-thumbnail"]
            if cookies_path and os.path.exists(cookies_path):
                command += ["--cookies", cookies_path]
            elif self.cookies_browser_var.get() != "None":
                command += ["--cookies-from-browser", self.cookies_browser_var.get()]
            if proxies:
                command += ["--proxy", random.choice(proxies)]
            command.append(url)

            try:
                proc = subprocess.Popen(
                    command,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    **NO_WINDOW,
                )
            except Exception as error:
                return "failed", f"could not start yt-dlp: {error}"
            with self.process_lock:
                self.active_processes.add(proc)
            try:
                _, stderr = proc.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                proc.kill()
                try:
                    proc.communicate(timeout=10)
                except Exception:
                    pass
                last_reason = f"timeout after {timeout}s"
                continue
            finally:
                with self.process_lock:
                    self.active_processes.discard(proc)

            if self.stop_event.is_set():
                return "failed", "stopped"
            if proc.returncode == 0:
                return "ok", ""
            last_reason = categorise_error(stderr)
            if last_reason in ("deleted/unavailable", "private/login required"):
                break  # retrying will not help
            time.sleep(random.uniform(2, 5) * attempt)
        return "failed", last_reason

    def run_downloader(self):
        input_path = self.input_var.get().strip()
        base_output = self.output_var.get().strip() or "tiktok_downloads"
        proxy_path = self.proxy_var.get().strip()
        cookies_path = self.cookies_var.get().strip()
        workers = max(1, min(8, int(self.workers_var.get())))
        timeout = max(30, int(self.timeout_var.get()))
        max_passes = max(1, int(self.passes_var.get()))

        try:
            os.makedirs(base_output, exist_ok=True)
            self.log(f"Reading URLs from: {input_path}")
            urls = extract_urls(input_path)
        except Exception as error:
            self.log(f"[ERROR] Could not read URLs: {error}")
            self.post("finished", ("Error", f"Could not read URLs:\n{error}", True))
            return

        self.total = len(urls)
        self.post("progress")
        self.log(f"Found {self.total} unique TikTok URLs.")
        if not urls:
            self.post("finished", ("No URLs", "No TikTok video URLs were found in that file.", True))
            return

        proxies = self.load_live_proxies(proxy_path)
        if cookies_path and os.path.exists(cookies_path):
            self.log("Using cookies file for authentication.")
        elif os.path.exists("cookies.txt"):
            cookies_path = "cookies.txt"
            self.log("Found cookies.txt next to the script; using it.")

        remaining = list(urls)
        for pass_num in range(1, max_passes + 1):
            if not remaining or self.stop_event.is_set():
                break
            self.log(f"\n--- PASS {pass_num}/{max_passes}: {len(remaining)} videos ---")
            failed_this_pass = {}

            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
                future_to_url = {
                    executor.submit(
                        self.download_one, url, base_output, proxies, cookies_path, timeout
                    ): url
                    for url in remaining
                }
                for future in concurrent.futures.as_completed(future_to_url):
                    url = future_to_url[future]
                    try:
                        status, reason = future.result()
                    except Exception as error:  # defensive; download_one handles its own errors
                        status, reason = "failed", str(error)[:160]
                    if status == "ok":
                        self.done_ok.add(url)
                        self.failed_final.pop(url, None)
                        self.log(f"[OK] {url}")
                    elif status == "skipped":
                        self.done_skipped.add(url)
                        self.failed_final.pop(url, None)
                        self.log(f"[SKIP] already have {url}")
                    else:
                        if reason != "stopped":
                            failed_this_pass[url] = reason
                            self.log(f"[FAILED] {url} — {reason}")
                    self.post("progress")

            remaining = list(failed_this_pass)
            # Only failures that survive every pass are final.
            self.failed_final = dict(failed_this_pass) if pass_num == max_passes else {}
            self.post("progress")
            if remaining and pass_num < max_passes and not self.stop_event.is_set():
                wait = 20 * pass_num
                self.log(f"Pass {pass_num} done. {len(remaining)} failed; waiting {wait}s before retry…")
                for _ in range(wait):
                    if self.stop_event.is_set():
                        break
                    time.sleep(1)

        # Persist history so future runs (even a month later) know what is done.
        now = datetime.now().isoformat(timespec="seconds")
        for url in self.done_ok:
            self.history[history_key(url)] = {"url": url, "status": "success", "date": now, "output": base_output}
        for url in self.done_skipped:
            self.history.setdefault(history_key(url), {"url": url, "status": "success", "date": now, "output": base_output})
        save_history(self.history)

        stopped = self.stop_event.is_set()
        if remaining and not stopped:
            self.failed_final = {url: self.failed_final.get(url, "failed") for url in remaining}
        self.post("progress")

        failed_log_path = None
        if self.failed_final:
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            failed_log_path = os.path.join(base_output, f"failed_downloads_{stamp}.txt")
            for url, reason in self.failed_final.items():
                self.history[history_key(url)] = {
                    "url": url, "status": "failed", "date": datetime.now().isoformat(timespec="seconds"),
                    "reason": reason,
                }
            save_history(self.history)
            try:
                with open(failed_log_path, "w", encoding="utf-8") as handle:
                    handle.write("# Failed TikTok video URLs (url<TAB>reason)\n")
                    for url, reason in sorted(self.failed_final.items()):
                        handle.write(f"{url}\t{reason}\n")
                self.log(f"Failed URLs saved to: {failed_log_path}")
            except Exception as error:
                self.log(f"[WARNING] Could not write failed log: {error}")

        # Separate success / failed list files in the output folder.
        try:
            success_path = os.path.join(base_output, "downloaded_success.txt")
            with open(success_path, "w", encoding="utf-8") as handle:
                handle.write("# Successfully downloaded TikTok video URLs\n")
                for url in sorted(self.done_ok | self.done_skipped):
                    handle.write(url + "\n")
            self.log(f"Success list saved: {success_path}")
            if failed_log_path:
                self.last_failed_file = failed_log_path
        except Exception as error:
            self.log(f"[WARNING] Could not write success list: {error}")

        try:
            total_bytes = 0
            for root_dir, _dirs, files in os.walk(base_output):
                for name in files:
                    if name.lower().endswith((".mp4", ".webm", ".mkv")):
                        total_bytes += os.path.getsize(os.path.join(root_dir, name))
            elapsed = time.time() - self.started_at if self.started_at else 0
            report_path = os.path.join(
                base_output, f"download_report_{datetime.now().strftime('%Y%m%d-%H%M%S')}.csv"
            )
            with open(report_path, "w", encoding="utf-8") as handle:
                handle.write("total,downloaded,skipped,failed,elapsed_seconds,output_size_mb,output_folder\n")
                handle.write(
                    f"{self.total},{len(self.done_ok)},{len(self.done_skipped)},"
                    f"{len(self.failed_final)},{elapsed:.0f},{total_bytes / 1048576:.1f},{base_output}\n"
                )
            self.log(f"Report saved: {report_path}")
        except Exception as error:
            self.log(f"[WARNING] Could not write report: {error}")

        summary_lines = [
            f"Downloaded: {len(self.done_ok)}",
            f"Skipped (already have): {len(self.done_skipped)}",
            f"Failed: {len(self.failed_final)}",
            f"Output folder: {base_output}",
        ]
        if failed_log_path:
            summary_lines.append(f"Failed log: {failed_log_path}")
        if stopped:
            self.log("\n[INFO] Stopped by user. Run again to resume — finished videos are skipped.")
            self.post("finished", ("Stopped", "\n".join(summary_lines), False))
        elif self.failed_final:
            self.post("finished", ("Completed with errors", "\n".join(summary_lines), True))
        else:
            self.log("\nALL VIDEOS DOWNLOADED SUCCESSFULLY!")
            self.post("finished", ("Success!", "\n".join(summary_lines), False))


if __name__ == "__main__":
    root = tk.Tk()
    app = TikTokDownloaderApp(root)
    root.mainloop()
