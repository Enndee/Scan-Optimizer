# Scan-Optimizer

Application de bureau Windows pour optimiser automatiquement les documents scannes. La taille des fichiers est generalement reduite de 95 a 99 % tout en preservant la lisibilite du texte et la qualite des couleurs.

## Fonctions

- Selection automatique du codec pour les pages noir et blanc, niveaux de gris, trame et couleur
- Redressement, nettoyage de fond et reduction du verso visible
- Pipeline speciale en pleine resolution pour les pages tramees / ditherisees
- Interface graphique avec apercu en direct, zoom et comparaison avant/apres
- Lancement autonome avec boutons `Add Files` et `Add Folder`
- Creation facultative de PDF OCR consultables via Tesseract
- Integration Windows via `Send to`

## Installation

1. Telechargez `Scan-Optimizer_v1.0_Release.zip` depuis les GitHub Releases.
2. Extrayez l'archive dans un dossier permanent.
3. Executez `Install_SendTo.bat` pour creer un raccourci Bureau et une entree `Send to`.

## Utilisation

- Depuis l'Explorateur : clic droit sur une ou plusieurs images, puis `Send to -> Scan-Optimizer`
- En mode autonome : lancez `Scan-Optimizer.exe` ou le raccourci Bureau, puis utilisez `Add Files` ou `Add Folder`
- La langue de l'interface peut etre modifiee dans la liste deroulante en bas a gauche

## Langues prises en charge

- Anglais
- Allemand
- Francais
- Espagnol
- Chinois

## Developpement

Lancer l'interface graphique :

```powershell
python scan_settings_gui.py
```

Construire l'executable :

```powershell
.\.venv\Scripts\pyinstaller.exe --onedir --windowed --name "Scan-Optimizer" --add-data "settings.json;." scan_settings_gui.py
```