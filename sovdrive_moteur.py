# -*- coding: utf-8 -*-
# =============================================================================
#  sovDrive - moteur de sauvegarde
#  CGExcel - Cyrille Gindre - (c) 2026
#  Version : 0.9.0
#  Licence : MIT + BAL 1.0 - Bonne Action License (voir le fichier LICENSE)
#  En échange, une seule chose vous est demandée, sur l'honneur : faire une
#  bonne action chaque jour. Aider un voisin, sourire à un inconnu, ramasser
#  un papier… c'est vous qui voyez.
# =============================================================================
"""Copie incrémentale d'un dossier (OneDrive ou non) vers un disque externe.

Arborescence créée dans le dossier de destination :
    <nom de la source>/         copie conforme de la source
    _sovDrive/Corbeille/<date_heure> - <nom>/   fichiers remplacés ou supprimés
    _sovDrive/                  repères, journaux, fichiers temporaires
Plusieurs sources peuvent partager une destination : chacune a sa copie et son repère.

La source n'est jamais modifiée. Seule action sur elle : redemander à OneDrive
de laisser « en ligne uniquement » un fichier qui l'était avant la copie.
"""

import argparse
import fnmatch
import hashlib
import json
import os
import re
import shutil
import stat
import sys
import threading
import time
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import sovdrive_telephone as tel

VERSION = "0.9.0"
PHRASE_BAL = (
    "En échange, une seule chose vous est demandée, sur l'honneur : faire une "
    "bonne action chaque jour. Aider un voisin, sourire à un inconnu, ramasser "
    "un papier… c'est vous qui voyez."
)

WINDOWS = os.name == "nt"
Go = 1024 ** 3
BLOC = 4 * 1024 * 1024
TOLERANCE_DATE = 2.0            # secondes (précision des disques exFAT)
ERREURS_DE_SUITE_MAX = 20
ATTENTE_EFFACEMENT = 10          # secondes laissées à OneDrive pour lâcher un dossier

DOSSIER_MIROIR = "Sauvegarde"    # nom d'avant la version 0.3.1, ou source sans nom (D:\)
DOSSIER_CORBEILLE = "Corbeille"
DOSSIER_TECHNIQUE = "_sovDrive"
FORMAT_SESSION = "%Y-%m-%d_%Hh%Mm%S"
MOTIF_SESSION = re.compile(r'^\d{4}-\d{2}-\d{2}_\d{2}h\d{2}m\d{2}( - [^\\/:*?"<>|]+)?$')
LONGUEUR_DATE = 19              # 2026-12-30_13h32m21, avant le nom de la source

# Fichiers système ou verrous temporaires, sans intérêt dans une sauvegarde
IGNORES = ("~$*", "thumbs.db", "desktop.ini",
           ".849c9593-d756-4e56-8d6e-42412f2a707b")

# Attributs Windows des fichiers OneDrive
ATTR_OFFLINE = 0x1000
ATTR_RECALL_ON_OPEN = 0x40000
ATTR_PINNED = 0x80000
ATTR_UNPINNED = 0x100000
ATTR_RECALL_ON_DATA_ACCESS = 0x400000
ATTRS_EN_LIGNE = ATTR_OFFLINE | ATTR_RECALL_ON_OPEN | ATTR_RECALL_ON_DATA_ACCESS
TAG_JONCTION = 0xA0000003


class ErreurSauvegarde(Exception):
    """Erreur qui interdit de commencer ou de poursuivre la sauvegarde."""


class Interruption(Exception):
    """Arrêt demandé par l'utilisateur."""


# --------------------------------------------------------------- utilitaires

def lp(chemin):
    """Chemin absolu, avec le préfixe Windows levant la limite de 260 caractères."""
    chemin = os.path.abspath(chemin)
    if not WINDOWS or chemin.startswith("\\\\?\\"):
        return chemin
    if chemin.startswith("\\\\"):
        return "\\\\?\\UNC\\" + chemin[2:]
    return "\\\\?\\" + chemin


def cle(rel):
    """Clé de comparaison : Windows ne distingue pas majuscules et minuscules."""
    return rel.lower() if WINDOWS else rel


def taille_lisible(n):
    for unite in ("octets", "Ko", "Mo", "Go"):
        if n < 1024:
            return f"{n:.0f} {unite}" if unite == "octets" else f"{n:.1f} {unite}".replace(".", ",")
        n /= 1024
    return f"{n:.2f} To".replace(".", ",")


def retirer_dossier(chemin):
    """Supprime un dossier vide, même marqué « lecture seule » comme le fait OneDrive."""
    try:
        os.rmdir(chemin)
    except PermissionError:
        os.chmod(chemin, stat.S_IRWXU)
        os.rmdir(chemin)


def effacer_arborescence(chemin):
    """Supprime définitivement un dossier et son contenu, en insistant si OneDrive ou
    l'antivirus retient un élément. Un reste de dossiers vides n'est pas une erreur."""
    limite = time.monotonic() + ATTENTE_EFFACEMENT

    def insister(fonction, element, erreur):
        erreur = erreur if isinstance(erreur, BaseException) else erreur[1]
        if fonction not in (os.unlink, os.remove, os.rmdir):
            raise erreur
        while True:
            try:
                os.chmod(element, stat.S_IRWXU)
                fonction(element)
                return
            except FileNotFoundError:
                return
            except OSError:
                if time.monotonic() > limite:
                    raise
                time.sleep(0.3)
    try:
        shutil.rmtree(chemin, **{
            "onexc" if sys.version_info >= (3, 12) else "onerror": insister})
    except OSError:
        if any(fichiers for _, _, fichiers in os.walk(chemin)):
            raise


def est_ignore(nom):
    return any(fnmatch.fnmatchcase(nom.lower(), motif) for motif in IGNORES)


