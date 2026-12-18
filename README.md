# 流量伪装 (v3.6.0)

Linux 轻量应用服务器（阿里云 / 腾讯云等前置入口机）自用命令行工具箱，安装后直接输入 **`sudo wz`** 即可使用，把装机后常做的三件事串成一个流程：

1. **清理云厂商监控**（阿里云助手 / 安骑士 / 云监控、腾讯云 TAT / 云监控 / 云镜、`cloud-init`）
2. **流量伪装 + 防限速 + 连接管控**（微信官方安装包限速补下行 + CAKE 动态阶梯限速 + 晚高峰自动收紧 + 重传自保 + 整机空闲 TCP `< 50` 无感回收 + UDP 防突发 + 单 IP 并发保护）
3. **安装 Realm 转发脚本**（拉取安装 `xwPF`，装完直接输 `pf` 管规则）

> 不碰 SSH、不装 Web 面板、不监听 80/443 等 HTTP/HTTPS 端口，也不创建 `ifb0` 虚拟网卡。

---

## 一键安装

安装完成后会自动清屏进入三步向导，每一步按 `Y` 立刻执行该项并清屏进入下一项，按 `n` 直接清屏跳过（步骤 2 默认采用前置机参数，也可输 `n` 逐项自定义）。

**直连 GitHub：**

```sh
curl -fL --retry 3 --connect-timeout 10 https://raw.githubusercontent.com/KJ20051223/QZWZ/main/install.sh -o install-vps-toolkit.sh && sudo sh install-vps-toolkit.sh
```

**国内机器（`gh-proxy` 加速）：**

```sh
curl -fL --retry 3 --connect-timeout 10 https://gh-proxy.org/https://raw.githubusercontent.com/KJ20051223/QZWZ/main/install.sh -o install-vps-toolkit.sh && sudo sh install-vps-toolkit.sh
```

**只装工具不跑向导 / 离线安装：**

```sh
sudo sh ./install.sh --no-wizard
sudo sh ./install.sh --offline --no-wizard
```

---

## 日常使用

安装后直接运行 **`sudo wz`**（或 `sudo vps-toolkit`）打开精简菜单，按 `0` 返回或退出：

```text
1. ★ 一键初始化全流程（清监控 → 流量伪装+防限速 → 装 Realm 转发脚本）
2. 流量伪装与防限速（微信补流 / CAKE / 晚高峰 / UDP / 进度）
3. Realm / MPTCP 端口转发（Realm 规则 / MPTCP 多路聚合）
4. 云厂商监控清理（检测 / 一键卸载 Agent）
5. 系统体检与网络诊断（网卡 / 路由 / SSH / 云平台）
6. 工具维护（备份恢复 / 日志 / 更新 / 卸载）
```

---

## 默认前置机参数（可在向导里自定义）

| 模块 | 默认配置 |
| :--- | :--- |
| **微信安装包补流** | 6 个腾讯官方安装包直链（大陆 CDN，流式丢弃不占硬盘）；比例 `1:2.5`、限速 `12.5 Mbps`、日兜底 `90 GB`、2 并发、北京时间 24h 作息曲线、速率抖动 + 拥塞退避 |
| **CAKE 动态限速** | 非高峰四档 `150 / 85 / 50 / 32 Mbps`；晚高峰（`19:30–23:30`）自动收紧为 `110 / 65 / 40 / 25 Mbps`；含 `5m/10m` 持续出站信用桶保命档（`step3`），热切不断流 |
| **重传率异常自保** | 30 秒滑动 TCP 重传率连续 15 秒 ≥ `8%` 时自动提前降一档，回落 ≤ `3%` 后恢复 |
| **无感连接数管控** | 每 `15s` 巡检整机 TCP，超 `46` 条时自动回收空闲 `≥ 30s` 的非活跃 TCP 至 `36` 条（绝不碰 SSH、回环与活跃视频/下载流）；配合 `tcp_fin_timeout=10` / `keepalive=120` 加速释放 |
| **nftables 防护** | 独立表 `inet qos_shield`（不干扰已有计费表）：非 DNS/NTP UDP 限 `45 Mbps`；单源 IP 并发 TCP 硬上限 `200`、新建 SYN `120/s` |
| **内核与 Realm** | BBR + 16MB 缓冲 + `initcwnd 32` + 收紧 TCP pacing 微突发 + ECN + `nf_conntrack 262144`；`realm` 热提权至 `NOFILE=1048576` / `Nice=-10` |

