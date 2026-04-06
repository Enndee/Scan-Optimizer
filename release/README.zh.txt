======================================
 Scan-Optimizer -- 安装说明
======================================

软件包内容
-----------
  dist\Scan-Optimizer\    已编译程序（Scan-Optimizer.exe + 库文件）
  Install_SendTo.bat      快捷方式安装脚本
  OptimizeScans_SendTo.bat  “Send to” 菜单启动脚本
  settings.json           默认设置
  README.zh.txt           本文件


安装
-----
1. 将此文件夹解压或复制到一个固定位置。
2. 运行 Install_SendTo.bat。
3. 程序会创建桌面快捷方式和 Send To 菜单项。


使用方法
---------
- 资源管理器：右键图像文件 -> Send to -> Scan-Optimizer
- 独立模式：启动 Scan-Optimizer.exe，然后使用 Add Files / Add Folder
- 可在左下角的语言下拉框中切换界面语言


卸载
-----
1. 删除 %APPDATA%\Microsoft\Windows\SendTo\Scan-Optimizer.lnk
2. 删除 Desktop\Scan-Optimizer.lnk
3. 删除应用程序文件夹


======================================