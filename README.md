# VPS Toolkit

专为 Linux VPS（尤其是阿里云、腾讯云等轻量应用服务器）打造的命令行运维工具箱，当前版本 **v3.5.0**。

它把日常最折腾的几件事整合进了一个工具里：
- **一键配置（`quickstart`）**：一条命令完成「全套防限速套件 + 微信官方安装包限速补流（1:2.5 比例、12.5 Mbps 限速、北京时间昼夜曲线）」配置并自动备份。
- **轻量服务器防限速套件（`qos`）**：内置出站 CAKE 动态阶梯调速（150/100/80 Mbps，北京时间晚高峰 19:30–23:30 自动收紧 120/85/65 Mbps）、TCP 重传率异常监测自保、`nftables` 独立表 UDP 45M 防突发 + 单源 IP 200 并发保护、BBR/pacing/ECN/conntrack 内核抗微突发调优与 `realm` 热调优（**无 `ifb0`、无任何 Web/TLS 监听端口**）。
- **下行流量管理（微信官方安装包源）**：内置 6 个腾讯微信官方安装包 CDN 直链（支持 `HTTP 206` 分片与大陆 IP 预检），支持「按上下行比例自动补下行」和「按日/月预算定时消耗流量」，全程保留令牌桶限速、速率抖动、拥塞长退避与流式丢弃（**不占硬盘空间**）。
- **Realm 端口转发**：一键安装/修复官方静态版 Realm（v2.9.6），可视化增删改查 TCP/UDP 转发规则、管理服务与导入导出备份。
- **云厂商 Agent 清理**：识别阿里云、腾讯云自带的监控/助手/安全插件及 `cloud-init`，支持安全审计与一键批量官方卸载。
- **双模式操作**：输入 `sudo vps-toolkit` 即可使用**全中文数字菜单**；直接执行子命令则默认输出 JSON（加 `--human` 输出中文报告），方便脚本调用。

> **安全克制，升级无感**
> - 不修改系统 SSH、防火墙、安全组、系统 Python 或 `libc`，也不新增任何 Web 面板或监听管理端口。
> - 升级时完整保留已有配置、当日流量统计、原任务启停状态及正在运行的 Realm 服务；新安装的自动下载任务默认关闭。

---

## 快速安装与一键初始化全流程

### 1. 一键安装并自动进入三步初始化向导（推荐）

执行下面这一条命令即可完成安装，并**自动依次引导完成全部 3 步初始化**：
1. **监控检测与清理**：自动审计阿里云/腾讯云监控与 Agent，支持一键卸载或跳过；
2. **流量伪装 + 防限速**：默认内置前置机实测推荐参数（微信官方安装包 6 源、比例 `1:2.5`、限速 `12.5 Mbps`、日兜底 `90 GB`、CAKE 非高峰 `150/100/80` + 北京时间晚高峰 `120/85/65` + 重传自保 `8%` + UDP `45M` + 单 IP `200` 并发 + BBR/ECN），支持**直接回车用默认参数**或**自己逐项自定义**；
3. **安装 Realm 转发脚本（xwPF）**：自动通过加速源拉取安装 xwPF，装完即可直接输入 `pf` 管理端口转发。

**国际 / 直连 GitHub 一键安装并进入三步向导：**

```sh
curl -fL --retry 3 --connect-timeout 10 https://raw.githubusercontent.com/KJ20051223/vps-toolkit/main/install.sh -o install-vps-toolkit.sh && sudo sh install-vps-toolkit.sh
```

**国内服务器（直连 GitHub 慢时使用 `gh-proxy` 加速）：**

```sh
curl -fL --retry 3 --connect-timeout 10 https://gh-proxy.org/https://raw.githubusercontent.com/KJ20051223/vps-toolkit/main/install.sh -o install-vps-toolkit.sh && sudo sh install-vps-toolkit.sh
```

### 2. 国内服务器单文件安装（连不上 GitHub 时）

在本地电脑下载本仓库中的 [`install.sh`](install.sh)（单文件已内嵌全部工具代码并带 SHA256 自校验），**只需把这一个文件上传到服务器**即可安装：

```sh
# 标准安装（完成后进入配置向导）
sudo sh ./install.sh

# 跳过交互向导，直接完成安装
sudo sh ./install.sh --no-wizard

# 完全离线安装（服务器已有 Python 3.8+、CA 证书、tzdata、bash、util-linux 等基础包时）
sudo sh ./install.sh --offline --no-wizard
```

