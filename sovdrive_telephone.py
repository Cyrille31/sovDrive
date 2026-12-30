# -*- coding: utf-8 -*-
# =============================================================================
#  sovDrive - lecture d'un téléphone branché en USB
#  CGExcel - Cyrille Gindre - (c) 2026
#  Version : 0.8.0
#  Licence : MIT + BAL 1.0 - Bonne Action License (voir le fichier LICENSE)
#  En échange, une seule chose vous est demandée, sur l'honneur : faire une
#  bonne action chaque jour. Aider un voisin, sourire à un inconnu, ramasser
#  un papier… c'est vous qui voyez.
# =============================================================================
"""Un téléphone (protocole MTP) n'a pas de lettre de lecteur : on passe par
l'interface « Windows Portable Devices » (WPD), appelée avec ctypes.

- `Telephone` : dossier d'un téléphone vu par le moteur de sauvegarde.
- `PiloteWPD` : dialogue avec Windows. Les tests le remplacent par un faux.

La connexion est demandée en lecture seule, et ce module ne contient aucune
fonction d'écriture ni de suppression.
"""

import base64
import ctypes
import os
import re
import subprocess
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta

PREFIXE = "Téléphone : "
RACINE = "DEVICE"               # identifiant WPD du téléphone lui-même
TOLERANCE_DATE = 2.0            # secondes
DECALAGE_MAX = 26               # heures entre les fuseaux les plus éloignés
NOM_IMPOSSIBLE = re.compile(r'[<>:"/\\|?*\x00-\x1f]|[. ]$')


@dataclass
class Objet:
    id: str
    parent: str
    nom: str                    # vide si le téléphone ne l'a pas donné
    dossier: bool
    taille: int                 # None si inconnue
    date: float                 # 0 si inconnue


class Infos:
    """Équivalent réduit de os.stat_result, pour le moteur."""

    def __init__(self, objet):
        self.st_size = objet.taille
        self.st_mtime = objet.date
        self.st_mtime_ns = self.st_atime_ns = int(objet.date) * 10 ** 9


def est_telephone(source):
    return source.startswith(PREFIXE)


def decouper(source):
    """« Téléphone : S23\\Interne\\Documents » -> ["S23", "Interne", "Documents"]"""
    return [p for p in source[len(PREFIXE):].split("\\") if p]


def meme_date(a, b):
    """Le téléphone donne l'heure locale sans fuseau : un écart d'un nombre rond
    d'heures (voyage, heure d'été) ne signifie pas que le fichier a changé."""
    if not a or not b:
        return True             # date inconnue : seule la taille compte
    ecart = abs(a - b)
    heures = round(ecart / 3600)
    return heures <= DECALAGE_MAX and abs(ecart - heures * 3600) <= TOLERANCE_DATE


class Telephone:
    """Dossier d'un téléphone : « Téléphone : S23\\Stockage interne\\Documents »."""

    def __init__(self, source, pilote=None):
        self.nom, *self.chemin = decouper(source)
        self.pilote = pilote or PiloteWPD()
        self._ids = {}          # chemin relatif -> Objet, gardé d'une connexion à l'autre

    @contextmanager
    def connecter(self):
        """À utiliser dans le fil qui fait le travail."""
        with self.pilote.session():
            trouves = [i for i, nom in self.pilote.appareils() if nom == self.nom]
            if not trouves:
                raise OSError(f"Téléphone introuvable : {self.nom}\nBranchez-le, déverrouillez-le "
                              "et choisissez « Transfert de fichiers » sur son écran.")
            if len(trouves) > 1:
                raise OSError(f"Plusieurs téléphones s'appellent « {self.nom} » : "
                              "n'en laissez qu'un seul branché.")
            self.pilote.ouvrir(trouves[0])
            self._ids.pop("", None)     # la racine est toujours recherchée à nouveau
            try:
                yield self
            finally:
                self.pilote.fermer()

    def present(self):
        try:
            self.pilote.objet(self._trouver("").id)
            return True
        except OSError:
            return False

    def lister(self, rel, etape=lambda: None):
        """Contenu du dossier `rel` : liste d'Objet. etape() est appelé à chaque objet."""
        dossier = self._trouver(rel)
        contenu = []
        for i in self.pilote.enfants(dossier.id):
            etape()
            o = self.pilote.objet(i)
            contenu.append(o)
            if o.nom:
                self._ids[os.path.join(rel, o.nom)] = o
        return contenu

    def infos(self, rel):
        return Infos(self._actuel(rel))

    def ouvrir(self, rel):
        return self.pilote.flux(self._actuel(rel).id)

    def _actuel(self, rel):
        """Objet relu sur le téléphone, après avoir vérifié que c'est toujours le même."""
        connu = self._trouver(rel)
        try:
            o = self.pilote.objet(connu.id)
        except OSError:
            o = None
        if not o or (o.nom, o.parent, o.dossier) != (connu.nom, connu.parent, connu.dossier):
            # Les identifiants ont changé (téléphone rebranché) : on repart des noms
            self._ids.clear()
            o = self._trouver(rel)
        if o.taille is None:
            raise OSError("taille inconnue")
        return o

    def _trouver(self, rel):
        if rel in self._ids:
            return self._ids[rel]
        if not rel:
            o = Objet(RACINE, "", self.nom, True, None, 0)
            for nom in self.chemin:
                o = self._enfant(o, nom)
            if not o.dossier:
                raise NotADirectoryError(f"Ce n'est pas un dossier : {o.nom}")
        else:
            self.lister(os.path.dirname(rel))       # retient d'un coup tout le dossier
            if rel not in self._ids:
                raise FileNotFoundError("fichier introuvable sur le téléphone")
            return self._ids[rel]
        self._ids[rel] = o
        return o

    def _enfant(self, dossier, nom):
        for i in self.pilote.enfants(dossier.id):
            o = self.pilote.objet(i)
            if o.nom == nom:
                return o
        raise FileNotFoundError(f"Introuvable sur le téléphone : {nom}")


