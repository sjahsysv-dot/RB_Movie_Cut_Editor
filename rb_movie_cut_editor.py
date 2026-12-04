#!/usr/bin/env python3
"""
RB Movie Cut Editor — a clean desktop editor for your OWN / original videos.

Layout inspired by a navy + gold panel UI: choose a video, preview a frame,
set a manual crop, adjust colours, optionally insert a personal clip, render.

This is NOT a copyright-bypass tool. It contains no voice/music removal,
no mirroring/flipping tricks, no freeze loops, no trial or license system.

Stdlib only (Tkinter). ffmpeg + ffprobe do the media work; they are looked
up in PyInstaller's bundle first, then beside the exe/script, then PATH.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading

APP_NAME = "RB Movie Cut Editor"

# ---------------------------------------------------------------- binaries

def find_binary(name):
    """Locate ffmpeg/ffprobe: PyInstaller bundle, beside exe/script, PATH."""
    exe = name + (".exe" if os.name == "nt" else "")
    candidates = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(os.path.join(meipass, exe))
        candidates.append(os.path.join(meipass, name))
    if getattr(sys, "frozen", False):
        base = os.path.dirname(os.path.abspath(sys.executable))
    else:
        base = os.path.dirname(os.path.abspath(__file__))
    candidates.append(os.path.join(base, exe))
    candidates.append(os.path.join(base, name))
    for path in candidates:
        if os.path.isfile(path):
            return path
    return shutil.which(name) or shutil.which(exe)


def _no_window_kwargs():
    if os.name == "nt":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    return {}


# ---------------------------------------------------------------- probing

def probe_media(ffprobe, path):
    """Return dict: duration, width, height, has_audio, has_video, format."""
    cmd = [ffprobe, "-v", "error", "-show_format", "-show_streams",
           "-of", "json", path]
    out = subprocess.run(cmd, capture_output=True, text=True,
                         **_no_window_kwargs())
    if out.returncode != 0:
        raise RuntimeError("ffprobe failed: " + (out.stderr or "")[-500:])
    data = json.loads(out.stdout or "{}")
    info = {"duration": 0.0, "width": 0, "height": 0,
            "has_audio": False, "has_video": False, "format": ""}
    fmt = data.get("format") or {}
    try:
        info["duration"] = float(fmt.get("duration") or 0)
    except (TypeError, ValueError):
        pass
    info["format"] = (fmt.get("format_name") or "").split(",")[0].upper()
    for stream in data.get("streams") or []:
        if stream.get("codec_type") == "video" and not info["has_video"]:
            info["has_video"] = True
            info["width"] = int(stream.get("width") or 0)
            info["height"] = int(stream.get("height") or 0)
            if not info["duration"] and stream.get("duration"):
                try:
                    info["duration"] = float(stream["duration"])
                except (TypeError, ValueError):
                    pass
        elif stream.get("codec_type") == "audio":
            info["has_audio"] = True
    return info


def fmt_time(seconds):
    seconds = max(0, int(round(seconds or 0)))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


# ---------------------------------------------------------------- colours
# UI slider values -> ffmpeg filters:
#   Brightness -50..50   -> eq brightness = v/100          (-0.5 .. 0.5)
#   Contrast   -50..50   -> eq contrast   = 1 + v/100      ( 0.5 .. 1.5)
#   Saturation   0..200  -> eq saturation = v/100          ( 0   .. 2.0, 100 = neutral)
#   Gamma      -50..50   -> eq gamma      = 1 + v/100      ( 0.5 .. 1.5)
#   Hue       -180..180  -> hue h=v degrees
#   Temperature -50..50  -> colortemperature 6500 - v*40 K (positive = warmer)
#   Tint       -50..50   -> colorbalance gm = v/200        (green <-> magenta)
COLOUR_DEFAULTS = {"brightness": 0, "contrast": 0, "saturation": 100,
                   "gamma": 0, "hue": 0, "temperature": 0, "tint": 0}


def colour_filters(colour):
    c = dict(COLOUR_DEFAULTS)
    c.update(colour or {})
    filters = []
    if (c["brightness"] or c["contrast"] or c["gamma"]
            or c["saturation"] != 100):
        filters.append(
            "eq=brightness={:.3f}:contrast={:.3f}:saturation={:.3f}"
            ":gamma={:.3f}".format(c["brightness"] / 100.0,
                                   1 + c["contrast"] / 100.0,
                                   c["saturation"] / 100.0,
                                   1 + c["gamma"] / 100.0))
    if c["hue"]:
        filters.append(f"hue=h={c['hue']}")
    if c["temperature"]:
        kelvin = int(max(1000, min(12000, 6500 - c["temperature"] * 40)))
        filters.append(f"colortemperature=temperature={kelvin}")
    if c["tint"]:
        filters.append("colorbalance=gm={:.3f}".format(c["tint"] / 200.0))
    return filters


# ---------------------------------------------------------------- render

def _even(n):
    n = int(n)
    return max(2, n - (n % 2))


def _video_chain(target_w, target_h, fit_mode, colour, crop_frac=None):
    """Crop (optional, fractions) -> fit/fill to target -> colour -> norm."""
    parts = []
    if crop_frac:
        fx, fy, fw, fh = crop_frac
        parts.append(
            "crop=trunc(iw*{:.6f}/2)*2:trunc(ih*{:.6f}/2)*2"
            ":trunc(iw*{:.6f}/2)*2:trunc(ih*{:.6f}/2)*2".format(fw, fh, fx, fy))
    if fit_mode == "fill":
        parts.append(f"scale={target_w}:{target_h}"
                     ":force_original_aspect_ratio=increase")
        parts.append(f"crop={target_w}:{target_h}")
    else:  # fit — no stretch, black bars fill the rest
        parts.append(f"scale={target_w}:{target_h}"
                     ":force_original_aspect_ratio=decrease")
        parts.append(f"pad={target_w}:{target_h}:(ow-iw)/2:(oh-ih)/2:black")
    parts.extend(colour_filters(colour))
    parts += ["fps=30", "setsar=1", "format=yuv420p"]
    return ",".join(parts)


def render_video(ffmpeg, ffprobe, input_path, output_path,
                 target_w=None, target_h=None,
                 crop_mode="manual", crop_frac=(0.0, 0.0, 1.0, 1.0),
                 fit_mode="fit", colour=None,
                 trim_start=None, trim_end=None, keep_audio=True,
                 insert_clip=None, insert_at=0.0,
                 progress_cb=None, cancel_event=None, proc_holder=None):
    """
    Render input_path to output_path (MP4, libx264 + AAC).

    target None = keep original size (even dimensions). insert_clip is
    spliced in (with its own sound) at insert_at seconds of the trimmed
    main timeline; size/fps/audio are normalised, silent audio is added
    where a source has none. Raises RuntimeError on failure/cancel.
    Returns the output path.
    """
    main = probe_media(ffprobe, input_path)
    if not main["has_video"]:
        raise RuntimeError("Selected file has no video stream.")
    if not target_w or not target_h:
        target_w, target_h = _even(main["width"]), _even(main["height"])
    else:
        target_w, target_h = _even(target_w), _even(target_h)

    start = max(0.0, float(trim_start or 0))
    end = float(trim_end) if trim_end else main["duration"]
    if main["duration"]:
        end = min(end, main["duration"])
    if end <= start:
        raise RuntimeError("Trim end must be after trim start.")
    main_dur = end - start

    clip = None
    clip_dur = 0.0
    if insert_clip:
        clip = probe_media(ffprobe, insert_clip)
        if not clip["has_video"]:
            raise RuntimeError("Inserted clip has no video stream.")
        clip_dur = clip["duration"]

    # Segments: (input_index, seg_start, seg_end, is_clip)
    segments = []
    if clip:
        at = max(0.0, min(float(insert_at or 0), main_dur))
        if at > 0.01:
            segments.append((0, start, start + at, False))
        segments.append((1, 0.0, clip_dur, True))
        if main_dur - at > 0.01:
            segments.append((0, start + at, end, False))
    else:
        segments.append((0, start, end, False))

    manual = crop_mode == "manual" and crop_frac and crop_frac[2] < 0.999 \
        or (crop_mode == "manual" and crop_frac and crop_frac[3] < 0.999)
    graph = []
    concat_inputs = []
    for i, (idx, s, e, is_clip) in enumerate(segments):
        dur = max(0.01, e - s)
        frac = crop_frac if (manual and not is_clip) else None
        chain = _video_chain(target_w, target_h, fit_mode, colour, frac)
        graph.append(f"[{idx}:v]trim=start={s:.3f}:end={e:.3f},"
                     f"setpts=PTS-STARTPTS,{chain}[v{i}]")
        concat_inputs.append(f"[v{i}]")
        if keep_audio:
            src = clip if is_clip else main
            if src["has_audio"]:
                graph.append(
                    f"[{idx}:a]atrim=start={s:.3f}:end={e:.3f},"
                    "asetpts=PTS-STARTPTS,aresample=48000,"
                    "aformat=sample_fmts=fltp:sample_rates=48000"
                    f":channel_layouts=stereo[a{i}]")
            else:
                graph.append(
                    "anullsrc=channel_layout=stereo:sample_rate=48000,"
                    f"atrim=0:{dur:.3f},asetpts=PTS-STARTPTS[a{i}]")
            concat_inputs.append(f"[a{i}]")
    n = len(segments)
    if keep_audio:
        graph.append("".join(concat_inputs)
                     + f"concat=n={n}:v=1:a=1[vout][aout]")
    else:
        graph.append("".join(concat_inputs)
                     + f"concat=n={n}:v=1:a=0[vout]")

    cmd = [ffmpeg, "-hide_banner", "-y", "-i", input_path]
    if clip:
        cmd += ["-i", insert_clip]
    cmd += ["-filter_complex", ";".join(graph), "-map", "[vout]"]
    if keep_audio:
        cmd += ["-map", "[aout]", "-c:a", "aac", "-b:a", "160k"]
    cmd += ["-c:v", "libx264", "-preset", "medium", "-crf", "20",
            "-movflags", "+faststart",
            "-progress", "pipe:1", "-nostats", output_path]

    total = main_dur + clip_dur
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True,
                            **_no_window_kwargs())
    if proc_holder is not None:
        proc_holder["proc"] = proc
    tail = []
    try:
        for line in proc.stdout:
            line = line.strip()
            if line:
                tail.append(line)
                tail = tail[-30:]
            if cancel_event is not None and cancel_event.is_set():
                proc.kill()
                break
            if progress_cb and line.startswith("out_time_ms="):
                try:
                    done = int(line.split("=", 1)[1]) / 1_000_000.0
                except ValueError:
                    continue
                if total > 0:
                    progress_cb(max(0.0, min(1.0, done / total)))
        proc.wait()
    finally:
        if proc_holder is not None:
            proc_holder.pop("proc", None)
    if cancel_event is not None and cancel_event.is_set():
        try:
            os.remove(output_path)
        except OSError:
            pass
        raise RuntimeError("Render cancelled.")
    if proc.returncode != 0:
        raise RuntimeError("ffmpeg failed:\n" + "\n".join(tail[-12:]))
    if progress_cb:
        progress_cb(1.0)
    return output_path


def unique_output_path(folder, input_path):
    base = os.path.splitext(os.path.basename(input_path))[0]
    candidate = os.path.join(folder, f"{base}_edited.mp4")
    counter = 2
    while os.path.exists(candidate):
        candidate = os.path.join(folder, f"{base}_edited_{counter}.mp4")
        counter += 1
    return candidate


# ---------------------------------------------------------------- GUI
NAVY = "#0a1628"
PANEL = "#10233f"
PANEL_EDGE = "#1d3a63"
GOLD = "#f2c14e"
GOLD_DARK = "#8a6414"
TEXT = "#f4f6fb"
MUTED = "#9fb2cc"
BTN = "#1b3358"

MODES = [("Video Maker", (1920, 1080)), ("SHORTS", (1080, 1920)),
         ("MOVIE CUT", None)]  # None = keep original size


def run_gui():
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    ffmpeg = find_binary("ffmpeg")
    ffprobe = find_binary("ffprobe")

    root = tk.Tk()
    root.title(APP_NAME)
    root.geometry("1420x880")
    root.minsize(1180, 760)
    root.configure(bg=NAVY)

    state = {
        "mode": "MOVIE CUT", "video": None, "info": None,
        "clip": None, "insert_on": False,
        "crop_mode": "manual", "fit_mode": "fit", "keep_audio": True,
        "crop_frac": [0.05, 0.05, 0.90, 0.90],
        "img_rect": None, "photo": None, "preview_job": None,
        "rendering": False, "cancel": threading.Event(), "proc_holder": {},
    }
    colour_vars = {k: tk.IntVar(value=v) for k, v in COLOUR_DEFAULTS.items()}
    output_var = tk.StringVar(value=os.path.join(os.path.expanduser("~"),
                                                 "Videos")
                              if os.path.isdir(os.path.join(
                                  os.path.expanduser("~"), "Videos"))
                              else os.path.expanduser("~"))
    insert_at_var = tk.StringVar(value="0")
    trim_start_var = tk.StringVar(value="")
    trim_end_var = tk.StringVar(value="")

    def label(parent, text, size=10, color=TEXT, bold=False, **kw):
        return tk.Label(parent, text=text, bg=kw.pop("bg", PANEL), fg=color,
                        font=("Segoe UI", size, "bold" if bold else "normal"),
                        **kw)

    def button(parent, text, command, gold=False, **kw):
        return tk.Button(parent, text=text, command=command,
                         bg=GOLD if gold else BTN,
                         fg="#1a1200" if gold else TEXT,
                         activebackground=GOLD if gold else PANEL_EDGE,
                         activeforeground="#1a1200" if gold else TEXT,
                         font=("Segoe UI", kw.pop("size", 10), "bold"),
                         relief="flat", cursor="hand2",
                         padx=12, pady=6, **kw)

    def panel(parent, title):
        frame = tk.Frame(parent, bg=PANEL, highlightbackground=PANEL_EDGE,
                         highlightthickness=1, padx=12, pady=10)
        label(frame, title, 11, GOLD, bold=True).pack(anchor="w")
        tk.Frame(frame, bg=GOLD, height=2, width=44).pack(anchor="w",
                                                          pady=(2, 8))
        return frame

    def entry(parent, var, width=10):
        return tk.Entry(parent, textvariable=var, width=width, bg=NAVY,
                        fg=TEXT, insertbackground=TEXT, relief="flat",
                        font=("Segoe UI", 10))

    # ---- top tabs
    top = tk.Frame(root, bg=NAVY, padx=14, pady=10)
    top.pack(fill="x")
    tab_buttons = {}

    def refresh_tabs():
        for name, btn in tab_buttons.items():
            sel = name == state["mode"]
            btn.configure(bg=GOLD if sel else BTN,
                          fg="#1a1200" if sel else TEXT)
        update_keep_label()

    def set_mode(name):
        state["mode"] = name
        refresh_tabs()

    for name, _size in MODES:
        b = button(top, name, lambda n=name: set_mode(n), size=11)
        b.pack(side="left", padx=(0, 8))
        tab_buttons[name] = b
    label(top, "nijer / original video edit korar jonno", 10, GOLD,
          bold=True, bg=NAVY).pack(side="left", padx=14)

    # ---- main grid: left | center | right
    body = tk.Frame(root, bg=NAVY, padx=14)
    body.pack(fill="both", expand=True)
    body.columnconfigure(1, weight=1)
    body.rowconfigure(0, weight=1)

    # left VIDEO panel
    left = panel(body, "VIDEO")
    left.grid(row=0, column=0, sticky="ns", padx=(0, 10))
    left.configure(width=300)
    row = tk.Frame(left, bg=PANEL)
    row.pack(fill="x")
    button(row, "Choose Video", lambda: choose_video(), gold=True,
           size=11).pack(side="left", fill="x", expand=True)
    button(row, "Clear", lambda: clear_video()).pack(side="left", padx=(8, 0))
    label(left, "Output Folder", 9, MUTED).pack(anchor="w", pady=(12, 2))
    row = tk.Frame(left, bg=PANEL)
    row.pack(fill="x")
    entry(row, output_var, width=24).pack(side="left", fill="x", expand=True)
    button(row, "Browse", lambda: browse_output()).pack(side="left",
                                                        padx=(8, 0))
    file_label = label(left, "No video chosen", 10, TEXT, bold=True,
                       wraplength=270, justify="left")
    file_label.pack(anchor="w", pady=(14, 0))
    meta_label = label(left, "", 9, MUTED)
    meta_label.pack(anchor="w")
    status_label = label(left, "● Waiting", 10, MUTED, bold=True)
    status_label.pack(anchor="w", pady=(6, 0))
    label(left, "Drag & drop na — Choose Video diye select koro",
          9, MUTED).pack(anchor="w", pady=(4, 0))

    tk.Frame(left, bg=PANEL_EDGE, height=1).pack(fill="x", pady=14)
    label(left, "PERSONAL VIDEO", 9, MUTED, bold=True).pack(anchor="w")
    insert_btn = button(left, "Insert personal video: OFF",
                        lambda: toggle_insert())
    insert_btn.pack(fill="x", pady=(6, 2))
    label(left, "tomar clip, tar sound shoho splice hobe",
          9, MUTED).pack(anchor="w")
    row = tk.Frame(left, bg=PANEL)
    row.pack(fill="x", pady=(8, 0))
    button(row, "Choose Clip", lambda: choose_clip()).pack(
        side="left", fill="x", expand=True)
    button(row, "Clear", lambda: clear_clip()).pack(side="left", padx=(8, 0))
    clip_label = label(left, "No clip chosen", 9, MUTED, wraplength=270,
                       justify="left")
    clip_label.pack(anchor="w", pady=(6, 0))
    row = tk.Frame(left, bg=PANEL)
    row.pack(fill="x", pady=(8, 0))
    label(row, "Insert at (seconds):", 10, GOLD, bold=True).pack(side="left")
    entry(row, insert_at_var, width=8).pack(side="left", padx=6)

    # center PREVIEW panel
    center = panel(body, "PREVIEW")
    center.grid(row=0, column=1, sticky="nsew", padx=(0, 10))
    keep_label = label(center, "Keep — × — px", 9, GOLD, bold=True)
    keep_label.pack(anchor="e")
    canvas = tk.Canvas(center, bg="#050b16", highlightthickness=0,
                       width=640, height=380)
    canvas.pack(fill="both", expand=True, pady=6)
    canvas.create_text(320, 190, text="Choose Video diye video select koro",
                       fill=MUTED, font=("Segoe UI", 12), tags="hint")
    timeline = tk.Scale(center, from_=0, to=100, orient="horizontal",
                        showvalue=False, bg=PANEL, fg=TEXT,
                        troughcolor=NAVY, highlightthickness=0,
                        command=lambda _v: schedule_preview())
    timeline.pack(fill="x")
    time_label = label(center, "00:00 / 00:00    Preview = real video frame",
                       9, MUTED)
    time_label.pack(anchor="w")
    label(center, "MANUAL crop ON thakle gold frame ta drag kore move koro, "
                  "corner drag kore resize koro. Ja dekhcho tai render hobe.",
          9, MUTED, wraplength=620, justify="left").pack(anchor="w",
                                                         pady=(4, 0))

    # right column: SETTINGS + COLOUR GRADING
    right = tk.Frame(body, bg=NAVY)
    right.grid(row=0, column=2, sticky="ns")
    right.configure(width=340)
    settings = panel(right, "SETTINGS")
    settings.pack(fill="x")
    label(settings, "Crop Mode", 9, MUTED).pack(anchor="w")
    crop_btns = {}
    row = tk.Frame(settings, bg=PANEL)
    row.pack(fill="x", pady=(2, 4))

    def set_crop_mode(mode):
        state["crop_mode"] = mode
        for name, btn in crop_btns.items():
            sel = name == mode
            btn.configure(bg=GOLD if sel else BTN,
                          fg="#1a1200" if sel else TEXT)
        draw_crop()

    for name, text in (("auto", "AUTO"), ("manual", "MANUAL")):
        b = button(row, text, lambda n=name: set_crop_mode(n))
        b.pack(side="left", fill="x", expand=True,
               padx=(0, 6) if name == "auto" else 0)
        crop_btns[name] = b
    label(settings, "Gold frame drag kore crop set koro (MANUAL).",
          9, MUTED).pack(anchor="w")
    label(settings, "Crop Fit", 9, MUTED).pack(anchor="w", pady=(10, 0))
    fit_btns = {}
    row = tk.Frame(settings, bg=PANEL)
    row.pack(fill="x", pady=(2, 4))

    def set_fit_mode(mode):
        state["fit_mode"] = mode
        for name, btn in fit_btns.items():
            sel = name == mode
            btn.configure(bg=GOLD if sel else BTN,
                          fg="#1a1200" if sel else TEXT)

    for name, text in (("fill", "Fill"), ("fit", "Fit — no stretch")):
        b = button(row, text, lambda n=name: set_fit_mode(n))
        b.pack(side="left", fill="x", expand=True,
               padx=(0, 6) if name == "fill" else 0)
        fit_btns[name] = b
    label(settings, "Fit = shape thik thakbe, black bar ashbe. "
                    "Fill = frame vore jabe, side crop hobe.",
          9, MUTED, wraplength=310, justify="left").pack(anchor="w")
    label(settings, "Audio", 9, MUTED).pack(anchor="w", pady=(10, 0))
    audio_btns = {}
    row = tk.Frame(settings, bg=PANEL)
    row.pack(fill="x", pady=(2, 4))

    def set_audio(keep):
        state["keep_audio"] = keep
        for val, btn in audio_btns.items():
            sel = val == keep
            btn.configure(bg=GOLD if sel else BTN,
                          fg="#1a1200" if sel else TEXT)

    for val, text in ((True, "Keep original"), (False, "Mute")):
        b = button(row, text, lambda v=val: set_audio(v))
        b.pack(side="left", fill="x", expand=True,
               padx=(0, 6) if val else 0)
        audio_btns[val] = b
    row = tk.Frame(settings, bg=PANEL)
    row.pack(fill="x", pady=(10, 0))
    label(row, "Trim start (s):", 9, MUTED).pack(side="left")
    entry(row, trim_start_var, width=7).pack(side="left", padx=4)
    label(row, "end (s):", 9, MUTED).pack(side="left")
    entry(row, trim_end_var, width=7).pack(side="left", padx=4)
    label(settings, "Blank rakhle full video.", 9, MUTED).pack(anchor="w")

    colour_panel = panel(right, "COLOUR GRADING")
    colour_panel.pack(fill="x", pady=(10, 0))
    slider_specs = [("Brightness", "brightness", -50, 50),
                    ("Contrast", "contrast", -50, 50),
                    ("Saturation", "saturation", 0, 200),
                    ("Gamma", "gamma", -50, 50),
                    ("Hue", "hue", -180, 180),
                    ("Temperature", "temperature", -50, 50),
                    ("Tint", "tint", -50, 50)]
    colour_value_labels = {}
    for text, key, lo, hi in slider_specs:
        row = tk.Frame(colour_panel, bg=PANEL)
        row.pack(fill="x")
        label(row, text, 9).pack(side="left")
        val = label(row, str(colour_vars[key].get()), 9, GOLD, bold=True)
        val.pack(side="right")
        colour_value_labels[key] = val
        scale = tk.Scale(colour_panel, from_=lo, to=hi,
                         orient="horizontal", showvalue=False, bg=PANEL,
                         troughcolor=NAVY, highlightthickness=0,
                         variable=colour_vars[key],
                         command=lambda v, lbl=val: lbl.configure(
                             text=str(int(float(v)))))
        scale.pack(fill="x")

    def reset_colours():
        for key, value in COLOUR_DEFAULTS.items():
            colour_vars[key].set(value)
            colour_value_labels[key].configure(text=str(value))
        set_status("Colours reset.")

    button(colour_panel, "Reset colours", reset_colours).pack(
        fill="x", pady=(8, 0))

    # ---- bottom render area
    bottom = tk.Frame(root, bg=NAVY, padx=14, pady=12)
    bottom.pack(fill="x")
    render_btn = button(bottom, "RENDER", lambda: on_render_click(),
                        gold=True, size=16)
    render_btn.configure(pady=12)
    render_btn.pack(fill="x")
    progress = ttk.Progressbar(bottom, maximum=100, mode="determinate")
    progress.pack(fill="x", pady=(10, 4))
    bottom_status = label(bottom, "Ready.", 9, MUTED, bg=NAVY)
    bottom_status.pack(anchor="w")

    def set_status(text):
        bottom_status.configure(text=text)

    # ---- helpers
    def target_size():
        size = dict(MODES)[state["mode"]]
        if size:
            return size
        info = state["info"]
        if info and info["width"]:
            return _even(info["width"]), _even(info["height"])
        return None

    def update_keep_label():
        size = target_size()
        keep_label.configure(
            text=f"Keep {size[0]} × {size[1]} px" if size
            else "Keep original size px")

    def browse_output():
        folder = filedialog.askdirectory(initialdir=output_var.get())
        if folder:
            output_var.set(folder)

    def choose_video():
        path = filedialog.askopenfilename(
            title="Choose Video",
            filetypes=[("Video", "*.mp4 *.mkv *.mov *.avi *.webm *.m4v"),
                       ("All files", "*.*")])
        if not path:
            return
        if not ffprobe:
            messagebox.showerror(APP_NAME, "ffprobe pawa jayni.")
            return
        try:
            info = probe_media(ffprobe, path)
        except Exception as exc:  # noqa: BLE001 - show to user
            messagebox.showerror(APP_NAME, str(exc))
            return
        state["video"], state["info"] = path, info
        file_label.configure(text=os.path.basename(path))
        meta_label.configure(
            text=f"{fmt_time(info['duration'])}  •  "
                 f"{info['width']} × {info['height']}  •  {info['format']}")
        status_label.configure(text="● Ready", fg="#3ddc84")
        timeline.configure(to=max(1, int(info["duration"])))
        timeline.set(0)
        update_keep_label()
        schedule_preview(immediate=True)

    def clear_video():
        state["video"] = state["info"] = None
        file_label.configure(text="No video chosen")
        meta_label.configure(text="")
        status_label.configure(text="● Waiting", fg=MUTED)
        canvas.delete("frame", "crop")
        canvas.create_text(320, 190,
                           text="Choose Video diye video select koro",
                           fill=MUTED, font=("Segoe UI", 12), tags="hint")
        time_label.configure(text="00:00 / 00:00")
        update_keep_label()

    def toggle_insert():
        state["insert_on"] = not state["insert_on"]
        on = state["insert_on"]
        insert_btn.configure(text=f"Insert personal video: "
                                  f"{'ON' if on else 'OFF'}",
                             bg=GOLD if on else BTN,
                             fg="#1a1200" if on else TEXT)

    def choose_clip():
        path = filedialog.askopenfilename(
            title="Choose Clip",
            filetypes=[("Video", "*.mp4 *.mkv *.mov *.avi *.webm *.m4v"),
                       ("All files", "*.*")])
        if path:
            state["clip"] = path
            clip_label.configure(text=os.path.basename(path))
            if not state["insert_on"]:
                toggle_insert()

    def clear_clip():
        state["clip"] = None
        clip_label.configure(text="No clip chosen")

    # ---- preview frame + crop rectangle
    def schedule_preview(immediate=False):
        if state["preview_job"]:
            root.after_cancel(state["preview_job"])
        state["preview_job"] = root.after(
            0 if immediate else 300, extract_preview)

    def extract_preview():
        state["preview_job"] = None
        if not state["video"] or not ffmpeg:
            return
        info = state["info"]
        at = min(float(timeline.get()), max(0.0, info["duration"] - 0.1))
        time_label.configure(
            text=f"{fmt_time(at)} / {fmt_time(info['duration'])}"
                 "    Preview = real video frame")
        cw = max(320, canvas.winfo_width())
        ch = max(240, canvas.winfo_height())
        scale = min((cw - 20) / max(1, info["width"]),
                    (ch - 20) / max(1, info["height"]))
        dw, dh = _even(info["width"] * scale), _even(info["height"] * scale)
        tmp = os.path.join(tempfile.gettempdir(), "rb_movie_cut_preview.png")
        cmd = [ffmpeg, "-hide_banner", "-y", "-ss", f"{at:.2f}",
               "-i", state["video"], "-frames:v", "1",
               "-vf", f"scale={dw}:{dh}", tmp]
        result = subprocess.run(cmd, capture_output=True,
                                **_no_window_kwargs())
        if result.returncode != 0 or not os.path.isfile(tmp):
            set_status("Preview frame ber kora gelo na.")
            return
        photo = tk.PhotoImage(file=tmp)
        state["photo"] = photo
        canvas.delete("hint", "frame")
        x0, y0 = (cw - dw) // 2, (ch - dh) // 2
        canvas.create_image(x0, y0, image=photo, anchor="nw", tags="frame")
        state["img_rect"] = (x0, y0, dw, dh)
        draw_crop()

    def draw_crop():
        canvas.delete("crop")
        rect = state["img_rect"]
        if not rect or not state["video"]:
            return
        x0, y0, dw, dh = rect
        fx, fy, fw, fh = state["crop_frac"]
        cx0, cy0 = x0 + fx * dw, y0 + fy * dh
        cx1, cy1 = cx0 + fw * dw, cy0 + fh * dh
        color = GOLD if state["crop_mode"] == "manual" else MUTED
        canvas.create_rectangle(cx0, cy0, cx1, cy1, outline=color, width=3,
                                tags="crop")
        for hx, hy in ((cx0, cy0), (cx1, cy0), (cx0, cy1), (cx1, cy1)):
            canvas.create_rectangle(hx - 6, hy - 6, hx + 6, hy + 6,
                                    fill=color, outline=color, tags="crop")

    drag = {"mode": None, "x": 0, "y": 0, "frac": None}

    def crop_px():
        x0, y0, dw, dh = state["img_rect"]
        fx, fy, fw, fh = state["crop_frac"]
        return (x0 + fx * dw, y0 + fy * dh,
                x0 + (fx + fw) * dw, y0 + (fy + fh) * dh)

    def on_press(event):
        if state["crop_mode"] != "manual" or not state["img_rect"]:
            return
        cx0, cy0, cx1, cy1 = crop_px()
        corners = {(cx0, cy0): "nw", (cx1, cy0): "ne",
                   (cx0, cy1): "sw", (cx1, cy1): "se"}
        drag["mode"] = None
        for (hx, hy), name in corners.items():
            if abs(event.x - hx) <= 12 and abs(event.y - hy) <= 12:
                drag["mode"] = name
                break
        if not drag["mode"] and cx0 <= event.x <= cx1 \
                and cy0 <= event.y <= cy1:
            drag["mode"] = "move"
        drag["x"], drag["y"] = event.x, event.y
        drag["frac"] = list(state["crop_frac"])

    def on_drag(event):
        if not drag["mode"] or not state["img_rect"]:
            return
        _x0, _y0, dw, dh = state["img_rect"]
        dx, dy = (event.x - drag["x"]) / dw, (event.y - drag["y"]) / dh
        fx, fy, fw, fh = drag["frac"]
        mode = drag["mode"]
        if mode == "move":
            fx = min(max(0.0, fx + dx), 1.0 - fw)
            fy = min(max(0.0, fy + dy), 1.0 - fh)
        else:
            if "e" in mode:
                fw = max(0.05, min(fw + dx, 1.0 - fx))
            if "s" in mode:
                fh = max(0.05, min(fh + dy, 1.0 - fy))
            if "w" in mode:
                new_fx = min(max(0.0, fx + dx), fx + fw - 0.05)
                fw, fx = fw + (fx - new_fx), new_fx
            if "n" in mode:
                new_fy = min(max(0.0, fy + dy), fy + fh - 0.05)
                fh, fy = fh + (fy - new_fy), new_fy
        state["crop_frac"] = [fx, fy, fw, fh]
        draw_crop()

    canvas.bind("<ButtonPress-1>", on_press)
    canvas.bind("<B1-Motion>", on_drag)
    canvas.bind("<Configure>", lambda _e: schedule_preview()
                if state["video"] else None)

    # ---- render
    def parse_seconds(text, name):
        text = (text or "").strip()
        if not text:
            return None
        try:
            return float(text)
        except ValueError:
            raise ValueError(f"{name} e number dao (seconds).")

    def on_render_click():
        if state["rendering"]:
            state["cancel"].set()
            proc = state["proc_holder"].get("proc")
            if proc:
                try:
                    proc.kill()
                except OSError:
                    pass
            set_status("Cancelling...")
            return
        if not state["video"]:
            messagebox.showwarning(APP_NAME, "Age Choose Video koro.")
            return
        if not ffmpeg or not ffprobe:
            messagebox.showerror(APP_NAME, "ffmpeg/ffprobe pawa jayni.")
            return
        folder = output_var.get().strip() or os.path.expanduser("~")
        try:
            os.makedirs(folder, exist_ok=True)
            trim_start = parse_seconds(trim_start_var.get(), "Trim start")
            trim_end = parse_seconds(trim_end_var.get(), "Trim end")
            insert_at = parse_seconds(insert_at_var.get(), "Insert at") or 0.0
        except (OSError, ValueError) as exc:
            messagebox.showerror(APP_NAME, str(exc))
            return
        if state["insert_on"] and not state["clip"]:
            messagebox.showwarning(APP_NAME,
                                   "Insert ON ache, kintu clip choose kora "
                                   "hoyni.")
            return
        output = unique_output_path(folder, state["video"])
        size = target_size()
        kwargs = dict(
            target_w=size[0] if size else None,
            target_h=size[1] if size else None,
            crop_mode=state["crop_mode"],
            crop_frac=tuple(state["crop_frac"]),
            fit_mode=state["fit_mode"],
            colour={k: v.get() for k, v in colour_vars.items()},
            trim_start=trim_start, trim_end=trim_end,
            keep_audio=state["keep_audio"],
            insert_clip=state["clip"] if state["insert_on"] else None,
            insert_at=insert_at,
            progress_cb=lambda f: root.after(0, update_progress, f),
            cancel_event=state["cancel"], proc_holder=state["proc_holder"])
        state["cancel"].clear()
        state["rendering"] = True
        render_btn.configure(text="CANCEL")
        progress.configure(value=0)
        set_status(f"Rendering... {os.path.basename(output)}")

        def work():
            try:
                render_video(ffmpeg, ffprobe, state["video"], output,
                             **kwargs)
                root.after(0, render_done, output, None)
            except Exception as exc:  # noqa: BLE001 - show to user
                root.after(0, render_done, None, str(exc))

        threading.Thread(target=work, daemon=True).start()

    def update_progress(frac):
        progress.configure(value=frac * 100)
        set_status(f"Rendering... {int(frac * 100)}%")

    def render_done(output, error):
        state["rendering"] = False
        render_btn.configure(text="RENDER")
        if error:
            progress.configure(value=0)
            set_status(error.splitlines()[0] if error else "Render failed.")
            if "cancelled" not in error.lower():
                messagebox.showerror(APP_NAME, error)
        else:
            progress.configure(value=100)
            set_status(f"Done! Saved: {output}")
            messagebox.showinfo(APP_NAME, f"Render done!\n{output}")

    set_crop_mode("manual")
    set_fit_mode("fit")
    set_audio(True)
    refresh_tabs()
    if not ffmpeg or not ffprobe:
        set_status("Warning: ffmpeg/ffprobe pawa jayni — EXE te bundle thake.")
    root.mainloop()


# ---------------------------------------------------------------- selftest

def run_selftest():
    ffmpeg = find_binary("ffmpeg")
    ffprobe = find_binary("ffprobe")
    if not ffmpeg or not ffprobe:
        print("SELFTEST FAIL: ffmpeg/ffprobe not found "
              f"(ffmpeg={ffmpeg}, ffprobe={ffprobe})")
        return 1
    tmp = tempfile.mkdtemp(prefix="rb_movie_cut_selftest_")
    try:
        main_path = os.path.join(tmp, "main.mp4")
        clip_path = os.path.join(tmp, "clip.mp4")
        out_path = os.path.join(tmp, "out.mp4")

        def generate(path, seconds, size, freq, source="testsrc"):
            cmd = [ffmpeg, "-hide_banner", "-y",
                   "-f", "lavfi", "-i",
                   f"{source}=size={size}:rate=30:duration={seconds}",
                   "-f", "lavfi", "-i",
                   f"sine=frequency={freq}:duration={seconds}",
                   "-c:v", "libx264", "-pix_fmt", "yuv420p",
                   "-c:a", "aac", "-shortest", path]
            result = subprocess.run(cmd, capture_output=True, text=True,
                                    **_no_window_kwargs())
            if result.returncode != 0:
                raise RuntimeError("test video generation failed:\n"
                                   + result.stderr[-800:])

        generate(main_path, 3, "640x360", 440)
        generate(clip_path, 1, "320x240", 880, source="testsrc2")

        seen = []
        render_video(
            ffmpeg, ffprobe, main_path, out_path,
            target_w=640, target_h=360,
            crop_mode="manual", crop_frac=(0.10, 0.10, 0.80, 0.80),
            fit_mode="fit",
            colour={"brightness": 8, "contrast": 5, "saturation": 92,
                    "gamma": 0, "hue": 10, "temperature": 11, "tint": 16},
            keep_audio=True,
            insert_clip=clip_path, insert_at=1.0,
            progress_cb=seen.append)

        info = probe_media(ffprobe, out_path)
        size = os.path.getsize(out_path)
        checks = {
            "output exists": os.path.isfile(out_path),
            "non-trivial size (>10KB)": size > 10_000,
            "has video stream": info["has_video"],
            "has audio stream": info["has_audio"],
            "duration > 3.5s (3s main + 1s clip)": info["duration"] > 3.5,
            "resolution 640x360": (info["width"], info["height"]) == (640, 360),
            "progress reported": bool(seen) and seen[-1] == 1.0,
        }
        for name, ok in checks.items():
            print(f"  [{'OK' if ok else 'FAIL'}] {name}")
        print(f"  output: {size} bytes, duration {info['duration']:.2f}s, "
              f"{info['width']}x{info['height']}")
        if all(checks.values()):
            print("SELFTEST PASS")
            return 0
        print("SELFTEST FAIL")
        return 1
    except Exception as exc:  # noqa: BLE001 - report and exit nonzero
        print(f"SELFTEST FAIL: {exc}")
        return 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--selftest" in argv:
        return run_selftest()
    run_gui()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