def est_dans(enfant, parent):
    enfant = os.path.normcase(os.path.realpath(enfant))
    parent = os.path.normcase(os.path.realpath(parent))
    try:
        return os.path.commonpath([enfant, parent]) == parent
    except ValueError:          # lecteurs différents
        return False


class Suivi:
    """Compte rendu d'avancement ; l'interface en fournit sa propre version."""

    def message(self, texte):
        pass

    def progression(self, fait, total, nom):
        pass


class Nuage:
    """Accès à l'état OneDrive des fichiers (sans effet hors de Windows)."""

    def en_ligne(self, infos):
        return bool(getattr(infos, "st_file_attributes", 0) & ATTRS_EN_LIGNE)

    def liberer(self, chemin):
        """Équivalent de « Libérer de l'espace » (attrib +U -P). OneDrive agit
        ensuite de lui-même, et jamais sur un fichier non synchronisé."""
        if not WINDOWS:
            return
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.SetFileAttributesW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD]
        k32.SetFileAttributesW.restype = wintypes.BOOL
        actuels = os.lstat(chemin).st_file_attributes
        # Seuls ces attributs sont acceptés par SetFileAttributesW
        modifiables = 0x1 | 0x2 | 0x4 | 0x20 | 0x2000
        voulus = (actuels & modifiables) | ATTR_UNPINNED
        if not k32.SetFileAttributesW(chemin, voulus):
            raise ctypes.WinError(ctypes.get_last_error())


def empecher_veille(actif):
    """Évite la mise en veille du PC. À appeler depuis le fil qui travaille."""
    if WINDOWS:
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(
            0x80000000 | (0x1 if actif else 0))


_fil = threading.local()        # priorité actuelle de chaque fil


def regler_priorite(faible):
    """Fait passer le fil en cours en arrière-plan : Windows sert alors les autres
    programmes d'abord, pour le processeur comme pour les disques. Vrai si c'est fait."""
    if faible == getattr(_fil, "faible", False):
        return True
    _fil.faible = faible
    if not WINDOWS:
        return True
    import ctypes
    k32 = ctypes.WinDLL("kernel32")
    k32.GetCurrentThread.restype = ctypes.c_void_p
    k32.SetThreadPriority.argtypes = [ctypes.c_void_p, ctypes.c_int]
    # THREAD_MODE_BACKGROUND_BEGIN / _END
    return bool(k32.SetThreadPriority(k32.GetCurrentThread(), 0x10000 if faible else 0x20000))


# ------------------------------------------------------------------- analyse

@dataclass
class Fichier:
    rel: str
    taille: int
    date: float
    en_ligne: bool = False


@dataclass
class Inventaire:
    fichiers: dict = field(default_factory=dict)
    dossiers: dict = field(default_factory=dict)
    illisibles: list = field(default_factory=list)      # (rel, erreur)
    liens: list = field(default_factory=list)


@dataclass
class Plan:
    session: str
    nouveaux: list
    modifies: list
    supprimes: list
    dossiers_a_creer: list
    dossiers_a_retirer: list
    illisibles: list
    liens: list
    nb_miroir: int
    nb_source: int
    copie: str = ""             # dossier qui reçoit la copie
    adoption: bool = False      # ce dossier existait déjà, sans venir de sovDrive
    accord: bool = False        # l'utilisateur accepte d'en faire la copie miroir

    def accorder(self):
        self.accord = True

    @property
    def adoptes(self):
        return [os.path.basename(self.copie)] if self.adoption else []

    @property
    def a_copier(self):
        return self.nouveaux + self.modifies

    @property
    def octets(self):
        return sum(f.taille for f in self.a_copier)

    @property
    def octets_en_ligne(self):
        return sum(f.taille for f in self.a_copier if f.en_ligne)

    @property
    def suppression_massive(self):
        return len(self.supprimes) > 20 and len(self.supprimes) > 0.2 * self.nb_miroir

    @property
    def vide(self):
        return not (self.a_copier or self.supprimes or self.dossiers_a_creer
                    or self.dossiers_a_retirer or self.adoption)

    def resume(self):
        lignes = [
            f"Fichiers dans la source : {self.nb_source}",
            f"Nouveaux : {len(self.nouveaux)}",
            f"Modifiés : {len(self.modifies)}",
            f"{'Absents' if self.adoption else 'Supprimés'} de la source (iront dans la Corbeille) : {len(self.supprimes)}",
            f"Volume à copier : {taille_lisible(self.octets)}, dont "
            f"{taille_lisible(self.octets_en_ligne)} à télécharger depuis OneDrive",
        ]
        if self.illisibles:
            lignes.append(f"Éléments illisibles : {len(self.illisibles)} (voir le journal)")
        if self.liens:
            lignes.append(f"Raccourcis système non suivis : {len(self.liens)}")
        lignes.append(f"Copie dans : {self.copie}")
        if self.adoption:
            lignes.append("Ce dossier existait déjà, sans venir de sovDrive.")
        return "\n".join(lignes)


@dataclass
class Bilan:
    copies: int = 0
    octets: int = 0
    mis_en_corbeille: int = 0
    erreurs: list = field(default_factory=list)
    non_liberes: int = 0
    interrompu: bool = False
    journal: str = ""

    def resume(self):
        etat = "Sauvegarde interrompue" if self.interrompu else (
            "Sauvegarde terminée AVEC DES ERREURS" if self.erreurs else "Sauvegarde terminée")
        lignes = [
            etat,
            f"Fichiers copiés : {self.copies} ({taille_lisible(self.octets)})",
            f"Fichiers mis dans la Corbeille : {self.mis_en_corbeille}",
            f"Erreurs : {len(self.erreurs)}",
        ]
        if self.non_liberes:
            lignes.append(f"Fichiers que OneDrive n'a pas encore libérés du PC : {self.non_liberes}")
        if self.interrompu or self.erreurs:
            lignes.append("Relancez sovDrive : seuls les fichiers manquants seront repris.")
        lignes.append(f"Journal : {self.journal}")
        return "\n".join(lignes)