def reunir(chemins):
    """Texte désignant des dossiers voisins : « Téléphone : S23\\Interne\\A | B »."""
    premier, *autres = chemins
    return PREFIXE + " | ".join(["\\".join(premier)] + [c[-1] for c in autres])


# L'Explorateur désigne les dossiers d'un téléphone par des identifiants : on les
# retrouve en descendant de nom en nom depuis « Ce PC ».
SCRIPT_OUVRIR = """
$dossier = (New-Object -ComObject Shell.Application).NameSpace(17)
foreach ($nom in $env:SOVDRIVE_CHEMIN -split '\\|') {
    $element = $null
    foreach ($x in $dossier.Items()) { if ($x.Name -ceq $nom) { $element = $x; break } }
    if (-not $element) { exit 2 }
    $dossier = $element.GetFolder
}
$element.InvokeVerb()
Start-Sleep 3
"""


def ouvrir_explorateur(chemin):
    """Ouvre [téléphone, stockage, dossier…] dans l'Explorateur de Windows."""
    if os.name != "nt":
        raise OSError("L'ouverture d'un téléphone n'est possible que sous Windows.")
    powershell = os.path.join(os.environ["SystemRoot"], "System32", "WindowsPowerShell",
                              "v1.0", "powershell.exe")
    fin = subprocess.run(
        [powershell, "-NoProfile", "-NonInteractive", "-STA", "-EncodedCommand",
         base64.b64encode(SCRIPT_OUVRIR.encode("utf-16-le")).decode()],
        env={**os.environ, "SOVDRIVE_CHEMIN": "|".join(chemin)}, stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120,
        creationflags=subprocess.CREATE_NO_WINDOW)
    if fin.returncode:
        raise OSError("Dossier introuvable sur le téléphone. Est-il branché, déverrouillé et en "
                      "mode « Transfert de fichiers » ?")


def _sous_dossiers(telephone, rel=""):
    return sorted((o.nom for o in telephone.lister(rel) if o.dossier and o.nom), key=str.lower)


def explorer(chemin, pilote=None):
    """Noms des sous-dossiers de chemin = [téléphone, stockage, dossier…]."""
    with Telephone(PREFIXE + "\\".join(chemin), pilote).connecter() as t:
        return _sous_dossiers(t)


def arborescence(chemin, pilote=None):
    """Niveaux à afficher pour retrouver `chemin` et ses voisins : [(dossier, sous-dossiers)],
    depuis la liste des téléphones ([]). Un dossier disparu arrête la descente."""
    pilote = pilote or PiloteWPD()
    with pilote.session():
        noms = sorted(nom for _, nom in pilote.appareils())
    niveaux = [([], noms)]
    if chemin and chemin[0] in noms:
        a_lire = chemin[:-1] or chemin
    elif len(noms) == 1:
        a_lire = noms                       # un seul téléphone : on l'ouvre d'office
    else:
        return niveaux
    with Telephone(PREFIXE + a_lire[0], pilote).connecter() as t:
        lu, noms = a_lire[:1], _sous_dossiers(t)
        niveaux.append((lu, noms))
        suite = a_lire[1:] or (noms if len(noms) == 1 else [])      # seul stockage : idem
        for nom in suite:
            if nom not in noms:
                break
            lu = lu + [nom]
            try:
                noms = _sous_dossiers(t, os.path.join(*lu[1:]))
            except OSError:
                break
            niveaux.append((lu, noms))
    return niveaux