### 3. 启动工具

```sh
sudo vps-toolkit                 # 打开中文数字交互菜单（推荐日常使用）
sudo vps-toolkit wizard          # 运行首次配置向导（体检 → Agent 审计 → 模块按需配置）
sudo vps-toolkit --human health  # 终端直接查看中文系统与网络体检报告
```

---

## 中文交互菜单一览（极简 6 项）

日常使用直接运行 `sudo vps-toolkit` 即可进入精简菜单（结果页常驻停留，按 `0` 返回上一级或退出）：

| 主菜单编号 | 功能分组 | 包含操作 |
| :--- | :--- | :--- |
| **`1`** | **★ 一键初始化全流程** | 清监控 → 流量伪装+防限速（默认前置机参数/自定义） → 安装 Realm 转发脚本 |
| **`2`** | **流量伪装与防限速** | 实时进度 · 防限速状态/重传率 · 微信源/启停 · 改参数 · 自定义档位 · 手动实测 · 校准历史流量 |
| **`3`** | **Realm 端口转发** | 安装 Realm 转发脚本（xwPF） · 规则增删改查 · Realm 状态/重启/日志 |
| **`4`** | **云厂商监控清理** | 检测云监控/Agent · 一键批量卸载 · 仅卸监控 · 单项卸载 · 卸载报告 |
| **`5`** | **系统体检与网络诊断** | 完整系统与 SSH/网卡/端口体检 · 云平台识别 · 基础硬件信息 |
| **`6`** | **工具维护** | 备份 · 恢复 · 日志 · 更新 · 卸载 |

### 一键配置与防限速常用命令

```sh
# 预览 / 一键部署全套防限速 + 微信官方安装包限速补流（默认 1:2.5 比例、12.5 Mbps 限速）
sudo vps-toolkit --human quickstart --dry-run
sudo vps-toolkit --human quickstart --replace-legacy

# 单独管理防限速套件（CAKE 150/100/80 + 晚高峰 120/85/65 + UDP 45M + 单IP 200并发 + 重传自保）
sudo vps-toolkit --human qos status
sudo vps-toolkit --human qos apply
sudo vps-toolkit --human qos disable

# 一键将下载源替换为 6 个腾讯微信官方安装包直链（限速规则保持生效）
sudo vps-toolkit --human traffic authorize --preset wechat --replace
```

> 习惯写脚本或命令行操作时，直接执行对应子命令默认输出标准 JSON；想在终端直接看中文排版，在子命令前加 `--human` 即可（如 `sudo vps-toolkit --human traffic status`）。

---

## 功能详解一：下行流量调度与自动补流（`traffic`）

