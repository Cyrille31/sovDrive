<img src="sovDrive.png" alt="Logo sovDrive" width="128">

# sovDrive

Sauvegarde incrémentale d'un dossier, OneDrive ou non, ou d'un téléphone branché en USB, vers un disque dur externe, même quand les fichiers « en ligne uniquement » occupent plus que l'espace libre du PC.

Version 0.9.0 - CGExcel - Cyrille Gindre - © 2026

## Installation (Windows 10 ou 11)

### Avec `sovDrive.exe` (rien à installer)

1. Sur GitHub, connecté à un compte, ouvrir l'onglet [Actions](https://github.com/Cyrille31/sovDrive/actions), puis la dernière exécution réussie de « Fabriquer sovDrive.exe ».
2. En bas de la page, télécharger `sovDrive-exe` (conservé 90 jours) et extraire le fichier ZIP.
3. Double-cliquer sur `sovDrive.exe`. Il peut être rangé n'importe où, y compris sur le disque externe.

L'exécutable n'est pas signé : Windows peut afficher un avertissement au premier lancement (« Informations complémentaires », puis « Exécuter quand même »).

### Avec Python

1. Installer Python 3.9 ou plus récent depuis [python.org](https://www.python.org/downloads/).
2. Placer `sovDrive.pyw`, `sovdrive_moteur.py`, `sovdrive_telephone.py` et `sovDrive.ico` dans le même dossier.
3. Double-cliquer sur `sovDrive.pyw`.

Aucune autre bibliothèque n'est nécessaire.

## Utilisation

1. Choisir le dossier à sauvegarder et un dossier de destination sur le disque externe.
2. **Analyser** montre ce qui serait fait, sans rien copier ni télécharger.
3. **Sauvegarder** refait l'analyse, demande confirmation, puis copie.

On peut arrêter à tout moment : au lancement suivant, seuls les fichiers manquants sont repris.

Pour utiliser le PC pendant une sauvegarde :

- **Pause** la suspend, **Reprendre** la continue. Avec un téléphone, la pause attend la fin du fichier en cours. Pendant la pause, le PC peut se mettre en veille.
- **Priorité faible** laisse passer les autres programmes d'abord. La case peut être cochée ou décochée en cours de sauvegarde ; décochée, la sauvegarde va à pleine vitesse.

OneDrive doit être démarré et connecté. Si Windows affiche une notification signalant que Python ou sovDrive télécharge des fichiers, ne pas choisir « Bloquer l'application ».

### Dossier d'un téléphone

1. Brancher le téléphone en USB, le déverrouiller et choisir « Transfert de fichiers » sur son écran.
2. Cliquer sur **Téléphone…**, déplier l'arborescence jusqu'au dossier voulu (par exemple `Documents\Chat2Doc`), le sélectionner, puis **Choisir « … »**. La fois suivante, l'arborescence s'ouvre sur ce dossier. Ctrl + clic ou Maj + clic pour choisir plusieurs dossiers voisins.
3. Choisir la destination, qui peut être la même que pour OneDrive, puis **Analyser** ou **Sauvegarder**.

Seuls les fichiers nouveaux ou modifiés sont transférés. Rien n'est modifié ni effacé sur le téléphone. sovDrive retient la destination de chaque source : on repasse de l'une à l'autre avec la liste « Dossier à sauvegarder ».

### Plusieurs dossiers à la fois

Des dossiers situés dans un même dossier peuvent être sauvegardés ensemble. Le champ « Dossier à sauvegarder » les sépare par `|`, ce qui permet aussi de les saisir à la main pour des dossiers du PC : `D:\Docs\Factures | Photos | Contrats`. Chacun garde sa propre copie et son propre journal.

Les boutons **Ouvrir** montrent la source ou la destination dans l'Explorateur.

## Contenu de la destination

| Dossier | Contenu |
|---|---|
| Nom du dossier sauvegardé (ex. `OneDrive`) | Copie de la source, lisible directement dans l'Explorateur |
| `_sovDrive\Corbeille\<date_heure> - <nom>` | Fichiers remplacés ou supprimés lors de cette session, pour cette source |
| `_sovDrive` | Journaux (`journaux\<date_heure> - <nom>.txt`) et données techniques |

**Vider la Corbeille…** supprime définitivement les sessions choisies. Pour restaurer un fichier, il suffit de le recopier depuis la copie ou depuis la Corbeille (bouton **Ouvrir dans l'Explorateur** de la même fenêtre). Avant la version 0.6.0, la Corbeille était à côté des copies ; elle est déplacée automatiquement.

Avant la version 0.3.1, la copie s'appelait toujours `Sauvegarde`. Elle est renommée à la sauvegarde suivante, sans rien recopier.

## Fonctionnement

- Un fichier est jugé modifié si sa taille ou sa date de modification a changé.
- Les fichiers en ligne sont téléchargés un par un. Après la copie, sovDrive demande à OneDrive de les remettre « en ligne uniquement ». Les fichiers déjà présents sur le PC y restent.
- Si l'espace libre du PC descend sous la réserve choisie (20 Go par défaut), sovDrive attend que OneDrive libère de la place.
- Chaque copie est relue et comparée à l'original avant de remplacer l'ancienne version.

## Sécurités

- La source n'est jamais modifiée ni supprimée.
- Un dossier source illisible n'est pas pris pour un dossier supprimé.
- Une source vide est refusée, et une disparition massive de fichiers demande une confirmation renforcée.
- Plusieurs sources peuvent partager une destination : chacune a son dossier, et sauvegarder l'une ne touche pas aux autres. Deux sources de même nom donnent « Nom » et « Nom (2) ».
- Si la destination contient déjà un dossier du même nom que sovDrive n'a pas créé, il demande s'il faut en faire la copie miroir. Les fichiers identiques (taille et date) sont gardés sans recopie ; les autres passent par la Corbeille. Sans accord, rien n'est modifié.

## Limites

- Un fichier renommé ou déplacé est recopié, et son ancien emplacement va dans la Corbeille.
- Un fichier modifié sans changement de taille ni de date n'est pas détecté.
- Les droits d'accès et la date de création ne sont pas conservés.
- Les verrous Office (`~$…`), `desktop.ini` et `Thumbs.db` sont ignorés ; les liens symboliques et jonctions ne sont pas suivis.
- Téléphone : un écart de date d'un nombre rond d'heures est attribué au fuseau horaire et ignoré si la taille est identique.

## Ligne de commande

```
py sovdrive_moteur.py "C:\Users\moi\OneDrive\Documents" "E:\sov OneDrive" --simulation
py sovdrive_moteur.py "C:\Users\moi\OneDrive\Documents" "E:\sov OneDrive"
py sovdrive_moteur.py "C:\Users\moi\OneDrive\Documents" "E:\sov OneDrive" --vider-corbeille 90
```

## Tests

```
py -m unittest
```

## Licence

MIT + BAL 1.0 — Bonne Action License (voir [LICENSE](LICENSE) et [BAL.md](BAL.md)).

En échange, une seule chose vous est demandée, sur l'honneur : faire une bonne action chaque jour. Aider un voisin, sourire à un inconnu, ramasser un papier… c'est vous qui voyez.
