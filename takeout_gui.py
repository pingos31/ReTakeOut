#!/usr/bin/env python3
"""IHM tkinter pour le tri Google Takeout (takeout_core).

Lancement :  python takeout_gui.py

Le traitement tourne dans un thread de fond ; l'IHM reste réactive
(progression, annulation propre, résumé final, ouverture du rapport).
"""

from __future__ import annotations

import os
import queue
import shutil
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import takeout_cli
import takeout_core as core

DEFAULT_EXTENSIONS = ",".join(sorted(core.DEFAULT_EXTENSIONS))


def count_source_files(input_dir: Path, extensions, exclude=()) -> tuple[int, int]:
    """Retourne (nb total de fichiers, nb de médias) dans input_dir.

    Les dossiers de ``exclude`` (sortie, quarantaine) sont élagués du parcours.
    """
    exts = {e.lower() for e in (extensions or core.DEFAULT_EXTENSIONS)}
    excluded = {Path(e).resolve() for e in exclude}
    total = media = 0
    for dirpath, dirnames, filenames in os.walk(input_dir):
        dp = Path(dirpath)
        dirnames[:] = [d for d in dirnames if (dp / d).resolve() not in excluded]
        for filename in filenames:
            total += 1
            if Path(filename).suffix.lower() in exts:
                media += 1
    return total, media


