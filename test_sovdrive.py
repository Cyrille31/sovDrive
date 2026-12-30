# -*- coding: utf-8 -*-
# sovDrive 0.9.0 - tests automatiques - CGExcel - Cyrille Gindre - (c) 2026
"""Lancer : python -m unittest   (n'utilise que des dossiers temporaires)"""

import ctypes
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from collections import namedtuple
from contextlib import contextmanager
from datetime import datetime
from unittest import mock

import sovdrive_moteur as m
import sovdrive_telephone as tel


class NuageSimule(m.Nuage):
    """Simule OneDrive : les fichiers en ligne uniquement portent une date repère.

    Le numéro de fichier (st_ino) ne convient pas : sous Windows, os.scandir le
    laisse à zéro.
    """

    DATE = 1e9

    def __init__(self):
        self.liberes = []

    def mettre_en_ligne(self, chemin):
        os.utime(chemin, (self.DATE, self.DATE))

    def en_ligne(self, infos):
        return infos.st_mtime == self.DATE

    def liberer(self, chemin):
        self.liberes.append(os.path.basename(chemin))


class TestSauvegarde(unittest.TestCase):
    def setUp(self):
        self.base = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.base, True)
        self.src = os.path.join(self.base, "Documents")
        self.dst = os.path.join(self.base, "Disque")
        os.makedirs(self.src)
        os.makedirs(self.dst)
        self.n = 0

    def ecrire(self, rel, texte):
        p = os.path.join(self.src, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(texte)
        return p

    def lire(self, *rel):
        with open(os.path.join(self.dst, *rel), encoding="utf-8") as f:
            return f.read()

    def sauver(self, **options):
        options.setdefault("reserve", 0)
        s = m.Sauvegarde(self.src, self.dst, **options)
        plan = s.analyser()
        self.n += 1
        plan.session = f"2026-01-01_00h00m{self.n:02d}"     # une session par appel
        return plan, s.executer(plan)

    def test_premiere_copie_puis_rien(self):
        p = self.ecrire(os.path.join("été", "a.txt"), "bonjour")
        os.utime(p, (1e9, 1e9))
        os.makedirs(os.path.join(self.src, "vide"))
        self.ecrire("~$verrou.docx", "x")
        _, bilan = self.sauver()
        self.assertEqual((bilan.copies, bilan.erreurs), (1, []))
        self.assertEqual(self.lire("Documents", "été", "a.txt"), "bonjour")
        self.assertTrue(os.path.isdir(os.path.join(self.dst, "Documents", "vide")))
        self.assertEqual(os.stat(os.path.join(self.dst, "Documents", "été", "a.txt")).st_mtime, 1e9)
        plan, _ = self.sauver()
        self.assertTrue(plan.vide)

    def test_modification_et_suppression_vont_en_corbeille(self):
        self.ecrire("a.txt", "v1")
        b = self.ecrire(os.path.join("d", "b.txt"), "b")
        self.sauver()
        self.ecrire("a.txt", "version 2")
        os.remove(b)
        os.rmdir(os.path.dirname(b))
        _, bilan = self.sauver()
        self.assertEqual(bilan.mis_en_corbeille, 2)
        self.assertEqual(self.lire("Documents", "a.txt"), "version 2")
        self.assertEqual(self.lire("_sovDrive", "Corbeille", "2026-01-01_00h00m02", "a.txt"), "v1")
        self.assertEqual(self.lire("_sovDrive", "Corbeille", "2026-01-01_00h00m02", "d", "b.txt"), "b")
        self.assertFalse(os.path.exists(os.path.join(self.dst, "Documents", "d")))

    def test_meme_taille_date_differente(self):
        p = self.ecrire("a.txt", "un")
        os.utime(p, (1e9, 1e9))
        self.sauver()
        self.ecrire("a.txt", "de")
        self.sauver()
        self.assertEqual(self.lire("Documents", "a.txt"), "de")

    def test_fichier_devient_dossier_et_inversement(self):
        p = self.ecrire("x", "fichier")
        q = self.ecrire(os.path.join("y", "z"), "z")
        self.sauver()
        os.remove(p)
        self.ecrire(os.path.join("x", "dedans"), "ok")
        shutil.rmtree(os.path.dirname(q))
        self.ecrire("y", "fichier y")
        _, bilan = self.sauver()
        self.assertEqual(bilan.erreurs, [])
        self.assertEqual(self.lire("Documents", "x", "dedans"), "ok")
        self.assertEqual(self.lire("Documents", "y"), "fichier y")

    def test_seuls_les_fichiers_en_ligne_sont_liberes(self):
        nuage = NuageSimule()
        nuage.mettre_en_ligne(self.ecrire("distant.txt", "d"))
        self.ecrire("local.txt", "l")
        plan, _ = self.sauver(nuage=nuage)
        self.assertEqual(plan.octets_en_ligne, 1)
        self.assertEqual(nuage.liberes, ["distant.txt"])

    def test_place_insuffisante_ne_telecharge_pas(self):
        nuage = NuageSimule()
        nuage.mettre_en_ligne(self.ecrire("distant.txt", "d"))
        self.ecrire("local.txt", "l")
        _, bilan = self.sauver(nuage=nuage, reserve=10 ** 18, attente_max=0)
        self.assertEqual(bilan.copies, 1)
        self.assertEqual([r for r, _ in bilan.erreurs], ["distant.txt"])
        self.assertEqual(nuage.liberes, [])

    def test_source_vide_refusee(self):
        p = self.ecrire("a.txt", "a")
        self.sauver()
        os.remove(p)
        with self.assertRaises(m.ErreurSauvegarde):
            self.sauver()
        self.assertEqual(self.lire("Documents", "a.txt"), "a")

    def test_dossier_illisible_ne_vaut_pas_suppression(self):
        self.ecrire("a.txt", "a")
        self.ecrire(os.path.join("d", "b.txt"), "b")
        self.sauver()
        vrai = os.scandir

        def scandir(chemin):
            if chemin == m.lp(os.path.join(self.src, "d")):
                raise PermissionError("refusé")
            return vrai(chemin)
        with mock.patch.object(m.os, "scandir", scandir):
            plan, bilan = self.sauver()
        self.assertEqual(plan.supprimes, [])
        self.assertEqual(len(bilan.erreurs), 1)
        self.assertEqual(self.lire("Documents", "d", "b.txt"), "b")

    def test_echec_de_copie_garde_l_ancienne_version(self):
        self.ecrire("a.txt", "v1")
        self.sauver()
        self.ecrire("a.txt", "version 2")
        with mock.patch.object(m.os, "fsync", side_effect=OSError("panne")):
            _, bilan = self.sauver()
        self.assertEqual(len(bilan.erreurs), 1)
        self.assertEqual(self.lire("Documents", "a.txt"), "v1")

    def test_arret_puis_reprise(self):
        for i in range(5):
            self.ecrire(f"{i}.txt", str(i))

        class Stop(m.Suivi):
            def message(s, texte):
                if texte.startswith("Copie 3"):
                    s.arret.set()
        suivi = Stop()
        suivi.arret = m.threading.Event()
        _, bilan = self.sauver(suivi=suivi, arret=suivi.arret)
        self.assertTrue(bilan.interrompu)
        self.assertEqual(bilan.copies, 2)
        _, bilan = self.sauver()
        self.assertEqual(bilan.copies, 3)

    def test_preparation_annoncee_et_interruptible(self):
        self.ecrire(os.path.join("d", "a.txt"), "a")
        messages = []

        class Stop(m.Suivi):
            def message(s, texte):
                messages.append(texte)
                if texte.startswith("Préparation de"):
                    s.arret.set()
        suivi = Stop()
        suivi.arret = m.threading.Event()
        _, bilan = self.sauver(suivi=suivi, arret=suivi.arret)
        self.assertIn("Préparation de la sauvegarde…", messages)
        self.assertTrue(bilan.interrompu)
        self.assertFalse(os.path.exists(os.path.join(self.dst, "Documents", "d")))
        messages.clear()
        suivi.message = messages.append
        suivi.arret.clear()
        _, bilan = self.sauver(suivi=suivi)
        self.assertEqual(bilan.copies, 1)
        self.assertLess(messages.index("Préparation : dossier 1 / 1"),
                        messages.index("Copie 1 / 1"))

    def test_destinations_refusees(self):
        self.ecrire("a.txt", "a")
        dedans = os.path.join(self.src, "sov")
        os.makedirs(dedans)
        with self.assertRaises(m.ErreurSauvegarde):
            m.Sauvegarde(self.src, dedans).analyser()
        with open(os.path.join(self.dst, "Documents"), "w"):    # un fichier, pas un dossier
            pass
        with self.assertRaisesRegex(m.ErreurSauvegarde, "n'a pas créé"):
            self.sauver()

    def test_dossier_deja_present(self):
        present = os.path.join(self.dst, "Documents")
        for nom, texte, date in (("pareil.txt", "p", 1e9), ("change.txt", "source", 1e9),
                                 ("neuf.txt", "n", 1e9)):
            os.utime(self.ecrire(nom, texte), (date, date))
        os.makedirs(present)
        for nom, texte in (("pareil.txt", "p"), ("change.txt", "vieux"), ("a moi.txt", "moi")):
            with open(os.path.join(present, nom), "w") as f:
                f.write(texte)
            os.utime(os.path.join(present, nom), (1e9, 1e9))
        # Sans accord : rien ne change, rien n'est créé
        with self.assertRaisesRegex(m.ErreurSauvegarde, "existe déjà"):
            self.sauver()
        self.assertEqual(os.listdir(self.dst), ["Documents"])
        self.assertEqual(self.lire("Documents", "change.txt"), "vieux")
        # Avec accord : l'identique est gardé, le reste passe par la Corbeille
        s = m.Lot(self.src, self.dst, 0)
        plan = s.analyser()
        self.assertEqual(plan.adoptes, ["Documents"])
        self.assertFalse(plan.vide)
        plan.accorder()
        bilan = s.executer(plan)
        self.assertEqual((bilan.copies, bilan.mis_en_corbeille), (2, 2))
        self.assertEqual(sorted(os.listdir(present)), ["change.txt", "neuf.txt", "pareil.txt"])
        corbeille = os.path.join("_sovDrive", "Corbeille", plan.plans[0].session)
        self.assertEqual(self.lire(corbeille, "a moi.txt"), "moi")
        self.assertEqual(self.lire(corbeille, "change.txt"), "vieux")
        # Ensuite, c'est une copie comme une autre
        plan, _ = self.sauver()
        self.assertTrue(plan.vide and not plan.adoption)

    def test_dossier_identique_ou_vide_deja_present(self):
        os.utime(self.ecrire("a.txt", "a"), (1e9, 1e9))
        shutil.copytree(self.src, os.path.join(self.dst, "Documents"))
        s = m.Lot(self.src, self.dst, 0)
        plan = s.analyser()
        self.assertFalse(plan.vide)         # il reste à demander l'accord
        plan.accorder()
        self.assertEqual(s.executer(plan).copies, 0)
        self.assertTrue(self.sauver()[0].vide)
        self.src = os.path.join(self.base, "Photos")
        self.ecrire("b.txt", "b")
        os.makedirs(os.path.join(self.dst, "Photos"))
        self.assertEqual(self.sauver()[1].copies, 1)        # dossier vide : rien à demander

    def test_plusieurs_sources_dans_une_destination(self):
        self.ecrire("a.txt", "a")
        self.sauver()
        premiere = self.src
        # Une source d'un autre nom, puis une source du même nom
        for dossier, copie in ((("Photos",), "Photos"), (("x", "Documents"), "Documents (2)")):
            self.src = os.path.join(self.base, *dossier)
            self.ecrire("b.txt", "v1")
            plan, bilan = self.sauver()
            self.assertEqual((bilan.copies, plan.supprimes), (1, []))
            self.assertIn(os.path.join(self.dst, copie), plan.resume())
            self.ecrire("b.txt", "version 2")
            s = m.Sauvegarde(self.src, self.dst)
            plan = s.analyser()
            self.assertTrue(plan.session.endswith(" - " + copie))
            bilan = s.executer(plan)
            self.assertEqual(self.lire(copie, "b.txt"), "version 2")
            self.assertEqual(self.lire("_sovDrive", "Corbeille", plan.session, "b.txt"), "v1")
            self.assertIn(self.src, self.lire("_sovDrive", "journaux", plan.session + ".txt"))
        self.assertEqual(self.lire("Documents", "a.txt"), "a")
        self.src = premiere
        self.assertTrue(self.sauver()[0].vide)
        # La Corbeille est commune, avec une session par source
        s = m.Sauvegarde(self.src, self.dst)
        sessions = s.contenu_corbeille()
        self.assertEqual([n[m.LONGUEUR_DATE:] for n, _ in sorted(sessions, key=lambda x: x[0][19:])],
                         [" - Documents (2)", " - Photos"])
        self.assertEqual(s.contenu_corbeille(jours=1), [])
        s.vider_corbeille(sessions)
        self.assertEqual(os.listdir(os.path.join(self.dst, "_sovDrive", "Corbeille")), [])
        # Un dossier étranger portant le nom voulu demande un accord
        self.src = os.path.join(self.base, "Musique")
        self.ecrire("c.txt", "c")
        os.makedirs(os.path.join(self.dst, "Musique", "à moi"))
        with self.assertRaisesRegex(m.ErreurSauvegarde, "Musique"):
            self.sauver()

    def test_ajout_a_une_destination_d_avant_la_0_5_0(self):
        self.ecrire("a.txt", "a")
        self.sauver()
        technique = os.path.join(self.dst, "_sovDrive")
        ancien = os.path.join(technique, "destination.json")
        os.replace(os.path.join(technique, "sources", "Documents.json"), ancien)
        premiere, self.src = self.src, os.path.join(self.base, "Photos")
        self.ecrire("b.txt", "b")
        self.assertEqual(self.sauver()[1].copies, 1)
        self.assertTrue(os.path.exists(ancien))     # repère de l'autre source, intact
        self.src = premiere
        self.assertTrue(self.sauver()[0].vide)
        self.assertFalse(os.path.exists(ancien))
        self.assertEqual(sorted(os.listdir(os.path.join(technique, "sources"))),
                         ["Documents.json", "Photos.json"])

    def test_suppression_massive_signalee(self):
        for i in range(60):
            self.ecrire(f"{i}.txt", "x")
        self.sauver()
        for i in range(40):
            os.remove(os.path.join(self.src, f"{i}.txt"))
        self.assertTrue(m.Sauvegarde(self.src, self.dst).analyser().suppression_massive)

    def test_vider_corbeille(self):
        self.ecrire("a.txt", "v1")
        self.sauver()
        self.ecrire("a.txt", "version 2")
        self.sauver()
        intrus = os.path.join(self.dst, "_sovDrive", "Corbeille", "à garder")
        os.makedirs(intrus)
        s = m.Sauvegarde(self.src, self.dst)
        sessions = s.contenu_corbeille()
        self.assertEqual(sessions, [("2026-01-01_00h00m02", 2)])
        s.vider_corbeille(sessions)
        self.assertEqual(os.listdir(os.path.join(self.dst, "_sovDrive", "Corbeille")), ["à garder"])
        self.assertEqual(self.lire("Documents", "a.txt"), "version 2")
        with self.assertRaises(m.ErreurSauvegarde):
            s.vider_corbeille([("..", 0)])

    def test_ancien_nom_de_copie(self):
        """Avant la 0.3.1 : copie dans « Sauvegarde », nom absent du repère."""
        self.ecrire("a.txt", "a")
        self.sauver()
        chemin = lambda *x: os.path.join(self.dst, *x)

        def vieillir():
            os.rename(chemin("Documents"), chemin("Sauvegarde"))
            os.remove(chemin("_sovDrive", "sources", "Documents.json"))
            with open(chemin("_sovDrive", "destination.json"), "w", encoding="utf-8") as f:
                json.dump({"source": self.src, "version": "0.3.0"}, f)
        vieillir()
        self.assertTrue(m.Sauvegarde(self.src, self.dst).analyser().vide)
        self.assertTrue(os.path.isdir(chemin("Sauvegarde")))       # l'analyse ne change rien
        _, bilan = self.sauver()
        self.assertEqual((bilan.copies, self.lire("Documents", "a.txt")), (0, "a"))
        self.assertFalse(os.path.exists(chemin("Sauvegarde")))
        # Un dossier « Sauvegarde » créé ensuite par l'utilisateur est laissé tranquille
        os.makedirs(chemin("Sauvegarde", "à moi"))
        plan, _ = self.sauver()
        self.assertTrue(plan.vide and os.path.isdir(chemin("Sauvegarde", "à moi")))
        shutil.rmtree(chemin("Sauvegarde"))
        # Renommage impossible, puis nom déjà pris : on continue avec l'ancien nom
        vieillir()
        self.ecrire("b.txt", "b")
        with mock.patch.object(m.os, "rename", side_effect=PermissionError("ouvert")):
            self.assertEqual(self.sauver()[1].copies, 1)
        self.assertEqual(self.lire("Sauvegarde", "b.txt"), "b")
        os.makedirs(chemin("Documents"))
        plan, _ = self.sauver()
        self.assertTrue(plan.vide)
        self.assertEqual(os.listdir(chemin("Documents")), [])

    def _pause_au_message(self, debut, puis_arret=False):
        """Suivi qui demande une pause au message donné, puis reprend (ou arrête)."""
        suivi = m.Suivi()
        suivi.recus, suivi.pause, suivi.arret = [], m.threading.Event(), m.threading.Event()

        def message(texte):
            suivi.recus.append(texte)
            if texte.startswith(debut) and suivi.recus.count(texte) == 1:
                suivi.pause.set()
            if texte == "En pause.":
                m.threading.Timer(0.1, suivi.arret.set if puis_arret else suivi.pause.clear).start()
        suivi.message = message
        return dict(suivi=suivi, pause=suivi.pause, arret=suivi.arret)

    def test_pause_et_reprise(self):
        for i in range(3):
            self.ecrire(f"{i}.txt", str(i))
        options = self._pause_au_message("Copie 2")
        with mock.patch.object(m, "empecher_veille") as veille:
            _, bilan = self.sauver(**options)
        self.assertEqual((bilan.copies, bilan.interrompu), (3, False))
        recus = options["suivi"].recus
        i = recus.index("En pause.")
        self.assertEqual(recus[i - 1:i + 3], ["Copie 2 / 3", "En pause.", "Copie 2 / 3", "Copie 3 / 3"])
        # Le PC peut se mettre en veille pendant la pause
        self.assertEqual([c.args[0] for c in veille.call_args_list], [True, False, True, False])

    def test_arret_pendant_une_pause(self):
        self.ecrire("a.txt", "a")
        _, bilan = self.sauver(**self._pause_au_message("Copie 1", puis_arret=True))
        self.assertTrue(bilan.interrompu)
        self.assertEqual(bilan.copies, 0)

    def test_priorite_changee_en_cours_de_route(self):
        for i in range(3):
            self.ecrire(f"{i}.txt", str(i))
        discret, vus, suivi = m.threading.Event(), [], m.Suivi()

        def message(texte):
            vus.append(getattr(m._fil, "faible", False))
            if texte.startswith("Copie"):
                (discret.set if texte.startswith("Copie 2") else discret.clear)()
        suivi.message = message
        self.sauver(suivi=suivi, discret=discret)
        self.assertEqual(vus[-3:], [False, False, True])
        self.assertFalse(m._fil.faible)

    def test_plusieurs_dossiers_voisins(self):
        chef = os.path.join(self.base, "Chef")
        for nom in "ABC":
            self.src = os.path.join(chef, nom)
            self.ecrire(os.path.join("d", "x.txt"), nom * 10)
        source = os.path.join(chef, "A") + " | B | C"
        etapes, messages = [], []
        suivi = m.Suivi()
        suivi.progression = lambda *x: etapes.append(x)
        suivi.message = messages.append
        lot = m.Lot(source, self.dst, 0, suivi)
        plan = lot.analyser()
        self.assertEqual(plan.octets, 30)
        self.assertIn("- B : 1 nouveau (", plan.resume())
        bilan = lot.executer(plan)
        self.assertEqual((bilan.copies, bilan.octets, bilan.erreurs), (3, 30, []))
        self.assertEqual([self.lire(n, "d", "x.txt")[0] for n in "ABC"], ["A", "B", "C"])
        self.assertEqual(etapes[-1][:2], (30, 30))
        self.assertEqual([e[0] for e in etapes], sorted(e[0] for e in etapes))
        self.assertIn("B - Copie 1 / 1", messages)
        self.assertEqual(len(os.listdir(bilan.journal)), 3)
        # Seul le dossier modifié est repris ; les autres n'ont pas de nouveau journal
        self.src = os.path.join(chef, "B")
        self.ecrire(os.path.join("d", "x.txt"), "neuf")
        lot = m.Lot(source, self.dst, 0)
        plan = lot.analyser()
        self.assertIn("- A : à jour", plan.resume())
        self.assertEqual(lot.executer(plan).copies, 1)
        self.assertTrue(m.Lot(source, self.dst, 0).analyser().vide)
        # Une panne sur un dossier est signalée avec son nom
        lot = m.Lot(source, self.dst, 0)
        self.ecrire(os.path.join("d", "x.txt"), "encore")
        plan = lot.analyser()
        with mock.patch.object(lot.sauvegardes[1], "executer",
                               side_effect=m.ErreurSauvegarde("panne")):
            with self.assertRaisesRegex(m.ErreurSauvegarde, "B : panne"):
                lot.executer(plan)

    def test_decouper_sources(self):
        t = tel.PREFIXE + "S23\\Interne\\Chat2Doc\\"
        self.assertEqual(m.decouper_sources(t + "A | B | A"), [t + "A", t + "B"])
        self.assertEqual(m.decouper_sources(self.src), [self.src])
        self.assertEqual(m.decouper_sources(""), [""])
        texte = tel.reunir([("S23", "Interne", "A"), ("S23", "Interne", "B")])
        self.assertEqual([tel.decouper(s) for s in m.decouper_sources(texte)],
                         [["S23", "Interne", "A"], ["S23", "Interne", "B"]])

    def test_ancienne_corbeille_deplacee(self):
        self.ecrire("a.txt", "v1")
        self.sauver()
        self.ecrire("a.txt", "version 2")
        self.sauver()
        nouvelle = os.path.join(self.dst, "_sovDrive", "Corbeille")
        ancienne = os.path.join(self.dst, "Corbeille")
        session = "2026-01-01_00h00m02"
        os.rename(nouvelle, ancienne)
        os.makedirs(os.path.join(ancienne, "à moi"))
        s = m.Sauvegarde(self.src, self.dst)
        self.assertEqual(s.contenu_corbeille(), [(session, 2)])
        self.assertEqual(os.listdir(ancienne), ["à moi"])       # rien d'étranger n'est touché
        os.rename(os.path.join(nouvelle, session), os.path.join(ancienne, session))
        os.rmdir(os.path.join(ancienne, "à moi"))
        self.sauver()
        self.assertFalse(os.path.exists(ancienne))
        self.assertEqual(self.lire("_sovDrive", "Corbeille", session, "a.txt"), "v1")

    def test_nom_de_la_copie(self):
        nom = lambda source: os.path.basename(m.Sauvegarde(source, self.dst).miroir)
        self.assertEqual(nom(self.src), "Documents")
        self.assertEqual(nom(os.path.join(self.base, "corbeille")), "Sauvegarde")
        self.assertEqual(nom(os.path.abspath(os.sep)), "Sauvegarde")
        self.assertEqual(nom(tel.PREFIXE + "S23\\Interne\\Chat2Doc\\Anne-Flore"), "Anne-Flore")

    def _corbeille_remplie(self):
        self.ecrire(os.path.join("d", "a.txt"), "v1")
        self.sauver()
        self.ecrire(os.path.join("d", "a.txt"), "version 2")
        self.sauver()
        s = m.Sauvegarde(self.src, self.dst)
        return s, s.contenu_corbeille(), os.path.join(s.corbeille, "2026-01-01_00h00m02")

    def test_corbeille_en_lecture_seule(self):
        """OneDrive marque ses dossiers « lecture seule » : Windows refuse alors de les ôter."""
        s, sessions, dossier = self._corbeille_remplie()
        for x in (os.path.join(dossier, "d", "a.txt"), os.path.join(dossier, "d"), dossier):
            if os.name == "nt":
                subprocess.run(["attrib", "+R", x], check=True)
        if os.name == "nt":
            with self.assertRaises(PermissionError):
                os.rmdir(os.path.join(dossier, "d"))
        s.vider_corbeille(sessions)
        self.assertFalse(os.path.exists(dossier))

    def test_corbeille_retenue_un_instant(self):
        s, sessions, dossier = self._corbeille_remplie()
        vrai, refus = os.rmdir, [3]

        def rmdir(chemin, **k):
            if refus[0]:
                refus[0] -= 1
                raise PermissionError(13, "Accès refusé")
            return vrai(chemin, **k)
        with mock.patch.object(m.os, "rmdir", rmdir), mock.patch.object(m.time, "sleep"):
            s.vider_corbeille(sessions)
        self.assertFalse(os.path.exists(dossier))

    def test_corbeille_retenue_longtemps(self):
        refuser = mock.Mock(side_effect=PermissionError(13, "Accès refusé"))
        s, sessions, dossier = self._corbeille_remplie()
        with mock.patch.object(m, "ATTENTE_EFFACEMENT", 0):
            with mock.patch.object(m.os, "unlink", refuser):        # fichier retenu : erreur
                with self.assertRaisesRegex(m.ErreurSauvegarde, "Réessayez"):
                    s.vider_corbeille(sessions)
            self.assertEqual(s.contenu_corbeille(), sessions)
            with mock.patch.object(m.os, "rmdir", refuser):         # dossiers vides : sans gravité
                s.vider_corbeille(sessions)
        self.assertTrue(os.path.isdir(dossier))
        self.assertEqual(s.contenu_corbeille(), [])
        self.assertFalse(os.path.exists(dossier))                   # reste ôté au passage

    def test_attributs_onedrive(self):
        Infos = namedtuple("Infos", "st_file_attributes")
        self.assertTrue(m.Nuage().en_ligne(Infos(0x20 | 0x400000)))
        self.assertFalse(m.Nuage().en_ligne(Infos(0x20)))


class PiloteSimule:
    """Téléphone de papier : fichiers = {chemin: (contenu, date)}."""

    def __init__(self, fichiers):
        self.fichiers, self.serie, self.lus = fichiers, 0, []
        self.branche, self.illisible, self.debranche_apres = True, None, None
        self.dossiers_lus = []

    @contextmanager
    def session(self):
        yield

    def appareils(self):
        return [("usb1", "S23")] if self.branche else []

    def ouvrir(self, ident):
        self.serie += 1             # les identifiants changent à chaque connexion

    def fermer(self):
        pass

    def _id(self, chemin):
        return f"{self.serie}|{chemin}" if chemin else tel.RACINE

    def _chemin(self, ident):
        if not self.branche:
            raise OSError("débranché")
        if ident == tel.RACINE:
            return ""
        serie, chemin = ident.split("|")
        if int(serie) != self.serie:
            raise FileNotFoundError(ident)
        return chemin

    def enfants(self, ident):
        chemin = self._chemin(ident)
        self.dossiers_lus.append(chemin)
        if chemin and chemin == self.illisible:
            raise OSError("illisible")
        debut = chemin + "/" if chemin else ""
        noms = {f[len(debut):].split("/")[0] for f in self.fichiers if f.startswith(debut)}
        return [self._id(debut + n) for n in sorted(noms)]

    def objet(self, ident):
        chemin = self._chemin(ident)
        parent, _, nom = chemin.rpartition("/")
        if chemin in self.fichiers:
            contenu, date = self.fichiers[chemin]
            taille = None if contenu is None else len(contenu)
            return tel.Objet(ident, self._id(parent), nom, False, taille, date)
        return tel.Objet(ident, self._id(parent), nom, True, None, 0)

    def flux(self, ident):
        chemin = self._chemin(ident)
        self.lus.append(chemin.rpartition("/")[2])
        if self.debranche_apres == len(self.lus):
            self.branche = False
            raise OSError("débranché")
        return io.BytesIO(self.fichiers[chemin][0])


class TestTelephone(unittest.TestCase):
    RACINE = "Interne/Documents/Chat2Doc/"

    def setUp(self):
        self.dst = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dst, True)
        self.f = {self.RACINE + k: v for k, v in {
            "Famille/2025 - Famille.docx": (b"word 2025", 1e9),
            "Famille/2026 - Famille.docx": (b"word 2026", 1e9),
            "Famille/Photos/IMG-1.jpg": (b"photo", 1e9),
            "Famille/.chat2doc/medias.tsv": (b"index", 1e9)}.items()}
        self.pilote = PiloteSimule(self.f)
        self.n = 0

    def sauver(self):
        source = tel.PREFIXE + "S23\\Interne\\Documents\\Chat2Doc"
        s = m.Sauvegarde(source, self.dst, telephone=tel.Telephone(source, self.pilote))
        self.pilote.lus.clear()
        plan = s.analyser()
        self.assertEqual(self.pilote.lus, [])       # l'analyse ne transfère rien
        self.n += 1
        plan.session = f"2026-01-01_00h00m{self.n:02d}"
        return plan, s.executer(plan)

    def lire(self, *rel):
        with open(os.path.join(self.dst, *rel), "rb") as f:
            return f.read()

    def test_seules_les_nouveautes_sont_transferees(self):
        _, bilan = self.sauver()
        self.assertEqual((bilan.copies, bilan.erreurs), (4, []))
        self.assertEqual(self.lire("Chat2Doc", "Famille", "Photos", "IMG-1.jpg"), b"photo")
        self.assertEqual(os.stat(os.path.join(
            self.dst, "Chat2Doc", "Famille", "2025 - Famille.docx")).st_mtime, 1e9)
        plan, _ = self.sauver()
        self.assertTrue(plan.vide)
        self.f[self.RACINE + "Famille/2026 - Famille.docx"] = (b"word 2026 bis", 1.1e9)
        self.f[self.RACINE + "Famille/Photos/IMG-2.jpg"] = (b"neuve", 1.1e9)
        _, bilan = self.sauver()
        self.assertEqual(sorted(self.pilote.lus), ["2026 - Famille.docx", "IMG-2.jpg"])
        self.assertEqual(bilan.mis_en_corbeille, 1)
        self.assertEqual(self.lire("_sovDrive", "Corbeille", "2026-01-01_00h00m03", "Famille",
                                   "2026 - Famille.docx"), b"word 2026")

    def test_grand_dossier_relu_une_seule_fois(self):
        for i in range(50):
            self.f[f"{self.RACINE}Famille/Photos/{i}.jpg"] = (b"x", 1e9)
        self.sauver()
        photos = [d for d in self.pilote.dossiers_lus if d.endswith("Photos")]
        self.assertEqual(len(photos), 2)            # analyse, puis copie

    def test_debranchement_puis_reprise(self):
        self.pilote.debranche_apres = 3
        with self.assertRaisesRegex(m.ErreurSauvegarde, "débranché"):
            self.sauver()
        self.pilote.branche, self.pilote.debranche_apres = True, None
        _, bilan = self.sauver()
        self.assertEqual(bilan.copies, 2)

    def test_telephone_absent_ou_dossier_absent(self):
        self.sauver()
        self.pilote.branche = False
        with self.assertRaisesRegex(m.ErreurSauvegarde, "introuvable"):
            self.sauver()
        self.pilote.branche = True
        self.f.clear()                              # stockage invisible : téléphone verrouillé
        with self.assertRaisesRegex(m.ErreurSauvegarde, "déverrouillé"):
            self.sauver()
        self.assertEqual(self.lire("Chat2Doc", "Famille", "Photos", "IMG-1.jpg"), b"photo")

    def test_illisible_ne_vaut_pas_suppression(self):
        self.sauver()
        self.pilote.illisible = self.RACINE + "Famille/Photos"
        plan, bilan = self.sauver()
        self.assertEqual((plan.supprimes, len(bilan.erreurs)), ([], 1))
        self.pilote.illisible = None
        self.f[self.RACINE + "Famille/Photos/IMG-1.jpg"] = (None, 1e9)      # taille inconnue
        plan, bilan = self.sauver()
        self.assertEqual((plan.supprimes, len(bilan.erreurs)), ([], 1))

    def test_pause_entre_deux_fichiers(self):
        """La lecture d'un fichier du téléphone n'est jamais suspendue au milieu."""
        self.sauver()
        self.f[self.RACINE + "Famille/a.txt"] = (b"a", 1.1e9)
        self.f[self.RACINE + "Famille/b.txt"] = (b"b", 1.1e9)
        pause, copies, vrai = m.threading.Event(), [], self.pilote.flux

        def flux(ident):
            pause.set()
            return vrai(ident)
        suivi = m.Suivi()

        def message(texte):
            if texte == "En pause.":
                copies.append(sorted(os.listdir(os.path.join(self.dst, "_sovDrive", "temp", "Chat2Doc"))))
                pause.clear()
        suivi.message = message
        source = tel.PREFIXE + "S23\\Interne\\Documents\\Chat2Doc"
        s = m.Sauvegarde(source, self.dst, suivi=suivi, pause=pause,
                         telephone=tel.Telephone(source, self.pilote))
        with mock.patch.object(self.pilote, "flux", flux):
            self.assertEqual(s.executer(s.analyser()).copies, 2)
        self.assertEqual(copies, [["copie.tmp"], ["copie.tmp"]])    # lecture finie, avant contrôle

    def test_nom_impossible_sous_windows(self):
        self.f[self.RACINE + "Famille/a:b.txt"] = (b"x", 1e9)
        self.f[self.RACINE + "Famille/c\\..\\d.txt"] = (b"x", 1e9)
        _, bilan = self.sauver()
        self.assertEqual((bilan.copies, len(bilan.erreurs)), (4, 2))

    def test_dates(self):
        self.assertTrue(tel.meme_date(1e9, 1e9 + 2 * 3600 + 1))     # autre fuseau
        self.assertTrue(tel.meme_date(0, 1e9))                      # date inconnue
        self.assertFalse(tel.meme_date(1e9, 1e9 + 600))
        self.assertFalse(tel.meme_date(1e9, 1e9 + 48 * 3600))
        jours = (datetime(2026, 12, 30, 13, 45, 7) - datetime(1899, 12, 30)).total_seconds() / 86400
        self.assertEqual(tel.date_locale(jours), datetime(2026, 12, 30, 13, 45, 7).timestamp())

    def test_choix_du_dossier(self):
        self.assertEqual(tel.explorer(["S23", "Interne", "Documents"], self.pilote), ["Chat2Doc"])

    def test_arborescence(self):
        lire = lambda *chemin: tel.arborescence(list(chemin), self.pilote)
        self.f[self.RACINE + "Cousins/a.txt"] = (b"a", 1e9)
        telephone, stockage = ([], ["S23"]), (["S23"], ["Interne"])
        documents = (["S23", "Interne"], ["Documents"])
        chat = (["S23", "Interne", "Documents"], ["Chat2Doc"])
        voisins = (["S23", "Interne", "Documents", "Chat2Doc"], ["Cousins", "Famille"])
        self.assertEqual(lire("S23", "Interne", "Documents", "Chat2Doc", "Famille"),
                         [telephone, stockage, documents, chat, voisins])
        # Dossier disparu : on s'arrête au dernier niveau connu
        self.assertEqual(lire("S23", "Interne", "Absent", "x", "y"),
                         [telephone, stockage, documents])
        # Premier choix, ou autre téléphone : le seul branché est ouvert d'office
        self.assertEqual(lire(), [telephone, stockage, documents])
        self.assertEqual(lire("S21", "Interne", "DCIM"), [telephone, stockage, documents])
        self.pilote.branche = False
        self.assertEqual(lire("S23", "Interne", "Documents"), [([], [])])


