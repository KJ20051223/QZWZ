#!/bin/sh
# One-command installer for OpenWrt / OpenClash per-relay <50 connection capper.
# Usage:
#   sh install-router-conn-cap.sh [--relays "1.2.3.4 5.6.7.8"] [--soft 18] [--target 14]
#   sh install-router-conn-cap.sh --uninstall
set -eu

REPO_RAW="${REPO_RAW:-https://raw.githubusercontent.com/KJ20051223/QZWZ/main/router}"
GH_PROXY="${GH_PROXY:-}"
ACTION="install"
RELAYS=""
SOFT_MAX=""
TARGET=""

while [ $# -gt 0 ]; do
  case "$1" in
    --uninstall) ACTION="uninstall" ;;
    --relays) shift; RELAYS="${1:-}" ;;
    --soft) shift; SOFT_MAX="${1:-}" ;;
    --target) shift; TARGET="${1:-}" ;;
    --gh-proxy) GH_PROXY="https://gh-proxy.org/" ;;
    -h|--help)
      echo "Usage: $0 [--relays \"ip1 ip2\"] [--soft 18] [--target 14] [--gh-proxy] [--uninstall]"
      exit 0
      ;;
    *) echo "Unknown option: $1" >&2; exit 1 ;;
  esac
  shift
done

if [ "$ACTION" = "uninstall" ]; then
  /etc/init.d/router-conn-cap stop 2>/dev/null || true
  /etc/init.d/router-conn-cap disable 2>/dev/null || true
  rm -f /etc/init.d/router-conn-cap /usr/bin/router-conn-cap.sh /tmp/router-conn-cap.*
  echo "[OK] router-conn-cap 已停止并卸载（/etc/router-conn-cap.conf 与 /etc/sysctl.conf 保留）"
  exit 0
fi

for cmd in curl jq ruby; do
  if ! command -v "$cmd" >/dev/null 2>&1; then
    echo "[ERROR] 缺少依赖: $cmd（OpenWrt 请先 opkg update && opkg install $cmd）" >&2
    exit 1
  fi
done

SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" 2>/dev/null && pwd || true)"
fetch_file() {
  local name="$1" dest="$2"
  if [ -n "$SCRIPT_DIR" ] && [ -f "$SCRIPT_DIR/$name" ]; then
    cp "$SCRIPT_DIR/$name" "$dest"
  else
    curl -fsSL --retry 3 --connect-timeout 10 "${GH_PROXY}${REPO_RAW}/${name}" -o "$dest"
  fi
}

set_sysctl() {
  local key="$1" val="$2" file="/etc/sysctl.conf"
  [ -f "$file" ] || touch "$file"
  if grep -q "^${key}=" "$file" 2>/dev/null; then
    sed -i "s|^${key}=.*|${key}=${val}|" "$file"
  else
    printf '%s=%s\n' "$key" "$val" >> "$file"
  fi
}

fetch_file "router-conn-cap.sh" "/usr/bin/router-conn-cap.sh"
fetch_file "router-conn-cap.init" "/etc/init.d/router-conn-cap"
chmod +x /usr/bin/router-conn-cap.sh /etc/init.d/router-conn-cap
sh -n /usr/bin/router-conn-cap.sh
sh -n /etc/init.d/router-conn-cap

if [ -n "$RELAYS" ] || [ -n "$SOFT_MAX" ] || [ -n "$TARGET" ]; then
  [ -f /etc/router-conn-cap.conf ] || printf '# Managed by install-router-conn-cap.sh\n' > /etc/router-conn-cap.conf
  [ -n "$RELAYS" ] && printf 'RELAYS="%s"\n' "$RELAYS" >> /etc/router-conn-cap.conf
  [ -n "$SOFT_MAX" ] && printf 'SOFT_MAX=%s\n' "$SOFT_MAX" >> /etc/router-conn-cap.conf
  [ -n "$TARGET" ] && printf 'TARGET=%s\n' "$TARGET" >> /etc/router-conn-cap.conf
fi

if [ -f /etc/sysctl.conf ]; then
  cp /etc/sysctl.conf "/etc/sysctl.conf.bak.$(date +%Y%m%d_%H%M%S)"
fi
set_sysctl "net.ipv4.tcp_fin_timeout" "10"
set_sysctl "net.ipv4.tcp_tw_reuse" "1"
set_sysctl "net.netfilter.nf_conntrack_tcp_timeout_time_wait" "10"
set_sysctl "net.netfilter.nf_conntrack_tcp_timeout_close_wait" "15"
set_sysctl "net.netfilter.nf_conntrack_tcp_timeout_fin_wait" "15"
set_sysctl "net.netfilter.nf_conntrack_tcp_timeout_established" "600"
sysctl -p >/dev/null 2>&1 || true

/etc/init.d/router-conn-cap enable
/etc/init.d/router-conn-cap restart </dev/null >/dev/null 2>&1

echo "[OK] router-conn-cap 安装并启动完成！"
echo "查看各前置实时连接数：/usr/bin/router-conn-cap.sh --status"
echo "查看清理日志：logread | grep router-conn-cap"
/usr/bin/router-conn-cap.sh --status || true
