# -*- coding: utf-8 -*-
# sovDrive 0.2.2 - tests automatiques - CGExcel - Cyrille Gindre - (c) 2026
"""Lancer : python -m unittest   (n'utilise que des dossiers temporaires)"""

import os
import shutil
import tempfile
import unittest
from collections import namedtuple
from unittest import mock

import sovdrive_moteur as m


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
        self.assertEqual(self.lire("Sauvegarde", "été", "a.txt"), "bonjour")
        self.assertTrue(os.path.isdir(os.path.join(self.dst, "Sauvegarde", "vide")))
        self.assertEqual(os.stat(os.path.join(self.dst, "Sauvegarde", "été", "a.txt")).st_mtime, 1e9)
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
        self.assertEqual(self.lire("Sauvegarde", "a.txt"), "version 2")
        self.assertEqual(self.lire("Corbeille", "2026-01-01_00h00m02", "a.txt"), "v1")
        self.assertEqual(self.lire("Corbeille", "2026-01-01_00h00m02", "d", "b.txt"), "b")
        self.assertFalse(os.path.exists(os.path.join(self.dst, "Sauvegarde", "d")))

    def test_meme_taille_date_differente(self):
        p = self.ecrire("a.txt", "un")
        os.utime(p, (1e9, 1e9))
        self.sauver()
        self.ecrire("a.txt", "de")
        self.sauver()
        self.assertEqual(self.lire("Sauvegarde", "a.txt"), "de")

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
        self.assertEqual(self.lire("Sauvegarde", "x", "dedans"), "ok")
        self.assertEqual(self.lire("Sauvegarde", "y"), "fichier y")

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
        self.assertEqual(self.lire("Sauvegarde", "a.txt"), "a")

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
        self.assertEqual(self.lire("Sauvegarde", "d", "b.txt"), "b")

    def test_echec_de_copie_garde_l_ancienne_version(self):
        self.ecrire("a.txt", "v1")
        self.sauver()
        self.ecrire("a.txt", "version 2")
        with mock.patch.object(m.os, "fsync", side_effect=OSError("panne")):
            _, bilan = self.sauver()
        self.assertEqual(len(bilan.erreurs), 1)
        self.assertEqual(self.lire("Sauvegarde", "a.txt"), "v1")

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
        self.assertFalse(os.path.exists(os.path.join(self.dst, "Sauvegarde", "d")))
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
        self.sauver()
        autre = os.path.join(self.base, "Autre")
        os.makedirs(autre)
        with self.assertRaises(m.ErreurSauvegarde):
            m.Sauvegarde(autre, self.dst).analyser()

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
        intrus = os.path.join(self.dst, "Corbeille", "à garder")
        os.makedirs(intrus)
        s = m.Sauvegarde(self.src, self.dst)
        sessions = s.contenu_corbeille()
        self.assertEqual(sessions, [("2026-01-01_00h00m02", 2)])
        s.vider_corbeille(sessions)
        self.assertEqual(os.listdir(os.path.join(self.dst, "Corbeille")), ["à garder"])
        self.assertEqual(self.lire("Sauvegarde", "a.txt"), "version 2")
        with self.assertRaises(m.ErreurSauvegarde):
            s.vider_corbeille([("..", 0)])

    def test_attributs_onedrive(self):
        Infos = namedtuple("Infos", "st_file_attributes")
        self.assertTrue(m.Nuage().en_ligne(Infos(0x20 | 0x400000)))
        self.assertFalse(m.Nuage().en_ligne(Infos(0x20)))


if __name__ == "__main__":
    unittest.main()
