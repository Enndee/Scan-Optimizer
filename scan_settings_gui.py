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
import multiprocessing
import os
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

try:
    import winsound
except ImportError:
    winsound = None

import numpy as np
from PIL import Image, ImageOps, ImageTk

import optimize_scans as optimizer
from scan_gui_i18n import (
    FORMAT_KEYS,
    LANGUAGE_OPTIONS,
    get_format_hint,
    get_format_key,
    get_format_label,
    get_language_name,
    get_tooltip,
    normalize_language,
    translate,
)


APP_DIR = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).parent
SETTINGS_FILE = APP_DIR / "settings.json"
LOCAL_TESSERACT_DIR = APP_DIR / ".venv" / "Tools" / "Tesseract-OCR"
LOCAL_TESSERACT_EXE = LOCAL_TESSERACT_DIR / "tesseract.exe"
DEU_TRAINEDDATA_URL = "https://github.com/tesseract-ocr/tessdata_fast/raw/main/deu.traineddata"

RESAMPLING = Image.Resampling.LANCZOS if hasattr(Image, "Resampling") else Image.LANCZOS
PREVIEW_MARGIN = 20
ZOOM_FACTOR = 4.0

DEFAULTS: dict[str, object] = {
    "longest_side": 3000,
    "format": "auto",
    "combine_pdf": False,
    "ocr_pdf": False,
    "open_result": True,
    "white_threshold": 230,
    "output_suffix": "_optimized",
    "zoom_factor": ZOOM_FACTOR,
    "language": "en",
}

def _find_tesseract() -> Path | None:
    local_candidate = _find_local_tesseract()
    if local_candidate is not None:
        return local_candidate
    return _find_system_tesseract()


def _find_local_tesseract() -> Path | None:
    local_candidates = [
        LOCAL_TESSERACT_EXE,
        APP_DIR / ".venv" / "Scripts" / "tesseract.exe",
    ]
    for candidate in local_candidates:
        if candidate.exists():
            return candidate
    return None


def _find_system_tesseract() -> Path | None:
    path_candidate = shutil.which("tesseract")

