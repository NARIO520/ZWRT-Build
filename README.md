# ZWRT-Build

![Build Firmware](https://github.com/cheneylaw/ZWRT-Build/actions/workflows/build-firmware.yml/badge.svg)

基于 [fxfall/ZWRT](https://github.com/fxfall/ZWRT) 的 **ZX279133 光猫自动编译仓库**。

这里不含任何上游源码，只放「怎么编」和「编哪些插件」。每次构建时实时拉取上游，打上本仓库的配置，产出可直接刷机的 ImmortalWrt 固件。

---

## 这是什么

一个纯配置的构建仓库：

- 源码永远是上游最新（或你指定的某个 ref），不持有副本，不存在 fork 同步冲突
- 插件清单、外部包来源、构建参数全部在这里版本化管理
- 构建产物发布在本仓库的 Releases，按机型分 tag，自动保留最近 3 次

## 这不是什么

- 不是 ZWRT 的分支，不接受上游代码的 PR，上游的 issue 请提到 [fxfall/ZWRT](https://github.com/fxfall/ZWRT/issues)
- 不提供定制编译服务，不保证任何机型/插件组合可用
- 不包含原厂固件备份，刷机前请自行备份

---

## 仓库结构

```
ZWRT-Build/
├── .github/workflows/build-firmware.yml   # 唯一的构建流程
├── configs/devices.json                    # 机型元数据（门户固件列表使用）
├── scripts/
│   ├── build-pages-site.py                 # 生成 Pages 门户、releases.json、packages-tree.json
│   ├── merge-apk-repo.py                   # 按机型独立签名 APK feed 与 packages.adb
│   └── gen-apk-repo-list.py                # 生成固件内 zwrt-builder.list
├── plugins.conf                            # 插件清单（会被拷进源码树）
├── packages.extra.conf                     # 上游没有或需覆盖上游版本的 GitHub 包源码
├── feeds.extra.conf                        # 可选：额外 feed
├── files/                                  # 可选：覆盖到固件根目录的文件
└── README.md
```

| 文件 | 作用 | 不写会怎样 |
|---|---|---|
| `build-firmware.yml` | 定义编译、打包、发布、清理全流程 | 无法构建 |
| `plugins.conf` | 一行一个包名，`-` 前缀强制关闭，`=m` 后缀仅编入在线软件源 | 只编机型默认包 |
| `packages.extra.conf` | `包名 仓库地址 包目录`，从外部仓库拉源码 | 外部插件不可用 |
| `feeds.extra.conf` | 追加 `src-git` feed | 只用上游四个默认 feed |
| `files/` | 直接覆盖到固件根目录（如 `files/etc/config/network`） | 使用上游默认配置 |
| `configs/devices.json` | 门户展示的机型名称、分类、实机验证状态与备注 | 门户固件列表为空 |
| `scripts/` | 按机型签名 APK 源、生成固件内源列表与 Pages 门户 | deploy-pages 无法发布门户 |

同一目录还可以放 `plugins-<机型>.conf`，只对指定机型生效，优先级高于 `plugins.conf`。

---

## 工作方式

```
触发（定时 / 手动）
   │
   ├─ 准备 /mnt 编译盘、安装编译依赖（check_only 跳过安装依赖）
   ├─ 检出本仓库到 cfg/          ← 拿 plugins.conf 等配置
   ├─ 克隆 fxfall/ZWRT 到 /mnt   ← 拿源码，checkout 到 upstream_ref，记录 commit
   ├─ 拷入 cfg 里的配置清单
   ├─ 恢复 dl + ccache 共享缓存（check_only 跳过）
   ├─ feeds update && install
   ├─ 追加外部插件（同一仓库只 clone 一次）
   ├─ 应用插件清单 → make defconfig（每个包逐个校验，缺一个就报错退出）
   ├─ 写入版本号（含编译时间戳）
   ├─ make download && make -j$(nproc)（启用 ccache，失败自动回落 make -j1 V=s）
   ├─ 按运行编号轮换一个机型任务保存 dl + ccache 共享缓存
   ├─ 收集产物 → 上传 artifact → 打包全部 .apk（含 kmod）→ 创建 Release
   ├─ deploy-pages：各机型 APK 按机型独立签名 packages.adb → 生成门户（版本卡片/固件下载/Release 历史/按机型包目录树）→ 部署 GitHub Pages
   └─ 清理：每个机型只保留最近 3 次，共享缓存只保留最近 1 份
```

关键点：**插件名写错不会白等一小时**。「应用插件清单」这一步会对每个包做 `grep` 校验，名字不存在或依赖不满足时立刻 `::error::` 并退出。`check_only` 模式会跳过编译依赖安装和 `dl + ccache` 共享缓存恢复，只保留上游 clone、feeds 与外部插件准备，通常 2~5 分钟就能出结果——仍远好过等一小时编译完才失败。

---

## 支持的机型

上游 `target/linux/zte/image/` 目前定义了 **17 个机型**，**全部 17 台都已接入工作流**（都是勾选项），默认勾选前四台（SG350H / G7615 / F7005MV3 / G7615AV5），一次构建全出这四台；其余按需点开。

| 默认 | input | Profile | 机型 | 产物 |
|:---:|---|---|---|---|
| ✅ | `dev_star_sg350h` | `star_sg350h` | STAR SG350H<br>*已实机验证，兼容 SG351 / SG350 v1.1* | sysupgrade + itb |
| ✅ | `dev_zte_g7615` | `zte_g7615` | ZTE ZXHN G7615<br>*已实机验证，上游已恢复 PCIe/Wi-Fi 与 sysupgrade* | sysupgrade + itb |
| ✅ | `dev_zte_f7005mv3` | `zte_f7005mv3` | ZTE ZXHN F7005MV3<br>*已实机验证，无 Wi-Fi 光猫* | sysupgrade + itb |
| ✅ | `dev_zte_g7615av5` | `zte_g7615av5` | ZTE ZXHN G7615AV5<br>*已实机测试验收（LAN/5GHz/2.5G/Combo PON）* | sysupgrade + itb |
| | `dev_zte_f7005tv3` | `zte_f7005tv3` | ZTE ZXHN F7005TV3<br>*中国电信 10G-EPON 无 Wi-Fi，2026-12-09 新增* | sysupgrade + itb |
| | `dev_cmdc_hx5-9salite` | `cmdc_hx5-9salite` | CMDC HX5-9saLite<br>*OEM F627 V6.0* | sysupgrade + itb |
| | `dev_skyworth_sk-d840n` | `skyworth_sk-d840n` | Skyworth SK-D840N<br>*中国移动无 Wi-Fi ONU* | sysupgrade + itb |
| | `dev_skyworth_sk-d849n-cu` | `skyworth_sk-d849n-cu` | Skyworth SK-D849N CU<br>*测试，未实机验证* | sysupgrade + itb |
| | `dev_zte_f7015uv3b` | `zte_f7015uv3b` | ZTE ZXHN F7015UV3b<br>*测试，未实机验证* | sysupgrade + itb |
| | `dev_zte_f7015tv3` | `zte_f7015tv3` | ZTE ZXHN F7015TV3<br>*2026-12-05 新增* | sysupgrade + itb |
| | `dev_zte_f7615uv3b` | `zte_f7615uv3b` | ZTE ZXHN F7615UV3b<br>*2026-12-05 新增，测试 / 实机验证中* | sysupgrade + itb |
| | `dev_zte_f7615mv3` | `zte_f7615mv3` | ZTE ZXHN F7615MV3<br>*Stage-1，仅内存引导，未实机验证* | **仅 itb** |
| | `dev_zte_f7615mv30` | `zte_f7615mv30` | ZTE ZXHN F7615MV30<br>*已实机验证刷机/Wi-Fi/USB，O5 待带纤实测* | sysupgrade + itb |
| | `dev_zte_g7615v2` | `zte_g7615v2` | ZTE ZXHN G7615V2<br>*测试，未实机验证* | sysupgrade + itb |
| | `dev_zte_g7715v5` | `zte_g7715v5` | ZTE ZXHN G7715V5<br>*持久化 NAND/PON/USB 已实机验证，Wi-Fi 7 QCN9224 待修复* | sysupgrade + itb |
| | `dev_zte_zxslc-sr1010` | `zte_zxslc-sr1010` | ZTE ZXSLC SR1010 | sysupgrade + itb |
| | `dev_zte_zxslc-sr1010-max` | `zte_zxslc-sr1010-max` | ZTE ZXSLC SR1010 Max | sysupgrade + itb |

定时构建编 `star_sg350h` + `zte_g7615` + `zte_f7005mv3` + `zte_g7615av5`，四台并行、一次出齐；面板前四台就是这四台。

> **子目标（subtarget）**：上游 `master` 把 zte 目标拆成了 `zx279133` 与 `zx279132` 两个子目标——SG350H、F7005MV3、G7615AV5 在 `zte/zx279133`，**G7615 V1 在 `zte/zx279132`**。每个机型的 `subtarget` 登记在 `configs/devices.json`，工作流按它写入 `CONFIG_TARGET_zte_<子目标>_DEVICE_<机型>=y`，产物路径、在线软件源 `targets/zte/<子目标>/packages` 与发布目录也都跟着机型自己的子目标走（未登记的机型回退 `zx279133`）。

> **G7615 V1 已恢复 PCIe/Wi-Fi 与 `sysupgrade.bin`**：上游（原 `next` 分支）在 2026-12-14/15 合入 `a89eb08`、`356d446`、`ce48c36` 等提交，重新启用设备树中的 `pcie0/pcie1/msi0/msi1/woe`（仅 `pcie2/msi2` 仍为 `disabled`），修复 ZX279132 冷启动 PCIe AXI 挂死、WAN DHCP/端口同步与 PVT hwmon，并默认装配原生 MT7916 Wi-Fi（`kmod-mt7915e`、`kmod-mt7916-firmware`、`wpad-openssl`、`zte-wlan-caldata`）与 `zte-meshd`/`luci-app-zmesh`。本仓库已将 G7615 V1 列为已实机验证机型，刷机前仍请确认能自行救砖。
>
> **带 Wi-Fi 的 PON 机型状态**：G7615 与 G7615AV5 已完成实机验证；F7615MV30 已实机验证刷机/Wi-Fi/USB，O5 待带纤实测；G7715V5 已实机验证持久化 NAND/PON/USB，Wi-Fi 7 QCN9224 仍待修复；其余带 Wi-Fi 机型（SK-D849N CU、F7615UV3b、F7615MV3、G7615V2）上游仍标测试/实机验证中。
>
> **G7715V5 持久化 NAND 提示**：现已产出 `sysupgrade.bin` + `initramfs.itb`，但采用 16 MiB kernel + 217 MiB 全 UBI 布局，会覆盖原厂 `kernel2/rootfs2` 等分区，已无原厂双系统后路，刷前务必备份原厂固件。

### 接入一个新机型

上游加了新机型时，在 `build-firmware.yml` 里改三处，缺一处就会“勾了不生效”：

1. `workflow_dispatch.inputs` 下加一个布尔项，例如 `dev_zte_xxx`
2. `prepare` 步骤的 `env:` 里加 `D18: ${{ inputs.dev_zte_xxx }}`（当前 D1~D17 已被占用）
3. `prepare` 的 `run:` 里加 `[ "$D18" = "true" ] && list="$list zte_xxx"`

`list` 里写的是 **Target Profile 名**，必须与 `target/linux/zte/image/**/*.mk` 中 `define Device/<名字>` 完全一致。写错不会静默出错，「写入基础配置」那步会用 `grep` 校验并在 2 分钟内报 `机型未生效`。

### 关于输入页的排版

GitHub 的 Run workflow 面板是按 input 顺序竖排的一列，无法分组或折叠。所以这里的做法是：

- 按「默认勾选 → 其他光猫 → 路由器 → 开关」排序，常用的永远在最上面
- description 全部压到一行以内（`SG350H · 211M UBI` 这种），避免每个选项占三行
- 产品名放 description，Profile 名放 README，面板里保持干净

---

## 怎么触发

**手动**

Actions → 左侧 `Build Firmware` → `Run workflow`，按需勾选：

| 参数 | 默认 | 说明 |
|---|:---:|---|
| `dev_*` | 前四台 | 要编哪些机型，可多选，并行上限 4 |
| `release` | ✅ | 编完创建 Release 并更新在线软件源；定时触发总是创建 |
| `check_only` | ⬜ | 只验证配置不编译，约 2~5 分钟，用来验证包名 |
| `publish_run_id` | 留空 | 仅重新发布在线软件源：填历史 run 的 ID，复用该次 `ZWRT-PKGS-*` 产物重建 Pages，跳过编译 |
| `upstream_ref` | 留空 | 上游的 ref，可填分支 / 标签 / commit；留空时用 `vars.UPSTREAM_REF` 或上游默认分支 `master` |

只想验证配置时勾 `check_only` 即可，编译、上传 artifact 和 Release 都会自动跳过（不需要再手动关 `release`）。

一个机型都不勾会直接 `::error::` 退出，不会偷偷回落到默认四台（回落只对定时触发生效）。

**定时**

默认每天一次，北京时间 **01:07**：

```yaml
  schedule:
    - cron: '7 1 * * *'
      timezone: "Asia/Shanghai"
```

改间隔只动这个 block：

```yaml
    - cron: '7 1 * * *'         # 每天 01:07（当前）
    - cron: '7 1 */3 * *'       # 每 3 天 01:07
    - cron: '7 1 * * 1'         # 每周一 01:07
```

三个要点：

- `timezone` 填 IANA 时区名（`Asia/Shanghai`），cron 按该时区解释，**不用再自己换算 UTC**。如果哪天发现任务晚了 8 小时，先检查 `timezone`，别急着手动减 8。
- 分钟故意写 `7` 而不是 `0`：整点是 `schedule` 最拥堵的时刻，容易被延迟几分钟甚至直接丢弃。
- 如担心某次 schedule 被高负载丢弃，可再加一条不同时间的 cron 做容错。
- `schedule` 只认默认分支上的 workflow 文件。

---

## 固定上游版本

不填 `upstream_ref` 时，定时触发会优先读取仓库变量 `UPSTREAM_REF`（Settings → Secrets and variables → Actions → Variables），变量未设置则跟随上游默认分支 `master`，上游推什么就编什么。手动触发可在 `upstream_ref` 输入框直接覆盖。想复现某次成功的构建，或者上游推了半成品想回退：

```yaml
upstream_ref: '9c7a7060'          # 某个 commit（示例）
upstream_ref: 'master'            # 跟随上游默认分支最新
```

这比 fork + Sync 更直接：不需要合并，不需要解决冲突，只改一个输入或仓库变量。每次 Release 的发布说明都会记录本次实际构建的上游短 commit 与 ref。

---

## 产物

**命名**

```
immortalwrt-<版本号>-<时间戳>-zte-zx279133-star_sg350h-squashfs-sysupgrade.bin
immortalwrt-<版本号>-<时间戳>-zte-zx279133-star_sg350h-initramfs.itb
immortalwrt-<版本号>-<时间戳>-zte-zx279132-zte_g7615-squashfs-sysupgrade.bin
```

中间的目标/子目标段随机型走（G7615 V1 为 `zte-zx279132`，其余默认四台为 `zte-zx279133`）。

`时间戳` 为北京时间 `yymmdd-HHMM`（如 `261205-2130`），同一次构建的版本号会同时写进文件名和 `/etc/openwrt_release`，刷完后在 LuCI 概览页可以对照。

**两种镜像**

| 文件 | 用途 |
|---|---|
| `*-squashfs-sysupgrade.bin` | 系统内升级（LuCI「备份/刷写固件」或 `sysupgrade`） |
| `*-initramfs.itb` | U-Boot / 原厂工具首次刷入、救砖 |

**例外：ZTE F7615MV3 目前为 Stage-1，只出 `initramfs.itb`**（内存引导，不生成 `sysupgrade.bin`）。其余机型（含 G7615、G7715V5）均为两种齐全。

`initramfs-factory.bin` 已由上游移除（kernel1 槽只有 31.5 MiB，装不下带大插件的 initramfs）。需要救砖场景请自备一份历史 factory 镜像长期保存。

**保留策略**

- Actions artifact：30 天
- Release：每个机型自动保留最近 3 次
- Actions 缓存：所有机型共享一份 `dl + ccache` 缓存，只保留最近 1 份；旧版按机型拆分的 `dl-*` / `ccache-*` 缓存会被自动清理
- 自建源中间产物 `ZWRT-PKGS-<机型>-*` artifact：保留 3 天、每机型最多 1 份；发布后的 GitHub Pages 站点每次整站原子替换，不进仓库 git 历史

---

## 自建 APK 软件源

固件同时启用官方在线源与本仓库自建源，两者并存：

- 官方源：`/etc/apk/repositories.d/distfeeds.list`（`base` + `packages` / `luci` / `routing` / `telephony`，只有用户态包/插件，不含 kmods）
- 自建源：`/etc/apk/repositories.d/zwrt-builder.list`，**按机型独立**，只指向本机型的源目录（**含 kmod 内核模块**）：
  `repos/<机型>/packages/aarch64_cortex-a53/{base,luci,packages,routing}/packages.adb` 与 `repos/<机型>/targets/zte/<子目标>/packages/packages.adb`（未构建的 feed 不会写入固件列表；`<子目标>` 取该机型 `configs/devices.json` 里的 `subtarget`，G7615 V1 为 `zx279132`，其余默认四台为 `zx279133`）

沿用上游 OpenWrt「按目录放 `.apk` + 同目录 `packages.adb`」的 feed 结构。编译阶段每个机型把本次产出的 `.apk`（含 `kmod-*`）按 `bin/` 原目录结构打包上传 `ZWRT-PKGS-<机型>-<run>`；`deploy-pages` 下载各机型软件包集合后**不再跨机型合并**，而是按机型分别复制到 `repos/<机型>/`，再用固定私钥 `APK_SIGNING_KEY` 为该机型的每个 feed 目录重新生成签名索引 `packages.adb`。各机型专属包（`base-files`、板级脚本、kmod、Wi-Fi 固件等）互不覆盖，设备也只会看到本机型的包。固件内置对应的 `/etc/apk/keys/public-key.pem`，可校验这里的包；固件内 `zwrt-builder.list` 按 `--device` 与 `tmp/.packageinfo` 检测实际启用的 feed 自动生成，避免引用不存在的目录。

插件清单支持 `包名=m`（OpenWrt 的 `CONFIG_PACKAGE_xxx=m`）：这类包仍会完整编译并打进本次 `ZWRT-PKGS-*`，因此会出现在各机型的在线软件源里，但**不会安装进固件镜像**；对应的中文翻译包（`luci-i18n-*-zh-cn`）同样可按 `=m` 放入软件源。当前 `mwan3`、`easytier`、`ttyd`、`vlmcsd`、`natmap` 五组插件（核心 + LuCI 界面 + 中文翻译）均采用这种方式，刷机后按需安装即可，例如 `apk update && apk add luci-app-mwan3`。工作流会校验 `=m` 包确实处于 `=m`（被其它固件包强制 `select` 成 `=y` 时会告警），并在 Release 说明里与「编入固件的插件」分开列出。

Pages 门户（`https://<owner>.github.io/<repo>/`）采用与 nattsu39/ZWRT-builder 相同的界面结构：

- **版本状态卡片**：当前编译上游 Commit、远程 `fxfall/ZWRT@master` 最新 Commit 对比、当前工作流 Commit
- **最新固件下载**：只展示 `configs/devices.json` 中登记的机型（当前为 `star_sg350h`、`zte_f7005mv3`、`zte_g7615`、`zte_g7615av5` 四款）；其他机型已从门户数据中删除，如需展示需在 `configs/devices.json` 补充条目并在 Actions 勾选编译。四款机型均标记为已实机验证，页面仅保留机型名称 / profile 搜索（已取消状态与类型筛选按钮），并列出最近 12 次 Release 历史
- **在线 APK 软件源**：按机型分标签切换，每个机型展示独立 feed 目录表、可搜索/折叠的包目录树（默认隐藏 `base` 基础系统包，可勾选「显示基础系统包」查看，搜索时会提示已隐藏的基础包匹配数）、单包直链、`packages.adb` 与 `zwrt-builder.list` 下载
- 同时输出 `releases.json`、`packages-tree.json`（按机型分节）、`merge-report.json`，并为每个机型的每个 feed 目录生成静态 `index.html` 防止直接访问 404

**启用前提**：

1. Settings → Pages → Build and deployment → Source 选 **GitHub Actions**（不要选分支，也不要走 Jekyll）；仓库需公开，设备才能免认证访问
2. Settings → Secrets and variables → Actions → New repository secret 添加 `APK_SIGNING_KEY`，内容为 EC（prime256v1）PEM 私钥（可用 `openssl ecparam -name prime256v1 -genkey -noout -out apk-signing-key.pem` 生成，私钥不要提交）

未配置密钥时编译和固件发布照常进行，但会告警、固件内自建源留空注释并跳过 Pages 部署；官方源不受影响。

**补发/重发**：手动触发时填 `publish_run_id`（历史 run 的 ID），可跳过编译，直接复用该次 `ZWRT-PKGS-*` 产物重新部署 Pages（需为改造后新格式的 run）。

设备上使用：

```sh
apk update
apk add luci-app-zmesh          # 或换成自建源里的任意包名

# 五组默认仅在线软件源提供的插件（核心 + LuCI + 中文翻译，按需选装）
apk add mwan3 luci-app-mwan3 luci-i18n-mwan3-zh-cn
apk add easytier luci-app-easytier luci-i18n-easytier-zh-cn
apk add ttyd luci-app-ttyd luci-i18n-ttyd-zh-cn
apk add vlmcsd luci-app-vlmcsd luci-i18n-vlmcsd-zh-cn
apk add natmap luci-app-natmap luci-i18n-natmap-zh-cn
```

也可在 LuCI「系统 → 软件包管理器」里刷新列表后安装。更换 `APK_SIGNING_KEY` 后，旧固件里的公钥仍对应旧密钥，需要重刷一次新固件才能信任新源。

---

## 刷机

1. 核对机型，确认文件名里的 `DEVICE` 与你的设备一致
2. 备份原厂固件和当前配置（`sysupgrade -b`）
3. `squashfs-sysupgrade.bin` 用于系统内升级；`initramfs.itb` 用于 U-Boot 救砖
4. 刷入后首次登录**立刻修改密码**

默认管理地址 `192.168.1.1`，用户 `root`，密码按上游默认（空）。刷机有风险，务必保留原厂固件备份。

**G7615 V1 补充**：上游已恢复 PCIe/Wi-Fi 与 `sysupgrade.bin`，本仓库已将其列为已实机验证机型。刷前做好救砖准备，刷入后首次登录立即修改密码并保留一份 `sysupgrade -b` 的配置备份。

---

## 目前编入的内容

插件清单以 `plugins.conf` 为准，当前实际启用的内容包括：

- **ZTE 光猫（机型默认）**：`luci-app-zte-pon`、`luci-app-zte-sqm`、`npu-qos`、`sqm-npu-policy`（NPU 硬件整形，Smart SQM v4，含 USB WAN 自动选择与热插拔）、`zte-pon-tools`、`zte-core`
- **ZTE 专用功能**：`luci-app-zte-iptv` + `zte-iptv-omcproxy` + `zte-iptv-msd`（IPTV）、`luci-app-zmesh` + `zmeshd` + `zmeshd-ir` + `zmesh-ctl`（EasyMesh 管理）、`luci-app-zte-oc`（NPU / CCI / NPPT 频率控制）、`luci-app-zte-audit` + `zte-audit`（NPU 行为审计）
- **代理 / 网关**：`luci-app-prism`（轻量透明代理与 NPU TUN 控制器）、`luci-app-lumen`（纯 C 轻量网关）
- **仅在线软件源（不预装进固件）**：
  - **多线负载**：`mwan3` + `luci-app-mwan3` + `luci-i18n-mwan3-zh-cn`（dl12345 的 nftables 3.6.12 移植版，源码来自 `packages.extra.conf`，`plugins.conf` 中标记为 `=m`，刷机后 `apk add luci-app-mwan3` 安装）
  - **内网穿透 / 远程访问**：`easytier` + `luci-app-easytier` + `luci-i18n-easytier-zh-cn`（EasyTier 组网，核心为官方 2.7.0 预编译二进制，依赖 `kmod-tun` 与 `luci-compat`，源码来自 `packages.extra.conf`，标记为 `=m`）
  - **远程终端**：`ttyd` + `luci-app-ttyd` + `luci-i18n-ttyd-zh-cn`（Web 终端，来自上游 `packages` / `luci` feed，标记为 `=m`）
  - **KMS 激活**：`vlmcsd` + `luci-app-vlmcsd` + `luci-i18n-vlmcsd-zh-cn`（KMS 模拟服务器，源码来自 `gaoderby/luci-app-kms`，经 `packages.extra.conf` 引入，标记为 `=m`）
  - **NAT 穿透**：`natmap` + `luci-app-natmap` + `luci-i18n-natmap-zh-cn`（NAT 全锥型端口映射，来自上游 `packages` / `luci` feed，标记为 `=m`，刷机后 `apk add luci-app-natmap` 安装）
- **固件在线更新**：`luci-app-zwrt-update`（默认从 `NARIO520/ZWRT-Build` 的 GitHub Releases 检测匹配当前机型的 sysupgrade 固件，校验 SHA-256 和镜像后在线刷入，默认保留配置；默认更新源由 `files/etc/config/zwrt_update` 指定，可在 LuCI「更新源设置」修改）
- **主题**：仅保留 Design（`luci-theme-design`）、Vantage（`luci-theme-vantage` + `luci-app-vantage`）、Maofan（`luci-theme-maofan` + `luci-app-maofan` + `maofan-data` + `maofan-stun`）、Carbon（`luci-theme-carbon`，毛玻璃风格）、Lusion（`luci-theme-lusion`，毛玻璃风格，默认主题）；其他主题已显式禁用
- **默认主题**：`files/etc/config/luci` 将 `/luci-static/lusion` 设为默认主题；`files/etc/uci-defaults/` 中覆盖的 Lusion、Design、Vantage、Carbon 与 `99-zx279133-theme` 脚本只负责注册主题和迁移失效的 Bootstrap 默认值，不会在首次启动或升级时覆盖当前有效主题
- **排除 Bootstrap 主题**：上游 `luci`、`luci-light`、`default-settings` 及其中文包会通过依赖强制选入 `luci-theme-bootstrap`。`plugins.conf` 因此关闭这些元包，并显式保留 `luci-app-package-manager`、`rpcd-mod-rrdns`；原 `default-settings` 的时区、NTP、DNS 与中文软件源初始化脚本已原样放入 `files/etc/uci-defaults/99-default-settings*`
- **中文界面**：`CONFIG_LUCI_LANG_zh_Hans=y`，已启用包的中文翻译自动编入；`files/etc/config/luci` 中 `lang` 为 `auto`，按浏览器语言自动选择

完整清单在每次 Release 的 `packages-<机型>.txt` 附件里，可逐项核对。`plugins.conf` 中仍保留 ZeroTier、Lucky、FlowProxy、LXC、Docker、fwupdate、dae 等注释项，需要时取消注释并在 `packages.extra.conf` / `feeds.extra.conf` 补齐来源即可。

---

## 常见问题

**`::error::插件 'xxx' 在配置里不存在`**

三种可能：包名拼错；所在 feed 没装（检查 `feeds.conf.default`）；包在上游不存在（`upstream_ref` 太旧）。先跑 `check_only` 定位。

**`::error::插件 'xxx' 存在但被关闭了`**

依赖不满足，或与其它包冲突。多为第三方包对内核版本敏感（本仓库是 Linux 7.3）。

**构建一小时才失败在 `target/linux/install`**

多为镜像超出分区槽位。检查是否又把体积大的插件塞进了 initramfs 路径。

**Release 创建 403**

新仓库默认只读。Settings → Actions → General → Workflow permissions 改成 `Read and write permissions`。

**上游改了 feed，缓存里是旧包**

`dl + ccache` 现在是所有机型共享的一份缓存；遇到旧包时到 Actions → Caches 删除最新的 `zwrt-shared-*` 缓存即可，下一次构建会自动重建。

**想用旧 fork 的产物**

旧 fork 的 Release 不会自动迁移，链接会失效。需要历史版本请提前下载留档。

---

## 致谢

- 源码与补丁：[fxfall/ZWRT](https://github.com/fxfall/ZWRT)
- 上游基线：[ImmortalWrt](https://github.com/immortalwrt/immortalwrt) / [OpenWrt](https://github.com/openwrt/openwrt)
- 主题：[luci-theme-vantage](https://github.com/anothaDev/luci-theme-vantage)
- 主题：[luci-theme-maofan](https://github.com/huladabang/luci-theme-maofan)
- 主题：[luci-theme-carbon](https://github.com/mrjoechen/luci-theme-carbon)
- 固件在线更新：[luci-app-zwrt-update](https://github.com/cheneylaw/luci-app-zwrt-update)

各组件版权归原作者所有，遵循各自的许可证。

---

<sub>本仓库仅存放构建配置。固件按「原样」提供，不对任何设备损坏、数据丢失或法律风险负责。</sub>
