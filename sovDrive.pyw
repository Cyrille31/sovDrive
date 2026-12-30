# -*- coding: utf-8 -*-
# =============================================================================
#  sovDrive - fenêtre principale (double-cliquer sur ce fichier)
#  CGExcel - Cyrille Gindre - (c) 2026
#  Version : 0.9.0
#  Licence : MIT + BAL 1.0 - Bonne Action License (voir le fichier LICENSE)
#  En échange, une seule chose vous est demandée, sur l'honneur : faire une
#  bonne action chaque jour. Aider un voisin, sourire à un inconnu, ramasser
#  un papier… c'est vous qui voyez.
# =============================================================================

import json
import os
import queue
import subprocess
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import sovdrive_moteur as moteur
import sovdrive_telephone as telephone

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
        self.minsize(780, 460)
        self._poser_icone()
        self.file = queue.Queue()
        self.suivi = SuiviFenetre(self.file)
        self.arret = threading.Event()
        self.pause = threading.Event()
        self.discret = threading.Event()        # priorité faible
        self.occupe = False
        self.fermer_ensuite = False

        config = self._lire_config()
        self.source = tk.StringVar(value=config.get("source", os.environ.get("OneDrive", "")))
        self.destination = tk.StringVar(value=config.get("destination", ""))
        # Destination retenue pour chaque source (OneDrive, téléphone…)
        self.paires = dict(config.get("paires", {}))
        if self.source.get() and self.destination.get():
            self.paires.setdefault(self.source.get(), self.destination.get())
        # Dernier choix sur le téléphone (« telephone » : liste, avant la version 0.7.0)
        self.dernier_telephone = config.get("source_telephone") or (
            telephone.reunir([config["telephone"]]) if config.get("telephone") else "")
        self.reserve = tk.StringVar(value=f"{config.get('reserve', 20):g}")

        self.faible = tk.BooleanVar(value=bool(config.get("priorite_faible", False)))
        self.regler_priorite()

        cadre = ttk.Frame(self, padding=14)
        cadre.pack(fill="both", expand=True)
        cadre.columnconfigure(1, weight=1)
        self.liste_sources = ttk.Combobox(cadre, textvariable=self.source,
                                          values=list(self.paires))
        self.liste_sources.bind("<<ComboboxSelected>>",
                                lambda _: self.choisir_source(self.source.get()))
        self._ligne_dossier(cadre, 0, "Dossier à sauvegarder", self.source,
                            self.liste_sources, self.choisir_source)
        self.b_telephone = ttk.Button(cadre, text="Téléphone…", command=self.telephones)
        self.b_telephone.grid(row=0, column=4, padx=(8, 0))
        self._ligne_dossier(cadre, 1, "Dossier de destination", self.destination,
                            ttk.Entry(cadre, textvariable=self.destination), self.destination.set)
        ttk.Label(cadre, text="Go à garder libres sur le PC").grid(row=2, column=0, sticky="w")
        ttk.Spinbox(cadre, from_=1, to=500, width=6, textvariable=self.reserve).grid(
            row=2, column=1, sticky="w", padx=8, pady=5)
        ttk.Checkbutton(cadre, text="Priorité faible (pour utiliser le PC pendant la sauvegarde)",
                        variable=self.faible, command=self.regler_priorite).grid(
            row=2, column=1, columnspan=4, sticky="e")

        barre = ttk.Frame(cadre)
        barre.grid(row=3, column=0, columnspan=5, sticky="w", pady=10)
        self.boutons = [
            ttk.Button(barre, text="Analyser", command=lambda: self.analyser(False)),
            ttk.Button(barre, text="Sauvegarder", command=lambda: self.analyser(True)),
            ttk.Button(barre, text="Vider la Corbeille…", command=self.corbeille),
        ]
        for b in self.boutons:
            b.pack(side="left", padx=(0, 8))
        self.boutons.append(self.b_telephone)
        self.b_pause = ttk.Button(barre, text="Pause", command=self.basculer_pause,
                                  state="disabled")
        self.b_pause.pack(side="left", padx=(0, 8))
        self.b_arret = ttk.Button(barre, text="Arrêter", command=self.arreter, state="disabled")
        self.b_arret.pack(side="left", padx=(0, 8))
        ttk.Button(barre, text="À propos", command=self.a_propos).pack(side="left")

        self.barre = ttk.Progressbar(cadre, maximum=1000)
        self.barre.grid(row=4, column=0, columnspan=5, sticky="ew")
        self.etat = ttk.Label(cadre, text="Prêt.")
        self.etat.grid(row=5, column=0, columnspan=5, sticky="w", pady=(6, 0))
        self.detail = ttk.Label(cadre, text="")
        self.detail.grid(row=6, column=0, columnspan=5, sticky="w", pady=(0, 6))
        self.texte = tk.Text(cadre, height=12, wrap="word", state="disabled",
                             font=("Segoe UI", 10))
        self.texte.grid(row=7, column=0, columnspan=5, sticky="nsew")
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

    def _ligne_dossier(self, cadre, ligne, titre, variable, champ, retenir):
        ttk.Label(cadre, text=titre).grid(row=ligne, column=0, sticky="w")
        champ.grid(row=ligne, column=1, sticky="ew", padx=8, pady=5)

        def choisir():
            depart = moteur.decouper_sources(variable.get())[0]
            if telephone.est_telephone(depart):
                depart = ""
            d = filedialog.askdirectory(initialdir=depart or None, title=titre)
            if d:
                retenir(os.path.normpath(d))
        ttk.Button(cadre, text="Parcourir…", command=choisir).grid(row=ligne, column=2)
        ttk.Button(cadre, text="Ouvrir", command=lambda: self.ouvrir(variable.get())).grid(
            row=ligne, column=3, padx=(8, 0))

    def ouvrir(self, texte):
        """Ouvre dans l'Explorateur le dossier, ou le dossier commun s'il y en a plusieurs."""
        premier, *autres = moteur.decouper_sources(texte)
        if telephone.est_telephone(premier):
            chemin = telephone.decouper(premier)
            chemin = chemin[:-1] if autres else chemin
            self.etat["text"] = "Ouverture du téléphone dans l'Explorateur…"

            def fil():      # à part, pour rester possible pendant une sauvegarde
                try:
                    telephone.ouvrir_explorateur(chemin)
                    self.file.put(("ouvert", None))
                except (OSError, subprocess.SubprocessError) as e:
                    self.file.put(("ouvert", str(e)))
            threading.Thread(target=fil, daemon=True).start()
            return
        dossier = os.path.dirname(premier) if autres else premier
        try:
            if not dossier or not os.path.isdir(dossier):
                raise OSError(f"Dossier introuvable : {dossier or '(aucun)'}")
            os.startfile(dossier)
        except OSError as e:
            messagebox.showerror("sovDrive", str(e))

    def choisir_source(self, source):
        """Rappelle la destination habituelle de cette source ; sinon, garde l'actuelle."""
        self.source.set(source)
        connue = self.paires.get(source)
        if not connue:              # déjà sauvegardée avec d'autres dossiers ?
            voulues = set(moteur.decouper_sources(source))
            connue = next((d for s, d in reversed(self.paires.items())
                           if voulues & set(moteur.decouper_sources(s))), None)
        self.destination.set(connue or self.destination.get())

    def telephones(self):
        """Ouvre l'arborescence là où se trouvent les derniers dossiers choisis."""
        if telephone.est_telephone(self.source.get()):
            self.dernier_telephone = self.source.get()
        derniers = self.chemins_telephone()
        self._lancer(lambda: telephone.arborescence(derniers[0]),
                     lambda niveaux: DialogueTelephone(self, niveaux, derniers))
        self.etat["text"] = "Lecture du téléphone…"

    def chemins_telephone(self):
        if not self.dernier_telephone:
            return [[]]
        return [telephone.decouper(s) for s in moteur.decouper_sources(self.dernier_telephone)]

    def choisir_telephone(self, chemins):
        self.dernier_telephone = telephone.reunir(chemins)
        self.choisir_source(self.dernier_telephone)
        self._ecrire_config(False)

    # ---------------------------------------------------------------- réglages

    def _lire_config(self):
        try:
            with open(CONFIG, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def _ecrire_config(self, associer=True):
        """associer : retenir aussi la destination actuelle pour cette source."""
        if associer and self.destination.get().strip():
            self.paires[self.source.get()] = self.destination.get()
            self.liste_sources["values"] = list(self.paires)
        try:
            os.makedirs(os.path.dirname(CONFIG), exist_ok=True)
            with open(CONFIG, "w", encoding="utf-8") as f:
                json.dump({"source": self.source.get(), "destination": self.destination.get(),
                           "paires": self.paires, "source_telephone": self.dernier_telephone,
                           "priorite_faible": self.faible.get(),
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
        return moteur.Lot(self.source.get().strip(), self.destination.get().strip(),
                          int(reserve * moteur.Go), self.suivi, arret=self.arret,
                          pause=self.pause, discret=self.discret)

    # ------------------------------------------------------------------ tâches

    def _lancer(self, travail, suite, echec=lambda: None, pausable=False):
        """Exécute travail() dans un fil séparé puis suite(résultat) dans la fenêtre,
        ou echec() si le travail n'a pas abouti."""
        self.echec = echec
        self.occupe = True
        self.arret.clear()
        self._fin_pause()
        self.b_pause["state"] = "normal" if pausable else "disabled"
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
                if quoi == "ouvert":
                    if not self.occupe:
                        self.etat["text"] = "Prêt."
                    if reste[0]:
                        messagebox.showerror("sovDrive", reste[0])
                    continue
                self.occupe = False
                self._montrer_progression()     # dernier état, souvent 100 %
                for b in self.boutons:
                    b["state"] = "normal"
                self.b_arret["state"] = "disabled"
                self.b_pause["state"] = "disabled"
                self._fin_pause()
                self.detail["text"] = ""
                self.etat["text"] = "Prêt."
                if self.fermer_ensuite:
                    self.destroy()
                    return
                if quoi == "erreur":
                    self.echec()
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
            self._montrer_progression()
        self.after(150, self._relever)

    def _montrer_progression(self):
        fait, total, nom = self.suivi.etat
        self.barre["value"] = 1000 * fait / total if total else 0
        if total:
            nom = nom if len(nom) < 80 else "…" + nom[-79:]
            self.detail["text"] = (f"{moteur.taille_lisible(fait)} / "
                                   f"{moteur.taille_lisible(total)}   {nom}")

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
            self._lancer(s.analyser, lambda plan: self._apres_analyse(s, plan, puis_copier),
                         pausable=True)

    def _apres_analyse(self, s, plan, puis_copier):
        self.ecrire(plan.resume())
        if not puis_copier:
            return
        if plan.vide and not plan.illisibles:
            messagebox.showinfo("sovDrive", "La sauvegarde est déjà à jour.")
            return
        question = plan.resume() + "\n\nLancer la sauvegarde ?"
        if plan.adoptes:
            question = moteur.question_adoption(plan.adoptes) + "\n\n" + plan.resume()
        if plan.suppression_massive:
            question = ("ATTENTION : beaucoup de fichiers de la copie sont absents de la source. "
                        "Est-ce normal ?\n\n" + question)
        prudence = plan.suppression_massive or plan.adoptes
        if messagebox.askyesno("sovDrive", question, icon="warning" if prudence else "question",
                               default="no" if prudence else "yes"):
            plan.accorder()
            self._lancer(lambda: s.executer(plan), self._apres_copie, pausable=True)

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

    def basculer_pause(self):
        if self.pause.is_set():
            self._fin_pause()
        else:
            self.pause.set()
            self.b_pause["text"] = "Reprendre"
            self.etat["text"] = "Pause demandée, à la fin de l'étape en cours…"

    def _fin_pause(self):
        self.pause.clear()
        self.b_pause["text"] = "Pause"

    def regler_priorite(self):
        """Prise en compte aussitôt, même pendant une sauvegarde."""
        (self.discret.set if self.faible.get() else self.discret.clear)()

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


class DialogueTelephone(tk.Toplevel):
    """Choix d'un ou plusieurs dossiers voisins dans l'arborescence du téléphone, lue au fur et à mesure."""

    CONSIGNE = ("Dépliez les dossiers avec la flèche ou un double-clic.\n"
                "Pour choisir plusieurs dossiers voisins : Ctrl + clic ou Maj + clic.")
    VOISINS = ("Seuls des dossiers voisins peuvent être choisis ensemble :\n"
               "ils doivent se trouver dans le même dossier.")
    ABSENT = ("Aucun téléphone trouvé. Branchez-le, déverrouillez-le et choisissez\n"
              "« Transfert de fichiers » sur son écran, puis cliquez sur Actualiser.")

    def __init__(self, parent, niveaux, choisi):
        super().__init__(parent)
        self.parent = parent
        self.title("Dossier du téléphone")
        self.transient(parent)
        self.geometry("560x480")
        self.minsize(460, 300)
        cadre = ttk.Frame(self, padding=14)
        cadre.pack(fill="both", expand=True)
        self.titre = ttk.Label(cadre)
        self.titre.pack(anchor="w")
        barre = ttk.Frame(cadre)
        barre.pack(side="bottom", anchor="w")
        self.b_choisir = ttk.Button(barre, command=self.choisir)
        self.b_choisir.pack(side="left", padx=(0, 8))
        ttk.Button(barre, text="Actualiser", command=self.recharger).pack(side="left", padx=(0, 8))
        ttk.Button(barre, text="Annuler", command=self.destroy).pack(side="left")
        zone = ttk.Frame(cadre)
        zone.pack(fill="both", expand=True, pady=8)
        self.arbre = ttk.Treeview(zone, show="tree", selectmode="extended")
        defile = ttk.Scrollbar(zone, command=self.arbre.yview)
        self.arbre["yscrollcommand"] = defile.set
        defile.pack(side="right", fill="y")
        self.arbre.pack(side="left", fill="both", expand=True)
        self.arbre.bind("<<TreeviewOpen>>", lambda _: self.deplier(self.arbre.focus()))
        self.arbre.bind("<<TreeviewSelect>>", lambda _: self.selectionner())
        self.afficher(niveaux, choisi)
        self.grab_set()
        self.arbre.focus_set()

    def afficher(self, niveaux, choisi):
        """Affiche les niveaux lus et sélectionne les dossiers `choisi`, ou à défaut le
        parent le plus proche."""
        if not self.winfo_exists():
            return
        self.arbre.delete(*self.arbre.get_children())
        self.noeuds = {(): ""}          # chemin -> ligne de l'arbre
        self.chemins = {}               # ligne de l'arbre -> chemin
        self.lus = set()
        self.retenus = []
        self.corrigee = False           # sélection en cours de correction
        for dossier, noms in niveaux:
            self._remplir(tuple(dossier), noms)
            if dossier:
                self.arbre.item(self.noeuds[tuple(dossier)], open=True)
        vises = [tuple(c) for c in choisi if tuple(c) in self.noeuds]
        if not vises:
            vise = tuple(choisi[0])
            while vise not in self.noeuds:
                vise = vise[:-1]
            vises = [vise]
        if vises[0]:
            ligne = self.noeuds[vises[0]]
            self.arbre.selection_set(*(self.noeuds[v] for v in vises))
            self.arbre.focus(ligne)
            self.arbre.update_idletasks()
            self.arbre.see(ligne)
        self.titre["text"] = self.CONSIGNE if niveaux[0][1] else self.ABSENT
        self.selectionner()

    def _remplir(self, chemin, noms):
        ligne = self.noeuds[chemin]
        self.arbre.delete(*self.arbre.get_children(ligne))
        self.lus.add(chemin)
        for nom in noms:
            enfant = self.arbre.insert(ligne, "end", text=nom)
            self.noeuds[chemin + (nom,)] = enfant
            self.chemins[enfant] = chemin + (nom,)
            self.arbre.insert(enfant, "end", text="Lecture…")       # rend la ligne dépliable

    def deplier(self, ligne):
        chemin = self.chemins.get(ligne)
        if not chemin or chemin in self.lus:
            return
        if self.parent.occupe:          # une lecture à la fois
            self.after_idle(self._replier, ligne)
            return
        self.titre["text"] = "Lecture du téléphone…"

        def lu(noms):
            if self.winfo_exists():
                self._remplir(chemin, noms)
                self.titre["text"] = self.CONSIGNE if noms else (
                    f"« {chemin[-1]} » ne contient pas de sous-dossier.")
        self.parent._lancer(lambda: telephone.explorer(list(chemin)), lu,
                            lambda: self._replier(ligne))

    def _replier(self, ligne):
        if self.winfo_exists():
            self.arbre.item(ligne, open=False)
            if not self.parent.occupe:
                self.titre["text"] = self.CONSIGNE

    def recharger(self):
        if not self.parent.occupe:
            vise = self.retenus or self.parent.chemins_telephone()
            self.titre["text"] = "Lecture du téléphone…"
            self.parent._lancer(lambda: telephone.arborescence(list(vise[0])),
                                lambda niveaux: self.afficher(niveaux, vise),
                                lambda: self.afficher([([], [])], [[]]))

    def selectionner(self):
        """Ne garde que des dossiers voisins, ceux du premier dossier choisi."""
        if self.corrigee:               # rappel dû à la correction ci-dessous
            self.corrigee = False
            return
        choix = {ligne: self.chemins[ligne] for ligne in self.arbre.selection()
                 if ligne in self.chemins}
        avant = [c for c in choix.values() if c in self.retenus]
        parent = (avant or list(choix.values()) or [()])[0][:-1]
        gardes = [ligne for ligne, c in choix.items() if c[:-1] == parent]
        self.retenus = [choix[ligne] for ligne in gardes]
        if len(gardes) < len(self.arbre.selection()):
            self.corrigee = True
            self.arbre.selection_set(*gardes)
            self.titre["text"] = self.VOISINS
        elif self.titre["text"] == self.VOISINS:
            self.titre["text"] = self.CONSIGNE
        self.actualiser()

    def actualiser(self):
        # Pas le téléphone ni un stockage entier : au moins un dossier
        possible = bool(self.retenus) and len(self.retenus[0]) > 2
        texte = "Choisir ce dossier"
        if possible and len(self.retenus) > 1:
            texte = f"Choisir les {len(self.retenus)} dossiers"
        elif possible:
            nom = self.retenus[0][-1]
            texte = f"Choisir « {nom if len(nom) <= 30 else nom[:29] + '…'} »"
        self.b_choisir["text"] = texte
        self.b_choisir["state"] = "normal" if possible else "disabled"

    def choisir(self):
        if not self.parent.occupe:
            self.parent.choisir_telephone(self.retenus)
            self.destroy()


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
        ttk.Label(cadre, text=f"Dossier : {sauvegarde.corbeille}").pack(anchor="w")
        self.liste = tk.Listbox(cadre, selectmode="extended", width=70, height=12)
        for nom, octets in sessions:
            self.liste.insert("end", f"{nom}   ({moteur.taille_lisible(octets)})")
        self.liste.pack(fill="both", expand=True, pady=8)
        ttk.Button(cadre, text="Tout sélectionner",
                   command=lambda: self.liste.selection_set(0, "end")).pack(side="left")
        ttk.Button(cadre, text="Supprimer définitivement",
                   command=self.supprimer).pack(side="left", padx=8)
        if moteur.WINDOWS and sessions:
            ttk.Button(cadre, text="Ouvrir dans l'Explorateur",
                       command=lambda: os.startfile(sauvegarde.corbeille)).pack(
                           side="left", padx=(0, 8))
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
