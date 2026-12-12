#!/bin/sh
# Per-relay concurrent connection capper for OpenWrt / OpenClash (Mihomo).
# Calibrated for relay 2x TCP amplification (inbound + outbound) + ~16 base TCP < 50.
# Protects active video/download streams, real UDP games/voice, SSH, and fresh connections.

CONF_FILE="/etc/router-conn-cap.conf"

# Default settings (override in /etc/router-conn-cap.conf)
API=""
SECRET=""
RELAYS=""
PROVIDER_GLOB="/tmp/etc/openclash/proxy_provider/*-all.yaml"
INTERVAL=15
SOFT_MAX=18
TARGET=14
HARD_TCP_TRIGGER=22
HARD_TCP_TARGET=18
MIN_IDLE_AGE=30
MIN_HARD_AGE=30
ACTIVE_DELTA_BYTES=500000

[ -f "$CONF_FILE" ] && . "$CONF_FILE"

if [ -z "$API" ]; then
  _port="$(uci -q get openclash.config.cn_port 2>/dev/null)"
  API="http://127.0.0.1:${_port:-9090}"
fi
if [ -z "$SECRET" ]; then
  SECRET="$(uci -q get openclash.config.dashboard_password 2>/dev/null)"
fi

MAP_FILE="/tmp/router-conn-cap.map.json"
PREV_FILE="/tmp/router-conn-cap.prev.json"
STAMP_FILE="/tmp/router-conn-cap.stamp"

auth_header() {
  if [ -n "$SECRET" ]; then
    printf 'Authorization: Bearer %s' "$SECRET"
  fi
}

refresh_map() {
  local cfg_path sig
  cfg_path="$(uci -q get openclash.config.config_path 2>/dev/null)"
  sig="$(printf '%s\n' "$RELAYS"; ls -l $PROVIDER_GLOB "$cfg_path" 2>/dev/null | md5sum | awk '{print $1}')"
  [ -n "$sig" ] || return 0
  if [ -s "$MAP_FILE" ] && [ -f "$STAMP_FILE" ] && [ "$(cat "$STAMP_FILE" 2>/dev/null)" = "$sig" ]; then
    return 0
  fi
  RELAYS_ENV="$RELAYS" GLOB_ENV="$PROVIDER_GLOB" CFG_ENV="$cfg_path" ruby -ryaml -e '
    explicit = ENV["RELAYS_ENV"].to_s.split(/[\s,]+/).reject(&:empty?)
    relays = {}
    explicit.each { |ip| relays[ip] = true }
    prov_files = Dir.glob(ENV["GLOB_ENV"].to_s)
    if relays.empty?
      prov_files.each do |f|
        d = YAML.load_file(f) rescue nil
        (d && d["proxies"] || []).each { |p| relays[p["server"].to_s] = true if p["server"] }
      end
    end
    cfg = ENV["CFG_ENV"].to_s
    files = ([cfg] + prov_files).reject(&:empty?).uniq
    files.each do |f|
      next unless File.exist?(f)
      d = YAML.load_file(f) rescue nil
      (d && d["proxies"] || []).each do |p|
        s = p["server"].to_s
        next if s.empty? || !p["name"]
        puts "#{p["name"]}\t#{s}" if relays.empty? || relays[s]
      end
    end
  ' 2>/dev/null | jq -Rn '[inputs | split("\t") | select(length==2) | {(.[0]): .[1]}] | add // {}' > "${MAP_FILE}.tmp.$$" 2>/dev/null
  if [ -s "${MAP_FILE}.tmp.$$" ]; then
    mv -f "${MAP_FILE}.tmp.$$" "$MAP_FILE"
    printf '%s' "$sig" > "$STAMP_FILE"
  else
    rm -f "${MAP_FILE}.tmp.$$"
  fi
}