# ------------------------------------------------------------ interface Windows

class GUID(ctypes.Structure):
    _fields_ = [("octets", ctypes.c_ubyte * 16)]

    def __init__(self, texte=None):
        super().__init__()
        if texte:
            self.octets[:] = uuid.UUID(texte).bytes_le


class CLE(ctypes.Structure):    # PROPERTYKEY
    _fields_ = [("fmtid", GUID), ("pid", ctypes.c_uint32)]


class _Valeur(ctypes.Union):
    _fields_ = [("ui4", ctypes.c_uint32), ("ui8", ctypes.c_uint64), ("date", ctypes.c_double),
                ("texte", ctypes.c_wchar_p), ("guid", ctypes.POINTER(GUID)),
                ("_place", ctypes.c_void_p * 2)]


class PROPVARIANT(ctypes.Structure):
    _anonymous_ = ("v",)
    _fields_ = [("vt", ctypes.c_ushort), ("_reserve", ctypes.c_ushort * 3), ("v", _Valeur)]


VT_DATE, VT_UI4, VT_UI8, VT_LPWSTR, VT_CLSID = 7, 19, 21, 31, 72

CLSID_MANAGER = "0af10cec-2ecd-4b92-9581-34f6ae0637f3"
IID_MANAGER = "a1567595-4c2f-4574-a6fa-ecef917b9a40"
CLSID_DEVICE = "728a21c5-3d9e-48d7-9810-864848f0f404"
IID_DEVICE = "625e2df8-6392-4cf0-9ad1-3cfa5f17775c"
CLSID_VALUES = "0c15d503-d017-47ce-9016-7b3f978721cc"
IID_VALUES = "6848f6f2-3155-4f86-b6f5-263eeeab3143"
CLSID_KEYS = "de2d022d-2480-43be-97f0-d1fa2cf98f4f"
IID_KEYS = "dada2357-e0ad-492e-98db-dd61c53ba353"

_OBJET = "ef6b490d-5cd8-437a-affc-da8b60ee4a3c"
_CLIENT = "204d9f0c-2292-4080-9f42-40664e70f859"


def _cle(fmtid, pid):
    return CLE(GUID(fmtid), pid)


PARENT, NOM, TYPE = _cle(_OBJET, 3), _cle(_OBJET, 4), _cle(_OBJET, 7)
TAILLE, NOM_FICHIER, DATE = _cle(_OBJET, 11), _cle(_OBJET, 12), _cle(_OBJET, 19)
CONTENU = _cle("e81e79be-34f0-41bf-b53f-f1a06ae87842", 0)
TYPE_DOSSIER = GUID("27e2e392-a111-48e0-ab0c-e17705a05f85")
TYPE_FONCTION = GUID("99ed0160-17ff-4c44-9d98-1d7a6f941921")     # stockage interne, carte SD

# Rang de chaque méthode dans son interface (PortableDeviceApi.h)
RELEASE = 2
M_DEVICES, M_REFRESH, M_FRIENDLY, M_DESCRIPTION = 3, 4, 5, 6
D_OPEN, D_CONTENT, D_CLOSE = 3, 5, 8
C_ENUM, C_PROPERTIES, C_TRANSFER = 3, 4, 5
P_GETVALUES = 5
R_GETSTREAM = 5
E_NEXT = 3
V_GETVALUE, V_SETSTRING, V_SETUINT = 6, 7, 9
K_ADD = 5
S_READ = 3

GENERIC_READ = 0x80000000
SECURITY_IMPERSONATION = 0x20000
INTROUVABLES = (0x80070002, 0x80070003, 0x80070490, 0x80070057)


def _appel(objet, rang, *args):
    """Appelle la méthode n° `rang` d'un objet COM ; args = (type, valeur)…"""
    table = ctypes.cast(objet, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    methode = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *(t for t, _ in args))(table[rang])
    hr = methode(objet, *(v for _, v in args)) & 0xFFFFFFFF
    if hr & 0x80000000:
        texte = f"{ctypes.FormatError(ctypes.c_long(hr).value).strip()} (0x{hr:08X})"
        raise (FileNotFoundError if hr in INTROUVABLES else OSError)(f"téléphone : {texte}")
    return hr