class Sauvegarde:
    def __init__(self, source, destination, reserve=20 * Go, suivi=None,
                 nuage=None, arret=None, attente_max=180, telephone=None,
                 pause=None, discret=None):
        if not source or not destination:
            raise ErreurSauvegarde("Indiquez le dossier à sauvegarder et la destination.")
        # Téléphone branché en USB (sans lettre de lecteur), ou None pour un dossier
        self.telephone = telephone or (tel.Telephone(source) if tel.est_telephone(source) else None)
        self.source = source if self.telephone else os.path.abspath(source)
        self.destination = os.path.abspath(destination)
        self.reserve = reserve
        self.suivi = suivi or Suivi()
        self.nuage = nuage or Nuage()
        # Commandes données par la fenêtre, lues par le fil qui travaille
        self.arret = arret or threading.Event()
        self.pause = pause or threading.Event()
        self.discret = discret or threading.Event()     # priorité faible
        self._eveille = False       # mise en veille du PC empêchée
        self._etape = "Reprise…"    # message à remettre après une pause
        self.attente_max = attente_max
        # La copie porte le nom du dossier source
        nom = self.telephone.chemin[-1] if self.telephone and self.telephone.chemin else (
            os.path.basename(self.source))
        if (not nom or tel.NOM_IMPOSSIBLE.search(nom)
                or nom.lower() in (DOSSIER_CORBEILLE.lower(), DOSSIER_TECHNIQUE.lower())):
            nom = DOSSIER_MIROIR
        self.miroir_voulu = self.miroir = os.path.join(self.destination, nom)
        self.technique = os.path.join(self.destination, DOSSIER_TECHNIQUE)
        self.corbeille = os.path.join(self.technique, DOSSIER_CORBEILLE)
        self.ancienne_corbeille = os.path.join(self.destination, DOSSIER_CORBEILLE)  # avant 0.6.0
        self.sources = os.path.join(self.technique, "sources")
        self.ancien_repere = os.path.join(self.technique, "destination.json")    # avant la 0.5.0
        self.repere = self.note = None      # fixés par verifier()
        self._a_verifier = []       # fichiers dont la libération est demandée
        self._journal = None

    # ------------------------------------------------------------- contrôles

    def _connexion(self):
        """Contexte à ouvrir pour lire la source (sans effet pour un dossier)."""
        return self.telephone.connecter() if self.telephone else nullcontext()

    def verifier(self, source_utile=True):
        if self.telephone:
            if source_utile and not self.telephone.present():
                raise ErreurSauvegarde(
                    f"Dossier introuvable : {self.source}\nLe téléphone est-il déverrouillé, en "
                    "mode « Transfert de fichiers » ?")
        elif not os.path.isdir(lp(self.source)):
            raise ErreurSauvegarde(f"Dossier à sauvegarder introuvable : {self.source}")
        if not os.path.isdir(lp(self.destination)):
            raise ErreurSauvegarde(
                f"Destination introuvable : {self.destination}\nLe disque est-il branché ?")
        if not self.telephone and (est_dans(self.destination, self.source)
                                   or est_dans(self.source, self.destination)):
            raise ErreurSauvegarde(
                "La source et la destination ne doivent pas être l'une dans l'autre.")
        self.a_adopter = False
        reperes = self._lire_reperes()
        self.deja_utilisee = bool(reperes)
        for fichier, repere in reperes:
            if os.path.normcase(repere["source"]) == os.path.normcase(self.source):
                self.repere, self.note = fichier, repere.get("miroir")
                self.miroir = self._miroir_existant()
                return
        self.repere, self.note = None, None
        self.miroir = self._miroir_nouveau([x for _, x in reperes])

    def _lire_reperes(self):
        """[(fichier, contenu)] : un repère par source sauvegardée dans cette destination."""
        fichiers = []
        if os.path.isdir(lp(self.sources)):
            fichiers = [os.path.join(self.sources, nom) for nom in sorted(os.listdir(lp(self.sources)))
                        if nom.endswith(".json")]
        if os.path.exists(lp(self.ancien_repere)):
            fichiers.append(self.ancien_repere)
        reperes = []
        for fichier in fichiers:
            try:
                with open(lp(fichier), encoding="utf-8") as f:
                    repere = json.load(f)
                repere["source"].lower()
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
                raise ErreurSauvegarde(f"Repère illisible : {fichier} ({e})")
            reperes.append((fichier, repere))
        return reperes

    def _miroir_existant(self):
        """Dossier de la copie d'une source déjà sauvegardée ici."""
        if self.note:
            return os.path.join(self.destination, os.path.basename(self.note))
        ancien = os.path.join(self.destination, DOSSIER_MIROIR)
        return ancien if os.path.isdir(lp(ancien)) else self.miroir_voulu

    def _miroir_nouveau(self, reperes):
        """Dossier pour une nouvelle source : « Nom », ou « Nom (2) » si une autre
        source du même nom est déjà sauvegardée ici."""
        pris = set()
        for x in reperes:
            if x.get("miroir"):
                pris.add(x["miroir"].lower())
            else:                       # copie d'avant la 0.3.1, pas encore renommée
                pris |= {DOSSIER_MIROIR.lower(), re.split(r"[\\/]", x["source"])[-1].lower()}
        base = nom = os.path.basename(self.miroir_voulu)
        n = 1
        while nom.lower() in pris:
            n += 1
            nom = f"{base} ({n})"
        miroir = os.path.join(self.destination, nom)
        if os.path.isdir(lp(miroir)) and not os.path.islink(lp(miroir)):
            # Utilisable seulement avec l'accord de l'utilisateur, sauf s'il est vide
            self.a_adopter = bool(os.listdir(lp(miroir)))
        elif os.path.lexists(lp(miroir)):
            raise ErreurSauvegarde(
                f"La destination contient déjà « {nom} », que sovDrive "
                "n'a pas créé. Choisissez un autre dossier de destination.")
        return miroir

    def _noter_repere(self):
        os.makedirs(lp(self.sources), exist_ok=True)
        nom = os.path.basename(self.miroir)
        self.repere, self.note = os.path.join(self.sources, nom + ".json"), nom
        with open(lp(self.repere + ".tmp"), "w", encoding="utf-8") as f:
            json.dump({"source": self.source, "version": VERSION, "miroir": nom},
                      f, ensure_ascii=False)
        os.replace(lp(self.repere + ".tmp"), lp(self.repere))

    def _renommer_ancien_miroir(self):
        """Avant la version 0.3.1, la copie s'appelait toujours « Sauvegarde »."""
        if self.miroir == self.miroir_voulu:
            return True
        if os.path.lexists(lp(self.miroir_voulu)):
            return False                # nom déjà pris : on garde l'ancien
        try:
            os.rename(lp(self.miroir), lp(self.miroir_voulu))
        except OSError:
            return False                # dossier ouvert ailleurs : au prochain lancement
        self.miroir = self.miroir_voulu
        return True

    def _deplacer_ancienne_corbeille(self):
        """Avant la version 0.6.0, la Corbeille était à côté des copies. Seules les
        sessions de sovDrive sont déplacées ; ce qui résiste attendra la fois suivante."""
        if not self.deja_utilisee or not os.path.isdir(lp(self.ancienne_corbeille)):
            return
        os.makedirs(lp(self.corbeille), exist_ok=True)
        for nom in os.listdir(lp(self.ancienne_corbeille)):
            cible = os.path.join(self.corbeille, nom)
            if MOTIF_SESSION.match(nom) and not os.path.lexists(lp(cible)):
                try:
                    os.rename(lp(os.path.join(self.ancienne_corbeille, nom)), lp(cible))
                except OSError:
                    pass
        try:
            os.rmdir(lp(self.ancienne_corbeille))
        except OSError:
            pass                        # pas vide : on la laisse

    def _preparer_destination(self):
        self._deplacer_ancienne_corbeille()
        if not self.repere:
            self._noter_repere()
        elif self.repere == self.ancien_repere and (self.note or self._renommer_ancien_miroir()):
            self._noter_repere()
            os.remove(lp(self.ancien_repere))
        for d in (self.miroir, self.corbeille, os.path.join(self.technique, "journaux")):
            os.makedirs(lp(d), exist_ok=True)
        # Un dossier temporaire par source : deux sauvegardes peuvent tourner ensemble
        self.temp = os.path.join(self.technique, "temp", os.path.basename(self.miroir))
        shutil.rmtree(lp(self.temp), ignore_errors=True)
        os.makedirs(lp(self.temp), exist_ok=True)

    def _stop(self, pause_possible=True):
        """Point de contrôle : arrêt, pause, priorité. Renvoie la durée de la pause."""
        if self.arret.is_set():
            raise Interruption()
        regler_priorite(self.discret.is_set())
        if not pause_possible or not self.pause.is_set():
            return 0
        debut = time.monotonic()
        self.suivi.message("En pause.")
        if self._eveille:
            empecher_veille(False)
        while self.pause.is_set():
            if self.arret.wait(0.2):
                raise Interruption()
        if self._eveille:
            empecher_veille(True)
        self.suivi.message(self._etape)
        return time.monotonic() - debut

    # --------------------------------------------------------------- analyse

    def inventorier(self, racine, est_source):
        """Parcourt une arborescence sans ouvrir (donc sans télécharger) un fichier."""
        inv = Inventaire()
        pile = [""]
        while pile:
            self._stop()
            rel_dossier = pile.pop()
            try:
                with os.scandir(lp(os.path.join(racine, rel_dossier))) as it:
                    entrees = list(it)
            except OSError as e:
                if not rel_dossier:
                    raise ErreurSauvegarde(f"Lecture impossible : {racine} ({e})")
                inv.illisibles.append((rel_dossier, str(e)))
                continue
            for entree in entrees:
                rel = os.path.join(rel_dossier, entree.name)
                if est_source and est_ignore(entree.name):
                    continue
                try:
                    infos = entree.stat(follow_symlinks=False)
                except OSError as e:
                    inv.illisibles.append((rel, str(e)))
                    continue
                if (stat.S_ISLNK(infos.st_mode)
                        or getattr(infos, "st_reparse_tag", 0) == TAG_JONCTION):
                    inv.liens.append(rel)
                elif stat.S_ISDIR(infos.st_mode):
                    inv.dossiers[cle(rel)] = rel
                    pile.append(rel)
                elif stat.S_ISREG(infos.st_mode):
                    inv.fichiers[cle(rel)] = Fichier(
                        rel, infos.st_size, infos.st_mtime,
                        est_source and self.nuage.en_ligne(infos))
            if est_source and len(inv.fichiers) % 50 == 0:
                self.suivi.message(f"Analyse : {len(inv.fichiers)} fichiers…")
        return inv

    def inventorier_telephone(self):
        inv = Inventaire()
        pile = [""]
        vus = 0

        def etape():
            nonlocal vus
            self._stop()
            vus += 1
            if vus % 20 == 0:
                self.suivi.message(f"Analyse du téléphone : {vus} éléments…")

        while pile:
            rel_dossier = pile.pop()
            try:
                objets = self.telephone.lister(rel_dossier, etape)
            except OSError as e:
                if not rel_dossier or not self.telephone.present():
                    raise ErreurSauvegarde(f"Lecture du téléphone impossible : {e}")
                inv.illisibles.append((rel_dossier, str(e)))
                continue
            for o in objets:
                if not o.nom:
                    # Nom inconnu : rien de ce dossier ne doit passer pour supprimé
                    inv.illisibles.append((rel_dossier, "élément sans nom sur le téléphone"))
                    continue
                if est_ignore(o.nom):
                    continue
                rel = os.path.join(rel_dossier, o.nom)
                if tel.NOM_IMPOSSIBLE.search(o.nom):
                    inv.illisibles.append((rel, "nom de fichier impossible sous Windows"))
                elif cle(rel) in inv.fichiers or cle(rel) in inv.dossiers:
                    inv.illisibles.append((rel, "deux éléments portent ce nom"))
                elif o.dossier:
                    inv.dossiers[cle(rel)] = rel
                    pile.append(rel)
                elif o.taille is None:
                    inv.illisibles.append((rel, "taille inconnue"))
                else:
                    inv.fichiers[cle(rel)] = Fichier(rel, o.taille, o.date, False)
        return inv

    def analyser(self):
        try:
            with self._connexion():
                self.verifier()
                self.suivi.message("Analyse de la source…")
                src = (self.inventorier_telephone() if self.telephone
                       else self.inventorier(self.source, True))
        except OSError as e:
            raise ErreurSauvegarde(str(e))
        self.suivi.message("Analyse de la sauvegarde existante…")
        dst = (self.inventorier(self.miroir, False)
               if os.path.isdir(lp(self.miroir)) else Inventaire())
        if dst.illisibles:
            raise ErreurSauvegarde(
                f"Une partie de la sauvegarde existante est illisible : {dst.illisibles[0]}. "
                "Vérifiez le disque externe.")
        if dst.fichiers and not src.fichiers:
            raise ErreurSauvegarde(
                "Le dossier source ne contient aucun fichier alors que la sauvegarde en "
                "contient. Par sécurité, rien n'a été modifié.")

        proteges = [cle(rel) for rel, _ in src.illisibles]

        def protege(k):
            """Vrai si l'élément se trouve là où la source n'a pas pu être lue."""
            return any(not p or k == p or k.startswith(p + os.sep) for p in proteges)

        nouveaux, modifies = [], []
        for k, f in src.fichiers.items():
            ancien = dst.fichiers.get(k)
            if ancien is None:
                nouveaux.append(f)
            elif (ancien.taille != f.taille
                  or not self._meme_date(ancien.date, f.date)):
                modifies.append(f)
        supprimes = [f for k, f in dst.fichiers.items()
                     if k not in src.fichiers and not protege(k)]
        ordre = lambda f: f.rel.lower()
        return Plan(
            session=(datetime.now().strftime(FORMAT_SESSION) + " - "
                     + os.path.basename(self.miroir)[:100].rstrip(". ")),
            copie=self.miroir, adoption=self.a_adopter,
            nouveaux=sorted(nouveaux, key=ordre),
            modifies=sorted(modifies, key=ordre),
            supprimes=sorted(supprimes, key=ordre),
            dossiers_a_creer=sorted(r for k, r in src.dossiers.items() if k not in dst.dossiers),
            # du plus profond au moins profond
            dossiers_a_retirer=sorted(
                (r for k, r in dst.dossiers.items()
                 if k not in src.dossiers and not protege(k)),
                key=lambda r: r.count(os.sep), reverse=True),
            illisibles=src.illisibles, liens=src.liens,
            nb_miroir=len(dst.fichiers), nb_source=len(src.fichiers))

    # ------------------------------------------------------------- exécution

    def _noter(self, texte):
        if self._journal:
            self._journal.write(texte + "\n")
            self._journal.flush()

    def _vers_corbeille(self, rel, session):
        cible = os.path.join(self.corbeille, session, rel)
        base, n = cible, 1
        while os.path.lexists(lp(cible)):
            n += 1
            cible = f"{base}.{n}"
        os.makedirs(lp(os.path.dirname(cible)), exist_ok=True)
        os.replace(lp(os.path.join(self.miroir, rel)), lp(cible))

    def _meme_date(self, a, b):
        return tel.meme_date(a, b) if self.telephone else abs(a - b) <= TOLERANCE_DATE

    def _infos_source(self, rel):
        return (self.telephone.infos(rel) if self.telephone
                else os.lstat(lp(os.path.join(self.source, rel))))

    def _ouvrir_source(self, rel):
        return (self.telephone.ouvrir(rel) if self.telephone
                else open(lp(os.path.join(self.source, rel)), "rb"))

    def _attendre_place(self, besoin):
        """Attend que OneDrive ait rendu assez de place sur le disque du PC."""
        limite = time.monotonic() + self.attente_max
        while True:
            limite += self._stop()
            libre = shutil.disk_usage(lp(self.source)).free
            if libre >= besoin + self.reserve:
                return
            if time.monotonic() > limite:
                raise OSError(
                    f"place insuffisante sur le disque du PC ({taille_lisible(libre)} libres, "
                    f"{taille_lisible(besoin)} nécessaires en plus de la réserve de "
                    f"{taille_lisible(self.reserve)})")
            self.suivi.message("Attente : OneDrive libère de la place sur le PC…")
            time.sleep(min(2, self.attente_max or 0.01))

    def _copier(self, f, session, avance):
        dst = os.path.join(self.miroir, f.rel)
        temp = lp(os.path.join(self.temp, "copie.tmp"))
        avant = self._infos_source(f.rel)
        en_ligne = self.nuage.en_ligne(avant)
        if en_ligne:
            self._attendre_place(avant.st_size)
        if shutil.disk_usage(lp(self.destination)).free < avant.st_size + 64 * 1024 * 1024:
            raise OSError("place insuffisante sur le disque de sauvegarde")
        try:
            lu = hashlib.blake2b()
            copies = 0
            with self._ouvrir_source(f.rel) as entree, open(temp, "wb") as sortie:
                while True:
                    # Un téléphone supporte mal une lecture suspendue : la pause
                    # attend alors la fin du fichier
                    self._stop(pause_possible=not self.telephone)
                    bloc = entree.read(BLOC)
                    if not bloc:
                        break
                    sortie.write(bloc)
                    lu.update(bloc)
                    copies += len(bloc)
                    avance(copies)
                sortie.flush()
                os.fsync(sortie.fileno())
            apres = self._infos_source(f.rel)
            if (copies != apres.st_size or apres.st_size != avant.st_size
                    or apres.st_mtime != avant.st_mtime):
                raise OSError("fichier modifié pendant la copie, à reprendre au prochain lancement")
            relu = hashlib.blake2b()
            with open(temp, "rb") as controle:
                while True:
                    self._stop()
                    bloc = controle.read(BLOC)
                    if not bloc:
                        break
                    relu.update(bloc)
            if relu.digest() != lu.digest():
                raise OSError("la copie relue diffère de l'original")
            if avant.st_mtime or not self.telephone:    # date parfois inconnue
                os.utime(temp, ns=(avant.st_atime_ns, avant.st_mtime_ns))
            os.makedirs(lp(os.path.dirname(dst)), exist_ok=True)
            # L'ancienne version n'est déplacée qu'une fois la nouvelle prête
            if os.path.lexists(lp(dst)):
                self._vers_corbeille(f.rel, session)
                remplace = 1
            else:
                remplace = 0
            os.replace(temp, lp(dst))
            return copies, remplace
        finally:
            if os.path.exists(temp):
                try:
                    os.remove(temp)
                except OSError:
                    pass
            if en_ligne:
                src = lp(os.path.join(self.source, f.rel))
                try:
                    self.nuage.liberer(src)
                    self._a_verifier.append(src)
                except OSError as e:
                    self._noter(f"NON LIBÉRÉ  {f.rel} : {e}")

    def _non_liberes(self, attente):
        limite = time.monotonic() + attente
        while True:
            reste = []
            for chemin in self._a_verifier:
                try:
                    if not self.nuage.en_ligne(os.lstat(chemin)):
                        reste.append(chemin)
                except OSError:
                    pass
            self._a_verifier = reste
            if not reste or self.arret.is_set() or time.monotonic() > limite:
                return len(reste)
            self.suivi.message(f"OneDrive libère encore {len(reste)} fichiers du PC…")
            time.sleep(2)

    def executer(self, plan):
        self.suivi.message("Préparation de la sauvegarde…")
        try:
            with self._connexion():
                return self._executer(plan)
        except OSError as e:
            if self.telephone:
                raise ErreurSauvegarde(str(e))
            raise

    def _executer(self, plan):
        self.verifier()
        if self.a_adopter and not plan.accord:
            raise ErreurSauvegarde(
                f"Le dossier « {os.path.basename(self.miroir)} » existe déjà dans la destination, "
                "sans venir de sovDrive. Rien n'a été modifié.")
        self._preparer_destination()
        bilan = Bilan(journal=os.path.join(
            self.technique, "journaux", plan.session + ".txt"))
        total, fait, de_suite = plan.octets, 0, 0
        with open(lp(bilan.journal), "w", encoding="utf-8-sig") as self._journal:
            self._noter(f"sovDrive {VERSION} - session {plan.session}")
            self._noter(f"Source : {self.source}\nDestination : {self.destination}\n")
            self._noter(plan.resume() + "\n")
            for rel, e in plan.illisibles:
                self._noter(f"ILLISIBLE   {rel} : {e}")
                bilan.erreurs.append((rel, e))
            for rel in plan.liens:
                self._noter(f"NON SUIVI   {rel}")
            self._eveille = True
            empecher_veille(True)
            try:
                for f in plan.supprimes:
                    self._stop()
                    try:
                        self._vers_corbeille(f.rel, plan.session)
                        bilan.mis_en_corbeille += 1
                        self._noter(f"CORBEILLE   {f.rel}")
                    except OSError as e:
                        self._echec(bilan, f.rel, e)
                for rel in plan.dossiers_a_retirer:
                    try:
                        retirer_dossier(lp(os.path.join(self.miroir, rel)))
                    except OSError:
                        pass            # dossier non vide : on le garde
                nb = len(plan.dossiers_a_creer)
                for i, rel in enumerate(plan.dossiers_a_creer, 1):
                    self._stop()
                    if i % 50 == 1:
                        self.suivi.message(f"Préparation : dossier {i} / {nb}")
                    try:
                        os.makedirs(lp(os.path.join(self.miroir, rel)), exist_ok=True)
                    except OSError as e:
                        self._echec(bilan, rel, e)
                for i, f in enumerate(plan.a_copier, 1):
                    self._stop()
                    self._etape = f"Copie {i} / {len(plan.a_copier)}"
                    self.suivi.message(self._etape)
                    self.suivi.progression(fait, total, f.rel)
                    try:
                        octets, remplace = self._copier(
                            f, plan.session,
                            lambda n, base=fait, nom=f.rel:
                                self.suivi.progression(base + n, total, nom))
                        bilan.copies += 1
                        bilan.octets += octets
                        bilan.mis_en_corbeille += remplace
                        de_suite = 0
                        self._noter(f"{'REMPLACÉ ' if remplace else 'COPIÉ    '}   {f.rel}")
                    except OSError as e:
                        self._echec(bilan, f.rel, e)
                        de_suite += 1
                        if de_suite >= ERREURS_DE_SUITE_MAX:
                            raise ErreurSauvegarde(
                                f"{de_suite} erreurs de suite, la sauvegarde s'arrête. "
                                f"Dernière erreur : {e}\nVérifiez la connexion Internet, "
                                "OneDrive et l'espace libre, puis relancez.")
                    fait += f.taille
                self.suivi.progression(total, total, "")
            except Interruption:
                bilan.interrompu = True
            except ErreurSauvegarde as e:
                self._noter(f"\nARRÊT : {e}")
                raise
            finally:
                self._eveille = False
                empecher_veille(False)
            bilan.non_liberes = self._non_liberes(min(60, self.attente_max))
            self._noter("\n" + bilan.resume())
        self._journal = None
        return bilan

    def _echec(self, bilan, rel, e):
        if not os.path.exists(lp(self.repere)):
            raise ErreurSauvegarde("Le disque de sauvegarde ne répond plus. A-t-il été débranché ?")
        if self.telephone and not self.telephone.present():
            raise ErreurSauvegarde(
                "Le téléphone ne répond plus. A-t-il été débranché ? Relancez la sauvegarde : "
                "seuls les fichiers manquants seront repris.")
        bilan.erreurs.append((rel, str(e)))
        self._noter(f"ERREUR      {rel} : {e}")

    # ------------------------------------------------------------- corbeille

    def contenu_corbeille(self, jours=0):
        """Sessions de la Corbeille vieilles d'au moins `jours` jours : [(nom, octets)]."""
        self.verifier(source_utile=False)
        self._deplacer_ancienne_corbeille()
        limite = datetime.now() - timedelta(days=jours)
        sessions = []
        if not os.path.isdir(lp(self.corbeille)):
            return sessions
        for nom in sorted(os.listdir(lp(self.corbeille))):
            if not MOTIF_SESSION.match(nom):
                continue
            if jours and datetime.strptime(nom[:LONGUEUR_DATE], FORMAT_SESSION) > limite:
                continue
            octets, nb = 0, 0
            for dossier, _, fichiers in os.walk(lp(os.path.join(self.corbeille, nom))):
                octets += sum(os.lstat(os.path.join(dossier, x)).st_size for x in fichiers)
                nb += len(fichiers)
            if not nb:                  # reste vide d'un effacement précédent
                for dossier, _, _ in os.walk(lp(os.path.join(self.corbeille, nom)), topdown=False):
                    try:
                        retirer_dossier(dossier)
                    except OSError:
                        pass
                continue
            sessions.append((nom, octets))
        return sessions

    def vider_corbeille(self, sessions):
        """Supprime définitivement les sessions indiquées (et rien d'autre)."""
        self.verifier(source_utile=False)
        echecs = []
        for nom, _ in sessions:
            if not MOTIF_SESSION.match(nom):
                raise ErreurSauvegarde(f"Nom de session inattendu : {nom}")
            try:
                effacer_arborescence(lp(os.path.join(self.corbeille, nom)))
            except FileNotFoundError:
                pass
            except OSError as e:
                echecs.append(f"- {nom} : {e.strerror or e}")
        if echecs:
            raise ErreurSauvegarde(
                "Une partie de la Corbeille n'a pas pu être effacée, sans doute parce qu'un "
                "fichier est ouvert ou en cours de synchronisation. Réessayez dans un moment.\n"
                + "\n".join(echecs[:10]))


