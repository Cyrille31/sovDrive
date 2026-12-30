# sovDrive - consignes pour Claude Code

Outil Windows de sauvegarde incrémentale d'un dossier OneDrive vers un disque externe. Répondre en français.

## Fichiers

- `sovdrive_moteur.py` : analyse, copie, Corbeille, ligne de commande. Bibliothèque standard uniquement.
- `sovdrive_telephone.py` : lecture d'un téléphone USB (MTP) par l'interface Windows WPD, avec `ctypes`. Ouverture en lecture seule ; ne pas y ajouter d'écriture.
- `sovDrive.pyw` : fenêtre Tkinter. Le travail se fait dans un fil séparé, qui parle à la fenêtre par une file.
- `sovDrive.svg` : logo d'origine ; `sovDrive.png` et `sovDrive.ico` en sont tirés.
- `test_sovdrive.py` : tests, à lancer avec `python -m unittest` avant chaque commit.
- `.github/workflows/build.yml` : à chaque envoi, tests sous Windows puis fabrication de `sovDrive.exe` (PyInstaller).
- `LICENSE` (MIT) et `BAL.md` (BAL 1.0) : textes de licence, identiques à ceux des autres projets CGExcel.

## Règles à ne pas casser

- Ne jamais écrire ni supprimer dans la source. Seule exception : `Nuage.liberer`, réservée aux fichiers qui étaient en ligne uniquement avant la copie.
- L'analyse ne doit ouvrir aucun fichier de la source : cela déclencherait son téléchargement.
- Rien ne disparaît de la copie (dossier au nom de la source, `Sauvegarde` avant la 0.3.1) sans passer par `_sovDrive/Corbeille` (`Corbeille` avant la 0.6.0). L'ancienne version n'est déplacée qu'une fois la nouvelle copiée et vérifiée.
- Plusieurs sources partagent une destination : une sauvegarde ne touche qu'à sa copie, désignée par son repère `_sovDrive/sources/<nom>.json` (`destination.json` avant la 0.5.0).
- Un dossier déjà présent que sovDrive n'a pas créé ne devient une copie qu'avec l'accord explicite de l'utilisateur (`plan.accord`), même avec `--oui`.
- Un élément illisible de la source n'est pas un élément supprimé.
- Seule l'action explicite « Vider la Corbeille » efface définitivement, après confirmation.
- Tout chemin passé au système de fichiers passe par `lp()` (chemins de plus de 260 caractères).

## À valider sous Windows

Les tests simulent OneDrive. Restent à vérifier en réel : détection des fichiers en ligne, libération par `SetFileAttributesW`, chemins longs, mise en veille, sauvegarde complète avec `sovDrive.exe`.

Validé en réel (30/12/2026) : lecture et sauvegarde d'un dossier du Galaxy S23, son ouverture dans l'Explorateur.

Le téléphone reste en lecture seule (décision du 30/12/2026) : pas de téléphone comme destination.

## Pistes

- Reconnaître les fichiers déplacés ou renommés pour ne pas les retélécharger.
- Télécharger plusieurs petits fichiers en parallèle.

## Conventions CGExcel

- Version sémantique, à tenir à jour dans `VERSION`, `sovdrive_moteur.py`, les cartouches, `README.md` et `CHANGELOG.md`. La mentionner dans les messages de commit.
- Pousser directement sur `main`, sans branche ni pull request, sauf demande contraire. Si l'environnement l'impose, le signaler.
- Licence MIT + BAL 1.0. Partout où elle est mentionnée hors `LICENSE`, ajouter : « En échange, une seule chose vous est demandée, sur l'honneur : faire une bonne action chaque jour. Aider un voisin, sourire à un inconnu, ramasser un papier… c'est vous qui voyez. »
- Signaler explicitement tout fichier caché créé ou modifié (`.github/…`, `.gitignore`).
