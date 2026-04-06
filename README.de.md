# Scan-Optimizer

Eine Windows-Desktop-Anwendung zur automatischen Optimierung gescannter Dokumente. Die Dateigrosse wird in der Regel um 95-99 % reduziert, ohne die Lesbarkeit von Text oder die Farbqualitat sichtbar zu verschlechtern.

## Funktionen

- Automatische Codec-Auswahl fur Schwarzweiss-, Graustufen-, Raster- und Farbseiten
- Entzerrung, Hintergrundbereinigung und Reduktion von Durchscheineffekten
- Spezielle Vollauflosungs-Pipeline fur gerasterte / geditherte Seiten
- GUI mit Live-Vorschau, Zoom und Vorher-/Nachher-Vergleich
- Eigenstandiger Start sowie Schaltflachen zum Hinzufugen von Dateien oder Ordnern
- Optionale durchsuchbare OCR-PDF uber Tesseract
- Windows-Integration uber `Senden an`

## Installation

1. `Scan-Optimizer_v1.0_Release.zip` von den GitHub-Releases herunterladen.
2. In einen dauerhaften Ordner entpacken.
3. `Install_SendTo.bat` ausfuhren, um eine Desktop-Verknupfung und einen `Senden an`-Eintrag anzulegen.

## Verwendung

- Im Explorer: Bilddateien markieren und `Senden an -> Scan-Optimizer` auswahlen
- Eigenstandig: `Scan-Optimizer.exe` oder die Desktop-Verknupfung starten und dann `Add Files` oder `Add Folder` verwenden
- Die GUI-Sprache kann unten links uber das Dropdown geandert werden

## Unterstutzte GUI-Sprachen

- Englisch
- Deutsch
- Franzosisch
- Spanisch
- Chinesisch

## Entwicklung

GUI starten:

```powershell
python scan_settings_gui.py
```

Release-Exe bauen:

```powershell
.\.venv\Scripts\pyinstaller.exe --onedir --windowed --name "Scan-Optimizer" --add-data "settings.json;." scan_settings_gui.py
```