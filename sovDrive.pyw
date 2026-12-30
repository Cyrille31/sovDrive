# -*- coding: utf-8 -*-
# =============================================================================
#  sovDrive - fenêtre principale (double-cliquer sur ce fichier)
#  CGExcel - Cyrille Gindre - (c) 2026
#  Version : 0.2.2
#  Licence : MIT + BAL 1.0 - Bonne Action License (voir le fichier LICENSE)
#  En échange, une seule chose vous est demandée, sur l'honneur : faire une
#  bonne action chaque jour. Aider un voisin, sourire à un inconnu, ramasser
#  un papier… c'est vous qui voyez.
# =============================================================================

import json
import os
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import sovdrive_moteur as moteur

CONFIG = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")),
                      "sovDrive", "config.json")


class SuiviFenetre(moteur.Suivi):
    def __init__(self, file):
        self.file = file
        self.etat = (0, 0, "")      # lu à intervalle régulier par la fenêtre

    def message(self, texte):
        self.file.put(("message", texte))

    def progression(self, fait, total, nom):
        self.etat = (fait, total, nom)


class Fenetre(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"sovDrive {moteur.VERSION} - CGExcel")
        self.minsize(680, 460)
        self._poser_icone()
        self.file = queue.Queue()
        self.suivi = SuiviFenetre(self.file)
        self.arret = threading.Event()
        self.occupe = False
        self.fermer_ensuite = False

        config = self._lire_config()
        self.source = tk.StringVar(value=config.get("source", os.environ.get("OneDrive", "")))
        self.destination = tk.StringVar(value=config.get("destination", ""))
        self.reserve = tk.StringVar(value=str(config.get("reserve", 20)))

        cadre = ttk.Frame(self, padding=14)
        cadre.pack(fill="both", expand=True)
        cadre.columnconfigure(1, weight=1)
        self._ligne_dossier(cadre, 0, "Dossier à sauvegarder", self.source)
        self._ligne_dossier(cadre, 1, "Dossier de destination", self.destination)
        ttk.Label(cadre, text="Go à garder libres sur le PC").grid(row=2, column=0, sticky="w")
        ttk.Spinbox(cadre, from_=1, to=500, width=6, textvariable=self.reserve).grid(
            row=2, column=1, sticky="w", padx=8, pady=5)

        barre = ttk.Frame(cadre)
        barre.grid(row=3, column=0, columnspan=3, sticky="w", pady=10)
        self.boutons = [
            ttk.Button(barre, text="Analyser", command=lambda: self.analyser(False)),
            ttk.Button(barre, text="Sauvegarder", command=lambda: self.analyser(True)),
            ttk.Button(barre, text="Vider la Corbeille…", command=self.corbeille),
        ]
        for b in self.boutons:
            b.pack(side="left", padx=(0, 8))
        self.b_arret = ttk.Button(barre, text="Arrêter", command=self.arreter, state="disabled")
        self.b_arret.pack(side="left", padx=(0, 8))
        ttk.Button(barre, text="À propos", command=self.a_propos).pack(side="left")

        self.barre = ttk.Progressbar(cadre, maximum=1000)
        self.barre.grid(row=4, column=0, columnspan=3, sticky="ew")
        self.etat = ttk.Label(cadre, text="Prêt.")
        self.etat.grid(row=5, column=0, columnspan=3, sticky="w", pady=(6, 0))
        self.detail = ttk.Label(cadre, text="")
        self.detail.grid(row=6, column=0, columnspan=3, sticky="w", pady=(0, 6))
        self.texte = tk.Text(cadre, height=12, wrap="word", state="disabled",
                             font=("Segoe UI", 10))
        self.texte.grid(row=7, column=0, columnspan=3, sticky="nsew")
        cadre.rowconfigure(7, weight=1)

        self.protocol("WM_DELETE_WINDOW", self.fermer)
        self.after(150, self._relever)

    def _poser_icone(self):
        """Icône de la fenêtre et de la barre des tâches (facultative)."""
        try:
            if moteur.WINDOWS:
                import ctypes
                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                    "CGExcel.sovDrive")
                self.iconbitmap(default=os.path.join(
                    os.path.dirname(os.path.abspath(__file__)), "sovDrive.ico"))
        except (OSError, AttributeError, tk.TclError):
            pass

    def _ligne_dossier(self, cadre, ligne, titre, variable):
        ttk.Label(cadre, text=titre).grid(row=ligne, column=0, sticky="w")
        ttk.Entry(cadre, textvariable=variable).grid(
            row=ligne, column=1, sticky="ew", padx=8, pady=5)

        def choisir():
            d = filedialog.askdirectory(initialdir=variable.get() or None, title=titre)
            if d:
                variable.set(os.path.normpath(d))
        ttk.Button(cadre, text="Parcourir…", command=choisir).grid(row=ligne, column=2)

    # ---------------------------------------------------------------- réglages

    def _lire_config(self):
        try:
            with open(CONFIG, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def _ecrire_config(self):
        try:
            os.makedirs(os.path.dirname(CONFIG), exist_ok=True)
            with open(CONFIG, "w", encoding="utf-8") as f:
                json.dump({"source": self.source.get(), "destination": self.destination.get(),
                           "reserve": float(self.reserve.get().replace(",", "."))}, f,
                          ensure_ascii=False, indent=2)
        except (OSError, ValueError):
            pass

    def _sauvegarde(self):
        try:
            reserve = float(self.reserve.get().replace(",", "."))
            if reserve < 1:
                raise ValueError
        except ValueError:
            raise moteur.ErreurSauvegarde("La réserve doit être un nombre d'au moins 1 Go.")
        return moteur.Sauvegarde(self.source.get().strip(), self.destination.get().strip(),
                                 int(reserve * moteur.Go), self.suivi, arret=self.arret)

    # ------------------------------------------------------------------ tâches

    def _lancer(self, travail, suite):
        """Exécute travail() dans un fil séparé puis suite(résultat) dans la fenêtre."""
        self.occupe = True
        self.arret.clear()
        self.suivi.etat = (0, 0, "")
        self.etat["text"] = "En cours…"
        for b in self.boutons:
            b["state"] = "disabled"
        self.b_arret["state"] = "normal"

        def fil():
            try:
                self.file.put(("fin", suite, travail()))
            except moteur.Interruption:
                self.file.put(("erreur", None))
            except Exception as e:
                self.file.put(("erreur", str(e) or repr(e)))
        threading.Thread(target=fil, daemon=True).start()

    def _relever(self):
        try:
            while True:
                quoi, *reste = self.file.get_nowait()
                if quoi == "message":
                    self.etat["text"] = reste[0]
                    continue
                self.occupe = False
                for b in self.boutons:
                    b["state"] = "normal"
                self.b_arret["state"] = "disabled"
                self.detail["text"] = ""
                self.etat["text"] = "Prêt."
                if self.fermer_ensuite:
                    self.destroy()
                    return
                if quoi == "fin":
                    reste[0](reste[1])
                elif reste[0]:
                    self.ecrire("ERREUR\n" + reste[0])
                    messagebox.showerror("sovDrive", reste[0])
                else:
                    self.ecrire("Arrêté.")
        except queue.Empty:
            pass
        if self.occupe:
            fait, total, nom = self.suivi.etat
            self.barre["value"] = 1000 * fait / total if total else 0
            if total:
                nom = nom if len(nom) < 80 else "…" + nom[-79:]
                self.detail["text"] = (f"{moteur.taille_lisible(fait)} / "
                                       f"{moteur.taille_lisible(total)}   {nom}")
        self.after(150, self._relever)

    def ecrire(self, texte):
        self.texte["state"] = "normal"
        self.texte.delete("1.0", "end")
        self.texte.insert("1.0", texte)
        self.texte["state"] = "disabled"

    def _creer(self):
        try:
            s = self._sauvegarde()
        except moteur.ErreurSauvegarde as e:
            messagebox.showerror("sovDrive", str(e))
            return None
        self._ecrire_config()
        return s

    def analyser(self, puis_copier):
        s = self._creer()
        if s:
            self._lancer(s.analyser, lambda plan: self._apres_analyse(s, plan, puis_copier))

    def _apres_analyse(self, s, plan, puis_copier):
        self.ecrire(plan.resume())
        if not puis_copier:
            return
        if plan.vide and not plan.illisibles:
            messagebox.showinfo("sovDrive", "La sauvegarde est déjà à jour.")
            return
        question = plan.resume() + "\n\nLancer la sauvegarde ?"
        if plan.suppression_massive:
            question = ("ATTENTION : beaucoup de fichiers ont disparu de la source. "
                        "Est-ce normal ?\n\n" + question)
        if messagebox.askyesno("sovDrive", question,
                               icon="warning" if plan.suppression_massive else "question",
                               default="no" if plan.suppression_massive else "yes"):
            self._lancer(lambda: s.executer(plan), self._apres_copie)

    def _apres_copie(self, bilan):
        texte = bilan.resume()
        if bilan.erreurs:
            texte += "\n\nPremières erreurs :\n" + "\n".join(
                f"- {rel} : {e}" for rel, e in bilan.erreurs[:15])
        self.ecrire(texte)
        (messagebox.showwarning if bilan.erreurs or bilan.interrompu
         else messagebox.showinfo)("sovDrive", bilan.resume())

    def corbeille(self):
        s = self._creer()
        if s:
            self._lancer(s.contenu_corbeille, lambda c: DialogueCorbeille(self, s, c))

    def arreter(self):
        self.arret.set()
        self.etat["text"] = "Arrêt en cours…"

    def a_propos(self):
        messagebox.showinfo(
            "À propos de sovDrive",
            f"sovDrive {moteur.VERSION}\nCGExcel - Cyrille Gindre - © 2026\n\n"
            "Licence MIT + BAL 1.0 — Bonne Action License\n\n" + moteur.PHRASE_BAL)

    def fermer(self):
        if not self.occupe:
            self.destroy()
        elif messagebox.askyesno("sovDrive", "Une opération est en cours. L'arrêter et quitter ?"):
            self.fermer_ensuite = True
            self.arreter()


class DialogueCorbeille(tk.Toplevel):
    """Choix des sessions à supprimer définitivement."""

    def __init__(self, parent, sauvegarde, sessions):
        super().__init__(parent)
        self.parent, self.s, self.sessions = parent, sauvegarde, sessions
        self.title("Corbeille")
        self.transient(parent)
        cadre = ttk.Frame(self, padding=14)
        cadre.pack(fill="both", expand=True)
        total = moteur.taille_lisible(sum(o for _, o in sessions))
        ttk.Label(cadre, text=f"{len(sessions)} session(s), {total}. "
                              "Sélectionnez celles à supprimer.").pack(anchor="w")
        self.liste = tk.Listbox(cadre, selectmode="extended", width=52, height=12)
        for nom, octets in sessions:
            self.liste.insert("end", f"{nom}   ({moteur.taille_lisible(octets)})")
        self.liste.pack(fill="both", expand=True, pady=8)
        ttk.Button(cadre, text="Tout sélectionner",
                   command=lambda: self.liste.selection_set(0, "end")).pack(side="left")
        ttk.Button(cadre, text="Supprimer définitivement",
                   command=self.supprimer).pack(side="left", padx=8)
        ttk.Button(cadre, text="Fermer", command=self.destroy).pack(side="left")
        self.grab_set()

    def supprimer(self):
        choix = [self.sessions[i] for i in self.liste.curselection()]
        if not choix:
            return
        total = moteur.taille_lisible(sum(o for _, o in choix))
        if messagebox.askyesno(
                "sovDrive", f"Supprimer définitivement {len(choix)} session(s), {total} ?\n"
                            "Ces fichiers ne pourront pas être récupérés.",
                icon="warning", default="no", parent=self):
            self.destroy()
            self.parent._lancer(lambda: self.s.vider_corbeille(choix),
                                lambda _: self.parent.ecrire(f"Corbeille : {total} libérés."))


if __name__ == "__main__":
    Fenetre().mainloop()