class TakeoutGui(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("Tri Google Takeout")
        self.geometry("640x520")
        self.minsize(560, 480)

        self._queue: queue.Queue = queue.Queue()
        self._worker: threading.Thread | None = None
        self._cancel_event = threading.Event()
        self._report_path: Path | None = None
        self._start_time = 0.0

        self._build_widgets()
        self._detect_exiftool()
        self.after(100, self._poll_queue)

    # ------------------------------------------------------------------ UI

    def _build_widgets(self) -> None:
        frm = ttk.Frame(self)
        frm.pack(fill="both", expand=True, padx=8, pady=8)

        # --- Dossiers ----------------------------------------------------
        row = 0
        ttk.Label(frm, text="Entrée (Takeout) :").grid(row=row, column=0, sticky="w")
        self.input_var = tk.StringVar()
        ttk.Entry(frm, textvariable=self.input_var, width=52).grid(
            row=row, column=1, sticky="we", padx=4)
        ttk.Button(frm, text="…", width=3,
                   command=lambda: self._browse(self.input_var)).grid(row=row, column=2)

        row += 1
        ttk.Label(frm, text="Sortie :").grid(row=row, column=0, sticky="w")
        self.output_var = tk.StringVar()
        ttk.Entry(frm, textvariable=self.output_var, width=52).grid(
            row=row, column=1, sticky="we", padx=4)
        ttk.Button(frm, text="…", width=3,
                   command=lambda: self._browse(self.output_var)).grid(row=row, column=2)

        # --- Options -----------------------------------------------------
        row += 1
        opt = ttk.LabelFrame(frm, text="Options")
        opt.grid(row=row, column=0, columnspan=3, sticky="we", pady=6)
        opt.columnconfigure(1, weight=1)

        ttk.Label(opt, text="Extensions :").grid(row=0, column=0, sticky="w", padx=4)
        self.ext_var = tk.StringVar(value=DEFAULT_EXTENSIONS)
        ttk.Entry(opt, textvariable=self.ext_var).grid(
            row=0, column=1, sticky="we", padx=4)

        ttk.Label(opt, text="Fuseau :").grid(row=1, column=0, sticky="w", padx=4)
        self.tz_var = tk.StringVar(value="Europe/Paris")
        ttk.Entry(opt, textvariable=self.tz_var, width=18).grid(
            row=1, column=1, sticky="w", padx=4)

        ttk.Label(opt, text="Doublons :").grid(row=2, column=0, sticky="w", padx=4)
        self.dup_var = tk.StringVar(value="skip")
        dup_box = ttk.Combobox(opt, textvariable=self.dup_var, width=12,
                               values=["skip", "quarantine", "keep"], state="readonly")
        dup_box.grid(row=2, column=1, sticky="w", padx=4)
        dup_box.bind("<<ComboboxSelected>>", self._toggle_dup_dir)

        ttk.Label(opt, text="Dossier doublons :").grid(row=3, column=0, sticky="w", padx=4)
        self.qdir_var = tk.StringVar()
        self.qdir_entry = ttk.Entry(opt, textvariable=self.qdir_var)
        self.qdir_entry.grid(row=3, column=1, sticky="we", padx=4)
        ttk.Button(opt, text="…", width=3,
                   command=lambda: self._browse(self.qdir_var)).grid(row=3, column=2)
        self._toggle_dup_dir()

        ttk.Label(opt, text="Manifeste :").grid(row=4, column=0, sticky="w", padx=4)
        self.manifest_var = tk.StringVar()
        ttk.Entry(opt, textvariable=self.manifest_var).grid(
            row=4, column=1, sticky="we", padx=4)
        ttk.Label(opt, text="(reprise incrémentale, optionnel)",
                  foreground="gray").grid(row=4, column=2, sticky="w")

        ttk.Label(opt, text="Rapport CSV :").grid(row=5, column=0, sticky="w", padx=4)
        self.report_var = tk.StringVar()
        ttk.Entry(opt, textvariable=self.report_var).grid(
            row=5, column=1, sticky="we", padx=4)

        flags = ttk.Frame(opt)
        flags.grid(row=6, column=0, columnspan=3, sticky="w", padx=4, pady=4)
        self.dry_var = tk.BooleanVar(value=False)
        self.move_var = tk.BooleanVar(value=False)
        self.exif_var = tk.BooleanVar(value=False)
        self.mtime_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(flags, text="Dry-run", variable=self.dry_var).pack(side="left")
        ttk.Checkbutton(flags, text="Déplacer", variable=self.move_var).pack(side="left", padx=8)
        self.exif_check = ttk.Checkbutton(
            flags, text="Réinjecter les métadonnées EXIF (exiftool)",
            variable=self.exif_var)
        self.exif_check.pack(side="left", padx=8)
        ttk.Checkbutton(flags, text="Aligner le mtime sur la date de prise de vue",
                        variable=self.mtime_var).pack(side="left", padx=8)

        # --- Actions ------------------------------------------------------
        btns = ttk.Frame(frm)
        btns.grid(row=3, column=0, columnspan=3, sticky="we", pady=4)
        self.start_btn = ttk.Button(btns, text="Lancer", command=self._start)
        self.start_btn.pack(side="left")
        self.cancel_btn = ttk.Button(btns, text="Annuler", command=self._cancel,
                                     state="disabled")
        self.cancel_btn.pack(side="left", padx=6)
        self.clean_btn = ttk.Button(btns, text="Vider la sortie…",
                                    command=self._clean_output)
        self.clean_btn.pack(side="left", padx=6)
        self.report_btn = ttk.Button(btns, text="Ouvrir le rapport",
                                     command=self._open_report, state="disabled")
        self.report_btn.pack(side="right")

        # --- Progression ---------------------------------------------------
        self.progress = ttk.Progressbar(frm, mode="determinate")
        self.progress.grid(row=4, column=0, columnspan=3, sticky="we", pady=4)
        self.status_var = tk.StringVar(value="En attente.")
        ttk.Label(frm, textvariable=self.status_var).grid(
            row=5, column=0, columnspan=3, sticky="w")

        # --- Log -----------------------------------------------------------
        self.log = tk.Text(frm, height=10, state="disabled", wrap="word")
        self.log.grid(row=6, column=0, columnspan=3, sticky="nsew", pady=4)
        frm.rowconfigure(6, weight=1)

        frm.columnconfigure(1, weight=1)

    # ------------------------------------------------------------- helpers

    def _browse(self, var: tk.StringVar) -> None:
        path = filedialog.askdirectory()
        if path:
            var.set(path)

    def _toggle_dup_dir(self, *_args) -> None:
        state = "normal" if self.dup_var.get() == "quarantine" else "disabled"
        self.qdir_entry.configure(state=state)

    def _detect_exiftool(self) -> None:
        if core.find_exiftool() is None:
            self.exif_check.configure(state="disabled")
            self.exif_var.set(False)
            self._log("exiftool absent du PATH : l'option EXIF est désactivée.")
        else:
            self._log("exiftool détecté : réinjection EXIF disponible.")

    def _log(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        # log compact : on garde les 300 dernières lignes
        lines = int(self.log.index("end-1c").split(".")[0])
        if lines > 300:
            self.log.delete("1.0", f"{lines - 300}.0")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _set_busy(self, busy: bool) -> None:
        state = "disabled" if busy else "normal"
        self.start_btn.configure(state=state)
        self.cancel_btn.configure(state="normal" if busy else "disabled")
        self.clean_btn.configure(state=state)

    # --------------------------------------------------------------- run

    def _start(self) -> None:
        input_dir = Path(self.input_var.get().strip() or ".")
        output_dir = Path(self.output_var.get().strip() or ".")
        if not input_dir.is_dir():
            messagebox.showerror("Erreur", f"Dossier d'entrée invalide :\n{input_dir}")
            return
        if output_dir.resolve() == input_dir.resolve() or takeout_cli._is_within(
                input_dir, output_dir):
            messagebox.showerror(
                "Erreur",
                "La sortie ne peut pas être le dossier d'entrée ni un de ses parents.")
            return
        if self.dup_var.get() == "quarantine" and not self.qdir_var.get().strip():
            messagebox.showerror("Erreur", "Politique 'quarantine' : indiquez le dossier doublons.")
            return

        # Chemins optionnels : manifeste libre, rapport par défaut à la
        # racine du dossier de sortie (nettoyé par « Vider la sortie »).
        manifest = Path(self.manifest_var.get().strip()) if self.manifest_var.get().strip() else None
        report_raw = self.report_var.get().strip()
        report = Path(report_raw) if report_raw else output_dir / "rapport.csv"
        self.report_var.set(str(report))
        self._report_path = report

        # Comptage préalable : fichiers sources vs médias à traiter.
        exclude = [output_dir]
        if self.dup_var.get() == "quarantine" and self.qdir_var.get().strip():
            exclude.append(Path(self.qdir_var.get().strip()))
        extensions = takeout_cli.parse_extensions(self.ext_var.get())
        try:
            total_files, media_files = count_source_files(
                input_dir, extensions, exclude=exclude)
        except OSError:
            total_files = media_files = 0
        self._log(
            f"Source : {total_files} fichiers dont {media_files} médias détectés.")
        if media_files == 0:
            messagebox.showwarning(
                "Aucun média",
                "Aucun fichier média détecté dans la source avec ces extensions.")
            return

        self._cancel_event.clear()
        self._start_time = time.monotonic()
        self.progress.configure(maximum=1, value=0)
        self.report_btn.configure(state="disabled")
        self._set_busy(True)
        self.status_var.set(f"Traitement en cours — {media_files} médias…")
        self._log(f"→ {input_dir}  ==>  {output_dir}")

        kwargs = dict(
            extensions=extensions,
            timezone_name=self.tz_var.get().strip() or "Europe/Paris",
            duplicates=self.dup_var.get(),
            duplicates_dir=(Path(self.qdir_var.get().strip())
                            if self.dup_var.get() == "quarantine" else None),
            dry_run=self.dry_var.get(),
            move=self.move_var.get(),
            report_path=report,
            resume_manifest=manifest,
            write_exif=self.exif_var.get(),
            align_mtime=self.mtime_var.get(),
        )
        self._worker = threading.Thread(
            target=self._worker_run, args=(input_dir, output_dir, kwargs),
            daemon=True)
        self._worker.start()

    def _worker_run(self, input_dir: Path, output_dir: Path, kwargs: dict) -> None:
        try:
            results = core.process_takeout(
                input_dir, output_dir,
                progress_cb=lambda d, t: self._queue.put(("progress", d, t)),
                should_cancel=self._cancel_event.is_set,
                **kwargs,
            )
            counts = core.summarize(results)
            elapsed = time.monotonic() - self._start_time
            self._queue.put(("done", counts, len(results), elapsed,
                             self._cancel_event.is_set()))
        except Exception as exc:  # jamais de traceback dans le thread
            self._queue.put(("error", str(exc)))

    def _cancel(self) -> None:
        self._cancel_event.set()
        self.status_var.set("Annulation demandée…")
        self._log("Annulation demandée, fin du fichier en cours…")

    # ------------------------------------------------------------- cleaning

    def _clean_output(self) -> None:
        """Vide le contenu du dossier de sortie (avec confirmation)."""
        if self._worker and self._worker.is_alive():
            messagebox.showwarning("Occupé", "Un traitement est en cours.")
            return
        out = self.output_var.get().strip()
        if not out:
            messagebox.showwarning("Vide", "Choisissez d'abord un dossier de sortie.")
            return
        output_dir = Path(out)
        input_dir = Path(self.input_var.get().strip() or ".")
        # Sécurité : ne jamais vider l'entrée ni un de ses parents
        if output_dir.resolve() == input_dir.resolve() or takeout_cli._is_within(
                output_dir, input_dir):
            messagebox.showerror(
                "Refusé",
                "Impossible de vider ce dossier : il contient (ou est) la source Takeout.")
            return
        if not output_dir.is_dir():
            self._log(f"Rien à nettoyer : {output_dir} n'existe pas.")
            return
        children = list(output_dir.iterdir())
        if not children:
            self._log(f"{output_dir} est déjà vide.")
            return
        ok = messagebox.askyesno(
            "Confirmer le nettoyage",
            f"Vider définitivement {len(children)} élément(s) de :\n{output_dir}\n\n"
            "Le dossier lui-même est conservé. Continuer ?")
        if not ok:
            return
        errors = 0
        for child in children:
            try:
                if child.is_dir():
                    shutil.rmtree(child)
                else:
                    child.unlink()
            except OSError as exc:
                errors += 1
                self._log(f"  ! impossible de supprimer {child.name} : {exc}")
        self._log(f"Sortie vidée ({len(children) - errors}/{len(children)} éléments).")
        if errors:
            messagebox.showwarning("Nettoyage partiel",
                                   f"{errors} élément(s) n'ont pas pu être supprimés.")

    # --------------------------------------------------------------- queue

    def _poll_queue(self) -> None:
        try:
            while True:
                msg = self._queue.get_nowait()
                kind = msg[0]
                if kind == "progress":
                    _, done, total = msg
                    self.progress.configure(maximum=max(total, 1), value=done)
                    elapsed = time.monotonic() - self._start_time
                    self.status_var.set(f"{done}/{total} fichiers — {elapsed:.0f}s")
                elif kind == "done":
                    _, counts, total, elapsed, cancelled = msg
                    self._finish(counts, total, elapsed, cancelled)
                elif kind == "error":
                    self._set_busy(False)
                    self.status_var.set("Erreur.")
                    messagebox.showerror("Erreur", msg[1])
        except queue.Empty:
            pass
        self.after(100, self._poll_queue)

    def _finish(self, counts: dict, total: int, elapsed: float,
                cancelled: bool) -> None:
        self._set_busy(False)
        labels = {
            "copied": "copiés", "moved": "déplacés",
            "skipped_duplicate": "doublons ignorés",
            "quarantined": "mis en quarantaine",
            "skipped_manifest": "déjà traités (manifeste)",
            "dry_run": "à traiter (dry-run)", "error": "erreurs",
        }
        parts = [f"{labels.get(k, k)} : {v}" for k, v in sorted(counts.items())]
        prefix = "Annulé — " if cancelled else ""
        summary = (f"{prefix}{total} fichiers en {elapsed:.1f}s — "
                   + " | ".join(parts))
        self.status_var.set(summary)
        self.progress.configure(value=self.progress["maximum"])
        self._log(summary)
        if self._report_path and Path(self._report_path).exists():
            self.report_btn.configure(state="normal")

    def _open_report(self) -> None:
        if self._report_path and Path(self._report_path).exists():
            os.startfile(str(self._report_path))  # type: ignore[attr-defined]


if __name__ == "__main__":
    TakeoutGui().mainloop()
