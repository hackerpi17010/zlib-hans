# zlib-comb

Z-Library 桌面版的简体中文启动器，带账号管理。

项目名 zlib-comb。

## 依赖

Linux、Python 3 + Tkinter（`python3-tk`）、Node.js 18+、bubblewrap（`bwrap`）。已安装 Z-Library 桌面版，默认 `/opt/Z-Library`，可用 `ZLIB_COMB_SRC` 指定。

## 直接运行

```bash
./zlib-comb-gui.py     # 图形启动器（启动 / 账号 / 工具）
./zlib-comb            # 终端启动；首次自动构建汉化副本
./zlib-comb build      # 重建汉化副本，只写 build/
./zlib-comb probe      # 测速并缓存镜像
./zlib-comb clean      # 删除汉化副本，保留账号、令牌和原版
```

参数：`--net current|clearnet|vless|auto|tor`、`--lang auto|zh`、`--fast|--no-fast`、`--profile DIR`。

## 账号和清理

账号页用邮箱密码登录。密码只用于当次登录，不落盘；令牌存在 `state/accounts.json`，权限 600。设为启动账号后，启动脚本通过环境变量把凭据注入汉化版进程，原版配置不动。未设置时沿用桌面版登录，汉化版校验成功后会把凭据同步到 `state/.desktop-account.json`，可在账号页导入。

账号接口走直连或系统代理，不经过桌面版内置的 VLESS/Tor。

“工具”页可以卸载汉化版、清理 Chromium 缓存和日志。卸载只删 `build/` 和构建状态；清缓存不动登录态、账号设置和下载的电子书。

账号页可查看会员状态、今日下载额度、捐助余额和到期时间，打开资料页、编辑页，切换或移除账号。

## 打包

```bash
./packaging/build-deb.sh
sudo apt install ./dist/zlib-comb_1.0.4_all.deb
```

安装后在 `/usr/share/zlib-comb`，首次运行复制到 `~/.local/share/zlib-comb`，并注册 `/usr/bin/zlib-comb`、`/usr/bin/zlib-comb-gui` 和桌面项。不包含 Z-Library 桌面版本体。

## 文件

- `zlib-comb-gui.py`：Tkinter 启动器
- `lib/account.py`：账号接口与令牌存储
- `lib/build.js`：生成汉化副本，包含翻译、连接、语言和账号补丁
- `lib/asar.js`、`lib/probe.js`、`lib/zh-hans.json`、`lib/zh-hans-runtime.js`
- `zlib-comb`：终端脚本
- `assets/icon.png`：桌面版自带图标
- `config/domains.json`：镜像候选
- `packaging/build-deb.sh`：.deb 打包脚本

## 许可

MIT。Z-Library 名称与图标归其权利人所有。
