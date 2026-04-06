"""Einstellungs-GUI fuer den Scan-Optimizer.

Wird von OptimizeScans_SendTo.bat gestartet und uebergibt die
Bild-Pfade als Argumente. Der Dialog liest / schreibt settings.json
neben dieser Datei und startet die Optimierung mit den gewaehlten
Parametern im Hintergrund.
"""
from __future__ import annotations

import contextlib
import io
import json
import queue
import shutil
import subprocess
import sys
import threading
import urllib.request
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import numpy as np
from PIL import Image, ImageOps, ImageTk

import optimize_scans as optimizer


if getattr(sys, "frozen", False):
    # Running as PyInstaller compiled exe — use directory next to the exe
    SETTINGS_FILE = Path(sys.executable).parent / "settings.json"
else:
    SETTINGS_FILE = Path(__file__).parent / "settings.json"
LOCAL_TESSERACT_DIR = Path(__file__).parent / ".venv" / "Tools" / "Tesseract-OCR"
LOCAL_TESSERACT_EXE = LOCAL_TESSERACT_DIR / "tesseract.exe"
DEU_TRAINEDDATA_URL = "https://github.com/tesseract-ocr/tessdata_fast/raw/main/deu.traineddata"

FORMATS: list[tuple[str, str]] = [
    ("auto", "PNG Auto (SW 2-Bit Grau / Farbe dynamisch)"),
    ("png", "PNG lossless (24-Bit)"),
]
FORMAT_KEYS = [entry[0] for entry in FORMATS]
FORMAT_BY_KEY = {key: label for key, label in FORMATS}
KEY_BY_FORMAT = {label: key for key, label in FORMATS}
RESAMPLING = Image.Resampling.LANCZOS if hasattr(Image, "Resampling") else Image.LANCZOS
PREVIEW_MARGIN = 20
ZOOM_FACTOR = 4.0

FORMAT_HINTS: dict[str, str] = {
    "auto": (
        "Fester PNG-Preset: SW-Seiten als 2-Bit-Graustufen-PNG, Farbseiten als dynamisch indiziertes PNG. "
        "Die Aufloesung bleibt erhalten."
    ),
    "png": "Lossless 24-Bit-PNG. Beste Farbtreue, in der Regel groesste Dateien.",
}

DEFAULTS: dict[str, object] = {
    "longest_side": 3000,
    "format": "auto",
    "combine_pdf": False,
    "ocr_pdf": False,
    "white_threshold": 230,
    "output_suffix": "_optimized",
    "zoom_factor": ZOOM_FACTOR,
}

TOOLTIPS: dict[str, str] = {
    "longest_side": (
        "Default: 3000 px. Bestimmt die maximale Seitenlaenge der Ausgabe. Hoehere Werte erhalten mehr Details, "
        "erhoehen aber Laufzeit und Dateigroesse. Kleinere Werte reduzieren Dateigroesse und Verarbeitungskosten."
    ),
    "format": (
        "Default: PNG Auto. Auto nutzt die optimierte Dokumentlogik mit 2-Bit-Grau fuer SW-Seiten und indiziertem "
        "PNG fuer Farbseiten. PNG lossless speichert 24-Bit ohne Quantisierung und ist meist groesser."
    ),
    "white_threshold": (
        "Default: 230. Niedrigere Werte lassen mehr hellgraues Papier und Schattierungen stehen, was Qualitaet fuer "
        "schwache Inhalte schuetzen kann, aber oft groessere Dateien erzeugt. Hoehere Werte machen den Hintergrund "
        "weisser und kompakter, koennen aber sehr helle Bilddetails entfernen. Bereich: 175 bis 255."
    ),
    "output_suffix": (
        "Default: _optimized. Wird an den Dateinamen der erzeugten Dateien angehaengt. Hat keinen Einfluss auf "
        "Qualitaet oder Dateigroesse."
    ),
    "combine_pdf": (
        "Default: aus. Fuegt alle optimierten Seiten zusaetzlich zu einer PDF zusammen. Die Einzelbilder bleiben dabei "
        "unveraendert bestehen."
    ),
    "ocr_pdf": (
        "Default: aus. Erstellt zusaetzlich eine durchsuchbare OCR-PDF. Erhoeht Laufzeit und benoetigt Tesseract, "
        "verbessert aber die Durchsuchbarkeit der Dokumente. Aktiviert automatisch auch die PDF-Erzeugung."
    ),
    "zoom_factor": (
        f"Default: {ZOOM_FACTOR:.1f}x. Bestimmt den Zoomgrad bei gehaltenem Linksklick in der Vorschau. Hoehere Werte "
        "zoomen staerker in feine Details hinein, niedrigere Werte zeigen einen groesseren Bildausschnitt."
    ),
}

def _find_tesseract() -> Path | None:
    local_candidate = _find_local_tesseract()
    if local_candidate is not None:
        return local_candidate
    return _find_system_tesseract()


def _find_local_tesseract() -> Path | None:
    local_candidates = [
        LOCAL_TESSERACT_EXE,
        Path(__file__).parent / ".venv" / "Scripts" / "tesseract.exe",
    ]
    for candidate in local_candidates:
        if candidate.exists():
            return candidate
    return None


def _find_system_tesseract() -> Path | None:
    path_candidate = shutil.which("tesseract")
    return Path(path_candidate) if path_candidate else None


