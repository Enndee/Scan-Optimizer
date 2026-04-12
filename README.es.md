# Scan-Optimizer

Aplicacion de escritorio para Windows que optimiza automaticamente documentos escaneados. Normalmente reduce el tamano de los archivos entre un 95 y un 99 % sin perder claridad de texto ni calidad de color.

## Funciones

- Seleccion automatica del codec para paginas en blanco y negro, escala de grises, tramado y color
- Correccion de inclinacion, limpieza del fondo y reduccion del traspaso del reverso
- Flujo especial a resolucion completa para paginas tramadas / con dithering
- GUI con vista previa en vivo, zoom y comparacion antes/despues
- Inicio independiente con botones `Add Files` y `Add Folder`
- PDF OCR con busqueda opcional mediante Tesseract
- Integracion de Windows mediante `Send to`

## Instalacion

1. Descarga `Scan-Optimizer_v1.1_Release.zip` desde GitHub Releases.
2. Extraelo en una carpeta permanente.
3. Ejecuta `Install_SendTo.bat` para crear un acceso directo de escritorio y una entrada `Send to`.

## Uso

- Desde el Explorador: clic derecho sobre una o varias imagenes y despues `Send to -> Scan-Optimizer`
- En modo independiente: abre `Scan-Optimizer.exe` o el acceso directo del escritorio y usa `Add Files` o `Add Folder`
- El idioma de la GUI puede cambiarse con el menu desplegable de la esquina inferior izquierda

## Idiomas compatibles

- Ingles
- Aleman
- Frances
- Espanol
- Chino

## Desarrollo

Iniciar la GUI:

```powershell
python scan_settings_gui.py
```

Compilar el ejecutable:

```powershell
.\.venv\Scripts\pyinstaller.exe --onedir --windowed --name "Scan-Optimizer" --add-data "settings.json;." scan_settings_gui.py
```