# ------------------------------------------------- plusieurs dossiers à la suite

def decouper_sources(texte):
    """« D:\\Docs\\A | B | C » -> [D:\\Docs\\A, D:\\Docs\\B, D:\\Docs\\C]. Le signe | est interdit
    dans un nom de fichier : il ne peut pas prêter à confusion."""
    premier, *autres = [x.strip() for x in texte.split("|") if x.strip()] or [""]
    if tel.est_telephone(premier):
        parent = premier.rpartition("\\")[0] + "\\"
    else:
        parent = os.path.join(os.path.dirname(premier), "")
    sources = [premier]
    for x in autres:
        complet = x if tel.est_telephone(x) or os.path.dirname(x) else parent + x
        if os.path.normcase(complet) not in map(os.path.normcase, sources):
            sources.append(complet)
    return sources


class SuiviLot(Suivi):
    """Rapporte l'avancement d'une sauvegarde à celui de l'ensemble."""

    def __init__(self, suivi, nom):
        self.suivi, self.nom, self.fait, self.total = suivi, nom, 0, 0

    def message(self, texte):
        self.suivi.message(f"{self.nom} - {texte}")

    def progression(self, fait, total, nom):
        self.suivi.progression(self.fait + fait, self.total, os.path.join(self.nom, nom))


