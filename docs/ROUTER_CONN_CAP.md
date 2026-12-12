# 软路由端单前置 `< 50` 无感连接数管控（OpenWrt / OpenClash）

除 VPS 前置端在 `sudo wz` 一键初始化中内置的 `conn_guard`（整机空闲 TCP 自动回收 + 快速内核连接回收）外，如果你使用 **OpenWrt + OpenClash（Mihomo）** 作为客户端出口，还可以额外在软路由端安装本配套守护脚本，按**前置服务器 IP**维度在发包源头控流。

## 为什么需要按中转 `×2` 校准？

- 中转机（Realm）每转发 1 条代理 TCP 连接，会在 VPS 上同时产生 **入站 + 出站 = 2 条 TCP**，加上系统底噪（约 14~18 条 TCP）。
- 因此要让 VPS 探针侧总 TCP 稳在 **50 以下**，软路由侧单前置活跃连接建议控制在 **14~18 条**。
- 切忌将空闲判定设得过短（如 10s），否则会误杀带心跳的长连接导致客户端反复重连，堆积大量 60s 才释放的 `TIME_WAIT`。

## 一键安装（在 OpenWrt 软路由执行）

**直连 GitHub：**

```sh
curl -fsSL https://raw.githubusercontent.com/KJ20051223/QZWZ/main/router/install-router-conn-cap.sh -o /tmp/install-router-conn-cap.sh && sh /tmp/install-router-conn-cap.sh
```

**国内加速（`gh-proxy`）：**

```sh
curl -fsSL https://gh-proxy.org/https://raw.githubusercontent.com/KJ20051223/QZWZ/main/router/install-router-conn-cap.sh -o /tmp/install-router-conn-cap.sh && sh /tmp/install-router-conn-cap.sh --gh-proxy
```

## 工作机制与保护策略

| 项目 | 默认值 | 说明 |
| :--- | :--- | :--- |
| **检测周期** | `15s` | 纯 `/tmp` 内存运行，零写闪存，`nice -n 10` |
| **空闲回收（无感）** | `> 18` 压回 `14` | 仅清理存活 `≥ 30s` 且连续 `15s` 零流量的空闲 TCP Keep-Alive 与 `≤ 64B` 游戏测速 UDP 僵尸包 |
| **硬顶兜底** | `≥ 22` 压回 `18` | 仅清理低流量（`< 50 KB/s`）非活跃老 TCP |
| **严格白名单** | 绝不触碰 | 真实游戏/语音 UDP、SSH（22 端口）、`< 30s` 新连接、`≥ 50 KB/s` 视频/下载流 |

## 常用命令与自定义

```sh
# 查看各前置实时连接数（只读）
/usr/bin/router-conn-cap.sh --status

# 查看清理日志
logread | grep router-conn-cap

# 自定义前置 IP 与阈值（可选，默认自动读取 OpenClash 配置）
cat <<'EOF' > /etc/router-conn-cap.conf
RELAYS="1.2.3.4 5.6.7.8"
SOFT_MAX=18
TARGET=14
EOF
/etc/init.d/router-conn-cap restart

# 卸载
sh /tmp/install-router-conn-cap.sh --uninstall
```
