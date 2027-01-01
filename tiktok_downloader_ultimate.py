"""
TikTok Bulk Downloader — ULTIMATE Edition
Developed by Atikul Islam Rabbi (https://atikulislam.me)

Dark modern UI, Extract / Download / History tabs, profile card,
video selection list, smart speed, multi-profile queue, filters,
Bangla/English toggle, update check, completion notification.
Core extraction/download logic lives in tiktok_downloader_gui.py.
"""

import concurrent.futures
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
import urllib.request
import webbrowser
from datetime import datetime
from tkinter import filedialog, messagebox, scrolledtext, ttk

from tiktok_downloader_gui import (
    NO_WINDOW,
    categorise_error,
    extract_profile_urls,
    extract_urls,
    history_key,
    load_history,
    save_history,
    write_url_pdf,
    ytdlp_path,
)

VERSION = "5.0.2"
CREDIT = "Developed by Atikul Islam Rabbi"
CREDIT_URL = "https://atikulislam.me"
RELEASES_API = "https://api.github.com/repos/Atikulislamx/tiktok-downloader-gui-v2/releases/latest"

BG = "#0f0f12"
CARD = "#1a1a21"
CARD2 = "#22222c"
TEXT = "#f2f2f5"
MUTED = "#a7a7b3"
ACCENT = "#fe2c55"
ACCENT2 = "#25f4ee"
GREEN = "#2ecc71"
AMBER = "#f5a623"

STRINGS = {
    "en": {
        "extract": "Extract", "download": "Download", "history": "History",
        "username": "TikTok username / profile URL (comma-separated for many):",
        "extract_btn": "Extract all video links to PDF",
        "auto": "Download automatically after extracting",
        "output": "Output folder:",
        "start": "▶ Start Downloading", "pause": "⏸ Pause", "resume": "▶ Resume",
        "stop": "■ Stop", "retry": "↻ Retry failed only",
        "ready": "Ready.", "search": "Search history:",
    },
    "bn": {
        "extract": "Link বের করা", "download": "Download", "history": "ইতিহাস",
        "username": "TikTok username / profile link (অনেকগুলো হলে comma দিয়ে):",
        "extract_btn": "সব video link PDF-এ বের করো",
        "auto": "Extract শেষে নিজে নিজে download শুরু হোক",
        "output": "Output folder:",
        "start": "▶ Download শুরু করো", "pause": "⏸ Pause", "resume": "▶ Resume",
        "stop": "■ Stop", "retry": "↻ শুধু failed আবার",
        "ready": "প্রস্তুত।", "search": "ইতিহাস খুঁজো:",
    },
}