def question_adoption(noms):
    if len(noms) == 1:
        debut = (f"Le dossier « {noms[0]} » existe déjà dans la destination, sans venir de "
                 "sovDrive.\nVoulez-vous en faire la copie miroir de la source ?")
    else:
        liste = ", ".join(noms[:10]) + ("…" if len(noms) > 10 else "")
        debut = (f"{len(noms)} dossiers existent déjà dans la destination, sans venir de "
                 f"sovDrive : {liste}.\nVoulez-vous en faire les copies miroir de leurs sources ?")
    return debut + ("\n\nLes fichiers identiques seront gardés sans être recopiés. Ceux qui sont "
                    "différents ou absents de la source iront dans la Corbeille de sovDrive.")


class PlanLot:
    LIGNES_MAX = 15                 # pour que la question tienne à l'écran

    def __init__(self, plans):
        self.plans = plans
        self.vide = all(p.vide for p in plans)
        self.illisibles = [x for p in plans for x in p.illisibles]
        self.suppression_massive = any(p.suppression_massive for p in plans)
        self.octets = sum(p.octets for p in plans)
        self.adoptes = [nom for p in plans for nom in p.adoptes]

    def accorder(self):
        for p in self.plans:
            p.accorder()

    def resume(self):
        if len(self.plans) == 1:
            return self.plans[0].resume()
        lignes = [f"{len(self.plans)} dossiers, {taille_lisible(self.octets)} à copier, dont "
                  f"{taille_lisible(sum(p.octets_en_ligne for p in self.plans))} à télécharger "
                  "depuis OneDrive", ""]
        # Les dossiers à signaler d'abord, puis ceux qui changent
        plans = sorted(self.plans, key=lambda p: (
            not p.suppression_massive, not p.adoption, not p.illisibles, p.vide))
        for p in plans[:self.LIGNES_MAX]:
            nom = os.path.basename(p.copie)
            if p.vide and not p.illisibles:
                lignes.append(f"- {nom} : à jour")
                continue
            details = [f"{len(liste)} {mot if len(liste) == 1 else pluriel}" for liste, mot, pluriel in (
                (p.nouveaux, "nouveau", "nouveaux"), (p.modifies, "modifié", "modifiés"),
                (p.supprimes, *(("absent de la source", "absents de la source") if p.adoption
                               else ("supprimé", "supprimés"))),
                (p.illisibles, "illisible", "illisibles")) if liste]
            lignes.append(f"- {nom} : {', '.join(details) or 'aucun fichier à changer'} "
                          f"({taille_lisible(p.octets)})"
                          + (" - DOSSIER DÉJÀ PRÉSENT" if p.adoption else "")
                          + (" - BEAUCOUP DE SUPPRESSIONS" if p.suppression_massive else ""))
        if len(plans) > self.LIGNES_MAX:
            lignes.append(f"- et {len(plans) - self.LIGNES_MAX} autres dossiers")
        lignes += ["", f"Copies dans : {os.path.dirname(self.plans[0].copie)}"]
        return "\n".join(lignes)