@unittest.skipUnless(os.name == "nt", "dialogue réel avec Windows")
class TestWPD(unittest.TestCase):
    def test_appareils_et_ouverture(self):
        p = tel.PiloteWPD()
        with p.session():
            self.assertIsInstance(p.appareils(), list)
            with self.assertRaises(OSError):
                p.ouvrir("\\\\?\\usb#inexistant")
            self.assertIsNone(p.device)

    def test_valeurs(self):
        p = tel.PiloteWPD()
        with p.session():
            v = p.creer(tel.CLSID_VALUES, tel.IID_VALUES)
            adresse = lambda x: (ctypes.c_void_p, ctypes.addressof(x))
            tel._appel(v, tel.V_SETSTRING, adresse(tel.NOM), (ctypes.c_wchar_p, "été.jpg"))
            tel._appel(v, 13, adresse(tel.TAILLE), (ctypes.c_uint64, 5 * 10 ** 9))
            tel._appel(v, 27, adresse(tel.TYPE), adresse(tel.TYPE_DOSSIER))
            pv = tel.PROPVARIANT(vt=tel.VT_DATE)
            pv.date = 46000.5
            tel._appel(v, 5, adresse(tel.DATE), adresse(pv))
            self.assertEqual(p.valeur(v, tel.NOM), "été.jpg")
            self.assertEqual(p.valeur(v, tel.TAILLE), 5 * 10 ** 9)
            self.assertEqual(p.valeur(v, tel.TYPE), bytes(tel.TYPE_DOSSIER.octets))
            self.assertEqual(p.valeur(v, tel.DATE), 46000.5)
            self.assertIsNone(p.valeur(v, tel.PARENT))
            tel._liberer(v)

    def test_priorite_du_fil(self):
        lue = ctypes.c_uint32()

        def priorite_disque():
            k32 = ctypes.WinDLL("kernel32")
            k32.GetCurrentThread.restype = ctypes.c_void_p
            lire = ctypes.WinDLL("ntdll").NtQueryInformationThread
            lire.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32,
                             ctypes.c_void_p]
            self.assertEqual(lire(k32.GetCurrentThread(), 22, ctypes.byref(lue), 4, None), 0)
            return lue.value
        depart = priorite_disque()      # 2 en général, 1 sur les machines de GitHub
        self.assertGreater(depart, 0)
        self.assertTrue(m.regler_priorite(True))
        self.assertEqual(priorite_disque(), 0)          # très faible
        self.assertTrue(m.regler_priorite(False))
        self.assertEqual(priorite_disque(), depart)

    def test_ouvrir_explorateur(self):
        with self.assertRaises(OSError):
            tel.ouvrir_explorateur(["Téléphone absent", "Interne"])
        dossier = tempfile.mkdtemp(prefix="François d'Oncieu ", dir="C:\\")
        self.addCleanup(shutil.rmtree, dossier, True)
        shell = "(New-Object -ComObject Shell.Application)"
        lire = lambda x: subprocess.run(["powershell", "-NoProfile", "-Command", x],
                                        capture_output=True, text=True).stdout.strip()
        disque = lire(shell + ".NameSpace('C:\\').Self.Name")
        tel.ouvrir_explorateur([disque, os.path.basename(dossier)])
        adresses = lire(shell + ".Windows() | ForEach-Object LocationURL")
        print("Explorateur :", adresses)

    def test_cles_et_flux(self):
        p = tel.PiloteWPD()
        with p.session():
            k = p.creer(tel.CLSID_KEYS, tel.IID_KEYS)
            tel._appel(k, tel.K_ADD, (ctypes.c_void_p, ctypes.addressof(tel.NOM)))
            nb = ctypes.c_uint32()
            tel._appel(k, 3, (ctypes.c_void_p, ctypes.addressof(nb)))
            self.assertEqual(nb.value, 1)
            tel._liberer(k)
            creer = ctypes.WinDLL("shlwapi").SHCreateMemStream
            creer.argtypes, creer.restype = [ctypes.c_char_p, ctypes.c_uint32], ctypes.c_void_p
            contenu = bytes(range(256)) * 3000
            with tel.Flux(ctypes.c_void_p(creer(contenu, len(contenu))), 0) as f:
                self.assertEqual(b"".join(iter(lambda: f.read(10 ** 6), b"")), contenu)


if __name__ == "__main__":
    unittest.main()
