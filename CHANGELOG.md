# Journal des versions

## 0.9.0 - 2026-12-30

- Bouton « Pause / Reprendre ».
- Case « Priorité faible », modifiable en cours de sauvegarde, pour garder un PC fluide (option `--priorite-faible` en ligne de commande).

## 0.8.1 - 2026-12-30

- Vider la Corbeille dans un dossier OneDrive n'affiche plus « Accès refusé » alors que les fichiers sont effacés.

## 0.8.0 - 2026-12-30

- Un dossier déjà présent dans la destination, sans venir de sovDrive, n'est plus refusé : sovDrive montre ce qui changerait et demande s'il faut en faire la copie miroir.

## 0.7.0 - 2026-12-30

- Plusieurs dossiers voisins du téléphone peuvent être choisis ensemble (Ctrl + clic, Maj + clic) et sauvegardés à la suite.
- Boutons « Ouvrir » pour voir la source et la destination dans l'Explorateur, téléphone compris.

## 0.6.0 - 2026-12-30

- La Corbeille est rangée dans `_sovDrive`. Les Corbeilles existantes y sont déplacées automatiquement.
- La fenêtre « Vider la Corbeille… » permet d'ouvrir la Corbeille dans l'Explorateur.
- La barre de progression va jusqu'au bout en fin de sauvegarde.

## 0.5.0 - 2026-12-30

- Plusieurs sources peuvent partager la même destination, chacune dans le dossier à son nom.
- Les journaux et les sessions de la Corbeille portent le nom de la source.
- Choisir une nouvelle source ne vide plus la destination. L'emplacement de la copie figure dans l'analyse, celui de la Corbeille dans sa fenêtre.

## 0.4.0 - 2026-12-30

- Choix d'un dossier du téléphone dans une arborescence dépliable, qui se rouvre sur le dernier dossier choisi, avec ses voisins.

## 0.3.1 - 2026-12-30

- La copie porte le nom du dossier sauvegardé au lieu de « Sauvegarde ». Les sauvegardes existantes sont renommées, sans recopie.
- Choix d'un dossier du téléphone : la ligne sélectionnée est prise en compte, et son nom figure sur le bouton.

## 0.3.0 - 2026-12-30

- Sauvegarde d'un dossier de téléphone branché en USB (bouton « Téléphone… »), en lecture seule, avec transfert des seules nouveautés.
- La destination de chaque source est retenue et rappelée.

## 0.2.2 - 2026-12-30

- La fenêtre n'affiche plus « Prêt. » pendant une opération : la préparation des dossiers est annoncée, et peut être arrêtée.

## 0.2.1 - 2026-12-30

- Ajout des textes de licence : `LICENSE` (MIT) et `BAL.md` (BAL 1.0).

## 0.2.0 - 2026-12-30

- `sovDrive.exe` autonome, sans installation de Python, fabriqué et vérifié automatiquement par GitHub.

## 0.1.1 - 2026-12-30

- Logo, affiché dans la fenêtre et la barre des tâches.

## 0.1.0 - 2026-12-30

- Première version : copie incrémentale, prise en charge des fichiers OneDrive en ligne uniquement, Corbeille par session, reprise après arrêt, fenêtre et ligne de commande.
