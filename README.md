# zlib-hans

Z-Library 桌面版简体中文启动器：本地汉化副本 + GTK4 账号管理。

## 依赖

- Linux，GTK 4 + PyGObject（`python3-gi`、`gir1.2-gtk-4.0`）
- Node.js 18+
- 已安装 Z-Library 桌面版（默认 `/opt/Z-Library`，可用 `ZLIB_SRC` 指定）

## 使用

```bash
./zlib-hans-gui.py     # 图形启动器（启动 / 账号）
./zlib-hans            # 终端启动；首次会自动构建汉化副本
./zlib-hans build      # 重建汉化副本（只写 build/）
./zlib-hans probe      # 测速并缓存镜像
./zlib-hans clean      # 卸载汉化副本（保留账号、令牌与原版）
```

参数：`--net current|clearnet|vless|auto|tor`、`--lang auto|zh`、`--fast|--no-fast`、`--profile DIR`。

桌面项：`cp zlib-hans.desktop ~/.local/share/applications/`。移动项目目录后需同步修改 `Exec`、`Path`、`Icon`。

## 打包 .deb

```bash
./packaging/build-deb.sh                         # 生成 dist/zlib-hans_1.0.4_all.deb
sudo apt install ./dist/zlib-hans_1.0.4_all.deb  # 使用系统包管理器安装
```

包内安装到 `/usr/share/zlib-hans`，首次运行复制到 `~/.local/share/zlib-hans`（构建、账号令牌等用户数据都在这里），并注册 `/usr/bin/zlib-hans`、`/usr/bin/zlib-hans-gui` 和桌面项。不包含 Z-Library 桌面版本体。

## 账号

- 在“账号”页用邮箱和密码登录；密码只用于当次登录请求，不落盘。
- 令牌保存在 `state/accounts.json`（权限 600）。设为启动账号后，启动脚本通过环境变量把凭据注入汉化版进程，不改原版配置。
- 未设置启动账号时沿用桌面版自身登录；汉化版登录校验成功后会同步当前凭据到 `state/.desktop-account.json`，可在账号页导入。
- 账号接口走直连或系统代理，不经过桌面版内置 VLESS/Tor。
- 账号页可查看会员状态、今日下载额度、捐助余额和到期时间，打开资料/编辑页面，切换或移除账号。
- 只想要账号管理、不想保留汉化副本时，用“工具 → 卸载汉化版”：只删除 `build/` 和构建状态，账号、令牌与 Z-Library 原版不受影响。
- “工具 → 磁盘占用 / 清理缓存”：显示原版、汉化副本和 `~/.config/Z-Library` 的占用；可清理 Chromium 缓存与日志，不动登录态、账号设置和下载的电子书。

## 文件

- `zlib-hans-gui.py`：GTK4 启动器
- `lib/account.py`：账号接口与令牌存储
- `lib/build.js`：生成汉化副本（翻译 + 连接/语言/账号补丁）
- `lib/asar.js`、`lib/probe.js`、`lib/zh-hans.json`、`lib/zh-hans-runtime.js`
- `zlib-hans`：终端脚本
- `assets/icon.png`：桌面版自带图标
- `config/domains.json`：镜像候选
- `packaging/build-deb.sh`：.deb 打包脚本

## 许可

MIT，见 LICENSE。Z-Library 名称与图标归其权利人所有。