def _ensure_local_tesseract(tr) -> Path:
    local_tesseract = _find_local_tesseract()
    if local_tesseract is not None:
        return local_tesseract

    winget = shutil.which("winget")
    if winget is None:
        raise RuntimeError(tr("error_winget_not_found"))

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
        raise RuntimeError(tr("error_tesseract_not_found_after_install"))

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
        raise RuntimeError(tr("error_local_tesseract_copy_failed"))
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
            result["language"] = normalize_language(str(result.get("language", "en")))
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
        self.files = self._sort_file_paths([Path(raw) for raw in files])
        self.settings = _load()
        self._language = normalize_language(str(self.settings.get("language", "en")))
        self.settings["language"] = self._language
        self._file_order_customized = False
        self._file_drag_index: int | None = None
        self._suspend_file_select = False
        self._tesseract_install_button: tk.Button | None = None
        self._tooltips: list[tuple[str, Tooltip]] = []
        self._preview_after_id: str | None = None
        self._preview_poll_id: str | None = None
        self._preview_token = 0
        self._preview_loading = False
        self._preview_results: queue.Queue[tuple[int, Path, Image.Image | None, str, int | None, str | None]] = queue.Queue()
        self._run_poll_id: str | None = None
        self._run_active = False
        self._current_processing_file: Path | None = None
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
        self._language_name_to_code = {get_language_name(code): code for code, _name in LANGUAGE_OPTIONS}
        self.title(self._tr("window_title"))
        self.configure(bg="#dfe4ea")
        self._build()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.minsize(1200, 780)
        try:
            self.state("zoomed")
        except tk.TclError:
            self.geometry("1440x920")
        self._apply_language()
        self._initialize_file_list()

    def _tr(self, key: str, **kwargs: object) -> str:
        return translate(self._language, key, **kwargs)

    def _sort_file_paths(self, paths: list[Path]) -> list[Path]:
        return sorted(paths, key=lambda path: (path.name.casefold(), str(path).casefold()))

    def _update_file_info_label(self) -> None:
        if self.files:
            self._file_info_label.configure(text=self._tr("files_info_count", count=len(self.files)))
        else:
            self._file_info_label.configure(text=self._tr("files_info_empty"))

    def _refresh_file_listbox(self, selected_path: Path | None = None) -> None:
        if selected_path is None and self._selected_file in self.files:
            selected_path = self._selected_file

        self._suspend_file_select = True
        try:
            self._file_list.delete(0, tk.END)
            for path in self.files:
                self._file_list.insert(tk.END, path.name)

            self._file_list.selection_clear(0, tk.END)
            if not self.files:
                return

            if selected_path not in self.files:
                selected_path = self.files[0]

            index = self.files.index(selected_path)
            self._file_list.selection_set(index)
            self._file_list.activate(index)
            self._file_list.see(index)
        finally:
            self._suspend_file_select = False

    def _get_pdf_anchor_file(self) -> Path | None:
        if self._selected_file in self.files:
            return self._selected_file
        if self.files:
            return self.files[0]
        return None

    def _add_new_paths(self, new_paths: list[Path]) -> None:
        if not new_paths:
            return

        selected_path = self._selected_file
        if self._file_order_customized:
            self.files.extend(self._sort_file_paths(new_paths))
        else:
            self.files = self._sort_file_paths([*self.files, *new_paths])

        self._refresh_file_listbox(selected_path)
        self._update_file_info_label()
        if selected_path is None and self.files:
            self._set_selected_file(self.files[0])

    def _refresh_tooltips(self) -> None:
        for key, tooltip in self._tooltips:
            tooltip.text = get_tooltip(self._language, key)

    def _apply_language(self) -> None:
        current_format = self._fmt_key()
        self.title(self._tr("window_title"))
        self._file_header_label.configure(text=self._tr("files_header"))
        self._update_file_info_label()
        self._add_files_button.configure(text=self._tr("add_files"))
        self._add_folder_button.configure(text=self._tr("add_folder"))
        self._clear_files_button.configure(text=self._tr("clear_list"))
        self._settings_header_label.configure(text=self._tr("settings_header"))
        self._side_label.configure(text=self._tr("longest_side"))
        self._format_label_widget.configure(text=self._tr("format"))
        self._white_label.configure(text=self._tr("white_threshold"))
        self._suffix_label.configure(text=self._tr("output_suffix"))
        self._combine_check.configure(text=self._tr("combine_pdf"))
        self._ocr_check.configure(text=self._tr("ocr_pdf"))
        self._open_result_check.configure(text=self._tr("open_result"))
        self._ocr_note_label.configure(text=self._tr("ocr_note"))
        if self._tesseract_install_button is not None:
            self._tesseract_install_button.configure(text=self._tr("install_tesseract"))
        self._run_button.configure(text=self._tr("run"))
        self._cancel_button.configure(text=self._tr("close"))
        self._preview_note_label.configure(text=self._tr("preview_note"))
        self._zoom_label.configure(text=self._tr("zoom"))
        self._language_label.configure(text=self._tr("language"))
        self._language_var.set(get_language_name(self._language))
        self._format_combo.configure(values=[get_format_label(self._language, key) for key in FORMAT_KEYS])
        self._format_var.set(get_format_label(self._language, current_format))
        if self._selected_file is None:
            self._preview_title_var.set(self._tr("preview_no_file"))
            if not self.files:
                self._selected_path_var.set(self._tr("files_none_available"))
        self._refresh_tooltips()
        self._update_hint()
        self._update_value_labels()
        self._render_canvas()

    def _build(self) -> None:
        self.columnconfigure(0, weight=0, minsize=420)
        self.columnconfigure(1, weight=1)
        self.rowconfigure(0, weight=1, minsize=360)
        self.rowconfigure(1, weight=0)

        file_frame = tk.Frame(self, bg="#eef2f6", bd=1, relief="solid")
        file_frame.grid(row=0, column=0, sticky="nsew", padx=(12, 8), pady=(12, 8))
        file_frame.columnconfigure(0, weight=1)
        file_frame.rowconfigure(1, weight=1)
        self._build_file_frame(file_frame)

        control_frame = tk.Frame(self, bg="#f7f9fb", bd=1, relief="solid")
        control_frame.grid(row=1, column=0, sticky="ew", padx=(12, 8), pady=(0, 12))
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
        self._file_header_label = tk.Label(
            parent,
            text=self._tr("files_header"),
            font=("Segoe UI Semibold", 11),
            bg="#eef2f6",
        )
        self._file_header_label.grid(row=0, column=0, sticky="w", padx=12, pady=(10, 4))

        self._file_info_label = tk.Label(parent, text="", font=("Segoe UI", 9), fg="#4f5d6b", bg="#eef2f6")
        self._file_info_label.grid(row=0, column=1, sticky="e", padx=12, pady=(10, 4))

        list_frame = tk.Frame(parent, bg="#eef2f6")
        list_frame.grid(row=1, column=0, columnspan=2, sticky="nsew", padx=12, pady=(0, 4))
        list_frame.columnconfigure(0, weight=1)
        list_frame.rowconfigure(0, weight=1)

        self._file_list = tk.Listbox(
            list_frame,
            activestyle="dotbox",
            exportselection=False,
            height=14,
            font=("Segoe UI", 10),
            selectbackground="#2f6fed",
            selectforeground="#ffffff",
        )
        self._file_list.grid(row=0, column=0, sticky="nsew")
        scrollbar = tk.Scrollbar(list_frame, orient="vertical", command=self._file_list.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        self._file_list.configure(yscrollcommand=scrollbar.set)
        self._file_list.bind("<<ListboxSelect>>", self._on_file_selected)
        self._file_list.bind("<ButtonPress-1>", self._on_file_press, add="+")
        self._file_list.bind("<B1-Motion>", self._on_file_drag, add="+")
        self._file_list.bind("<ButtonRelease-1>", self._on_file_drag_release, add="+")

        btn_frame = tk.Frame(parent, bg="#eef2f6")
        btn_frame.grid(row=2, column=0, columnspan=2, sticky="ew", padx=12, pady=(2, 4))
        self._add_files_button = tk.Button(
            btn_frame,
            text=self._tr("add_files"),
            command=self._add_files,
            width=20,
        )
        self._add_files_button.pack(side="left", padx=(0, 6))
        self._add_folder_button = tk.Button(
            btn_frame,
            text=self._tr("add_folder"),
            command=self._add_folder,
            width=20,
        )
        self._add_folder_button.pack(side="left", padx=(0, 6))
        self._clear_files_button = tk.Button(
            btn_frame,
            text=self._tr("clear_list"),
            command=self._clear_files,
            width=12,
        )
        self._clear_files_button.pack(side="right")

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
        self._settings_header_label = tk.Label(
            parent,
            text=self._tr("settings_header"),
            font=("Segoe UI Semibold", 12),
            bg="#f7f9fb",
        )
        self._settings_header_label.grid(row=row, column=0, columnspan=3, sticky="w", padx=14, pady=(14, 10))
        row += 1

        self._side_label = tk.Label(parent, text=self._tr("longest_side"), bg="#f7f9fb")
        self._side_label.grid(row=row, column=0, sticky="w", padx=(14, 10), pady=6)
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
        self._add_tooltip("longest_side", self._side_label, side_spin)
        row += 1

        self._format_label_widget = tk.Label(parent, text=self._tr("format"), bg="#f7f9fb")
        self._format_label_widget.grid(row=row, column=0, sticky="w", padx=(14, 10), pady=6)
        self._format_var = tk.StringVar(value=get_format_label(self._language, str(self.settings["format"])))
        self._format_combo = ttk.Combobox(
            parent,
            textvariable=self._format_var,
            values=[get_format_label(self._language, key) for key in FORMAT_KEYS],
            state="readonly",
            width=31,
        )
        self._format_combo.grid(row=row, column=1, columnspan=2, sticky="ew", padx=(0, 14), pady=6)
        self._format_combo.bind("<<ComboboxSelected>>", self._on_format_changed)
        self._add_tooltip("format", self._format_label_widget, self._format_combo)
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

        self._white_label = tk.Label(parent, text=self._tr("white_threshold"), bg="#f7f9fb")
        self._white_label.grid(row=row, column=0, sticky="w", padx=(14, 10), pady=6)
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
        self._add_tooltip("white_threshold", self._white_label, white_scale, self._white_value_label)
        row += 1

        self._suffix_label = tk.Label(parent, text=self._tr("output_suffix"), bg="#f7f9fb")
        self._suffix_label.grid(row=row, column=0, sticky="w", padx=(14, 10), pady=6)
        self._suffix_var = tk.StringVar(value=str(self.settings["output_suffix"]))
        suffix_entry = tk.Entry(parent, textvariable=self._suffix_var)
        suffix_entry.grid(row=row, column=1, columnspan=2, sticky="ew", padx=(0, 14), pady=6)
        suffix_entry.bind("<KeyRelease>", self._on_setting_changed)
        self._add_tooltip("output_suffix", self._suffix_label, suffix_entry)
        row += 1

        separator = ttk.Separator(parent, orient="horizontal")
        separator.grid(row=row, column=0, columnspan=3, sticky="ew", padx=14, pady=(10, 10))
        row += 1

        self._combine_pdf_var = tk.BooleanVar(value=bool(self.settings["combine_pdf"]))
        self._combine_check = tk.Checkbutton(
            parent,
            text=self._tr("combine_pdf"),
            variable=self._combine_pdf_var,
            command=self._on_pdf_option_changed,
            bg="#f7f9fb",
            anchor="w",
            justify="left",
            wraplength=360,
        )
        self._combine_check.grid(row=row, column=0, columnspan=3, sticky="w", padx=14, pady=(0, 6))
        self._add_tooltip("combine_pdf", self._combine_check)
        row += 1

        self._ocr_pdf_var = tk.BooleanVar(value=bool(self.settings["ocr_pdf"]))
        self._ocr_check = tk.Checkbutton(
            parent,
            text=self._tr("ocr_pdf"),
            variable=self._ocr_pdf_var,
            command=self._on_pdf_option_changed,
            bg="#f7f9fb",
            anchor="w",
            justify="left",
            wraplength=360,
        )
        self._ocr_check.grid(row=row, column=0, columnspan=3, sticky="w", padx=14, pady=(0, 6))
        self._add_tooltip("ocr_pdf", self._ocr_check)
        row += 1



        self._ocr_note_label = tk.Label(
            parent,
            text=self._tr("ocr_note"),
            font=("Segoe UI", 8),
            bg="#f7f9fb",
            fg="#5a6773",
            justify="left",
            wraplength=360,
        )
        self._ocr_note_label.grid(row=row, column=0, columnspan=3, sticky="w", padx=14, pady=(0, 8))
        row += 1
        self._update_pdf_option_states()

        self._open_result_var = tk.BooleanVar(value=bool(self.settings.get("open_result", False)))
        self._open_result_check = tk.Checkbutton(
            parent,
            text=self._tr("open_result"),
            variable=self._open_result_var,
            command=self._on_setting_changed,
            bg="#f7f9fb",
            anchor="w",
            justify="left",
            wraplength=360,
        )
        self._open_result_check.grid(row=row, column=0, columnspan=3, sticky="w", padx=14, pady=(0, 10))
        self._add_tooltip("open_result", self._open_result_check)
        row += 1

        if _find_tesseract() is None:
            self._tesseract_install_button = tk.Button(
                parent,
                text=self._tr("install_tesseract"),
                command=self._install_local_tesseract,
                width=35,
            )
            self._tesseract_install_button.grid(row=row, column=0, columnspan=3, sticky="w", padx=14, pady=(0, 10))
            row += 1

        parent.rowconfigure(row, weight=1)

        button_frame = tk.Frame(parent, bg="#f7f9fb")
        button_frame.grid(row=row + 1, column=0, columnspan=3, sticky="ew", padx=14, pady=(8, 14))
        button_frame.columnconfigure(1, weight=1)

        self._progress_frame = tk.Frame(button_frame, bg="#f7f9fb")
        self._progress_frame.grid(row=0, column=0, columnspan=3, sticky="ew", pady=(0, 8))
        self._progress_frame.grid_remove()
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

        language_frame = tk.Frame(button_frame, bg="#f7f9fb")
        language_frame.grid(row=1, column=0, sticky="w")
        self._language_label = tk.Label(language_frame, text=self._tr("language"), bg="#f7f9fb", fg="#4f5d6b")
        self._language_label.grid(row=0, column=0, sticky="w", padx=(0, 6))
        self._language_var = tk.StringVar(value=get_language_name(self._language))
        self._language_combo = ttk.Combobox(
            language_frame,
            textvariable=self._language_var,
            values=[name for _code, name in LANGUAGE_OPTIONS],
            state="readonly",
            width=12,
        )
        self._language_combo.grid(row=0, column=1, sticky="w")
        self._language_combo.bind("<<ComboboxSelected>>", self._on_language_changed)

        self._button_box = tk.Frame(button_frame, bg="#f7f9fb")
        self._button_box.grid(row=1, column=2, sticky="e")
        self._run_button = tk.Button(self._button_box, text=self._tr("run"), command=self._run, width=16)
        self._run_button.pack(side="left", padx=(0, 8))
        self._cancel_button = tk.Button(self._button_box, text=self._tr("close"), command=self._on_close, width=12)
        self._cancel_button.pack(side="left")

        self._update_hint()
        self._update_value_labels()

    def _build_preview_frame(self, parent: tk.Frame) -> None:
        header = tk.Frame(parent, bg="#1d232a")
        header.grid(row=0, column=0, sticky="ew", padx=14, pady=(12, 6))
        header.columnconfigure(0, weight=1)
        header.columnconfigure(1, weight=0)

        self._preview_title_var = tk.StringVar(value=self._tr("preview_no_file"))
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
        self._preview_status_var = tk.StringVar(value=self._tr("preview_status_original"))
        tk.Label(
            header_right,
            textvariable=self._preview_status_var,
            bg="#1d232a",
            fg="#9fb4c9",
            font=("Segoe UI", 10),
            anchor="e",
            justify="right",
        ).grid(row=0, column=0, sticky="e")
        self._preview_stats_var = tk.StringVar(value=self._tr("preview_stats_none"))
        tk.Label(
            header_right,
            textvariable=self._preview_stats_var,
            bg="#1d232a",
            fg="#d7e2ec",
            font=("Segoe UI", 10),
            anchor="e",
            justify="right",
        ).grid(row=1, column=0, sticky="e")

        self._preview_note_label = tk.Label(
            parent,
            text=self._tr("preview_note"),
            bg="#1d232a",
            fg="#9fb4c9",
            justify="left",
            wraplength=900,
        )
        self._preview_note_label.grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 8))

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
        self._zoom_label = tk.Label(zoom_box, text=self._tr("zoom"), bg="#1d232a", fg="#9fb4c9")
        self._zoom_label.grid(row=0, column=0, sticky="e", padx=(0, 6))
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
        self._add_tooltip("zoom_factor", self._zoom_label, zoom_scale, self._zoom_value_label)

    def _add_tooltip(self, key: str, *widgets: tk.Widget) -> None:
        for widget in widgets:
            self._tooltips.append((key, Tooltip(widget, get_tooltip(self._language, key))))

    def _add_files(self) -> None:
        paths = filedialog.askopenfilenames(
            title=self._tr("select_images"),
            filetypes=[
                (self._tr("filetype_images"), "*.jpg *.jpeg *.png *.tif *.tiff *.bmp *.webp"),
                (self._tr("filetype_all"), "*.*"),
            ],
        )
        if not paths:
            return
        existing = {p for p in self.files}
        new_paths = [Path(p) for p in paths if Path(p) not in existing]
        self._add_new_paths(new_paths)

    def _add_folder(self) -> None:
        folder = filedialog.askdirectory(title=self._tr("select_folder"))
        if not folder:
            return
        folder_path = Path(folder)
        extensions = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".webp"}
        existing = {p for p in self.files}
        new_paths = sorted(
            p for p in folder_path.iterdir()
            if p.is_file() and p.suffix.lower() in extensions and p not in existing
        )
        self._add_new_paths(new_paths)
        if not new_paths:
            messagebox.showinfo(self._tr("folder_info_title"), self._tr("folder_no_new_images", folder=folder_path))

    def _clear_files(self) -> None:
        if self._run_active:
            return
        self.files.clear()
        self._file_order_customized = False
        self._file_drag_index = None
        self._file_list.delete(0, tk.END)
        self._selected_file = None
        self._selected_original = None
        self._selected_original_size = 0
        self._selected_preview = None
        self._selected_preview_codec = ""
        self._selected_preview_size = 0
        self._selected_path_var.set("")
        self._preview_title_var.set(self._tr("preview_no_file"))
        self._update_file_info_label()
        self._render_canvas()

    def _initialize_file_list(self) -> None:
        self._refresh_file_listbox()
        self._update_file_info_label()
        if self.files:
            self._set_selected_file(self.files[0])
        else:
            self._selected_path_var.set(self._tr("files_none_available"))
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
            self._preview_status_var.set(self._tr("preview_status_failed", error=exc))
            messagebox.showerror(self._tr("image_error_title"), f"{path}\n\n{exc}")
        self._schedule_preview_refresh(delay=0)

    def _collect_settings(self, show_errors: bool) -> dict[str, object] | None:
        try:
            longest_side = int(self._side_var.get())
        except ValueError:
            if show_errors:
                messagebox.showerror(self._tr("error_title"), self._tr("invalid_longest_side"))
            return None

        if longest_side < 100:
            if show_errors:
                messagebox.showerror(self._tr("error_title"), self._tr("min_longest_side"))
            return None

        white_threshold = int(self._white_threshold_var.get())
        if not 175 <= white_threshold <= 255:
            if show_errors:
                messagebox.showerror(self._tr("error_title"), self._tr("invalid_white_threshold"))
            return None

        output_suffix = self._suffix_var.get().strip() or "_optimized"
        settings: dict[str, object] = {
            "longest_side": longest_side,
            "format": self._fmt_key(),
            "combine_pdf": bool(self._combine_pdf_var.get()),
            "ocr_pdf": bool(self._ocr_pdf_var.get()),
            "open_result": bool(self._open_result_var.get()),
            "white_threshold": white_threshold,
            "output_suffix": output_suffix,
            "zoom_factor": float(self._zoom_factor_var.get()),
            "language": self._language,
        }
        return settings

    def _build_pipeline_params(self, settings: dict[str, object]) -> optimizer.PipelineParams:
        return replace(
            optimizer.PipelineParams(),
            white_threshold=int(settings["white_threshold"]),
        )

    def _fmt_key(self) -> str:
        value = self._format_var.get()
        return get_format_key(self._language, value)

    def _update_hint(self) -> None:
        self._hint_var.set(get_format_hint(self._language, self._fmt_key()))

    def _update_value_labels(self) -> None:
        self._white_value_label.configure(text=str(self._white_threshold_var.get()))
        if hasattr(self, "_zoom_value_label"):
            self._zoom_value_label.configure(text=f"{self._zoom_factor_var.get():.1f}x")

    def _set_run_active(self, active: bool) -> None:
        self._run_active = active
        if not active:
            self._current_processing_file = None
        self._run_button.configure(state="disabled" if active else "normal")
        self._cancel_button.configure(state="disabled" if active else "normal")
        if active and not self._progress_frame.winfo_manager():
            self._progress_frame.grid(row=0, column=0, columnspan=3, sticky="ew", pady=(0, 8))
        if not active and self._progress_frame.winfo_manager():
            self._progress_frame.grid_remove()

    def _update_run_progress(self, fraction: float, message: str) -> None:
        if not self._progress_frame.winfo_manager():
            self._progress_frame.grid(row=0, column=0, columnspan=3, sticky="ew", pady=(0, 8))
        self._progress_value_var.set(max(0.0, min(100.0, fraction * 100.0)))
        self._progress_status_var.set(message)

    def _show_processing_file(self, path: Path) -> None:
        self._current_processing_file = path
        self._selected_file = path
        self._selected_preview = None
        self._selected_preview_codec = ""
        self._selected_preview_size = 0
        self._preview_loading = False
        self._preview_title_var.set(path.name)
        self._selected_path_var.set(str(path))
        self._selected_original_size = path.stat().st_size if path.exists() else 0
        try:
            self._selected_original = self._load_image(path)
            self._preview_status_var.set(self._tr("preview_status_processing"))
            if path in self.files:
                index = self.files.index(path)
                self._file_list.selection_clear(0, tk.END)
                self._file_list.selection_set(index)
                self._file_list.activate(index)
                self._file_list.see(index)
            self._render_canvas()
        except Exception as exc:
            self._selected_original = None
            self._preview_status_var.set(self._tr("preview_status_failed", error=exc))

    def _clear_processing_file(self) -> None:
        self._current_processing_file = None
        self._render_canvas()

    def _open_result_target(self, target: Path | None) -> None:
        if target is None or not target.exists():
            return
        try:
            os.startfile(str(target))
        except AttributeError:
            subprocess.Popen(["explorer", str(target)])
        except OSError as exc:
            messagebox.showerror(self._tr("error_title"), self._tr("open_result_failed", error=exc))

    def _play_completion_sound(self) -> None:
        try:
            if winsound is not None:
                winsound.MessageBeep(winsound.MB_ICONASTERISK)
            else:
                self.bell()
        except Exception:
            with contextlib.suppress(Exception):
                self.bell()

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
        self._update_pdf_option_states()

    def _update_pdf_option_states(self) -> None:
        return

    def _on_language_changed(self, _event: object = None) -> None:
        new_language = self._language_name_to_code.get(self._language_var.get(), "en")
        if new_language == self._language:
            return
        self._language = normalize_language(new_language)
        self.settings["language"] = self._language
        self._apply_language()
        snapshot = self._collect_settings(show_errors=False)
        if snapshot is None:
            snapshot = dict(DEFAULTS)
            snapshot["language"] = self._language
        _save(snapshot)

    def _install_local_tesseract(self) -> None:
        if self._tesseract_install_button is not None:
            self._tesseract_install_button.configure(state="disabled")
        self.update_idletasks()

        try:
            local_tesseract = _ensure_local_tesseract(self._tr)
        except subprocess.CalledProcessError as exc:
            if self._tesseract_install_button is not None:
                self._tesseract_install_button.configure(state="normal")
            messagebox.showerror(
                self._tr("tesseract_install_failed_title"),
                self._tr("tesseract_install_failed_code", code=exc.returncode),
            )
            return
        except Exception as exc:
            if self._tesseract_install_button is not None:
                self._tesseract_install_button.configure(state="normal")
            messagebox.showerror(self._tr("tesseract_install_failed_title"), str(exc))
            return

        if self._tesseract_install_button is not None:
            self._tesseract_install_button.destroy()
            self._tesseract_install_button = None
        messagebox.showinfo(
            self._tr("tesseract_installed_title"),
            self._tr("tesseract_installed_body", path=local_tesseract),
        )

    def _on_file_selected(self, _event: object = None) -> None:
        if self._suspend_file_select:
            return
        selection = self._file_list.curselection()
        if not selection:
            return
        self._set_selected_file(self.files[int(selection[0])])

    def _on_file_press(self, event: tk.Event[tk.Widget]) -> None:
        if self._run_active or not self.files:
            return
        index = self._file_list.nearest(event.y)
        if not 0 <= index < len(self.files):
            self._file_drag_index = None
            return

        self._file_drag_index = index
        selected_path = self.files[index]

        self._suspend_file_select = True
        try:
            self._file_list.selection_clear(0, tk.END)
            self._file_list.selection_set(index)
            self._file_list.activate(index)
        finally:
            self._suspend_file_select = False

        if self._selected_file != selected_path:
            self._set_selected_file(selected_path)

    def _on_file_drag(self, event: tk.Event[tk.Widget]) -> None:
        if self._run_active or self._file_drag_index is None or len(self.files) < 2:
            return

        target_index = max(0, min(self._file_list.nearest(event.y), len(self.files) - 1))
        if target_index == self._file_drag_index:
            return

        dragged_path = self.files.pop(self._file_drag_index)
        self.files.insert(target_index, dragged_path)
        self._file_drag_index = target_index
        self._file_order_customized = True
        self._refresh_file_listbox(dragged_path)
        self._selected_file = dragged_path
        self._preview_title_var.set(dragged_path.name)
        self._selected_path_var.set(str(dragged_path))

    def _on_file_drag_release(self, _event: object = None) -> None:
        self._file_drag_index = None

    def _schedule_preview_refresh(self, delay: int = 250) -> None:
        if self._preview_after_id is not None:
            self.after_cancel(self._preview_after_id)
            self._preview_after_id = None

        self._update_value_labels()

        if self._selected_original is None:
            self._render_canvas()
            return

        self._preview_loading = True
        self._preview_status_var.set(self._tr("preview_status_loading"))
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
            self._preview_status_var.set(self._tr("preview_status_waiting"))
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
            self._preview_status_var.set(self._tr("preview_status_failed", error=error_message))
            self._render_canvas()
            return

        self._selected_preview = preview_image
        self._selected_preview_codec = codec_name
        self._selected_preview_size = int(preview_size or 0)
        self._preview_status_var.set(self._tr("preview_status_preview", codec=codec_name))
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
            self._preview_stats_var.set(self._tr("preview_stats_file", size=original_kib))
        else:
            self._preview_stats_var.set(self._tr("preview_stats_none"))

        if self._selected_original is None:
            self._preview_status_var.set(self._tr("preview_no_file"))
            return
        if self._show_original_override:
            self._preview_status_var.set(self._tr("preview_status_original_hold"))
            return
        if self._preview_loading:
            self._preview_status_var.set(self._tr("preview_status_loading"))
            return
        if self._run_active and self._current_processing_file is not None and self._selected_file == self._current_processing_file:
            self._preview_status_var.set(self._tr("preview_status_processing"))
            return
        if self._selected_preview is not None:
            savings = 0.0
            if self._selected_original_size > 0:
                savings = 100.0 * (1.0 - (self._selected_preview_size / self._selected_original_size))
            self._preview_stats_var.set(
                self._tr(
                    "preview_stats_full",
                    original=original_kib,
                    preview=self._selected_preview_size / 1024,
                    savings=savings,
                )
            )
            self._preview_status_var.set(self._tr("preview_status_preview", codec=self._selected_preview_codec))
            return
        self._preview_status_var.set(self._tr("preview_status_original"))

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
                text=self._tr("canvas_no_image"),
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
                self._tr("run_active_title"),
                self._tr("run_active_body"),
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
            open_result=bool(settings.get("open_result", False)),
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
            elif event_type == "current_file":
                if isinstance(payload, str) and payload:
                    self._show_processing_file(Path(payload))
                else:
                    self._clear_processing_file()
            elif event_type == "done":
                self._set_run_active(False)
                self._update_run_progress(1.0, self._tr("progress_complete"))
                summary = payload if isinstance(payload, dict) else {}
                self._clear_processing_file()
                self._play_completion_sound()
                open_target = summary.get("open_target")
                if isinstance(open_target, str) and open_target:
                    self._open_result_target(Path(open_target))
            elif event_type == "error":
                self._set_run_active(False)
                self._update_run_progress(0.0, self._tr("progress_failed"))
                messagebox.showerror(self._tr("error_title"), str(payload))

        if self._run_active or not self._run_results.empty():
            self._run_poll_id = self.after(80, self._poll_run_results)

    def _run_worker(self, settings: dict[str, object], pdf_anchor_file: Path | None) -> None:
        try:
            args = self._build_run_args(settings)
            params = self._build_pipeline_params(settings)
            total_units = len(self.files) + int(bool(self.files) and (args.combine_pdf or args.ocr_pdf)) + int(args.ocr_pdf)
            total_units = max(total_units, 1)
            output_paths: list[Path] = []
            worker_count = optimizer.parallel_worker_count(len(self.files))

            if worker_count > 1 and len(self.files) > 1:
                self._run_results.put(("current_file", "", None))

                def batch_progress(fraction: float, message: str) -> None:
                    overall = (max(0.0, min(1.0, fraction)) * len(self.files)) / total_units
                    self._run_results.put(("progress", overall, message))

                summaries = optimizer.process_files_batch(self.files, args, params, progress_callback=batch_progress)
                output_paths = [Path(str(summary["output"])) for summary in summaries]
            else:
                summaries: list[dict[str, object]] = []
                for index, source_path in enumerate(self.files):
                    prefix = f"[{index + 1}/{len(self.files)}] "
                    self._run_results.put(("current_file", str(source_path), None))

                    def per_file_progress(fraction: float, message: str, *, task_index: int = index, label_prefix: str = prefix) -> None:
                        overall = (task_index + max(0.0, min(1.0, fraction))) / total_units
                        self._run_results.put(("progress", overall, label_prefix + message))

                    summary = optimizer.process_file(source_path, args, params, progress_callback=per_file_progress)
                    summaries.append(summary)
                    output_paths.append(Path(str(summary["output"])))

            next_task = len(self.files)
            open_target: Path | None = output_paths[0].parent if output_paths else None
            if output_paths and (args.combine_pdf or args.ocr_pdf):
                pdf_anchor = pdf_anchor_file if pdf_anchor_file is not None else self.files[0]
                self._run_results.put(("current_file", "", None))
                self._run_results.put(("progress", next_task / total_units, self._tr("progress_combined_pdf")))
                combined_pdf = optimizer.build_reference_pdf_path(
                    pdf_anchor,
                    temporary_suffix="_base" if args.ocr_pdf else "",
                )
                optimizer.combine_images_to_pdf(output_paths, combined_pdf)
                open_target = combined_pdf
                next_task += 1
                self._run_results.put((
                    "progress",
                    next_task / total_units,
                    self._tr("progress_pdf_created", name=combined_pdf.name),
                ))

                if args.ocr_pdf:
                    progress_key = "progress_ocr_pdf"
                    created_key = "progress_ocr_pdf_created"
                    self._run_results.put(("current_file", "", None))
                    self._run_results.put(("progress", next_task / total_units, self._tr(progress_key)))
                    ocr_pdf = optimizer.build_reference_pdf_path(pdf_anchor)
                    optimizer.combine_images_to_ocr_pdf(output_paths, ocr_pdf, args.ocr_lang, base_pdf_path=combined_pdf)
                    open_target = optimizer.cleanup_pipeline_outputs(output_paths, combined_pdf=combined_pdf, ocr_pdf=ocr_pdf) or ocr_pdf
                    next_task += 1
                    self._run_results.put((
                        "progress",
                        next_task / total_units,
                        self._tr(created_key, name=ocr_pdf.name),
                    ))
                else:
                    open_target = optimizer.cleanup_pipeline_outputs(output_paths, combined_pdf=combined_pdf) or combined_pdf

            self._run_results.put((
                "done",
                {
                    "combine_pdf": bool(settings["combine_pdf"]),
                    "ocr_pdf": bool(settings["ocr_pdf"]),
                    "open_target": str(open_target) if bool(settings.get("open_result", False)) and open_target is not None else "",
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
            messagebox.showerror(self._tr("error_title"), self._tr("no_files"))
            return

        if bool(settings["ocr_pdf"]) and _find_tesseract() is None:
            messagebox.showerror(
                self._tr("ocr_unavailable_title"),
                self._tr("ocr_unavailable_body"),
            )
            return

        _save(settings)

        self._run_results = queue.Queue()
        self._set_run_active(True)
        self._update_run_progress(0.0, self._tr("progress_starting"))
        self._ensure_run_polling()
        pdf_anchor_file = self._get_pdf_anchor_file()
        threading.Thread(target=self._run_worker, args=(settings, pdf_anchor_file), daemon=True).start()


def main() -> None:
    multiprocessing.freeze_support()
    files = sys.argv[1:]
    App(files).mainloop()


if __name__ == "__main__":
    main()