def _ensure_local_tesseract() -> Path:
    local_tesseract = _find_local_tesseract()
    if local_tesseract is not None:
        return local_tesseract

    winget = shutil.which("winget")
    if winget is None:
        raise RuntimeError("winget wurde nicht gefunden. Tesseract kann nicht automatisch installiert werden.")

    subprocess.run(
        [
            winget,
            "install",
            "--id",
            "UB-Mannheim.TesseractOCR",
            "--silent",
            "--accept-package-agreements",
            "--accept-source-agreements",
        ],
        check=True,
    )

    system_tesseract = _find_system_tesseract()
    if system_tesseract is None:
        raise RuntimeError("Tesseract wurde installiert, konnte danach aber nicht gefunden werden.")

    system_root = system_tesseract.parent
    if LOCAL_TESSERACT_DIR.exists():
        shutil.rmtree(LOCAL_TESSERACT_DIR)
    shutil.copytree(system_root, LOCAL_TESSERACT_DIR)

    tessdata_dir = LOCAL_TESSERACT_DIR / "tessdata"
    tessdata_dir.mkdir(parents=True, exist_ok=True)
    deu_file = tessdata_dir / "deu.traineddata"
    if not deu_file.exists():
        urllib.request.urlretrieve(DEU_TRAINEDDATA_URL, deu_file)

    if not LOCAL_TESSERACT_EXE.exists():
        raise RuntimeError("Die lokale Tesseract-Kopie in .venv konnte nicht erstellt werden.")
    return LOCAL_TESSERACT_EXE


def _load() -> dict[str, object]:
    if SETTINGS_FILE.exists():
        try:
            stored = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            if isinstance(stored, dict):
                stored.pop("preview_enabled", None)
                stored.pop("color_cluster_tolerance", None)
            result = {**DEFAULTS, **stored}
            if result.get("format") not in FORMAT_KEYS:
                result["format"] = "auto"
            return result
        except Exception:
            pass
    return dict(DEFAULTS)


def _save(settings: dict[str, object]) -> None:
    SETTINGS_FILE.write_text(json.dumps(settings, indent=2), encoding="utf-8")


class Tooltip:
    def __init__(self, widget: tk.Widget, text: str) -> None:
        self.widget = widget
        self.text = text
        self._after_id: str | None = None
        self._window: tk.Toplevel | None = None
        self._x = 0
        self._y = 0
        widget.bind("<Enter>", self._on_enter, add="+")
        widget.bind("<Leave>", self._on_leave, add="+")
        widget.bind("<Motion>", self._on_motion, add="+")
        widget.bind("<ButtonPress>", self._on_leave, add="+")

    def _on_enter(self, event: tk.Event[tk.Widget]) -> None:
        self._x = event.x_root
        self._y = event.y_root
        self._schedule()

    def _on_motion(self, event: tk.Event[tk.Widget]) -> None:
        self._x = event.x_root
        self._y = event.y_root
        if self._window is not None:
            self._window.geometry(f"+{self._x + 14}+{self._y + 14}")

    def _on_leave(self, _event: object = None) -> None:
        if self._after_id is not None:
            self.widget.after_cancel(self._after_id)
            self._after_id = None
        if self._window is not None:
            self._window.destroy()
            self._window = None

    def _schedule(self) -> None:
        if self._after_id is not None:
            self.widget.after_cancel(self._after_id)
        self._after_id = self.widget.after(450, self._show)

    def _show(self) -> None:
        self._after_id = None
        if self._window is not None or not self.text:
            return
        self._window = tk.Toplevel(self.widget)
        self._window.wm_overrideredirect(True)
        self._window.attributes("-topmost", True)
        self._window.geometry(f"+{self._x + 14}+{self._y + 14}")
        label = tk.Label(
            self._window,
            text=self.text,
            justify="left",
            background="#fff8d8",
            relief="solid",
            borderwidth=1,
            wraplength=360,
            padx=10,
            pady=8,
            font=("Segoe UI", 9),
        )
        label.pack()


