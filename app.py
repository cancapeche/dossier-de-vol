"""Dossier de vol — interface graphique.

Saisir le trajet (codes OACI), choisir les options, cliquer sur « Générer » :
l'application interroge SOFIA-Briefing, Météo-France et le SIA via le moteur
sofia_briefing.py, assemble un seul PDF et le dépose dans Téléchargements.
Le bouton en haut à droite vérifie et installe les mises à jour GitHub.
"""

from __future__ import annotations

import json
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import traceback
import webbrowser
from datetime import datetime, timezone
from pathlib import Path
from tkinter import messagebox

import customtkinter as ctk

import sofia_briefing as engine
import updater
from version import APP_NAME, __version__

# --------------------------------------------------------------------------
# Thème
# --------------------------------------------------------------------------

ACCENT = "#2f7fd6"
ACCENT_HOVER = "#2468b3"
OK_COLOR = "#2fb36d"
ERR_COLOR = "#e5534b"
WARN_COLOR = "#d9a43a"
MUTED = ("#5b6472", "#9aa4b2")
CARD = ("#ffffff", "#1d232c")
BG = ("#eef1f5", "#13171d")

SECTIONS = [
    ("notam", "NOTAM trajet", "skip_notam"),
    ("meteo", "Météo trajet", "skip_meteo"),
    ("opmet", "OPMET (METAR/TAF)", "skip_opmet"),
    ("temsi", "TEMSI / WINTEM", "skip_temsi"),
    ("vac", "Cartes VAC", "skip_vac"),
]
SEG_STYLE = dict(selected_color=ACCENT, selected_hover_color=ACCENT_HOVER,
                 unselected_color=("#d5dbe3", "#2b323c"), unselected_hover_color=("#c3ccd7", "#36404c"),
                 text_color=("#16202b", "#e6e9ee"))
TRAFFIC = {"VFR": "V", "VFR + IFR": "VI", "IFR": "I"}

LINE_RE = re.compile(r"^(?P<name>[^:\n]{2,48}): (?P<st>OK|ECHEC)\b\s*(?:->|—)?\s*(?P<detail>.*)$")


def resource(rel: str) -> Path:
    """Chemin d'un fichier embarqué (fonctionne aussi dans l'exe)."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / rel


def settings_path() -> Path:
    root = Path(os.environ.get("APPDATA") or Path.home() / ".config")
    d = root / "DossierDeVol"
    d.mkdir(parents=True, exist_ok=True)
    return d / "settings.json"


def load_settings() -> dict:
    try:
        return json.loads(settings_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_settings(data: dict) -> None:
    try:
        settings_path().write_text(json.dumps(data, indent=2), encoding="utf-8")
    except OSError:
        pass


def open_path(p: Path, select: bool = False) -> None:
    try:
        if sys.platform == "win32":
            if select:
                subprocess.Popen(["explorer", "/select,", str(p)])
            else:
                os.startfile(str(p))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R" if select else "", str(p)])
        else:
            subprocess.Popen(["xdg-open", str(p.parent if select else p)])
    except OSError:
        pass


class QueueWriter:
    """Remplace stdout/stderr pendant la génération : chaque ligne écrite par
    le moteur est envoyée à l'interface."""

    def __init__(self, q: queue.Queue, kind: str):
        self.q, self.kind, self.buf = q, kind, ""

    def write(self, s: str) -> int:
        self.buf += s
        while "\n" in self.buf:
            line, self.buf = self.buf.split("\n", 1)
            self.q.put((self.kind, line))
        return len(s)

    def flush(self) -> None:
        if self.buf:
            self.q.put((self.kind, self.buf))
            self.buf = ""


# --------------------------------------------------------------------------
# Application
# --------------------------------------------------------------------------