def _liberer(objet):
    if objet:
        table = ctypes.cast(objet, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
        ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(table[RELEASE])(objet)


@contextmanager
def _obtenu(objet, rang, *args):
    """Objet COM rendu par une méthode dont le dernier paramètre est un pointeur."""
    p = ctypes.c_void_p()
    _appel(objet, rang, *args, (ctypes.c_void_p, ctypes.addressof(p)))
    try:
        yield p
    finally:
        _liberer(p)


def date_locale(jours):
    """Date Windows (jours depuis le 30/12/1899, heure locale) -> horodatage."""
    try:
        d = datetime(1899, 12, 30) + timedelta(seconds=round(jours * 86400))
        return max(0.0, d.timestamp())
    except (OverflowError, ValueError, OSError):
        return 0.0


class Flux:
    """Lecture d'un fichier du téléphone (IStream), utilisable avec `with`."""

    def __init__(self, stream, bloc):
        self.stream = stream
        self.tampon = ctypes.create_string_buffer(max(bloc, 256 * 1024))

    def read(self, n):
        lu = ctypes.c_uint32()
        _appel(self.stream, S_READ, (ctypes.c_void_p, ctypes.addressof(self.tampon)),
               (ctypes.c_uint32, min(n, len(self.tampon))),
               (ctypes.c_void_p, ctypes.addressof(lu)))
        return ctypes.string_at(self.tampon, lu.value)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        _liberer(self.stream)
        self.stream = None


class PiloteWPD:
    def __init__(self):
        self._fermer()

    def _fermer(self):
        self.device = self.content = self.properties = self.resources = self.cles = None

    @contextmanager
    def session(self):
        """Prépare COM pour le fil en cours."""
        if os.name != "nt":
            raise OSError("La lecture d'un téléphone n'est possible que sous Windows.")
        self.ole = ctypes.WinDLL("ole32")
        self.ole.CoInitializeEx.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        self.ole.CoTaskMemFree.argtypes = [ctypes.c_void_p]
        self.ole.CoTaskMemFree.restype = None
        self.ole.PropVariantClear.argtypes = [ctypes.c_void_p]
        self.ole.CoCreateInstance.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32,
                                              ctypes.c_void_p, ctypes.c_void_p]
        hr = self.ole.CoInitializeEx(None, 0) & 0xFFFFFFFF
        if hr & 0x80000000 and hr != 0x80010106:        # déjà préparé autrement
            raise OSError(f"Windows refuse l'accès aux appareils (0x{hr:08X})")
        try:
            yield self
        finally:
            if not hr & 0x80000000:
                self.ole.CoUninitialize()

    def creer(self, clsid, iid):
        p = ctypes.c_void_p()
        hr = self.ole.CoCreateInstance(ctypes.byref(GUID(clsid)), None, 1,
                                       ctypes.byref(GUID(iid)), ctypes.byref(p)) & 0xFFFFFFFF
        if hr & 0x80000000:
            raise OSError("Windows ne sait pas dialoguer avec un téléphone sur ce PC "
                          f"(0x{hr:08X}). Sur une édition « N », installez le Media Feature Pack.")
        return p

    def appareils(self):
        """[(identifiant, nom)] des téléphones, sans les clés USB ni les disques."""
        m = self.creer(CLSID_MANAGER, IID_MANAGER)
        try:
            _appel(m, M_REFRESH)
            nb = ctypes.c_uint32()
            pointeur_nb = (ctypes.c_void_p, ctypes.addressof(nb))
            _appel(m, M_DEVICES, (ctypes.c_void_p, None), pointeur_nb)
            if not nb.value:
                return []
            ids = (ctypes.c_void_p * nb.value)()
            _appel(m, M_DEVICES, (ctypes.c_void_p, ctypes.addressof(ids)), pointeur_nb)
            trouves = [self._texte(p) for p in ids[:nb.value] if p]
            return [(i, self._nom_appareil(m, i)) for i in trouves
                    if "wpdbusenumroot" not in i.lower()]
        finally:
            _liberer(m)

    def _nom_appareil(self, m, ident):
        for methode in (M_FRIENDLY, M_DESCRIPTION):
            try:
                nom = ctypes.create_unicode_buffer(512)
                nb = ctypes.c_uint32(len(nom))
                _appel(m, methode, (ctypes.c_wchar_p, ident),
                       (ctypes.c_void_p, ctypes.addressof(nom)),
                       (ctypes.c_void_p, ctypes.addressof(nb)))
                if nom.value.strip():
                    return nom.value.replace("\\", "_")
            except OSError:
                pass
        return "Appareil sans nom"

    def _texte(self, pointeur):
        try:
            return ctypes.wstring_at(pointeur)
        finally:
            self.ole.CoTaskMemFree(pointeur)

    def ouvrir(self, ident):
        client = self.creer(CLSID_VALUES, IID_VALUES)
        try:
            cle = lambda pid: (ctypes.c_void_p, ctypes.addressof(cles[pid]))
            cles = {pid: _cle(_CLIENT, pid) for pid in (2, 3, 4, 5, 8, 9)}
            _appel(client, V_SETSTRING, cle(2), (ctypes.c_wchar_p, "sovDrive"))
            for pid, valeur in ((3, 1), (4, 0), (5, 0), (8, SECURITY_IMPERSONATION),
                                (9, GENERIC_READ)):
                _appel(client, V_SETUINT, cle(pid), (ctypes.c_uint32, valeur))
            self.device = self.creer(CLSID_DEVICE, IID_DEVICE)
            try:
                _appel(self.device, D_OPEN, (ctypes.c_wchar_p, ident), (ctypes.c_void_p, client))
                self.content = self._interface(self.device, D_CONTENT)
                self.properties = self._interface(self.content, C_PROPERTIES)
                self.resources = self._interface(self.content, C_TRANSFER)
                self.cles = self.creer(CLSID_KEYS, IID_KEYS)
                for c in (PARENT, NOM, NOM_FICHIER, TYPE, TAILLE, DATE):
                    _appel(self.cles, K_ADD, (ctypes.c_void_p, ctypes.addressof(c)))
            except BaseException:
                self.fermer()
                raise
        finally:
            _liberer(client)

    @staticmethod
    def _interface(objet, rang):
        p = ctypes.c_void_p()
        _appel(objet, rang, (ctypes.c_void_p, ctypes.addressof(p)))
        return p

    def fermer(self):
        for p in (self.cles, self.resources, self.properties, self.content):
            _liberer(p)
        if self.device:
            try:
                _appel(self.device, D_CLOSE)
            except OSError:
                pass
            _liberer(self.device)
        self._fermer()

    def enfants(self, ident):
        ids = []
        with _obtenu(self.content, C_ENUM, (ctypes.c_uint32, 0), (ctypes.c_wchar_p, ident),
                     (ctypes.c_void_p, None)) as liste:
            while True:
                lot = (ctypes.c_void_p * 64)()
                nb = ctypes.c_uint32()
                hr = _appel(liste, E_NEXT, (ctypes.c_uint32, len(lot)),
                            (ctypes.c_void_p, ctypes.addressof(lot)),
                            (ctypes.c_void_p, ctypes.addressof(nb)))
                ids += [self._texte(p) for p in lot[:nb.value] if p]
                if hr or not nb.value:          # S_FALSE : fin de la liste
                    return ids

    def objet(self, ident):
        with _obtenu(self.properties, P_GETVALUES, (ctypes.c_wchar_p, ident),
                     (ctypes.c_void_p, self.cles)) as v:
            genre = self.valeur(v, TYPE)
            fonction = genre == bytes(TYPE_FONCTION.octets)
            nom, fichier = self.valeur(v, NOM), self.valeur(v, NOM_FICHIER)
            jours = self.valeur(v, DATE)
            return Objet(ident, self.valeur(v, PARENT) or "",
                         (nom or fichier if fonction else fichier or nom) or "",
                         fonction or genre == bytes(TYPE_DOSSIER.octets),
                         self.valeur(v, TAILLE), date_locale(jours) if jours else 0.0)

    def valeur(self, valeurs, cle):
        """Valeur d'une propriété, ou None si le téléphone ne la donne pas."""
        pv = PROPVARIANT()
        try:
            _appel(valeurs, V_GETVALUE, (ctypes.c_void_p, ctypes.addressof(cle)),
                   (ctypes.c_void_p, ctypes.addressof(pv)))
        except OSError:
            return None
        try:
            if pv.vt == VT_LPWSTR:
                return pv.texte
            if pv.vt == VT_CLSID:
                return bytes(pv.guid.contents.octets)
            return {VT_UI4: pv.ui4, VT_UI8: pv.ui8, VT_DATE: pv.date}.get(pv.vt)
        finally:
            self.ole.PropVariantClear(ctypes.addressof(pv))

    def flux(self, ident):
        bloc = ctypes.c_uint32()
        p = ctypes.c_void_p()
        _appel(self.resources, R_GETSTREAM, (ctypes.c_wchar_p, ident),
               (ctypes.c_void_p, ctypes.addressof(CONTENU)), (ctypes.c_uint32, 0),
               (ctypes.c_void_p, ctypes.addressof(bloc)), (ctypes.c_void_p, ctypes.addressof(p)))
        return Flux(p, min(bloc.value, 4 * 1024 * 1024))