class App(tk.Tk):
    def __init__(self, files: list[str]) -> None:
        super().__init__()
        self.files = [Path(raw) for raw in files]
        self.settings = _load()
        self._tesseract_install_button: tk.Button | None = None
        self._tooltips: list[Tooltip] = []
        self._preview_after_id: str | None = None
        self._preview_poll_id: str | None = None
        self._preview_token = 0
        self._preview_loading = False
        self._preview_results: queue.Queue[tuple[int, Path, Image.Image | None, str, int | None, str | None]] = queue.Queue()
        self._run_poll_id: str | None = None
        self._run_active = False
        self._run_results: queue.Queue[tuple[str, object, object | None]] = queue.Queue()
        self._selected_file: Path | None = None
        self._selected_original: Image.Image | None = None
        self._selected_original_size = 0
        self._selected_preview: Image.Image | None = None
        self._selected_preview_codec = ""
        self._selected_preview_size = 0
        self._canvas_image: ImageTk.PhotoImage | None = None
        self._display_bbox: tuple[int, int, int, int] | None = None
        self._zoom_active = False
        self._show_original_override = False
        self._zoom_anchor = (0.5, 0.5)
        self.title("Scan-Optimizer - Einstellungen")
        self.configure(bg="#dfe4ea")
        self._build()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.minsize(1200, 780)
        try:
            self.state("zoomed")
        except tk.TclError:
            self.geometry("1440x920")
        self._initialize_file_list()

    def _build(self) -> None:
        self.columnconfigure(0, weight=0, minsize=420)
        self.columnconfigure(1, weight=1)
        self.rowconfigure(0, weight=0)
        self.rowconfigure(1, weight=1)

        file_frame = tk.Frame(self, bg="#eef2f6", bd=1, relief="solid")
        file_frame.grid(row=0, column=0, sticky="nsew", padx=(12, 8), pady=(12, 8))
        file_frame.columnconfigure(0, weight=1)
        file_frame.rowconfigure(1, weight=1)
        self._build_file_frame(file_frame)

        control_frame = tk.Frame(self, bg="#f7f9fb", bd=1, relief="solid")
        control_frame.grid(row=1, column=0, sticky="nsew", padx=(12, 8), pady=(0, 12))
        control_frame.columnconfigure(1, weight=1)
        self._build_control_frame(control_frame)

        preview_frame = tk.Frame(self, bg="#1d232a", bd=1, relief="solid")
        preview_frame.grid(row=0, column=1, rowspan=2, sticky="nsew", padx=(0, 12), pady=12)
        preview_frame.columnconfigure(0, weight=1)
        preview_frame.rowconfigure(2, weight=1)
        self._build_preview_frame(preview_frame)

        self.bind_all("<ButtonRelease-1>", self._on_left_release, add="+")
        self.bind_all("<ButtonRelease-3>", self._on_right_release, add="+")

    def _build_file_frame(self, parent: tk.Frame) -> None:
        header = tk.Label(
            parent,
            text="Dateien",
            font=("Segoe UI Semibold", 11),
            bg="#eef2f6",
        )
        header.grid(row=0, column=0, sticky="w", padx=12, pady=(10, 4))

        file_text = (
            f"{len(self.files)} Datei(en) uebergeben" if self.files else "Keine Dateien (Testlauf)"
        )
        info = tk.Label(parent, text=file_text, font=("Segoe UI", 9), fg="#4f5d6b", bg="#eef2f6")
        info.grid(row=0, column=1, sticky="e", padx=12, pady=(10, 4))

        list_frame = tk.Frame(parent, bg="#eef2f6")
        list_frame.grid(row=1, column=0, columnspan=2, sticky="nsew", padx=12, pady=(0, 4))
        list_frame.columnconfigure(0, weight=1)
        list_frame.rowconfigure(0, weight=1)

        self._file_list = tk.Listbox(
            list_frame,
            activestyle="dotbox",
            exportselection=False,
            height=max(4, min(8, len(self.files) or 4)),
            font=("Segoe UI", 10),
            selectbackground="#2f6fed",
            selectforeground="#ffffff",
        )
        self._file_list.grid(row=0, column=0, sticky="nsew")
        scrollbar = tk.Scrollbar(list_frame, orient="vertical", command=self._file_list.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        self._file_list.configure(yscrollcommand=scrollbar.set)
        self._file_list.bind("<<ListboxSelect>>", self._on_file_selected)

        btn_frame = tk.Frame(parent, bg="#eef2f6")
        btn_frame.grid(row=2, column=0, columnspan=2, sticky="ew", padx=12, pady=(2, 4))
        tk.Button(
            btn_frame,
            text="+ Dateien hinzufuegen",
            command=self._add_files,
            width=20,
        ).pack(side="left", padx=(0, 6))
        tk.Button(
            btn_frame,
            text="+ Ordner hinzufuegen",
            command=self._add_folder,
            width=20,
        ).pack(side="left", padx=(0, 6))
        tk.Button(
            btn_frame,
            text="Liste leeren",
            command=self._clear_files,
            width=12,
        ).pack(side="right")

        self._selected_path_var = tk.StringVar(value="")
        path_label = tk.Label(
            parent,
            textvariable=self._selected_path_var,
            bg="#eef2f6",
            fg="#4f5d6b",
            anchor="w",
            justify="left",
            wraplength=1400,
        )
        path_label.grid(row=3, column=0, columnspan=2, sticky="ew", padx=12, pady=(0, 10))

    def _build_control_frame(self, parent: tk.Frame) -> None:
        row = 0
        tk.Label(
            parent,
            text="Einstellungen",
            font=("Segoe UI Semibold", 12),
            bg="#f7f9fb",
        ).grid(row=row, column=0, columnspan=3, sticky="w", padx=14, pady=(14, 10))
        row += 1

        side_label = tk.Label(parent, text="Maximale Seitenlaenge:", bg="#f7f9fb")
        side_label.grid(row=row, column=0, sticky="w", padx=(14, 10), pady=6)
        self._side_var = tk.StringVar(value=str(self.settings["longest_side"]))
        side_spin = tk.Spinbox(
            parent,
            from_=100,
            to=10000,
            increment=100,
            textvariable=self._side_var,
            width=9,
        )
        side_spin.grid(row=row, column=1, sticky="w", padx=(0, 8), pady=6)
        tk.Label(parent, text="px", bg="#f7f9fb", fg="#5a6773").grid(row=row, column=2, sticky="w", pady=6)
        side_spin.bind("<KeyRelease>", self._on_setting_changed)
        side_spin.bind("<FocusOut>", self._on_setting_changed)
        side_spin.bind("<Return>", self._on_setting_changed)
        self._add_tooltip("longest_side", side_label, side_spin)
        row += 1

        format_label = tk.Label(parent, text="Ausgabeformat:", bg="#f7f9fb")
        format_label.grid(row=row, column=0, sticky="w", padx=(14, 10), pady=6)
        self._format_var = tk.StringVar(value=FORMAT_BY_KEY[str(self.settings["format"])])
        fmt_combo = ttk.Combobox(
            parent,
            textvariable=self._format_var,
            values=[label for _, label in FORMATS],
            state="readonly",
            width=31,
        )
        fmt_combo.grid(row=row, column=1, columnspan=2, sticky="ew", padx=(0, 14), pady=6)
        fmt_combo.bind("<<ComboboxSelected>>", self._on_format_changed)
        self._add_tooltip("format", format_label, fmt_combo)
        row += 1

        self._hint_var = tk.StringVar(value="")
        hint_label = tk.Label(
            parent,
            textvariable=self._hint_var,
            bg="#f7f9fb",
            fg="#5a6773",
            justify="left",
            wraplength=360,
        )
        hint_label.grid(row=row, column=0, columnspan=3, sticky="w", padx=14, pady=(0, 8))
        row += 1

        white_label = tk.Label(parent, text="Weiss-Schwelle:", bg="#f7f9fb")
        white_label.grid(row=row, column=0, sticky="w", padx=(14, 10), pady=6)
        self._white_threshold_var = tk.IntVar(value=int(self.settings["white_threshold"]))
        white_scale = tk.Scale(
            parent,
            from_=175,
            to=255,
            orient="horizontal",
            resolution=1,
            showvalue=False,
            variable=self._white_threshold_var,
            command=self._on_slider_changed,
            bg="#f7f9fb",
            highlightthickness=0,
            length=220,
        )
        white_scale.grid(row=row, column=1, sticky="ew", padx=(0, 8), pady=6)
        self._white_value_label = tk.Label(parent, width=5, bg="#f7f9fb", anchor="w")
        self._white_value_label.grid(row=row, column=2, sticky="w", pady=6)
        self._add_tooltip("white_threshold", white_label, white_scale, self._white_value_label)
        row += 1

        suffix_label = tk.Label(parent, text="Datei-Suffix:", bg="#f7f9fb")
        suffix_label.grid(row=row, column=0, sticky="w", padx=(14, 10), pady=6)
        self._suffix_var = tk.StringVar(value=str(self.settings["output_suffix"]))
        suffix_entry = tk.Entry(parent, textvariable=self._suffix_var)
        suffix_entry.grid(row=row, column=1, columnspan=2, sticky="ew", padx=(0, 14), pady=6)
        suffix_entry.bind("<KeyRelease>", self._on_setting_changed)
        self._add_tooltip("output_suffix", suffix_label, suffix_entry)
        row += 1

        separator = ttk.Separator(parent, orient="horizontal")
        separator.grid(row=row, column=0, columnspan=3, sticky="ew", padx=14, pady=(10, 10))
        row += 1

        self._combine_pdf_var = tk.BooleanVar(value=bool(self.settings["combine_pdf"]))
        combine_check = tk.Checkbutton(
            parent,
            text="Zusaetzlich alle optimierten Seiten zu einer PDF zusammenfuehren",
            variable=self._combine_pdf_var,
            command=self._on_pdf_option_changed,
            bg="#f7f9fb",
            anchor="w",
            justify="left",
            wraplength=360,
        )
        combine_check.grid(row=row, column=0, columnspan=3, sticky="w", padx=14, pady=(0, 6))
        self._add_tooltip("combine_pdf", combine_check)
        row += 1

        self._ocr_pdf_var = tk.BooleanVar(value=bool(self.settings["ocr_pdf"]))
        ocr_check = tk.Checkbutton(
            parent,
            text="Zusaetzlich OCR-PDF erzeugen (benoetigt Tesseract)",
            variable=self._ocr_pdf_var,
            command=self._on_pdf_option_changed,
            bg="#f7f9fb",
            anchor="w",
            justify="left",
            wraplength=360,
        )
        ocr_check.grid(row=row, column=0, columnspan=3, sticky="w", padx=14, pady=(0, 6))
        self._add_tooltip("ocr_pdf", ocr_check)
        row += 1

        tk.Label(
            parent,
            text="OCR erzeugt eine durchsuchbare Zusatz-PDF. Sprache: Deutsch + Englisch.",
            font=("Segoe UI", 8),
            bg="#f7f9fb",
            fg="#5a6773",
            justify="left",
            wraplength=360,
        ).grid(row=row, column=0, columnspan=3, sticky="w", padx=14, pady=(0, 8))
        row += 1

        if _find_tesseract() is None:
            self._tesseract_install_button = tk.Button(
                parent,
                text="Lokales Tesseract pruefen und installieren",
                command=self._install_local_tesseract,
                width=35,
            )
            self._tesseract_install_button.grid(row=row, column=0, columnspan=3, sticky="w", padx=14, pady=(0, 10))
            row += 1

        parent.rowconfigure(row, weight=1)

        button_frame = tk.Frame(parent, bg="#f7f9fb")
        button_frame.grid(row=row + 1, column=0, columnspan=3, sticky="ew", padx=14, pady=(8, 14))

        self._progress_frame = tk.Frame(button_frame, bg="#f7f9fb")
        self._progress_status_var = tk.StringVar(value="")
        self._progress_value_var = tk.DoubleVar(value=0.0)
        tk.Label(
            self._progress_frame,
            textvariable=self._progress_status_var,
            bg="#f7f9fb",
            fg="#4f5d6b",
            anchor="w",
            justify="left",
            font=("Segoe UI", 9),
        ).pack(fill="x")
        self._progress_bar = ttk.Progressbar(
            self._progress_frame,
            orient="horizontal",
            mode="determinate",
            maximum=100.0,
            variable=self._progress_value_var,
            length=250,
        )
        self._progress_bar.pack(fill="x", pady=(4, 0))

        self._button_box = tk.Frame(button_frame, bg="#f7f9fb")
        self._button_box.pack(side="right")
        self._run_button = tk.Button(self._button_box, text="OK - Optimieren", command=self._run, width=16)
        self._run_button.pack(side="left", padx=(0, 8))
        self._cancel_button = tk.Button(self._button_box, text="Schliessen", command=self._on_close, width=12)
        self._cancel_button.pack(side="left")

        self._update_hint()
        self._update_value_labels()

    def _build_preview_frame(self, parent: tk.Frame) -> None:
        header = tk.Frame(parent, bg="#1d232a")
        header.grid(row=0, column=0, sticky="ew", padx=14, pady=(12, 6))
        header.columnconfigure(0, weight=1)
        header.columnconfigure(1, weight=0)

        self._preview_title_var = tk.StringVar(value="Keine Datei ausgewaehlt")
        tk.Label(
            header,
            textvariable=self._preview_title_var,
            bg="#1d232a",
            fg="#f4f7fb",
            font=("Segoe UI Semibold", 12),
            anchor="w",
        ).grid(row=0, column=0, sticky="w")

        header_right = tk.Frame(header, bg="#1d232a")
        header_right.grid(row=0, column=1, sticky="e")
        self._preview_status_var = tk.StringVar(value="Anzeige: Original")
        tk.Label(
            header_right,
            textvariable=self._preview_status_var,
            bg="#1d232a",
            fg="#9fb4c9",
            font=("Segoe UI", 10),
            anchor="e",
            justify="right",
        ).grid(row=0, column=0, sticky="e")
        self._preview_stats_var = tk.StringVar(value="Datei: -")
        tk.Label(
            header_right,
            textvariable=self._preview_stats_var,
            bg="#1d232a",
            fg="#d7e2ec",
            font=("Segoe UI", 10),
            anchor="e",
            justify="right",
        ).grid(row=1, column=0, sticky="e")

        note = tk.Label(
            parent,
            text=(
                "Linke Maustaste halten = Zoom. Rechte Maustaste halten = Originalbild. "
                "Auch waehrend des Zooms wird mit Rechtsklick das Original an derselben Bildstelle eingeblendet."
            ),
            bg="#1d232a",
            fg="#9fb4c9",
            justify="left",
            wraplength=900,
        )
        note.grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 8))

        self._canvas = tk.Canvas(parent, bg="#10151a", highlightthickness=0, cursor="crosshair")
        self._canvas.grid(row=2, column=0, sticky="nsew", padx=14, pady=(0, 14))
        self._canvas.bind("<Configure>", self._on_canvas_configure)
        self._canvas.bind("<ButtonPress-1>", self._on_left_press)
        self._canvas.bind("<B1-Motion>", self._on_zoom_motion)
        self._canvas.bind("<ButtonPress-3>", self._on_right_press)
        self._canvas.bind("<B3-Motion>", self._on_zoom_motion)

        footer = tk.Frame(parent, bg="#1d232a")
        footer.grid(row=3, column=0, sticky="ew", padx=14, pady=(0, 12))
        footer.columnconfigure(0, weight=1)

        zoom_box = tk.Frame(footer, bg="#1d232a")
        zoom_box.grid(row=0, column=1, sticky="e")
        zoom_label = tk.Label(zoom_box, text="Zoom:", bg="#1d232a", fg="#9fb4c9")
        zoom_label.grid(row=0, column=0, sticky="e", padx=(0, 6))
        self._zoom_factor_var = tk.DoubleVar(value=float(self.settings.get("zoom_factor", ZOOM_FACTOR)))
        zoom_scale = tk.Scale(
            zoom_box,
            from_=2.0,
            to=8.0,
            resolution=0.5,
            orient="horizontal",
            showvalue=False,
            variable=self._zoom_factor_var,
            command=self._on_zoom_slider_changed,
            bg="#1d232a",
            fg="#9fb4c9",
            highlightthickness=0,
            troughcolor="#31414f",
            activebackground="#4b6880",
            length=120,
        )
        zoom_scale.grid(row=0, column=1, sticky="e")
        self._zoom_value_label = tk.Label(zoom_box, width=5, bg="#1d232a", fg="#d7e2ec", anchor="w")
        self._zoom_value_label.grid(row=0, column=2, sticky="w", padx=(6, 0))
        self._add_tooltip("zoom_factor", zoom_label, zoom_scale, self._zoom_value_label)

    def _add_tooltip(self, key: str, *widgets: tk.Widget) -> None:
        text = TOOLTIPS.get(key, "")
        for widget in widgets:
            self._tooltips.append(Tooltip(widget, text))

    def _add_files(self) -> None:
        paths = filedialog.askopenfilenames(
            title="Bilddateien auswaehlen",
            filetypes=[
                ("Bilddateien", "*.jpg *.jpeg *.png *.tif *.tiff *.bmp *.webp"),
                ("Alle Dateien", "*.*"),
            ],
        )
        if not paths:
            return
        existing = {p for p in self.files}
        new_paths = [Path(p) for p in paths if Path(p) not in existing]
        for path in new_paths:
            self.files.append(path)
            self._file_list.insert(tk.END, path.name)
        if new_paths and self._selected_file is None:
            self._file_list.selection_set(0)
            self._set_selected_file(self.files[0])

    def _add_folder(self) -> None:
        folder = filedialog.askdirectory(title="Ordner auswaehlen")
        if not folder:
            return
        folder_path = Path(folder)
        extensions = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".webp"}
        existing = {p for p in self.files}
        new_paths = sorted(
            p for p in folder_path.iterdir()
            if p.is_file() and p.suffix.lower() in extensions and p not in existing
        )
        for path in new_paths:
            self.files.append(path)
            self._file_list.insert(tk.END, path.name)
        if new_paths and self._selected_file is None:
            self._file_list.selection_set(0)
            self._set_selected_file(self.files[0])
        if not new_paths:
            messagebox.showinfo("Ordner", f"Keine neuen Bilddateien in:\n{folder_path}")

    def _clear_files(self) -> None:
        if self._run_active:
            return
        self.files.clear()
        self._file_list.delete(0, tk.END)
        self._selected_file = None
        self._selected_original = None
        self._selected_original_size = 0
        self._selected_preview = None
        self._selected_preview_codec = ""
        self._selected_preview_size = 0
        self._selected_path_var.set("")
        self._preview_title_var.set("Keine Datei ausgewaehlt")
        self._render_canvas()

    def _initialize_file_list(self) -> None:
        for path in self.files:
            self._file_list.insert(tk.END, path.name)
        if self.files:
            self._file_list.selection_clear(0, tk.END)
            self._file_list.selection_set(0)
            self._file_list.activate(0)
            self._set_selected_file(self.files[0])
        else:
            self._selected_path_var.set("Keine Dateien vorhanden.")
            self._render_canvas()

    def _load_image(self, path: Path) -> Image.Image:
        with Image.open(path) as handle:
            image = ImageOps.exif_transpose(handle)
            return image.convert("RGB")

    def _set_selected_file(self, path: Path) -> None:
        self._zoom_active = False
        self._show_original_override = False
        self._selected_preview = None
        self._selected_preview_codec = ""
        self._selected_preview_size = 0
        self._preview_loading = False
        self._selected_file = path
        self._preview_title_var.set(path.name)
        self._selected_path_var.set(str(path))
        self._selected_original_size = path.stat().st_size if path.exists() else 0
        try:
            self._selected_original = self._load_image(path)
        except Exception as exc:
            self._selected_original = None
            self._preview_status_var.set("Bild konnte nicht geladen werden")
            messagebox.showerror("Bildfehler", f"{path}\n\n{exc}")
        self._schedule_preview_refresh(delay=0)

    def _collect_settings(self, show_errors: bool) -> dict[str, object] | None:
        try:
            longest_side = int(self._side_var.get())
        except ValueError:
            if show_errors:
                messagebox.showerror("Fehler", "Bitte eine gueltige maximale Seitenlaenge eingeben.")
            return None

        if longest_side < 100:
            if show_errors:
                messagebox.showerror("Fehler", "Die Seitenlaenge muss mindestens 100 px sein.")
            return None

        white_threshold = int(self._white_threshold_var.get())
        if not 175 <= white_threshold <= 255:
            if show_errors:
                messagebox.showerror("Fehler", "Die Weiss-Schwelle muss zwischen 175 und 255 liegen.")
            return None

        output_suffix = self._suffix_var.get().strip() or "_optimized"
        settings: dict[str, object] = {
            "longest_side": longest_side,
            "format": self._fmt_key(),
            "combine_pdf": bool(self._combine_pdf_var.get()),
            "ocr_pdf": bool(self._ocr_pdf_var.get()),
            "white_threshold": white_threshold,
            "output_suffix": output_suffix,
            "zoom_factor": float(self._zoom_factor_var.get()),
        }
        return settings

    def _build_pipeline_params(self, settings: dict[str, object]) -> optimizer.PipelineParams:
        return replace(
            optimizer.PipelineParams(),
            white_threshold=int(settings["white_threshold"]),
        )

    def _fmt_key(self) -> str:
        value = self._format_var.get()
        if value in KEY_BY_FORMAT:
            return KEY_BY_FORMAT[value]
        if value in FORMAT_KEYS:
            return value
        return "auto"

    def _update_hint(self) -> None:
        self._hint_var.set(FORMAT_HINTS.get(self._fmt_key(), ""))

    def _update_value_labels(self) -> None:
        self._white_value_label.configure(text=str(self._white_threshold_var.get()))
        if hasattr(self, "_zoom_value_label"):
            self._zoom_value_label.configure(text=f"{self._zoom_factor_var.get():.1f}x")

    def _set_run_active(self, active: bool) -> None:
        self._run_active = active
        self._run_button.configure(state="disabled" if active else "normal")
        self._cancel_button.configure(state="disabled" if active else "normal")
        if active and not self._progress_frame.winfo_manager():
            self._progress_frame.pack(side="left", fill="x", expand=True, padx=(0, 12), before=self._button_box)

    def _update_run_progress(self, fraction: float, message: str) -> None:
        if not self._progress_frame.winfo_manager():
            self._progress_frame.pack(side="left", fill="x", expand=True, padx=(0, 12), before=self._button_box)
        self._progress_value_var.set(max(0.0, min(100.0, fraction * 100.0)))
        self._progress_status_var.set(message)

    def _on_format_changed(self, _event: object = None) -> None:
        self._update_hint()
        self._schedule_preview_refresh()

    def _on_slider_changed(self, _value: object = None) -> None:
        self._update_value_labels()
        self._schedule_preview_refresh()

    def _on_setting_changed(self, _event: object = None) -> None:
        self._schedule_preview_refresh()

    def _on_zoom_slider_changed(self, _value: object = None) -> None:
        self._update_value_labels()
        if self._zoom_active or self._show_original_override:
            self._render_canvas()

    def _on_pdf_option_changed(self) -> None:
        if self._ocr_pdf_var.get():
            self._combine_pdf_var.set(True)

    def _install_local_tesseract(self) -> None:
        if self._tesseract_install_button is not None:
            self._tesseract_install_button.configure(state="disabled")
        self.update_idletasks()

        try:
            local_tesseract = _ensure_local_tesseract()
        except subprocess.CalledProcessError as exc:
            if self._tesseract_install_button is not None:
                self._tesseract_install_button.configure(state="normal")
            messagebox.showerror(
                "Tesseract-Installation fehlgeschlagen",
                f"Die automatische Installation wurde mit Fehlercode {exc.returncode} beendet.",
            )
            return
        except Exception as exc:
            if self._tesseract_install_button is not None:
                self._tesseract_install_button.configure(state="normal")
            messagebox.showerror("Tesseract-Installation fehlgeschlagen", str(exc))
            return

        if self._tesseract_install_button is not None:
            self._tesseract_install_button.destroy()
            self._tesseract_install_button = None
        messagebox.showinfo("Tesseract installiert", f"Lokales Tesseract wurde eingerichtet:\n{local_tesseract}")

    def _on_file_selected(self, _event: object = None) -> None:
        selection = self._file_list.curselection()
        if not selection:
            return
        self._set_selected_file(self.files[int(selection[0])])

    def _schedule_preview_refresh(self, delay: int = 250) -> None:
        if self._preview_after_id is not None:
            self.after_cancel(self._preview_after_id)
            self._preview_after_id = None

        self._update_value_labels()

        if self._selected_original is None:
            self._render_canvas()
            return

        self._preview_loading = True
        self._preview_status_var.set("Vorschau wird berechnet...")
        self._render_canvas()
        self._preview_after_id = self.after(delay, self._start_preview_worker)

    def _start_preview_worker(self) -> None:
        self._preview_after_id = None
        if self._selected_original is None or self._selected_file is None:
            self._preview_loading = False
            self._render_canvas()
            return

        settings = self._collect_settings(show_errors=False)
        if settings is None:
            self._preview_loading = False
            self._preview_status_var.set("Vorschau wartet auf gueltige Werte")
            self._render_canvas()
            return

        self._preview_token += 1
        token = self._preview_token
        source_path = self._selected_file
        source_image = self._selected_original.copy()
        preview_format = str(settings["format"])
        params = self._build_pipeline_params(settings)
        longest_side = int(settings["longest_side"])
        self._ensure_preview_polling()

        def worker() -> None:
            try:
                image_rgb = np.array(source_image, dtype=np.uint8)
                sink = io.StringIO()
                with contextlib.redirect_stdout(sink):
                    if preview_format == "auto":
                        codec_result, _optimized, _preserve_mask = optimizer.choose_fixed_png_codec(
                            image_rgb, longest_side, params
                        )
                        preview_rgb = optimizer.decode_image_bytes(codec_result.payload)
                        codec_name = codec_result.name
                        preview_size = codec_result.size_bytes
                    else:
                        preview_rgb, preserve_mask, _ = optimizer.optimize_image(image_rgb, longest_side, params)
                        codec_result = optimizer.choose_codec(preview_rgb, preserve_mask, preview_format)
                        preview_rgb = optimizer.decode_image_bytes(codec_result.payload)
                        codec_name = codec_result.name
                        preview_size = codec_result.size_bytes
                preview_image = Image.fromarray(preview_rgb)
                self._preview_results.put((token, source_path, preview_image, codec_name, preview_size, None))
            except Exception as exc:
                self._preview_results.put((token, source_path, None, "", None, str(exc)))

        threading.Thread(target=worker, daemon=True).start()

    def _ensure_preview_polling(self) -> None:
        if self._preview_poll_id is None:
            self._preview_poll_id = self.after(50, self._poll_preview_results)

    def _poll_preview_results(self) -> None:
        self._preview_poll_id = None
        processed = False
        while True:
            try:
                token, source_path, preview_image, codec_name, preview_size, error_message = self._preview_results.get_nowait()
            except queue.Empty:
                break
            processed = True
            self._finish_preview(token, source_path, preview_image, codec_name, preview_size, error_message)

        if self._preview_loading or not self._preview_results.empty() or processed:
            self._preview_poll_id = self.after(50, self._poll_preview_results)

    def _finish_preview(
        self,
        token: int,
        source_path: Path,
        preview_image: Image.Image | None,
        codec_name: str,
        preview_size: int | None,
        error_message: str | None,
    ) -> None:
        if token != self._preview_token or source_path != self._selected_file:
            return

        self._preview_loading = False
        if error_message is not None:
            self._selected_preview = None
            self._selected_preview_codec = ""
            self._selected_preview_size = 0
            self._preview_status_var.set(f"Vorschau fehlgeschlagen: {error_message}")
            self._render_canvas()
            return

        self._selected_preview = preview_image
        self._selected_preview_codec = codec_name
        self._selected_preview_size = int(preview_size or 0)
        self._preview_status_var.set(f"Anzeige: Vorschau ({codec_name})")
        self._render_canvas()

    def _get_display_image(self) -> Image.Image | None:
        if self._selected_original is None:
            return None
        if self._show_original_override:
            return self._selected_original
        if self._selected_preview is not None:
            return self._selected_preview
        return self._selected_original

    def _update_preview_status(self) -> None:
        original_kib = self._selected_original_size / 1024 if self._selected_original_size else 0.0
        if self._selected_original_size:
            self._preview_stats_var.set(f"Datei: {original_kib:.1f} KiB")
        else:
            self._preview_stats_var.set("Datei: -")

        if self._selected_original is None:
            self._preview_status_var.set("Keine Datei ausgewaehlt")
            return
        if self._show_original_override:
            self._preview_status_var.set("Anzeige: Original (rechte Maustaste gehalten)")
            return
        if self._preview_loading:
            self._preview_status_var.set("Vorschau wird berechnet...")
            return
        if self._selected_preview is not None:
            savings = 0.0
            if self._selected_original_size > 0:
                savings = 100.0 * (1.0 - (self._selected_preview_size / self._selected_original_size))
            self._preview_stats_var.set(
                f"Datei: {original_kib:.1f} KiB | Vorschau: {self._selected_preview_size / 1024:.1f} KiB | Ersparnis: {savings:.1f}%"
            )
            self._preview_status_var.set(f"Anzeige: Vorschau ({self._selected_preview_codec})")
            return
        self._preview_status_var.set("Anzeige: Original")

    def _render_source(self, source: Image.Image, canvas_width: int, canvas_height: int) -> Image.Image:
        target_size = (
            max(1, canvas_width - PREVIEW_MARGIN * 2),
            max(1, canvas_height - PREVIEW_MARGIN * 2),
        )
        if not self._zoom_active:
            return ImageOps.contain(source, target_size, RESAMPLING)

        center_x = self._zoom_anchor[0] * source.width
        center_y = self._zoom_anchor[1] * source.height
        zoom_factor = max(1.5, float(self._zoom_factor_var.get()))
        crop_width = max(64, int(round(source.width / zoom_factor)))
        crop_height = max(64, int(round(source.height / zoom_factor)))
        left = int(round(center_x - crop_width / 2))
        top = int(round(center_y - crop_height / 2))
        left = max(0, min(left, max(0, source.width - crop_width)))
        top = max(0, min(top, max(0, source.height - crop_height)))
        crop = source.crop((left, top, left + crop_width, top + crop_height))
        return ImageOps.contain(crop, target_size, RESAMPLING)

    def _render_canvas(self) -> None:
        self._update_preview_status()
        canvas_width = max(1, self._canvas.winfo_width())
        canvas_height = max(1, self._canvas.winfo_height())
        self._canvas.delete("all")

        source = self._get_display_image()
        if source is None:
            self._display_bbox = None
            self._canvas.create_text(
                canvas_width // 2,
                canvas_height // 2,
                text="Kein Bild ausgewaehlt",
                fill="#91a4b8",
                font=("Segoe UI", 16),
            )
            return

        rendered = self._render_source(source, canvas_width, canvas_height)
        self._canvas_image = ImageTk.PhotoImage(rendered)
        x = canvas_width // 2
        y = canvas_height // 2
        self._canvas.create_image(x, y, image=self._canvas_image, anchor="center")
        left = x - rendered.width // 2
        top = y - rendered.height // 2
        self._display_bbox = (left, top, left + rendered.width, top + rendered.height)

    def _point_to_anchor(self, event: tk.Event[tk.Widget]) -> tuple[float, float]:
        if self._display_bbox is None:
            return self._zoom_anchor
        left, top, right, bottom = self._display_bbox
        width = max(1, right - left)
        height = max(1, bottom - top)
        x = min(max(event.x, left), right)
        y = min(max(event.y, top), bottom)
        return ((x - left) / width, (y - top) / height)

    def _on_canvas_configure(self, _event: object = None) -> None:
        self._render_canvas()

    def _on_left_press(self, event: tk.Event[tk.Widget]) -> None:
        if self._get_display_image() is None:
            return
        self._zoom_active = True
        self._zoom_anchor = self._point_to_anchor(event)
        self._render_canvas()

    def _on_zoom_motion(self, event: tk.Event[tk.Widget]) -> None:
        if not self._zoom_active and not self._show_original_override:
            return
        self._zoom_anchor = self._point_to_anchor(event)
        self._render_canvas()

    def _on_left_release(self, _event: object = None) -> None:
        if not self._zoom_active:
            return
        self._zoom_active = False
        self._render_canvas()

    def _on_right_press(self, event: tk.Event[tk.Widget]) -> None:
        if self._selected_original is None:
            return
        self._show_original_override = True
        self._zoom_anchor = self._point_to_anchor(event)
        self._render_canvas()

    def _on_right_release(self, _event: object = None) -> None:
        if not self._show_original_override:
            return
        self._show_original_override = False
        self._render_canvas()

    def _on_close(self) -> None:
        if self._run_active:
            messagebox.showwarning(
                "Verarbeitung aktiv",
                "Die Optimierung laeuft noch. Bitte warte, bis der aktuelle Durchlauf abgeschlossen ist.",
            )
            return
        self.destroy()

    def _build_run_args(self, settings: dict[str, object]) -> SimpleNamespace:
        return SimpleNamespace(
            format=str(settings["format"]),
            max_size=0,
            longest_side=int(settings["longest_side"]),
            output_dir=None,
            output_suffix=str(settings["output_suffix"]),
            combine_pdf=bool(settings["combine_pdf"]),
            ocr_pdf=bool(settings["ocr_pdf"]),
            ocr_lang="deu+eng",
        )

    def _ensure_run_polling(self) -> None:
        if self._run_poll_id is None:
            self._run_poll_id = self.after(80, self._poll_run_results)

    def _poll_run_results(self) -> None:
        self._run_poll_id = None
        while True:
            try:
                event_type, payload, extra = self._run_results.get_nowait()
            except queue.Empty:
                break

            if event_type == "progress":
                self._update_run_progress(float(payload), str(extra or ""))
            elif event_type == "done":
                self._set_run_active(False)
                self._update_run_progress(1.0, "Optimierung abgeschlossen.")
                summary = payload if isinstance(payload, dict) else {}
                extra_lines: list[str] = []
                if bool(summary.get("combine_pdf")):
                    extra_lines.append("Zusaetzliche PDF wurde im Unterordner 'optimized_scans' erzeugt.")
                if bool(summary.get("ocr_pdf")):
                    extra_lines.append("Zusaetzliche OCR-PDF wurde ebenfalls erzeugt.")
                messagebox.showinfo(
                    "Fertig",
                    "Optimierung abgeschlossen!\nErgebnisse im Unterordner 'optimized_scans'."
                    + ("\n" + "\n".join(extra_lines) if extra_lines else ""),
                )
            elif event_type == "error":
                self._set_run_active(False)
                self._update_run_progress(0.0, "Optimierung fehlgeschlagen.")
                messagebox.showerror("Fehler", str(payload))

        if self._run_active or not self._run_results.empty():
            self._run_poll_id = self.after(80, self._poll_run_results)

    def _run_worker(self, settings: dict[str, object]) -> None:
        try:
            args = self._build_run_args(settings)
            params = self._build_pipeline_params(settings)
            total_units = len(self.files) + int(bool(self.files) and (args.combine_pdf or args.ocr_pdf)) + int(args.ocr_pdf)
            total_units = max(total_units, 1)
            summaries: list[dict[str, object]] = []
            output_paths: list[Path] = []

            for index, source_path in enumerate(self.files):
                prefix = f"[{index + 1}/{len(self.files)}] "

                def per_file_progress(fraction: float, message: str, *, task_index: int = index, label_prefix: str = prefix) -> None:
                    overall = (task_index + max(0.0, min(1.0, fraction))) / total_units
                    self._run_results.put(("progress", overall, label_prefix + message))

                summary = optimizer.process_file(source_path, args, params, progress_callback=per_file_progress)
                summaries.append(summary)
                output_paths.append(Path(str(summary["output"])))

            next_task = len(self.files)
            if output_paths and (args.combine_pdf or args.ocr_pdf):
                self._run_results.put(("progress", next_task / total_units, "Erzeuge kombinierte PDF..."))
                combined_pdf = optimizer.build_combined_pdf_path(output_paths, ocr=False)
                optimizer.combine_images_to_pdf(output_paths, combined_pdf)
                next_task += 1
                self._run_results.put(("progress", next_task / total_units, f"PDF erstellt: {combined_pdf.name}"))

                if args.ocr_pdf:
                    self._run_results.put(("progress", next_task / total_units, "Erzeuge OCR-PDF..."))
                    ocr_pdf = optimizer.build_combined_pdf_path(output_paths, ocr=True)
                    optimizer.combine_images_to_ocr_pdf(output_paths, ocr_pdf, args.ocr_lang, base_pdf_path=combined_pdf)
                    next_task += 1
                    self._run_results.put(("progress", next_task / total_units, f"OCR-PDF erstellt: {ocr_pdf.name}"))

            self._run_results.put((
                "done",
                {
                    "combine_pdf": bool(settings["combine_pdf"]),
                    "ocr_pdf": bool(settings["ocr_pdf"]),
                    "summary_count": len(summaries),
                },
                None,
            ))
        except Exception as exc:
            self._run_results.put(("error", str(exc), None))

    def _run(self) -> None:
        if self._run_active:
            return
        settings = self._collect_settings(show_errors=True)
        if settings is None:
            return

        if not self.files:
            messagebox.showerror("Fehler", "Bitte zuerst Dateien zur Verarbeitung hinzufuegen.")
            return

        if bool(settings["ocr_pdf"]) and _find_tesseract() is None:
            messagebox.showerror(
                "OCR nicht verfuegbar",
                "Fuer OCR wird Tesseract benoetigt, aber es wurde weder lokal in .venv noch im PATH gefunden.",
            )
            return

        _save(settings)

        self._run_results = queue.Queue()
        self._set_run_active(True)
        self._update_run_progress(0.0, "Verarbeitung startet...")
        self._ensure_run_polling()
        threading.Thread(target=self._run_worker, args=(settings,), daemon=True).start()


def main() -> None:
    files = sys.argv[1:]
    App(files).mainloop()


if __name__ == "__main__":
    main()