class UltimateApp:
    def __init__(self, root):
        self.root = root
        self.root.title(f"TikTok Bulk Downloader ULTIMATE v{VERSION} — {CREDIT}")
        self.root.geometry("980x860")
        self.root.minsize(860, 720)
        self.root.configure(bg=BG)

        self.lang = "bn"
        self.ui_queue = queue.Queue()
        self.stop_event = threading.Event()
        self.pause_event = threading.Event()
        self.history = load_history()
        self.urls = []            # currently loaded URL list
        self.selected = set()     # URLs ticked for download
        self.done_ok, self.done_skip, self.failed = set(), set(), {}
        self.total = 0
        self.started_at = None
        self.active_processes = set()
        self.process_lock = threading.Lock()
        self.last_failed_file = ""
        self.profile_queue = []

        self.build_ui()
        self.root.after(100, self.drain_queue)
        self.refresh_history()
        threading.Thread(target=self.check_update, daemon=True).start()

    # ---------------- UI helpers ----------------
    def t(self, key):
        return STRINGS[self.lang][key]

    def label(self, parent, text, size=10, bold=False, color=TEXT, bg=BG):
        return tk.Label(parent, text=text, bg=bg, fg=color,
                        font=("Segoe UI", size, "bold" if bold else "normal"))

    def button(self, parent, text, command, bg=ACCENT, fg="white", size=11):
        return tk.Button(parent, text=text, command=command, bg=bg, fg=fg,
                         activebackground=bg, activeforeground=fg, relief=tk.FLAT,
                         font=("Segoe UI", size, "bold"), padx=16, pady=8, cursor="hand2")

    def entry(self, parent, var):
        return tk.Entry(parent, textvariable=var, bg=CARD2, fg=TEXT,
                        insertbackground=TEXT, relief=tk.FLAT, font=("Segoe UI", 11))

    def build_ui(self):
        header = tk.Frame(self.root, bg=BG)
        header.pack(fill=tk.X, padx=20, pady=(16, 4))
        self.label(header, "TikTok Bulk Downloader", 20, True).pack(side=tk.LEFT)
        self.label(header, "  ULTIMATE", 20, True, ACCENT).pack(side=tk.LEFT)
        self.lang_btn = self.button(header, "English", self.toggle_lang, bg=CARD2, size=9)
        self.lang_btn.pack(side=tk.RIGHT)
        credit = tk.Label(header, text=CREDIT, bg=BG, fg=ACCENT2,
                          font=("Segoe UI", 10, "underline"), cursor="hand2")
        credit.pack(side=tk.RIGHT, padx=14)
        credit.bind("<Button-1>", lambda _e: webbrowser.open(CREDIT_URL))

        style = ttk.Style()
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("TNotebook", background=BG, borderwidth=0)
        style.configure("TNotebook.Tab", background=CARD, foreground=TEXT,
                        padding=(18, 8), font=("Segoe UI", 11, "bold"))
        style.map("TNotebook.Tab", background=[("selected", ACCENT)],
                  foreground=[("selected", "white")])
        style.configure("Horizontal.TProgressbar", background=ACCENT, troughcolor=CARD2)

        self.tabs = ttk.Notebook(self.root)
        self.tabs.pack(fill=tk.BOTH, expand=True, padx=20, pady=10)
        self.tab_extract = tk.Frame(self.tabs, bg=BG)
        self.tab_download = tk.Frame(self.tabs, bg=BG)
        self.tab_history = tk.Frame(self.tabs, bg=BG)
        self.tabs.add(self.tab_extract, text=self.t("extract"))
        self.tabs.add(self.tab_download, text=self.t("download"))
        self.tabs.add(self.tab_history, text=self.t("history"))
        self.build_extract_tab()
        self.build_download_tab()
        self.build_history_tab()

        footer = tk.Frame(self.root, bg=BG)
        footer.pack(fill=tk.X, padx=20, pady=(0, 12))
        self.status_label = self.label(footer, self.t("ready"), 10, False, MUTED)
        self.status_label.pack(side=tk.LEFT)
        foot_credit = tk.Label(footer, text=f"{CREDIT}  ·  atikulislam.me  ·  v{VERSION}",
                               bg=BG, fg=MUTED, font=("Segoe UI", 9), cursor="hand2")
        foot_credit.pack(side=tk.RIGHT)
        foot_credit.bind("<Button-1>", lambda _e: webbrowser.open(CREDIT_URL))

    def build_extract_tab(self):
        tab = self.tab_extract
        self.username_label = self.label(tab, self.t("username"), 11, True)
        self.username_label.pack(anchor="w", pady=(14, 6))
        self.profile_var = tk.StringVar()
        self.entry(tab, self.profile_var).pack(fill=tk.X, ipady=8)

        card = tk.Frame(tab, bg=CARD)
        card.pack(fill=tk.X, pady=14)
        self.profile_card = self.label(
            card, "Profile card will appear here after extraction starts.", 11, False, MUTED, CARD)
        self.profile_card.pack(anchor="w", padx=16, pady=14)

        row = tk.Frame(tab, bg=BG)
        row.pack(fill=tk.X)
        self.extract_btn = self.button(row, self.t("extract_btn"), self.start_extract)
        self.extract_btn.pack(side=tk.LEFT)
        self.auto_var = tk.BooleanVar(value=True)
        tk.Checkbutton(row, text=self.t("auto"), variable=self.auto_var, bg=BG, fg=TEXT,
                       selectcolor=CARD2, activebackground=BG, activeforeground=TEXT,
                       font=("Segoe UI", 10)).pack(side=tk.LEFT, padx=16)

        opts = tk.Frame(tab, bg=BG)
        opts.pack(fill=tk.X, pady=14)
        self.label(opts, "Browser cookies:").pack(side=tk.LEFT)
        self.cookies_browser_var = tk.StringVar(value="None")
        ttk.Combobox(opts, textvariable=self.cookies_browser_var, width=10, state="readonly",
                     values=["None", "chrome", "edge", "firefox"]).pack(side=tk.LEFT, padx=(6, 18))
        self.label(opts, "Quality:").pack(side=tk.LEFT)
        self.quality_var = tk.StringVar(value="Original")
        ttk.Combobox(opts, textvariable=self.quality_var, width=11, state="readonly",
                     values=["Original", "720p", "480p"]).pack(side=tk.LEFT, padx=(6, 18))
        self.label(opts, "Speed:").pack(side=tk.LEFT)
        self.speed_var = tk.StringVar(value="Smart")
        ttk.Combobox(opts, textvariable=self.speed_var, width=10, state="readonly",
                     values=["Smart", "Safe", "Balanced", "Turbo"]).pack(side=tk.LEFT, padx=6)

        self.extract_progress_label = self.label(tab, "", 11, True, ACCENT2)
        self.extract_progress_label.pack(anchor="w", pady=(6, 4))
        self.extract_bar = ttk.Progressbar(tab, orient="horizontal", mode="determinate")
        self.extract_bar.pack(fill=tk.X)

        self.label(tab, "Videos found (untick any you do not want):", 11, True).pack(
            anchor="w", pady=(16, 6))
        list_frame = tk.Frame(tab, bg=CARD)
        list_frame.pack(fill=tk.BOTH, expand=True)
        self.video_list = tk.Listbox(list_frame, bg=CARD, fg=TEXT, selectmode=tk.MULTIPLE,
                                     relief=tk.FLAT, font=("Consolas", 9),
                                     highlightthickness=0, activestyle="none")
        self.video_list.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=8, pady=8)
        scroll = ttk.Scrollbar(list_frame, command=self.video_list.yview)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.video_list.config(yscrollcommand=scroll.set)
        btns = tk.Frame(tab, bg=BG)
        btns.pack(fill=tk.X, pady=10)
        self.button(btns, "Select all", lambda: self.video_list.select_set(0, tk.END),
                    bg=CARD2, size=10).pack(side=tk.LEFT)
        self.button(btns, "Select none", lambda: self.video_list.select_clear(0, tk.END),
                    bg=CARD2, size=10).pack(side=tk.LEFT, padx=8)
        self.button(btns, "Download selected →", self.download_selected, size=10).pack(side=tk.RIGHT)

    def build_download_tab(self):
        tab = self.tab_download
        self.label(tab, "URL file (PDF / TXT / CSV):", 11, True).pack(anchor="w", pady=(14, 6))
        row = tk.Frame(tab, bg=BG)
        row.pack(fill=tk.X)
        self.input_var = tk.StringVar()
        self.entry(row, self.input_var).pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=7)
        self.button(row, "Browse…", self.browse_input, bg=CARD2, size=10).pack(side=tk.LEFT, padx=(8, 0))

        self.output_label = self.label(tab, self.t("output"), 11, True)
        self.output_label.pack(anchor="w", pady=(12, 6))
        row2 = tk.Frame(tab, bg=BG)
        row2.pack(fill=tk.X)
        self.output_var = tk.StringVar(value=os.path.join(os.getcwd(), "tiktok_downloads"))
        self.entry(row2, self.output_var).pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=7)
        self.button(row2, "Browse…", self.browse_output, bg=CARD2, size=10).pack(side=tk.LEFT, padx=(8, 0))
        self.button(row2, "Open folder", self.open_output, bg=CARD2, size=10).pack(side=tk.LEFT, padx=(8, 0))

        buttons = tk.Frame(tab, bg=BG)
        buttons.pack(pady=16)
        self.start_btn = self.button(buttons, self.t("start"), self.start_download)
        self.start_btn.pack(side=tk.LEFT, padx=5)
        self.pause_btn = self.button(buttons, self.t("pause"), self.toggle_pause, bg=AMBER)
        self.pause_btn.pack(side=tk.LEFT, padx=5)
        self.pause_btn.config(state=tk.DISABLED)
        self.stop_btn = self.button(buttons, self.t("stop"), self.stop, bg=CARD2)
        self.stop_btn.pack(side=tk.LEFT, padx=5)
        self.stop_btn.config(state=tk.DISABLED)
        self.button(buttons, self.t("retry"), self.retry_failed, bg=CARD2, size=10).pack(side=tk.LEFT, padx=5)

        self.stats_label = self.label(tab, "Downloaded: 0 | Skipped: 0 | Failed: 0 | Remaining: 0",
                                      11, True, TEXT, CARD)
        self.stats_label.pack(fill=tk.X, ipady=8)
        self.progress_label = self.label(tab, "Progress: 0 / 0 (0%)", 11, True)
        self.progress_label.pack(anchor="w", pady=(12, 4))
        self.progress_bar = ttk.Progressbar(tab, orient="horizontal", mode="determinate")
        self.progress_bar.pack(fill=tk.X)
        self.eta_label = self.label(tab, "", 10, False, MUTED)
        self.eta_label.pack(anchor="w", pady=(4, 8))

        self.label(tab, "Live log:", 11, True).pack(anchor="w")
        self.log_area = scrolledtext.ScrolledText(
            tab, height=12, bg=CARD, fg=TEXT, insertbackground=TEXT,
            font=("Consolas", 9), relief=tk.FLAT, state=tk.DISABLED)
        self.log_area.pack(fill=tk.BOTH, expand=True, pady=(6, 10))

    def build_history_tab(self):
        tab = self.tab_history
        row = tk.Frame(tab, bg=BG)
        row.pack(fill=tk.X, pady=(14, 8))
        self.search_label = self.label(row, self.t("search"), 11, True)
        self.search_label.pack(side=tk.LEFT)
        self.search_var = tk.StringVar()
        search_entry = self.entry(row, self.search_var)
        search_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=10, ipady=6)
        search_entry.bind("<KeyRelease>", lambda _e: self.refresh_history())
        self.button(row, "Refresh", self.refresh_history, bg=CARD2, size=10).pack(side=tk.LEFT)

        self.history_summary = self.label(tab, "", 11, True, ACCENT2)
        self.history_summary.pack(anchor="w", pady=6)
        frame = tk.Frame(tab, bg=CARD)
        frame.pack(fill=tk.BOTH, expand=True, pady=(0, 14))
        self.history_list = tk.Listbox(frame, bg=CARD, fg=TEXT, relief=tk.FLAT,
                                       font=("Consolas", 9), highlightthickness=0)
        self.history_list.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=8, pady=8)
        scroll = ttk.Scrollbar(frame, command=self.history_list.yview)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.history_list.config(yscrollcommand=scroll.set)

    # ---------------- language ----------------
    def toggle_lang(self):
        self.lang = "en" if self.lang == "bn" else "bn"
        self.lang_btn.config(text="বাংলা" if self.lang == "en" else "English")
        self.tabs.tab(0, text=self.t("extract"))
        self.tabs.tab(1, text=self.t("download"))
        self.tabs.tab(2, text=self.t("history"))
        self.username_label.config(text=self.t("username"))
        self.extract_btn.config(text=self.t("extract_btn"))
        self.output_label.config(text=self.t("output"))
        self.start_btn.config(text=self.t("start"))
        self.stop_btn.config(text=self.t("stop"))
        self.search_label.config(text=self.t("search"))
        self.status_label.config(text=self.t("ready"))

    # ---------------- queue / log ----------------
    def post(self, kind, payload=None):
        self.ui_queue.put((kind, payload))

    def log(self, message):
        self.post("log", message)

    def drain_queue(self):
        try:
            while True:
                kind, payload = self.ui_queue.get_nowait()
                if kind == "log":
                    self.log_area.config(state=tk.NORMAL)
                    self.log_area.insert(tk.END, payload + "\n")
                    self.log_area.see(tk.END)
                    self.log_area.config(state=tk.DISABLED)
                    self.status_label.config(text=payload[:110])
                elif kind == "extract_progress":
                    item, found, total, rnd, rounds = payload
                    if total:
                        self.extract_bar.config(mode="determinate", maximum=total,
                                                value=min(found, total))
                        pct = int(min(found, total) / total * 100)
                        self.extract_progress_label.config(
                            text=f"{item}: {found} / {total} links ({pct}%) — round {rnd}/{rounds}")
                    else:
                        self.extract_progress_label.config(
                            text=f"{item}: {found} links so far — round {rnd}/{rounds}")
                elif kind == "profile_card":
                    username, count = payload
                    self.profile_card.config(
                        text=f"@{username}  ·  {count} video links extracted  ·  {CREDIT}", fg=TEXT)
                elif kind == "extracted":
                    self.on_extracted(payload)
                elif kind == "extract_failed":
                    self.extract_btn.config(state=tk.NORMAL)
                    self.extract_bar.stop()
                    messagebox.showerror("Extraction failed", payload)
                elif kind == "progress":
                    self.refresh_progress()
                elif kind == "finished":
                    self.on_finished(payload)
                elif kind == "update":
                    if messagebox.askyesno("Update available",
                                           f"Version {payload} is available. Open the download page?"):
                        webbrowser.open(
                            "https://github.com/Atikulislamx/tiktok-downloader-gui-v2/releases/latest")
        except queue.Empty:
            pass
        self.root.after(100, self.drain_queue)

    # ---------------- extraction ----------------
    def start_extract(self):
        profile = self.profile_var.get().strip()
        if not profile:
            messagebox.showerror("Error", "Enter a TikTok username or profile URL first.")
            return
        if ytdlp_path() is None:
            messagebox.showerror("yt-dlp not found", "yt-dlp is required.")
            return
        self.extract_btn.config(state=tk.DISABLED)
        self.extract_bar.config(mode="indeterminate")
        self.extract_bar.start(12)
        self.extract_progress_label.config(text="Extracting video links…")
        self.profile_card.config(text=f"Loading profile: {profile} …", fg=TEXT)
        threading.Thread(target=self.run_extract, args=(profile,), daemon=True).start()

    def run_extract(self, profile):
        profiles = [p.strip() for p in re.split(r"[,\n;]+", profile) if p.strip()]
        output_dir = self.output_var.get().strip() or "tiktok_downloads"
        os.makedirs(output_dir, exist_ok=True)
        combined, last_pdf, errors = [], "", []
        browser = self.cookies_browser_var.get()
        for item in profiles:
            try:
                self.log(f"Extracting @{item.lstrip('@')} …")
                username, urls = extract_profile_urls(
                    item, "", log=self.log,
                    cookies_browser="" if browser == "None" else browser,
                    progress=lambda f, t, r, rs, i=item: self.post(
                        "extract_progress", (i, f, t, r, rs)),
                )
                if not urls:
                    raise RuntimeError("No public videos found.")
                previous = os.path.join(output_dir, f"tiktok_{username}_video_urls.txt")
                if os.path.exists(previous):
                    urls = list(dict.fromkeys(urls + extract_urls(previous)))
                pdf_path = os.path.join(output_dir, f"tiktok_{username}_video_urls.pdf")
                write_url_pdf(pdf_path, username, urls)
                with open(previous, "w", encoding="utf-8") as handle:
                    handle.write("\n".join(urls) + "\n")
                self.log(f"@{username}: {len(urls)} links → {pdf_path}")
                combined.extend(urls)
                last_pdf = pdf_path
                self.post("profile_card", (username, len(urls)))
            except Exception as error:
                errors.append(f"{item}: {error}")
                self.log(f"[ERROR] {item}: {error}")
        if not combined:
            self.post("extract_failed", "\n".join(errors) or "No URLs extracted.")
            return
        combined = list(dict.fromkeys(combined))
        if len(profiles) > 1:
            last_pdf = os.path.join(output_dir, "tiktok_combined_profiles_video_urls.pdf")
            write_url_pdf(last_pdf, "combined profiles", combined)
        self.post("extracted", (last_pdf, combined))

    def on_extracted(self, payload):
        pdf_path, urls = payload
        self.extract_bar.stop()
        self.extract_bar.config(mode="determinate", maximum=100, value=100)
        self.extract_btn.config(state=tk.NORMAL)
        self.extract_progress_label.config(text=f"Extraction complete: {len(urls)} video links in PDF")
        self.urls = urls
        self.video_list.delete(0, tk.END)
        for index, url in enumerate(urls, 1):
            mark = "✓ " if self.history.get(history_key(url), {}).get("status") == "success" else "  "
            self.video_list.insert(tk.END, f"{mark}{index}. {url}")
        self.video_list.select_set(0, tk.END)
        self.input_var.set(pdf_path)
        if self.auto_var.get():
            self.tabs.select(1)
            self.start_download(urls_override=urls)

    def download_selected(self):
        chosen = [self.urls[i] for i in self.video_list.curselection()] if self.urls else []
        if not chosen:
            messagebox.showinfo("Nothing selected", "Extract a profile first, then select videos.")
            return
        self.tabs.select(1)
        self.start_download(urls_override=chosen)

    # ---------------- download ----------------
    def browse_input(self):
        path = filedialog.askopenfilename(filetypes=[("URL files", "*.pdf *.txt *.csv"), ("All", "*.*")])
        if path:
            self.input_var.set(path)

    def browse_output(self):
        path = filedialog.askdirectory()
        if path:
            self.output_var.set(path)

    def open_output(self):
        folder = self.output_var.get() or "."
        os.makedirs(folder, exist_ok=True)
        if sys.platform.startswith("win"):
            os.startfile(folder)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", folder])
        else:
            subprocess.Popen(["xdg-open", folder])

    def speed_settings(self):
        return {
            "Safe": (2, 1, 300), "Balanced": (4, 4, 240),
            "Turbo": (8, 8, 150), "Smart": (6, 4, 200),
        }.get(self.speed_var.get(), (4, 4, 240))

    def start_download(self, urls_override=None):
        if urls_override:
            urls = list(dict.fromkeys(urls_override))
        else:
            path = self.input_var.get().strip()
            if not path or not os.path.exists(path):
                messagebox.showerror("Error", "Select a PDF/TXT/CSV file with TikTok URLs.")
                return
            try:
                urls = extract_urls(path)
            except Exception as error:
                messagebox.showerror("Error", f"Could not read URLs: {error}")
                return
        if not urls:
            messagebox.showinfo("No URLs", "No TikTok video URLs found.")
            return
        already = [u for u in urls
                   if self.history.get(history_key(u), {}).get("status") == "success"]
        self.force = set()
        if already:
            answer = messagebox.askyesnocancel(
                "Already downloaded",
                f"{len(already)} of {len(urls)} videos were downloaded before.\n\n"
                "Yes = download again\nNo = skip them\nCancel = do not start")
            if answer is None:
                return
            if answer:
                self.force = set(already)
            else:
                urls = [u for u in urls if u not in set(already)]
        self.stop_event.clear()
        self.pause_event.clear()
        self.done_ok, self.done_skip, self.failed = set(), set(), {}
        self.total = len(urls)
        self.started_at = time.time()
        self.start_btn.config(state=tk.DISABLED)
        self.pause_btn.config(state=tk.NORMAL, text=self.t("pause"))
        self.stop_btn.config(state=tk.NORMAL)
        self.refresh_progress()
        threading.Thread(target=self.run_download, args=(urls,), daemon=True).start()

    def toggle_pause(self):
        if self.pause_event.is_set():
            self.pause_event.clear()
            self.pause_btn.config(text=self.t("pause"))
            self.log("Resumed.")
        else:
            self.pause_event.set()
            self.pause_btn.config(text=self.t("resume"))
            self.log("Paused — queued videos wait, running ones finish.")

    def stop(self):
        self.stop_event.set()
        self.pause_event.clear()
        with self.process_lock:
            procs = list(self.active_processes)
        for proc in procs:
            try:
                proc.terminate()
            except Exception:
                pass
        self.log("Stop requested.")

    def retry_failed(self):
        candidate = self.last_failed_file
        if not candidate or not os.path.exists(candidate):
            folder = self.output_var.get().strip() or "tiktok_downloads"
            files = []
            if os.path.isdir(folder):
                files = sorted(
                    (os.path.join(folder, n) for n in os.listdir(folder)
                     if n.startswith("failed_downloads") and n.endswith(".txt")),
                    key=os.path.getmtime)
            candidate = files[-1] if files else ""
        if not candidate:
            messagebox.showinfo("No failed list", "No failed list found yet.")
            return
        self.input_var.set(candidate)
        self.start_download()

    def download_one(self, url, base_output, fragments, timeout):
        while self.pause_event.is_set() and not self.stop_event.is_set():
            time.sleep(0.3)
        if self.stop_event.is_set():
            return "failed", "stopped"
        creator = re.search(r"tiktok\.com/(@[\w.]+)", url)
        folder = os.path.join(base_output, creator.group(1)) if creator else base_output
        os.makedirs(folder, exist_ok=True)
        video_id = history_key(url)
        if url not in self.force and any(video_id in n for n in os.listdir(folder)):
            return "skipped", "already downloaded"
        quality = {
            "Original": "bv*+ba/b",
            "720p": "bv*[height<=720]+ba/b[height<=720]/b",
            "480p": "bv*[height<=480]+ba/b[height<=480]/b",
        }.get(self.quality_var.get(), "bv*+ba/b")
        last_reason = "unknown error"
        for attempt in range(1, 4):
            if self.stop_event.is_set():
                return "failed", "stopped"
            command = [ytdlp_path() or "yt-dlp", "-P", folder,
                       "-o", "%(uploader)s_%(id)s.%(ext)s"]
            if url in self.force:
                command.append("--force-overwrites")
            else:
                command += ["--no-overwrites", "--download-archive",
                            os.path.join(folder, ".download-archive.txt")]
            command += ["-f", quality, "--merge-output-format", "mp4",
                        "-N", str(fragments), "--retries", "3",
                        "--fragment-retries", "3", "--socket-timeout", "30",
                        "--geo-bypass", "--no-warnings"]
            if shutil.which("aria2c"):
                command += ["--downloader", "aria2c", "--downloader-args", "aria2c:-x 8 -s 8 -k 1M"]
            browser = self.cookies_browser_var.get()
            if browser != "None":
                command += ["--cookies-from-browser", browser]
            command.append(url)
            try:
                proc = subprocess.Popen(command, stdout=subprocess.PIPE,
                                        stderr=subprocess.PIPE, text=True, **NO_WINDOW)
            except Exception as error:
                return "failed", f"could not start yt-dlp: {error}"
            with self.process_lock:
                self.active_processes.add(proc)
            try:
                _, stderr = proc.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                proc.kill()
                last_reason = f"timeout after {timeout}s"
                continue
            finally:
                with self.process_lock:
                    self.active_processes.discard(proc)
            if self.stop_event.is_set():
                return "failed", "stopped"
            if proc.returncode == 0:
                return "ok", ""
            if "cookie" in (stderr or "").lower() and self.cookies_browser_var.get() != "None":
                self.cookies_browser_var.set("None")
                self.log("[WARNING] Browser cookies could not be read (browser is running/locked). Continuing without cookies.")
                continue
            last_reason = categorise_error(stderr)
            if last_reason in ("deleted/unavailable", "private/login required"):
                break
            time.sleep(2 * attempt)
        return "failed", last_reason

    def run_download(self, urls):
        base_output = self.output_var.get().strip() or "tiktok_downloads"
        os.makedirs(base_output, exist_ok=True)
        workers, fragments, timeout = self.speed_settings()
        self.log(f"Downloading {len(urls)} videos — {self.speed_var.get()} mode, "
                 f"{workers} parallel. {CREDIT}")
        remaining = list(urls)
        for pass_num in range(1, 4):
            if not remaining or self.stop_event.is_set():
                break
            failed_this = {}
            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
                futures = {executor.submit(self.download_one, u, base_output, fragments, timeout): u
                           for u in remaining}
                for future in concurrent.futures.as_completed(futures):
                    url = futures[future]
                    try:
                        status, reason = future.result()
                    except Exception as error:
                        status, reason = "failed", str(error)[:140]
                    if status == "ok":
                        self.done_ok.add(url)
                        self.log(f"[OK] {url}")
                    elif status == "skipped":
                        self.done_skip.add(url)
                        self.log(f"[SKIP] {url}")
                    elif reason != "stopped":
                        failed_this[url] = reason
                        self.log(f"[FAILED] {url} — {reason}")
                    # Smart speed: many rate-limit failures -> slow down next pass
                    self.post("progress")
            remaining = list(failed_this)
            self.failed = dict(failed_this)
            if remaining and pass_num < 3 and not self.stop_event.is_set():
                if self.speed_var.get() == "Smart" and any(
                        "rate" in r for r in failed_this.values()):
                    workers = max(2, workers // 2)
                    self.log(f"Smart speed: rate limit detected, slowing to {workers} parallel.")
                wait = 15 * pass_num
                self.log(f"Pass {pass_num} done, {len(remaining)} failed. Retry in {wait}s…")
                for _ in range(wait):
                    if self.stop_event.is_set():
                        break
                    time.sleep(1)

        now = datetime.now().isoformat(timespec="seconds")
        for url in self.done_ok:
            self.history[history_key(url)] = {"url": url, "status": "success",
                                              "date": now, "output": base_output}
        for url, reason in self.failed.items():
            self.history[history_key(url)] = {"url": url, "status": "failed",
                                              "date": now, "reason": reason}
        save_history(self.history)

        try:
            with open(os.path.join(base_output, "downloaded_success.txt"), "w",
                      encoding="utf-8") as handle:
                handle.write("# Successfully downloaded TikTok video URLs\n")
                for url in sorted(self.done_ok | self.done_skip):
                    handle.write(url + "\n")
            if self.failed:
                stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
                self.last_failed_file = os.path.join(base_output, f"failed_downloads_{stamp}.txt")
                with open(self.last_failed_file, "w", encoding="utf-8") as handle:
                    handle.write("# Failed TikTok video URLs (url<TAB>reason)\n")
                    for url, reason in sorted(self.failed.items()):
                        handle.write(f"{url}\t{reason}\n")
            elapsed = time.time() - self.started_at if self.started_at else 0
            report = os.path.join(base_output,
                                  f"download_report_{datetime.now().strftime('%Y%m%d-%H%M%S')}.csv")
            with open(report, "w", encoding="utf-8") as handle:
                handle.write("total,downloaded,skipped,failed,elapsed_seconds,output_folder\n")
                handle.write(f"{self.total},{len(self.done_ok)},{len(self.done_skip)},"
                             f"{len(self.failed)},{elapsed:.0f},{base_output}\n")
        except Exception as error:
            self.log(f"[WARNING] Could not write lists/report: {error}")
        self.post("progress")
        self.post("finished", None)

    def refresh_progress(self):
        finished = len(self.done_ok) + len(self.done_skip) + len(self.failed)
        pct = int(finished / self.total * 100) if self.total else 0
        self.progress_bar.config(mode="determinate", maximum=100, value=pct)
        self.progress_label.config(text=f"Progress: {finished} / {self.total} videos ({pct}%)")
        self.stats_label.config(
            text=f"  Downloaded: {len(self.done_ok)} | Skipped: {len(self.done_skip)} | "
                 f"Failed: {len(self.failed)} | Remaining: {max(0, self.total - finished)}")
        if self.started_at and finished:
            elapsed = time.time() - self.started_at
            rate = finished / elapsed if elapsed else 0
            eta = (self.total - finished) / rate if rate else 0
            self.eta_label.config(
                text=f"Elapsed {int(elapsed // 60)}m {int(elapsed % 60)}s · "
                     f"{rate * 60:.1f} videos/min · ETA {int(eta // 60)}m {int(eta % 60)}s")

    def on_finished(self, _payload):
        self.start_btn.config(state=tk.NORMAL)
        self.pause_btn.config(state=tk.DISABLED)
        self.stop_btn.config(state=tk.DISABLED)
        self.refresh_history()
        try:
            self.root.bell()
        except Exception:
            pass
        messagebox.showinfo(
            "Finished",
            f"Downloaded: {len(self.done_ok)}\nSkipped: {len(self.done_skip)}\n"
            f"Failed: {len(self.failed)}\n\n{CREDIT}")

    # ---------------- history ----------------
    def refresh_history(self):
        query = self.search_var.get().strip().lower() if hasattr(self, "search_var") else ""
        entries = sorted(self.history.values(), key=lambda e: e.get("date", ""), reverse=True)
        ok = sum(1 for e in entries if e.get("status") == "success")
        self.history_summary.config(
            text=f"Total remembered: {len(entries)}  ·  Downloaded: {ok}  ·  Failed: {len(entries) - ok}")
        self.history_list.delete(0, tk.END)
        for entry in entries:
            line = f"{entry.get('date', '')[:10]}  {entry.get('status', ''):8s}  {entry.get('url', '')}"
            if query and query not in line.lower():
                continue
            self.history_list.insert(tk.END, line)

    # ---------------- update check ----------------
    def check_update(self):
        try:
            request = urllib.request.Request(RELEASES_API, headers={"User-Agent": "TikTokDownloaderGUI"})
            with urllib.request.urlopen(request, timeout=10) as response:
                data = json.load(response)
            latest = (data.get("tag_name") or "").lstrip("v")
            if latest and latest != VERSION and latest > VERSION:
                self.post("update", latest)
        except Exception:
            pass


def main():
    root = tk.Tk()
    UltimateApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