class Lot:
    """Une ou plusieurs sources sauvegardées à la suite dans la même destination.
    Chacune garde sa propre copie, son journal et ses sessions de Corbeille."""

    def __init__(self, source, destination, reserve=20 * Go, suivi=None, **options):
        self.suivi = suivi or Suivi()
        sources = decouper_sources(source)
        self.suivis = [self.suivi if len(sources) == 1 else
                       SuiviLot(self.suivi, re.split(r"[\\/]", x)[-1]) for x in sources]
        self.sauvegardes = [Sauvegarde(x, destination, reserve, suivi, **options)
                            for x, suivi in zip(sources, self.suivis)]
        self.corbeille = self.sauvegardes[0].corbeille
        self.contenu_corbeille = self.sauvegardes[0].contenu_corbeille
        self.vider_corbeille = self.sauvegardes[0].vider_corbeille

    def analyser(self):
        return PlanLot([s.analyser() for s in self.sauvegardes])

    def executer(self, lot):
        if len(self.sauvegardes) == 1:
            return self.sauvegardes[0].executer(lot.plans[0])
        total = Bilan()
        fait = 0
        for s, suivi, plan in zip(self.sauvegardes, self.suivis, lot.plans):
            if plan.vide and not plan.illisibles:
                continue
            nom = os.path.basename(plan.copie)
            suivi.fait, suivi.total = fait, lot.octets
            try:
                b = s.executer(plan)
            except ErreurSauvegarde as e:
                raise ErreurSauvegarde(f"{nom} : {e}\n\nFichiers déjà copiés dans les dossiers "
                                       f"précédents : {total.copies}")
            total.copies += b.copies
            total.octets += b.octets
            total.mis_en_corbeille += b.mis_en_corbeille
            total.non_liberes += b.non_liberes
            total.erreurs += [(os.path.join(nom, rel), e) for rel, e in b.erreurs]
            total.journal = os.path.dirname(b.journal)
            fait += plan.octets
            if b.interrompu:
                total.interrompu = True
                break
        return total


