# 应用更新与升级

应用版本集中在 `gatecar_version.py`。应用更新与插件市场更新分开显示。
在“设置 → 应用更新”可查看当前版本、检查新版本、阅读更新说明并下载。默认手动检查，使用内置更新服务时可勾选“启动时检查更新”。
服务端只查询固定仓库 `qq735/gatecar-simulator` 的 GitHub Releases，不把 main 提交或预发布推给普通用户。
使用 [GitHub Releases API](https://docs.github.com/en/rest/releases/releases#get-the-latest-release) 提供的版本及附件信息。

## 下载与校验

Windows 冻结桌面版下载 `GateCar.exe` 与 `GateCar.exe.sha256`；源码版下载 `gatecar-simulator.zip` 与 `gatecar-simulator.sha256`。
附件 URL 必须属于固定仓库与版本，重定向限 GitHub/CDN HTTPS；检查正式版本、大小、文件头、SHA-256，并在 GitHub 提供 digest 时核对摘要。
下载在后台流式执行，显示进度、支持取消、失败重试。取消等待当前网络读取结束（最多一次网络超时），未完成文件不会作为更新使用。
更新状态不会占用仿真锁。网络不可用、附件缺失、校验失败或下载取消都不会替换当前程序。
SHA-256 验证完整性，来源依赖 GitHub HTTPS 和仓库发布权限，不等同于发布者代码签名。

## Windows 安装与回滚

下载就绪后点击“退出并安装更新”，产品会明确要求确认退出；助手准备失败时保留当前应用运行。
安装助手以隐藏进程启动，先把已验证 EXE 暂存到安装目录并校验，准备完成后应用退出。
助手等待运行进程和冻结启动器释放文件，核对旧 EXE 摘要未变化，再将旧程序移到同目录唯一的 `.backup-...` 文件，放入新 EXE 并启动。
新版本使用相同 DATA_ROOT 启动，界面就绪后返回含正确版本的健康标记。失败或超时后关闭此次启动的进程树，恢复并启动旧 EXE。
更新只处理 EXE、自己的暂存/锁文件及更新缓存，不移动或删除 GateCar-data 中的插件、配置、控制器或回放。
`GATECAR_DATA_HOME`、显式 `--data-dir` 和插件目录环境变量沿用原设置。

成功后保留旧 EXE 备份。磁盘权限、第三方占用或文件被外部修改可能导致安装/回滚无法完成；备份会保留，不强行覆盖变化后的文件。
结果写在插件配置目录的 `app-updates/last-install.json`，界面显示上次安装结果。
助手准备超时后只清理与此次进程和 token 匹配的锁及暂存 EXE，不删除备份或其他更新任务的锁；应用未能退出时轮询恢复到可重试状态。
若退出后尚未替换 EXE 就失败，原文件摘要未变化时会重启旧版；外部修改或权限问题下请按记录手动重新启动。
需要人工恢复时先退出 GateCar，将该记录指向的备份复制回 `GateCar.exe`；不要删除用户数据目录。
从 v1.4.5 起，重启助手让新进程使用独立的 PyInstaller 临时目录。如果从旧版本更新后出现 `Failed to load Python DLL` 并回滚，请在退出 GateCar 后备份原 EXE，从正式发行页下载新 EXE 放回同一路径，保留原 `GateCar-data`。
更新协议从 v1.3.0 起提供，早期 EXE 需先手动升级。

## 源码版升级

下载并保存已校验源码包，解压到新目录，建立虚拟环境并安装 requirements.txt。
先备份旧目录的 build 数据，再选择一种方式：

1. 保留原 DATA_ROOT：启动新程序前设置 `GATECAR_DATA_HOME` 为旧数据根目录的绝对路径，或使用 `python desktop.py --data-dir <旧数据根目录>`。
2. 迁移数据：退出旧程序，把旧 build 目录复制到新数据根目录，保留插件状态、导入控制器和回放；不要只复制插件源文件而遗漏状态文件。

源码运行时默认 DATA_ROOT 是源码根目录；EXE 默认是安装目录下的 GateCar-data。
不要把新源码覆盖进正在运行的旧目录。程序不会自动执行下载源码、删除旧目录或自动迁移数据。

## 发布与验证

tag `vX.Y.Z` 触发发布流水线：三平台测试通过后构建 Windows EXE，执行冻结双车型、C 工作区和控制器插件验证，生成 EXE/源码包及 SHA-256 附件，再发布正式 Release。
版本号必须与 gatecar_version.py 一致。Windows 助手测试实际替换独立测试 EXE，覆盖健康成功、失败回滚和数据文件保持。
正式 tag 构建显式要求可用 C/C++ 编译器，避免安装助手/工作区测试因缺少编译器而被跳过后继续发布。
本地更新测试通过真实 HTTP 测试服务器覆盖当前版本、有更新、取消、来源拒绝、截断、校验失败和重试，不依赖未来正式版本存在。

本机接口：`GET /api/plugin-updates`，`POST /api/plugin-updates/{check,download,cancel,install}`（`{}`），
`POST /api/plugin-updates/settings`（`{"auto_check":true}`），`GET /api/plugin-updates/file`。全部由本机同源检查保护，不接受远程 URL 或自选安装路径。
