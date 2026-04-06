======================================
 Scan-Optimizer -- Guia de instalacion
======================================

CONTENIDO DEL PAQUETE
----------------------
  dist\Scan-Optimizer\    Aplicacion compilada (Scan-Optimizer.exe + bibliotecas)
  Install_SendTo.bat      Instalador de accesos directos
  OptimizeScans_SendTo.bat  Lanzador para la entrada "Send to"
  settings.json           Ajustes predeterminados
  README.es.txt           Este archivo


INSTALACION
------------
1. Extrae o copia esta carpeta a una ubicacion permanente.
2. Ejecuta Install_SendTo.bat.
3. Se crearan un acceso directo en el escritorio y una entrada Send To.


USO
----
- Explorador: clic derecho en imagenes -> Send to -> Scan-Optimizer
- Modo independiente: abre Scan-Optimizer.exe y usa Add Files / Add Folder
- El idioma de la interfaz puede cambiarse con el menu desplegable de la esquina inferior izquierda


DESINSTALACION
---------------
1. Elimina %APPDATA%\Microsoft\Windows\SendTo\Scan-Optimizer.lnk
2. Elimina Desktop\Scan-Optimizer.lnk
3. Elimina la carpeta de la aplicacion


======================================