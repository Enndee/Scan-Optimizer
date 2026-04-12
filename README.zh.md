# Scan-Optimizer

这是一个 Windows 桌面应用，用于自动优化扫描文档。通常可以在保持文字清晰度和颜色质量的同时，将文件大小减少 95% 到 99%。

## 功能

- 自动为黑白、灰度、网点和彩色页面选择合适的编码格式
- 自动校正倾斜、清理背景、减弱背面透印
- 针对网点 / 抖动页面提供全分辨率专用处理流程
- 提供带实时预览、缩放和前后对比的图形界面
- 支持独立启动，并可通过 `Add Files` 和 `Add Folder` 加载文件
- 可选通过 Tesseract 生成可搜索 OCR PDF
- 支持 Windows `Send to` 集成

## 安装

1. 从 GitHub Releases 下载 `Scan-Optimizer_v1.1_Release.zip`。
2. 解压到一个固定目录。
3. 运行 `Install_SendTo.bat`，创建桌面快捷方式和 `Send to` 菜单项。

## 使用方法

- 在资源管理器中：右键一个或多个图像文件，然后选择 `Send to -> Scan-Optimizer`
- 独立模式：启动 `Scan-Optimizer.exe` 或桌面快捷方式，然后使用 `Add Files` 或 `Add Folder`
- GUI 语言可以通过左下角的下拉框切换

## 支持的界面语言

- 英语
- 德语
- 法语
- 西班牙语
- 中文

## 开发

启动 GUI：

```powershell
python scan_settings_gui.py
```

构建发布版可执行文件：

```powershell
.\.venv\Scripts\pyinstaller.exe --onedir --windowed --name "Scan-Optimizer" --add-data "settings.json;." scan_settings_gui.py
```