class App(ctk.CTk):
    def __init__(self) -> None:
        super().__init__()
        self.settings = load_settings()
        ctk.set_appearance_mode(self.settings.get("theme", "dark"))

        self.title(f"{APP_NAME} {__version__}")
        self.geometry("1040x700")
        self.minsize(900, 620)
        self.configure(fg_color=BG)
        self._set_icon()

        self.q: queue.Queue = queue.Queue()
        self.worker: threading.Thread | None = None
        self.deliverable: Path | None = None
        self.release: updater.Release | None = None
        self.expected_steps = 1
        self.done_steps = 0

        self.f_title = ctk.CTkFont(size=22, weight="bold")
        self.f_h2 = ctk.CTkFont(size=15, weight="bold")
        self.f_body = ctk.CTkFont(size=13)
        self.f_small = ctk.CTkFont(size=12)
        self.f_route = ctk.CTkFont(size=20, weight="bold")

        self.grid_columnconfigure(0, weight=0, minsize=410)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(1, weight=1)

        self._build_header()
        self._build_form()
        self._build_progress()

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(100, self._poll)
        self.after(800, lambda: self._check_update(silent=True))

    # ---------------------------------------------------------------- UI
    def _set_icon(self) -> None:
        try:
            if sys.platform == "win32":
                self.iconbitmap(str(resource("assets/icon.ico")))
            else:
                from tkinter import PhotoImage
                self._icon_img = PhotoImage(file=str(resource("assets/icon.png")))
                self.iconphoto(True, self._icon_img)
        except Exception:
            pass

    def _card(self, parent, **grid) -> ctk.CTkFrame:
        f = ctk.CTkFrame(parent, fg_color=CARD, corner_radius=14)
        f.grid(**grid)
        return f

    def _build_header(self) -> None:
        h = ctk.CTkFrame(self, fg_color="transparent")
        h.grid(row=0, column=0, columnspan=2, sticky="ew", padx=22, pady=(18, 8))
        h.grid_columnconfigure(1, weight=1)

        try:
            from PIL import Image
            logo = ctk.CTkImage(Image.open(resource("assets/icon.png")), size=(42, 42))
            ctk.CTkLabel(h, image=logo, text="").grid(row=0, column=0, rowspan=2, padx=(0, 12))
        except Exception:
            pass
        ctk.CTkLabel(h, text=APP_NAME, font=self.f_title).grid(row=0, column=1, sticky="w")
        ctk.CTkLabel(h, text="NOTAM · météo · cartes TEMSI/WINTEM · VAC — SOFIA, Météo-France, SIA",
                     font=self.f_small, text_color=MUTED).grid(row=1, column=1, sticky="w")

        right = ctk.CTkFrame(h, fg_color="transparent")
        right.grid(row=0, column=2, rowspan=2, sticky="e")
        self.theme_btn = ctk.CTkButton(
            right, text="☀" if ctk.get_appearance_mode() == "Dark" else "☾", width=38, height=34,
            fg_color=CARD, text_color=("#1d232c", "#e6e9ee"), hover_color=("#dde3ea", "#2a323d"),
            command=self._toggle_theme,
        )
        self.theme_btn.pack(side="right", padx=(8, 0))
        self.update_btn = ctk.CTkButton(
            right, text="Mise à jour", height=34, width=150,
            fg_color=CARD, text_color=("#1d232c", "#e6e9ee"), hover_color=("#dde3ea", "#2a323d"),
            command=self._on_update_click,
        )
        self.update_btn.pack(side="right")
        self.version_lbl = ctk.CTkLabel(right, text=f"v{__version__}", font=self.f_small, text_color=MUTED)
        self.version_lbl.pack(side="right", padx=10)

    def _build_form(self) -> None:
        c = self._card(self, row=1, column=0, sticky="nsew", padx=(22, 10), pady=(6, 22))
        c.grid_columnconfigure(0, weight=1)
        pad = {"padx": 20}

        ctk.CTkLabel(c, text="Trajet", font=self.f_h2).grid(row=0, column=0, sticky="w", pady=(18, 6), **pad)
        # (pas de textvariable : sinon le texte d'exemple grisé ne s'affiche pas)
        self.route_entry = ctk.CTkEntry(
            c, height=48, font=self.f_route, placeholder_text="LFQO LFAK LFQQ", corner_radius=10,
        )
        if self.settings.get("route"):
            self.route_entry.insert(0, self.settings["route"])
        self.route_entry.grid(row=1, column=0, sticky="ew", **pad)
        self.route_entry.bind("<Return>", lambda _e: self._start())
        self.route_entry.bind("<KeyRelease>", lambda _e: self._update_route_preview())

        self.route_preview = ctk.CTkLabel(c, text="", font=self.f_small, text_color=MUTED,
                                          justify="left", anchor="w", wraplength=360)
        self.route_preview.grid(row=2, column=0, sticky="ew", pady=(6, 0), **pad)

        # Heure ---------------------------------------------------------
        ctk.CTkLabel(c, text="Heure de départ (UTC)", font=self.f_h2).grid(
            row=3, column=0, sticky="w", pady=(16, 6), **pad)
        trow = ctk.CTkFrame(c, fg_color="transparent")
        trow.grid(row=4, column=0, sticky="ew", **pad)
        trow.grid_columnconfigure(1, weight=1)
        self.when_var = ctk.StringVar(value="Maintenant")
        ctk.CTkSegmentedButton(trow, values=["Maintenant", "Choisir"], variable=self.when_var,
                               command=lambda _v: self._update_when(),
                               **SEG_STYLE
                               ).grid(row=0, column=0, sticky="w")
        self.dt_entry = ctk.CTkEntry(trow, placeholder_text="AAAA-MM-JJ HH:MM", height=32)
        self.dt_entry.grid(row=0, column=1, sticky="ew", padx=(10, 0))
        self._update_when()

        # Règles --------------------------------------------------------
        ctk.CTkLabel(c, text="Règles de vol (filtre NOTAM)", font=self.f_h2).grid(
            row=5, column=0, sticky="w", pady=(16, 6), **pad)
        self.traffic_var = ctk.StringVar(value=self.settings.get("traffic", "VFR"))
        ctk.CTkSegmentedButton(c, values=list(TRAFFIC), variable=self.traffic_var,
                               **SEG_STYLE
                               ).grid(row=6, column=0, sticky="w", **pad)

        # Sections ------------------------------------------------------
        ctk.CTkLabel(c, text="Contenu du dossier", font=self.f_h2).grid(
            row=7, column=0, sticky="w", pady=(16, 4), **pad)
        sec = ctk.CTkFrame(c, fg_color="transparent")
        sec.grid(row=8, column=0, sticky="ew", **pad)
        sec.grid_columnconfigure((0, 1), weight=1)
        saved = self.settings.get("sections", {})
        self.section_vars: dict[str, ctk.BooleanVar] = {}
        for i, (key, label, _skip) in enumerate(SECTIONS):
            v = ctk.BooleanVar(value=saved.get(key, True))
            self.section_vars[key] = v
            ctk.CTkSwitch(sec, text=label, variable=v, font=self.f_body, progress_color=ACCENT
                          ).grid(row=i // 2, column=i % 2, sticky="w", pady=4)

        zrow = ctk.CTkFrame(c, fg_color="transparent")
        zrow.grid(row=9, column=0, sticky="ew", pady=(8, 0), **pad)
        ctk.CTkLabel(zrow, text="Zones des cartes :", font=self.f_small, text_color=MUTED).pack(side="left")
        zones = self.settings.get("zones", ["FRANCE", "EUROC"])
        self.zone_vars = {}
        for z in ("FRANCE", "EUROC"):
            v = ctk.BooleanVar(value=z in zones)
            self.zone_vars[z] = v
            ctk.CTkCheckBox(zrow, text=z, variable=v, font=self.f_small, width=20,
                            fg_color=ACCENT, hover_color=ACCENT_HOVER, checkbox_width=18,
                            checkbox_height=18).pack(side="left", padx=(10, 0))

        # Bouton --------------------------------------------------------
        c.grid_rowconfigure(10, weight=1)
        self.go_btn = ctk.CTkButton(c, text="Générer le dossier de vol", height=50, corner_radius=12,
                                    font=ctk.CTkFont(size=16, weight="bold"),
                                    fg_color=ACCENT, hover_color=ACCENT_HOVER, command=self._start)
        self.go_btn.grid(row=11, column=0, sticky="ew", pady=(16, 20), **pad)

        self._update_route_preview()

    def _build_progress(self) -> None:
        c = self._card(self, row=1, column=1, sticky="nsew", padx=(10, 22), pady=(6, 22))
        c.grid_columnconfigure(0, weight=1)
        c.grid_rowconfigure(2, weight=1)

        top = ctk.CTkFrame(c, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew", padx=20, pady=(18, 6))
        top.grid_columnconfigure(0, weight=1)
        self.status_lbl = ctk.CTkLabel(top, text="Prêt", font=self.f_h2, anchor="w")
        self.status_lbl.grid(row=0, column=0, sticky="w")
        self.details_btn = ctk.CTkButton(top, text="Journal", width=80, height=28,
                                         fg_color="transparent", border_width=1,
                                         border_color=("#c9d1db", "#3a4350"),
                                         text_color=MUTED, hover_color=("#e8ecf1", "#262d37"),
                                         command=self._toggle_log)
        self.details_btn.grid(row=0, column=1, sticky="e")

        self.bar = ctk.CTkProgressBar(c, height=8, progress_color=ACCENT)
        self.bar.set(0)
        self.bar.grid(row=1, column=0, sticky="ew", padx=20, pady=(4, 10))

        self.steps = ctk.CTkScrollableFrame(c, fg_color="transparent")
        self.steps.grid(row=2, column=0, sticky="nsew", padx=10)
        self.steps.grid_columnconfigure(1, weight=1)
        self.step_rows = 0
        self._show_placeholder()

        self.log = ctk.CTkTextbox(c, height=150, font=ctk.CTkFont(family="Consolas", size=11),
                                  fg_color=("#f4f6f9", "#151a21"), wrap="word")
        self.log.configure(state="disabled")
        self.log_visible = False

        self.result = ctk.CTkFrame(c, fg_color=("#e7f6ee", "#183326"), corner_radius=12)
        self.result.grid_columnconfigure(0, weight=1)
        self.result_lbl = ctk.CTkLabel(self.result, text="", font=self.f_small, anchor="w", justify="left",
                                       wraplength=260)
        self.result_lbl.grid(row=0, column=0, sticky="ew", padx=16, pady=12)
        ctk.CTkButton(self.result, text="Ouvrir le PDF", width=120, height=34, fg_color=OK_COLOR,
                      hover_color="#27975c", command=lambda: self.deliverable and open_path(self.deliverable)
                      ).grid(row=0, column=1, padx=(0, 8))
        ctk.CTkButton(self.result, text="Afficher le dossier", width=140, height=34, fg_color="transparent",
                      border_width=1, border_color=OK_COLOR, text_color=(OK_COLOR, "#7fdcaa"),
                      hover_color=("#d4efe0", "#1f4131"),
                      command=lambda: self.deliverable and open_path(self.deliverable, select=True)
                      ).grid(row=0, column=2, padx=(0, 14))

    # ---------------------------------------------------------- helpers
    def _show_placeholder(self) -> None:
        self.placeholder = ctk.CTkLabel(
            self.steps,
            text="Saisissez les codes OACI à gauche puis cliquez sur « Générer ».\n\n"
                 "Premier code = départ, dernier = arrivée,\n"
                 "codes du milieu = aérodromes de dégagement.\n\n"
                 "Le PDF final est ouvert automatiquement et copié\n"
                 "dans votre dossier Téléchargements.",
            font=self.f_body, text_color=MUTED, justify="center")
        self.placeholder.grid(row=0, column=0, columnspan=3, pady=60, padx=20)

    def _update_route_preview(self) -> None:
        codes = engine._parse_codes(self.route_entry.get())
        if not codes:
            txt = "Exemples : LFQO LFQQ   ·   LFPN LFAK LFOP"
        elif len(codes) == 1:
            txt = f"Départ {codes[0]} — ajoutez au moins l'arrivée"
        else:
            txt = f"Départ {codes[0]}  →  Arrivée {codes[-1]}"
            if len(codes) > 2:
                txt += f"\nDégagement{'s' if len(codes) > 3 else ''} : {', '.join(codes[1:-1])}"
        self.route_preview.configure(text=txt)

    def _update_when(self) -> None:
        if self.when_var.get() == "Maintenant":
            self.dt_entry.configure(state="normal")
            self.dt_entry.delete(0, "end")
            self.dt_entry.configure(placeholder_text=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"),
                                    state="disabled")
        else:
            self.dt_entry.configure(state="normal")
            if not self.dt_entry.get():
                self.dt_entry.insert(0, datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"))
            self.dt_entry.focus_set()

    def _toggle_theme(self) -> None:
        mode = "light" if ctk.get_appearance_mode() == "Dark" else "dark"
        ctk.set_appearance_mode(mode)
        self.theme_btn.configure(text="☀" if mode == "dark" else "☾")
        self.settings["theme"] = mode
        save_settings(self.settings)

    def _toggle_log(self) -> None:
        if self.log_visible:
            self.log.grid_forget()
        else:
            self.log.grid(row=3, column=0, sticky="ew", padx=20, pady=(8, 0))
        self.log_visible = not self.log_visible

    def _log(self, line: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", line + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _add_step(self, ok: bool | None, name: str, detail: str = "") -> None:
        color = OK_COLOR if ok else (ERR_COLOR if ok is False else WARN_COLOR)
        sym = "✓" if ok else ("✕" if ok is False else "•")
        r = self.step_rows
        dot = ctk.CTkLabel(self.steps, text=sym, width=26, height=26, corner_radius=13,
                           fg_color=color, text_color="white", font=ctk.CTkFont(size=13, weight="bold"))
        dot.grid(row=r, column=0, padx=(10, 10), pady=4)
        ctk.CTkLabel(self.steps, text=name, font=self.f_body, anchor="w").grid(row=r, column=1, sticky="w")
        if detail:
            ctk.CTkLabel(self.steps, text=detail[:90], font=self.f_small, text_color=MUTED,
                         anchor="e").grid(row=r, column=2, sticky="e", padx=(8, 10))
        self.step_rows += 1
        self.after(30, lambda: self.steps._parent_canvas.yview_moveto(1.0))

    # ---------------------------------------------------------- génération
    def _collect(self):
        codes = engine._parse_codes(self.route_entry.get())
        if len(codes) < 2:
            messagebox.showwarning(APP_NAME, "Il faut au moins 2 codes OACI : départ et arrivée.")
            return None
        args = engine.default_args()
        if self.when_var.get() == "Choisir":
            raw = self.dt_entry.get().strip().replace("T", " ")
            try:
                dt = datetime.fromisoformat(raw)
            except ValueError:
                messagebox.showwarning(APP_NAME, "Heure invalide. Format attendu : AAAA-MM-JJ HH:MM (UTC).")
                return None
            args.dt = dt.strftime("%Y-%m-%dT%H:%M:%S")
        args.traffic = TRAFFIC[self.traffic_var.get()]
        for key, _label, skip in SECTIONS:
            setattr(args, skip, not self.section_vars[key].get())
        zones = [z for z, v in self.zone_vars.items() if v.get()]
        if not zones:
            args.skip_temsi = True
        args.meteo_zones = zones or ["FRANCE"]
        args.no_open = True
        args.out_dir = tempfile.mkdtemp(prefix="sofia_")
        if all(getattr(args, s) for _k, _l, s in SECTIONS):
            messagebox.showwarning(APP_NAME, "Activez au moins une section du dossier.")
            return None

        self.settings.update(
            route=" ".join(codes), traffic=self.traffic_var.get(),
            sections={k: v.get() for k, v in self.section_vars.items()}, zones=zones,
        )
        save_settings(self.settings)

        steps = 1  # fusion
        steps += sum(not getattr(args, s) for s in ("skip_notam", "skip_meteo", "skip_opmet"))
        if not args.skip_temsi:
            steps += 4 * len(zones)
        if not args.skip_vac:
            steps += len(dict.fromkeys(codes))
        self.expected_steps = steps
        return codes, args

    def _start(self) -> None:
        if self.worker and self.worker.is_alive():
            return
        got = self._collect()
        if not got:
            return
        codes, args = got
        for w in self.steps.winfo_children():
            w.destroy()
        self.step_rows = 0
        self.done_steps = 0
        self.deliverable = None
        self.result.grid_forget()
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")
        self.bar.configure(progress_color=ACCENT)
        self.bar.set(0.02)
        self.status_lbl.configure(text=f"Récupération en cours…  {'  →  '.join([codes[0], codes[-1]])}")
        self.go_btn.configure(state="disabled", text="Génération en cours…")
        self.route_entry.configure(state="disabled")

        self.worker = threading.Thread(target=self._run, args=(codes, args), daemon=True)
        self.worker.start()

    def _run(self, codes, args) -> None:
        out, err = sys.stdout, sys.stderr
        sys.stdout = QueueWriter(self.q, "out")
        sys.stderr = QueueWriter(self.q, "err")
        try:
            code, deliverable = engine.run_briefing(codes, args)
            self.q.put(("done", (code, deliverable)))
        except Exception as e:
            self.q.put(("err", traceback.format_exc()))
            self.q.put(("fail", str(e)))
        finally:
            for w in (sys.stdout, sys.stderr):
                try:
                    w.flush()
                except Exception:
                    pass
            sys.stdout, sys.stderr = out, err

    def _poll(self) -> None:
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind in ("out", "err"):
                    self._handle_line(payload, kind)
                elif kind == "done":
                    self._finish(*payload)
                elif kind == "fail":
                    self._finish(1, None, payload)
                elif kind == "upd":
                    self._update_found(payload)
                elif kind == "upd_none":
                    self._update_none(payload)
                elif kind == "upd_progress":
                    self.update_btn.configure(text=f"Téléchargement {int(payload * 100)} %")
                elif kind == "upd_ready":
                    self._update_ready(payload)
                elif kind == "upd_error":
                    self.update_btn.configure(state="normal", text="Mise à jour")
                    messagebox.showerror(APP_NAME, f"Mise à jour impossible :\n{payload}")
        except queue.Empty:
            pass
        self.after(80, self._poll)

    def _handle_line(self, line: str, kind: str) -> None:
        if not line.strip():
            return
        self._log(line)
        m = LINE_RE.match(line.strip())
        if m:
            ok = m.group("st") == "OK"
            detail = m.group("detail")
            if ok and detail:
                detail = ""
            self._add_step(ok, m.group("name").strip(), detail)
            self.done_steps += 1
            self.bar.set(min(0.95, self.done_steps / max(self.expected_steps, 1)))
        elif line.startswith("Dossier de vol assemblé"):
            self._add_step(True, "Assemblage du dossier PDF")
            self.bar.set(0.97)
        elif line.startswith("Erreur de session"):
            self._add_step(False, "Connexion à SOFIA", line.split(":", 1)[-1].strip())

    def _finish(self, code: int, deliverable: Path | None, error: str | None = None) -> None:
        self.go_btn.configure(state="normal", text="Générer le dossier de vol")
        self.route_entry.configure(state="normal")
        if deliverable:
            self.deliverable = Path(deliverable)
            self.bar.set(1)
            self.bar.configure(progress_color=OK_COLOR)
            self.status_lbl.configure(text="Dossier prêt ✓")
            self.result_lbl.configure(text=f"{self.deliverable.name}\ndans {self.deliverable.parent.name}")
            self.result.grid(row=4, column=0, sticky="ew", padx=20, pady=(10, 20))
            open_path(self.deliverable)
        else:
            self.bar.configure(progress_color=ERR_COLOR)
            self.bar.set(1)
            self.status_lbl.configure(text="Échec — aucun dossier produit")
            if error:
                self._add_step(False, "Erreur inattendue", error)
            if not self.log_visible:
                self._toggle_log()

    # ---------------------------------------------------------- mises à jour
    def _check_update(self, silent: bool) -> None:
        if not silent:
            self.update_btn.configure(state="disabled", text="Vérification…")

        def job():
            try:
                rel = updater.check_latest()
                self.q.put(("upd", rel) if rel else ("upd_none", silent))
            except Exception as e:
                if not silent:
                    self.q.put(("upd_error", f"Impossible de joindre GitHub ({e})."))
        threading.Thread(target=job, daemon=True).start()

    def _update_found(self, rel: updater.Release) -> None:
        self.release = rel
        self.update_btn.configure(state="normal", text=f"⬆  Installer v{rel.version}",
                                  fg_color=OK_COLOR, hover_color="#27975c", text_color="white")

    def _update_none(self, silent: bool) -> None:
        self.update_btn.configure(state="normal", text="Mise à jour")
        if not silent:
            messagebox.showinfo(APP_NAME, f"Vous avez la dernière version (v{__version__}).")

    def _on_update_click(self) -> None:
        if not self.release:
            self._check_update(silent=False)
            return
        rel = self.release
        notes = rel.notes[:800] or "(pas de notes de version)"
        if not updater.is_frozen() or not rel.asset_url:
            if messagebox.askyesno(APP_NAME, f"Version {rel.version} disponible.\n\n{notes}\n\n"
                                             "Ouvrir la page de téléchargement ?"):
                webbrowser.open(rel.page_url)
            return
        if self.worker and self.worker.is_alive():
            messagebox.showinfo(APP_NAME, "Attendez la fin de la génération en cours.")
            return
        if not messagebox.askyesno(APP_NAME, f"Installer la version {rel.version} ?\n\n{notes}\n\n"
                                             "L'application va redémarrer."):
            return
        self.update_btn.configure(state="disabled", text="Téléchargement…")

        def job():
            try:
                path = updater.download(rel, lambda p: self.q.put(("upd_progress", p)))
                self.q.put(("upd_ready", path))
            except Exception as e:
                self.q.put(("upd_error", str(e)))
        threading.Thread(target=job, daemon=True).start()

    def _update_ready(self, path: Path) -> None:
        try:
            updater.apply_and_restart(path)
        except Exception as e:
            self.update_btn.configure(state="normal", text="Mise à jour")
            messagebox.showerror(APP_NAME, f"Mise à jour impossible :\n{e}")
            return
        self.destroy()

    def _on_close(self) -> None:
        if self.worker and self.worker.is_alive():
            if not messagebox.askyesno(APP_NAME, "Une génération est en cours. Quitter quand même ?"):
                return
        self.destroy()


def main() -> None:
    App().mainloop()


if __name__ == "__main__":
    main()