工具不会擅自连接未知第三方测速点，首次使用需先添加一个允许拉取的大文件直链（例如[清华大学开源软件镜像站 Ubuntu ISO](https://mirrors.tuna.tsinghua.edu.cn/ubuntu-releases/24.04/) 等正规大文件地址；海外机器请先执行 `sudo vps-toolkit traffic configure --region overseas` 切换地区）。

### 1. 添加下载源、手动测速与实时进度

```sh
# 1) 添加允许拉取的测试文件直链（可添加多个，异常时自动切换备用源）
sudo vps-toolkit traffic authorize 'https://你的已授权大文件地址/ubuntu-24.04-live-server-amd64.iso'

# 2) 手动试跑 20 MB 下行测试（流式读取后立即清理，与自动任务共用预算上限）
sudo vps-toolkit traffic test --mb 20

# 3) 打开每秒刷新的终端实时进度面板（按 0 回车退出；也可用 traffic progress 查看单次快照）
sudo vps-toolkit traffic watch
```

> 手动测试同样支持单次限速与校验，例如 `traffic download --mb 50 --mbps 3 --max-runtime 120` 或附加 `--sha256 <摘要>`；在比例模式下若比例已达标但仍想强行测速，可加 `--ignore-ratio`。

### 2. 模式 A：按「上下行比例」自动补下行（推荐转发场景）

适合需要维持整机上下行流量比例（如 `1:2` 或 `1:3`）的服务器。工具会读取出口网卡的累计总上传（TX）与总下载（RX）：
- 例如设为 `1:2` 时：若当前整机累计上传 `5 GB`、累计下载 `6 GB`（目标应为 `10 GB`），工具会自动补下约 `4 GB`；**一旦达标立即停止，不会为了跑满每日额度继续耗流**。
- 跨日、跨月与重启均持续累加，不按天清零（日/月预算在此模式下仅作为安全兜底上限）。

可在菜单 **10 → 8 累计上下行比例设置** 中按提示开启，或直接执行命令：

```sh
# 开启比例模式：维持上行:下行 = 1:2，每分钟检测缺口并跟随补流，峰值限速 10 Mbps
sudo vps-toolkit traffic configure --strategy ratio --ratio 1:2 --ratio-schedule follow --ratio-interface auto --mbps 10

# 设定每日/每月安全兜底上限（可选）
sudo vps-toolkit traffic configure --daily-gb 30 --monthly-gb 900

# 启用后台自动调度（若旧版 traffic-scheduler 仍在运行，加 --replace-legacy 平滑接管）
sudo vps-toolkit traffic enable
```

**历史流量校准与多网卡指定：**
- 若安装前服务器曾重启导致网卡计数归零，可在菜单 **10 → 9** 或用命令补录**当前实际累计总量**（非差值，不会清零当日预算）：
  ```sh
  sudo vps-toolkit traffic ratio-seed --upload-gb 50 --download-gb 80
  ```
- 默认 `auto` 会自动锁定默认公网出口网卡（避开 `lo`、`docker0`、`veth` 重复计数）。多公网网卡机器可手动指定（更换网卡后需执行一次上面的 `ratio-seed` 校准）：
  ```sh
  sudo vps-toolkit traffic configure --ratio-interface eth0
  ```

### 3. 模式 B：按「每日/每月固定额度」定时消耗流量

如果不需要看上下行比例，只想每天在指定预算内自动分散消耗下行流量（菜单 **10 → 15 切换下载模式** 可随时切回固定额度）：

```sh
# 切换为固定额度模式：每日上限 10 GB、每月 300 GB，限速 5 Mbps，按模拟作息权重随机分散
sudo vps-toolkit traffic configure --strategy quota --daily-gb 10 --monthly-gb 300 --mbps 5 --hourly-weights estimated

# 默认全天随机触发；也可指定允许的时间窗口，或改为固定时间点执行
sudo vps-toolkit traffic configure --window 08:00-23:30 --times ''
# 例：改为每天固定三个时间点触发（传空字符串 --times '' 即可恢复随机）
sudo vps-toolkit traffic configure --times 09:20,13:45,20:10

# 启用 / 关闭自动调度
sudo vps-toolkit traffic enable
sudo vps-toolkit traffic disable
```

### 4. 轻量服务器防限速、业务带宽避让与并发控制

针对轻量应用服务器（出入向共享带宽、突发容忍度低）以及公共镜像站防刷策略，工具**默认已开启**以下四项保护（无需手动折腾，也可在菜单 **10 → 16 / 17 / 18** 中微调）：

1. **中国大陆 IP 预检与自动换源**：默认 `region=cn`，下载前先检查 DNS 解析与目标 IP 归属地；若解析到海外/港澳台 CDN 或疑似污染 IP，会自动用阿里 DoH（`dns.alidns.com`）复核，不合格则记录原因并自动切换到下一个已授权源。
2. **业务双向带宽实时避让**：配置链路总带宽与业务预留带宽后，工具会实时读取网卡 `TX + RX` 总吞吐，发现 Realm 转发或其他业务正在跑流量时自动下调自身下载限速，优先给业务让路：
   ```sh
   # 例：服务器共享总带宽 10 Mbps，至少为业务预留 4 Mbps，下载自身最高不超过 8 Mbps
   sudo vps-toolkit traffic configure --link-mbps 10 --reserve-mbps 4 --mbps 8
   ```
3. **自适应分块、速率抖动与批次间隔**：多连接按「总限速 × 约 8 秒」动态切块，每跑完一批随机休息 `5–10` 秒；每批速度在 `60%–100%` 间自然波动，且在 `≤ 10 Mbps` 低速下自动收紧为 1–2 个连接并调小接收缓冲，抑制 TCP 慢启动尖峰。
4. **疑似限速/拥塞自动长退避**：若连续 3 批实际速度跌破目标的 40% 或连续超时重试，自动休息 `15–30 分钟`（写入冷却状态，定时任务自动跳过），避免顶风硬刷。

**常用运行控制命令（下载途中改限速约 0.2 秒即刻生效，无需重启任务）：**

```sh
sudo vps-toolkit traffic configure --mbps 3                        # 运行中实时调速（所有连接共享总限速）
sudo vps-toolkit traffic configure --max-concurrency 4 --download-mode file       # 多连接分段文件模式（需源站支持 Range）
sudo vps-toolkit traffic configure --max-concurrency 4 --download-mode speedtest  # 仅下行测速模式（不执行任何上传测速）
sudo vps-toolkit traffic pause                                     # 暂停下载（当前小分块读完后停下）
sudo vps-toolkit traffic resume                                    # 恢复下载（或加 --job <任务编号> 续传指定中断任务）
sudo vps-toolkit traffic stop                                      # 停止当前下载任务（不影响运行中的 Realm）
```

---

## 功能详解二：PF / Realm 端口转发管理（`pf`）

主菜单 **6 安装/修复 PF**（或命令 `sudo vps-toolkit pf repair`）会通过 `gh-proxy` 加速源自动拉取 [`zywe03/realm-xwPF`](https://github.com/zywe03/realm-xwPF) 脚本，校验内容与语法并替换加速源后直接执行 `xwPF.sh install`；安装完成后可直接在终端输入 `pf` 唤出原版可视化面板。

同时工具箱自身也内置了兼容 `/etc/realm/config.json` 的命令行规则管理与离线静态包安装能力（Realm `v2.9.6` `musl` 版）：

```sh
# 诊断当前转发环境 / 通过加速源一键安装或修复 xwPF（安装后可直接输 pf 进入原版面板）
sudo vps-toolkit pf diagnose
sudo vps-toolkit pf repair

# 完全离线环境手动安装静态版 Realm（提前下载官方 tar.gz 上传到服务器，自动校验 SHA256）
sudo vps-toolkit pf install --archive ./realm-x86_64-unknown-linux-musl.tar.gz

# 转发规则增删改查（默认仅保存配置；加上 --apply 才会平滑重启生效，启动失败自动回滚）
sudo vps-toolkit pf rule list
sudo vps-toolkit pf rule add --listen 0.0.0.0:12345 --remote 目标地址:443 --protocol both --apply
sudo vps-toolkit pf rule edit 0 --remote 新目标地址:443 --protocol tcp --apply
sudo vps-toolkit pf rule delete 0 --apply

# 服务启停、开机自启与日志排查
sudo vps-toolkit pf service start
sudo vps-toolkit pf service enable
sudo vps-toolkit pf service logs

# 备份导出与导入转发规则
sudo vps-toolkit pf export ./realm-backup.json
sudo vps-toolkit pf import ./realm-backup.json --apply
```

---

## 功能详解三：云厂商 Agent 检查与卸载（`agent`）

自动识别主流国内云厂商预装的后台组件及初始化服务，区分进程、服务、安装包与自启动残留：
- **阿里云**：云助手（`aliyun-assist`）、云安全中心 / 安骑士（`aegis`）、云监控（`cloudmonitor`）
- **腾讯云**：自动化助手（`tat`）、云监控（`barad` / `sgagent`）、主机安全 / 云镜（`yunjing`）
- **通用组件**：`cloud-init`（若机器 DMI 信息无法自动识别云厂商，可在核实后用 `sudo vps-toolkit cloud select aliyun` 或 `tencent` 指定）

### 1. 检查状态与一键批量卸载（推荐）

最省心的方式是运行 `sudo vps-toolkit` 进入菜单 **3 检查客户机 Agent** 或 **4 Agent 卸载管理**，查看检测清单后直接选择「一键卸载全部已检测 Agent」或「仅卸载监控 Agent」；命令行等价操作如下：

```sh
# 查看中文检测报告
sudo vps-toolkit --human agent audit

# 预览批量卸载计划（只看不删，列出哪些能卸、哪些缺前置条件）
sudo vps-toolkit --human agent remove-all --dry-run

# 仅处理监控类插件（保留云助手、安全客户端与 cloud-init）
sudo vps-toolkit --human agent remove-all --scope monitoring --dry-run

# 批量卸载但保留 cloud-init（预览）
sudo vps-toolkit --human agent remove-all --keep-cloud-init --dry-run

# 查看最近一次批量卸载的逐项结果与复查报告
sudo vps-toolkit --human agent removal-report
```

> **卸载前必看安全提醒**
> 1. **请务必用独立 SSH 登录操作**：卸载阿里云助手或腾讯云 TAT 后，云控制台网页上的「免密远程连接 / 发送命令」会失效；请确保你已经用自己的 SSH 密钥或密码连上服务器，且网卡 IP/路由配置已持久化（命令行执行需显式加 `--confirm-network-independent`）。
> 2. **安全客户端需先在控制台放行**：阿里云安全中心（安骑士）与腾讯云主机安全（云镜）带有自保护，工具不会暴力强杀或强删文件；请先到对应云控制台关闭自保护 / 开启卸载授权，再配合 `--console-authorized` 调用官方卸载器。
> 3. **`cloud-init` 安全兜底**：工具卸载 `cloud-init` 时会自动保留现有网络配置文件（如 `50-cloud-init.yaml`）且不重启网络；若系统包依赖不允许干净卸载，会自动写入[官方禁用标记](https://docs.cloud-init.io/en/latest/howto/disable_cloud_init.html)阻止下次开机运行，并如实标记为「仅禁用」。

如需单独卸载某个组件，也可使用单项模式（校验 root 权限与官方脚本 SHA256）：

```sh
sudo vps-toolkit agent remove barad --official-script /可信路径/官方卸载脚本.sh --sha256 <官方摘要> --confirm barad
sudo vps-toolkit agent verify
```

---

## 备份、更新与卸载

```sh
# 打包备份工具配置、Realm 规则与流量统计（自动防路径穿越与符号链接污染）
sudo vps-toolkit backup create

# 恢复备份（先预览变更，确认无误后加 --apply --confirm restore 写入；不会自动重启服务或清零已耗流量）
sudo vps-toolkit backup restore ./backup.tar.gz
sudo vps-toolkit backup restore ./backup.tar.gz --apply --confirm restore

# 在线检查并更新工具箱
sudo vps-toolkit update --check
sudo vps-toolkit update

# 国内离线更新：上传新版 install.sh 后本地校验升级
sudo vps-toolkit update --installer ./install.sh

# 卸载 vps-toolkit 统一入口与新定时服务（默认保留原有 Realm、旧定时任务、配置文件与备份）
sudo vps-toolkit uninstall --confirm uninstall
```

---

## 使用须知与常见问题

- **流量单位与云账单差异**：本工具统一按十进制计量（`1 GB = 10^9 字节`，`1 Mbps = 10^6 比特/秒`）。比例模式读取 Linux 内核 [`/proc/net/dev`](https://docs.kernel.org/networking/statistics.html) 网卡总收发字节，可能包含协议开销或同网卡内网流量，与云厂商后台计费账单会有细微差异，建议给预算留出适当余量。
- **应用层限速边界**：限速器在应用层精确控制所有并发连接合计接收的有效负载（无启动突发），但 TCP/TLS 握手、重传、内核缓冲区在途数据及其他进程流量不在控制范围内，网卡瞬时监控偶有微小波动属正常现象。
- **Agent 卸载边界**：本工具仅审计和调用官方流程清理虚拟机**操作系统内部**的客户端插件，不涉及云平台宿主机、虚拟网络或控制台层面的基础监控。如需恢复已卸载插件，可按审计报告中的官方文档在云控制台一键重装。

---

## 运行环境与延伸文档

- **系统要求**：Linux（`x86_64` 或 `ARM64`）、Python `3.8+`（含标准库 `ssl` / `fcntl`），服务托管支持 `systemd` 或 `OpenRC`。
- **发行版支持**：安装脚本适配 `apt`（Ubuntu / Debian）、`dnf/yum`（Rocky / Alma / CentOS Stream / Fedora / Alibaba Cloud Linux / TencentOS）、`apk`（Alpine），并提供 `zypper` / `pacman` 分支（详见 [GitHub Actions](https://github.com/KJ20051223/vps-toolkit/actions) 19 项自动回归流水线）。
- **相关文档**：[架构与模块说明](docs/ARCHITECTURE.md) · [兼容性与验收矩阵](docs/COMPATIBILITY.md) · [测试记录与摘要](docs/TESTING.md) · [备份与恢复指南](docs/RECOVERY.md) · [Agent 官方卸载审计依据](docs/AUDIT.md)

**开源许可**：[MIT License](LICENSE)（沿用原 `traffic-scheduler` 计量与调度内核；对 `realm-xwPF` 的兼容实现与许可证说明详见 [`REALM-XWPF-LICENSE`](REALM-XWPF-LICENSE) 与 [审计记录](docs/AUDIT.md)）。