run_tick() {
  local mode="$1"
  local cur_file="/tmp/router-conn-cap.cur.$$"
  local out_file="/tmp/router-conn-cap.out.$$"
  local hdr

  refresh_map
  [ -s "$MAP_FILE" ] || return 0
  [ -s "$PREV_FILE" ] || printf '{}' > "$PREV_FILE"

  hdr="$(auth_header)"
  if [ -n "$hdr" ]; then
    curl -sS --max-time 3 -H "$hdr" "$API/connections" > "$cur_file" 2>/dev/null
  else
    curl -sS --max-time 3 "$API/connections" > "$cur_file" 2>/dev/null
  fi
  [ $? -eq 0 ] || { rm -f "$cur_file"; return 0; }
  jq -e '.connections | type == "array"' "$cur_file" >/dev/null 2>&1 || { rm -f "$cur_file"; return 0; }

  jq -n \
    --slurpfile cur "$cur_file" \
    --slurpfile map "$MAP_FILE" \
    --slurpfile prev "$PREV_FILE" \
    --argjson soft "$SOFT_MAX" \
    --argjson target "$TARGET" \
    --argjson hard_trig "$HARD_TCP_TRIGGER" \
    --argjson hard_tgt "$HARD_TCP_TARGET" \
    --argjson min_idle "$MIN_IDLE_AGE" \
    --argjson min_hard "$MIN_HARD_AGE" \
    --argjson active_bytes "$ACTIVE_DELTA_BYTES" \
    '
    (now | floor) as $now
    | ($map[0] // {}) as $m
    | ($prev[0] // {}) as $p
    | ($cur[0].connections // []) as $conns
    | [ $conns[]
        | ($m[.chains[0] // ""] // null) as $ip
        | select($ip != null)
        | ((.upload // 0) + (.download // 0)) as $bytes
        | ($p[.id] // null) as $pb
        | ((((.start // "") | split(".")[0] | rtrimstr("Z")) + "Z") | try fromdateiso8601 catch $now) as $st
        | {
            id: .id, ip: $ip, net: (.metadata.network // ""),
            dport: (.metadata.destinationPort // ""), bytes: $bytes,
            delta: (if $pb == null then -1 else ($bytes - $pb) end),
            idle: ($pb != null and $bytes == $pb), start: $st, age: ($now - $st)
          }
      ] as $tracked
    | ($tracked | group_by(.ip) | map(
        .[0].ip as $ip | length as $total
        | ([.[] | select(.net == "tcp")] | length) as $tcp
        | ([.[] | select(.net == "udp")] | length) as $udp
        | ([.[] | select(.idle)] | length) as $idle_cnt
        | (if $total > $soft then
             ([.[] | select(.age >= $min_idle and .idle and (
                (.net == "udp" and .bytes <= 64) or (.net == "tcp" and .dport != "22")
              ))] | sort_by((if .net == "udp" then 0 else 1 end), .start, .bytes)
              | .[0:($total - $target)])
           else [] end) as $t1_objs
        | ($t1_objs | map(.id)) as $t1
        | ($tcp - ([$t1_objs[] | select(.net == "tcp")] | length)) as $after_t1_tcp
        | (if $after_t1_tcp >= $hard_trig then
             ($t1 | map({(.): true}) | add // {}) as $t1set
             | ([.[] | select(.net == "tcp" and .dport != "22" and .age >= $min_hard and ($t1set[.id] | not) and (.delta < $active_bytes))]
                | sort_by((if .delta < 0 then 999999999 else .delta end), .start)
                | .[0:($after_t1_tcp - $hard_tgt)] | map(.id))
           else [] end) as $t2
        | { ip: $ip, total: $total, tcp: $tcp, udp: $udp, idle: $idle_cnt,
            close_t1: ($t1 | length), close_t2: ($t2 | length), close_ids: ($t1 + $t2) }
      )) as $groups
    | { summary: ($groups | map({ip, total, tcp, udp, idle, close_t1, close_t2})),
        close_ids: ($groups | map(.close_ids) | add // []),
        next_prev: ($tracked | map({(.id): .bytes}) | add // {}) }
    ' > "$out_file" 2>/dev/null || { rm -f "$cur_file" "$out_file"; return 0; }

  if [ "$mode" = "status" ]; then
    jq -r '.summary[] | "\(.ip)\ttotal=\(.total)\ttcp=\(.tcp)\tudp=\(.udp)\tidle=\(.idle)\twould_trim=\(.close_t1 + .close_t2)"' "$out_file"
    [ "$(jq '.summary | length' "$out_file")" = "0" ] && echo "(no active connections to tracked relays)"
    rm -f "$cur_file" "$out_file"
    return 0
  fi

  jq '.next_prev' "$out_file" > "${PREV_FILE}.tmp.$$" 2>/dev/null && mv -f "${PREV_FILE}.tmp.$$" "$PREV_FILE"

  local ids closed=0 id msg
  ids="$(jq -r '.close_ids[]' "$out_file" 2>/dev/null)"
  if [ -n "$ids" ]; then
    for id in $ids; do
      if [ -n "$hdr" ]; then
        curl -sS --max-time 2 -X DELETE -H "$hdr" "$API/connections/$id" >/dev/null 2>&1 && closed=$((closed + 1))
      else
        curl -sS --max-time 2 -X DELETE "$API/connections/$id" >/dev/null 2>&1 && closed=$((closed + 1))
      fi
    done
    msg="$(jq -r '.summary[] | select(.close_t1 + .close_t2 > 0) | "\(.ip):\(.total)->\(.total - .close_t1 - .close_t2)(idle:\(.close_t1),hard:\(.close_t2))"' "$out_file" | tr '\n' ' ')"
    logger -t router-conn-cap "trimmed $closed conns: $msg"
  fi

  if [ "$mode" = "once" ]; then
    jq -r '.summary[] | "\(.ip)\ttotal=\(.total)\ttcp=\(.tcp)\tudp=\(.udp)\tidle=\(.idle)\ttrimmed=\(.close_t1 + .close_t2)"' "$out_file"
    [ "$(jq '.summary | length' "$out_file")" = "0" ] && echo "(no active connections to tracked relays)"
  fi

  rm -f "$cur_file" "$out_file"
}

case "$1" in
  --status) run_tick status; exit 0 ;;
  --once)   run_tick once;   exit 0 ;;
esac

while true; do
  run_tick daemon
  sleep "$INTERVAL"
done
