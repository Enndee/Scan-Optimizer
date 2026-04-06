======================================
 Scan-Optimizer -- Guide d'installation
======================================

CONTENU DU PAQUET
------------------
  dist\Scan-Optimizer\    Application compilee (Scan-Optimizer.exe + bibliotheques)
  Install_SendTo.bat      Programme d'installation des raccourcis
  OptimizeScans_SendTo.bat  Lanceur pour l'entree "Send to"
  settings.json           Parametres par defaut
  README.fr.txt           Ce fichier


INSTALLATION
-------------
1. Extrayez ou copiez ce dossier dans un emplacement permanent.
2. Executez Install_SendTo.bat.
3. Un raccourci Bureau et une entree Send To seront crees.


UTILISATION
------------
- Explorateur : clic droit sur des images -> Send to -> Scan-Optimizer
- Mode autonome : lancez Scan-Optimizer.exe puis utilisez Add Files / Add Folder
- La langue de l'interface peut etre modifiee via la liste deroulante en bas a gauche


DESINSTALLATION
----------------
1. Supprimez %APPDATA%\Microsoft\Windows\SendTo\Scan-Optimizer.lnk
2. Supprimez Desktop\Scan-Optimizer.lnk
3. Supprimez le dossier de l'application


======================================