---

## 常用命令行速查

命令行默认输出 JSON，前面加 `--human` 看中文排版：

```sh
# 重跑三步初始化向导
sudo wz wizard

# 不走交互，直接按默认参数一键配置（防限速 + 微信补流）
sudo wz --human quickstart --replace-legacy

# 查看 / 应用 / 停用防限速规则（含连接管控阈值自定义）
sudo wz --human qos status
sudo wz --human qos apply
sudo wz --human qos apply --conn-soft-max 46 --conn-target 36 --conn-idle-sec 30
sudo wz --human qos disable

# 查看补流状态 / 实时进度 / 手动 10MB 微信源实测
sudo wz --human traffic status
sudo wz traffic watch
sudo wz --human traffic test --mb 10 --ignore-ratio

# 一键切回微信官方 6 源 / 校准重启前历史累计流量
sudo wz --human traffic authorize --preset wechat --replace
sudo wz --human traffic ratio-seed --upload-gb 50 --download-gb 120

# 安装 Realm 转发脚本（xwPF） / 规则管理
sudo wz --human pf repair
sudo wz --human pf rule list

# MPTCP 内核 L4 转发（前置模式：全量配置 / 单条增删 / 冲突与连通性自检 / 三端指引）
sudo wz --human mptcp apply --target 203.0.113.10 --map 20001:30001 --check
sudo wz --human mptcp add --map 20002:30002
sudo wz --human mptcp remove --port 20002
sudo wz --human mptcp check
sudo wz --human mptcp status
sudo wz --human mptcp guide

# MPTCP 落地端模式（一键广播所有前置公网 IP + 防单子流死锁 sysctl 调优）
sudo wz --human mptcp backend apply --relay 198.51.100.11 --relay 198.51.100.12
sudo wz --human mptcp backend status
sudo wz --human mptcp backend disable

# 检测并预览卸载云厂商监控
sudo wz --human agent audit
sudo wz --human agent remove-all --dry-run

# 备份 / 更新 / 卸载
sudo wz --human backup create
sudo wz --human update
sudo wz --human uninstall --confirm uninstall
```

查看实时防限速状态文件和拦截计数也可以直接看：

```sh
cat /run/qos-guard/status.json
nft list table inet qos_shield
```

---

## 软路由配套（OpenWrt / OpenClash）

若配合 OpenWrt + OpenClash 使用，可在软路由端额外安装按前置 IP 汇总的源头防抖限连脚本（详见 [`docs/ROUTER_CONN_CAP.md`](docs/ROUTER_CONN_CAP.md)）：

```sh
curl -fsSL https://gh-proxy.org/https://raw.githubusercontent.com/KJ20051223/QZWZ/main/router/install-router-conn-cap.sh -o /tmp/install-router-conn-cap.sh && sh /tmp/install-router-conn-cap.sh --gh-proxy
```

## 注意事项

- **卸载云助手前请用独立 SSH 登录**：卸掉阿里云助手或腾讯云 TAT 后，云控制台网页免密登录会失效；安骑士 / 云镜需先在云控制台关闭自保护。
- **流量计量差异**：比例模式读网卡 `/proc/net/dev` 累计字节，按十进制（`1 GB = 10^9 B`）算，和云商账单会有轻微误差，预算建议留一点余量。
- **环境要求**：Linux (`x86_64` / `ARM64`)、Python 3.8+、`systemd` 或 `OpenRC`。

## 致谢

首先感谢 [zywe03/realm-xwPF](https://github.com/zywe03/realm-xwPF) 的 xwPF 脚本，本项目在调用 xwPF 时做了国内加速源适配，方便国内服务器直接一键安装部署。

---

更多细节见 [`docs/`](docs/ARCHITECTURE.md) · 协议：[MIT License](LICENSE) & [`REALM-XWPF-LICENSE`](REALM-XWPF-LICENSE)。