# ---------------------------------------------------------- ligne de commande

class SuiviConsole(Suivi):
    def __init__(self):
        self.dernier = 0

    def progression(self, fait, total, nom):
        if total and time.monotonic() - self.dernier > 1:
            self.dernier = time.monotonic()
            print(f"{100 * fait / total:5.1f} %  {nom}", flush=True)


def main(argv=None):
    p = argparse.ArgumentParser(description=f"sovDrive {VERSION} - CGExcel")
    p.add_argument("source", help="dossier, ou « Téléphone : NOM\\Stockage\\Dossier » ; "
                                  "plusieurs dossiers voisins : \"D:\\Docs\\A | B | C\"")
    p.add_argument("destination")
    p.add_argument("--reserve", type=float, default=20,
                   help="Go à toujours laisser libres sur le PC (20 par défaut)")
    p.add_argument("--simulation", action="store_true", help="analyse sans rien copier")
    p.add_argument("--oui", action="store_true",
                   help="ne pas demander confirmation (sauf suppression massive ou dossier déjà présent)")
    p.add_argument("--priorite-faible", action="store_true",
                   help="laisser la priorité aux autres programmes")
    p.add_argument("--vider-corbeille", type=int, metavar="JOURS",
                   help="vide la Corbeille des sessions d'au moins JOURS jours (0 = tout)")
    a = p.parse_args(argv)
    try:
        discret = threading.Event()
        if a.priorite_faible:
            discret.set()
        s = Lot(a.source, a.destination, int(a.reserve * Go), SuiviConsole(), discret=discret)
        if a.vider_corbeille is not None:
            sessions = s.contenu_corbeille(a.vider_corbeille)
            print(f"{len(sessions)} session(s), {taille_lisible(sum(o for _, o in sessions))}")
            if sessions and input("Supprimer définitivement ? (oui/non) ").strip().lower() == "oui":
                s.vider_corbeille(sessions)
                print("Corbeille vidée.")
            return 0
        plan = s.analyser()
        print(plan.resume())
        if a.simulation:
            return 0
        if plan.suppression_massive:
            print("ATTENTION : beaucoup de fichiers sont absents de la source.")
        if plan.adoptes:
            print(question_adoption(plan.adoptes))
        if plan.suppression_massive or plan.adoptes or not a.oui:
            if input("Lancer la sauvegarde ? (oui/non) ").strip().lower() != "oui":
                return 1
        plan.accorder()
        bilan = s.executer(plan)
        print(bilan.resume())
        return 2 if bilan.erreurs or bilan.interrompu else 0
    except (ErreurSauvegarde, OSError) as e:
        print(f"ERREUR : {e}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
