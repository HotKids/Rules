#!/usr/bin/env bash
set -euo pipefail

# Compact Panel provisioner for Snell and SS2022.
# SS2022 follows jinqians/ss-2022.sh: shadowsocks-rust, ss-rust.service,
# /etc/ss-rust/config.json, tcp_and_udp, fast_open, and 2022 key lengths.

SNBIN=/usr/local/bin/snell-server
SNDIR=/etc/snell
SNCONF=$SNDIR/snell-server.conf
SNMETA=$SNDIR/.install_meta
SNSVC=snell-server
SNUNIT=/etc/systemd/system/$SNSVC.service
SSBIN=/usr/local/bin/ss-rust
SSDIR=/etc/ss-rust
SSCONF=$SSDIR/config.json
SSMETA=$SSDIR/.install_meta
SSVER=$SSDIR/ver.txt
SSSVC=ss-rust
SSUNIT=/etc/systemd/system/$SSSVC.service
# 心跳（protocol 无关）：register 返回的长期 token + systemd timer 每 60s 上报健康
HBDIR=/etc/snell-panel
HBENV=$HBDIR/heartbeat.env
HBSH=$HBDIR/heartbeat.sh
HBSVC=snell-panel-heartbeat
HBUNIT=/etc/systemd/system/$HBSVC.service
HBTIMER=/etc/systemd/system/$HBSVC.timer
SURGE=https://dl.nssurge.com/snell
OPEN_API=https://api.github.com/repos/missuo/opensnell/releases/latest
SSR_API=https://api.github.com/repos/shadowsocks/shadowsocks-rust/releases/latest

ACT=${1:-help}; [ $# -gt 0 ] && shift || true
PROTO= API= ID= TOKEN= API_TOKEN= VER= SNVER= SSVER_IN= METHOD= IP= PORT= NAME=
HB_TOKEN= HB_INTERVAL=
VARIANT=official; TFO=true; PSK=

die(){ echo "[ERROR] $*" >&2; exit 1; }
log(){ echo "[INFO] $*"; }
ok(){ echo "[OK] $*"; }
root(){ [ "$(id -u)" -eq 0 ] || die "Please run as root"; }
need(){ [ -n "$2" ] || die "Missing required flag: $1"; }
yes(){ case "$(printf %s "$1"|tr A-Z a-z)" in 1|true|yes|on) return 0;; *) return 1;; esac; }
esc(){ local s=$1; s=${s//\\/\\\\}; s=${s//\"/\\\"}; printf %s "$s"; }

usage(){ cat <<EOF
Usage: $0 install|upgrade|uninstall|status|restart [flags]
  --protocol snell|ss2022 --api-url URL --node-id ID --token TOKEN
  --version 5|6|2022 --snell-version VER --method SS2022_METHOD
  --ip HOST --port PORT --name NAME --variant official|opensnell --tfo true|false
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --protocol) PROTO=${2:-}; shift 2;; --api-url) API=${2:-}; shift 2;;
    --node-id) ID=${2:-}; shift 2;; --token) TOKEN=${2:-}; shift 2;;
    --api-token) API_TOKEN=${2:-}; shift 2;; --version) VER=${2:-}; shift 2;;
    --snell-version) SNVER=${2:-}; shift 2;; --ss-version) SSVER_IN=${2:-}; shift 2;;
    --method|--ss-method) METHOD=${2:-}; shift 2;; --ip) IP=${2:-}; shift 2;;
    --port) PORT=${2:-}; shift 2;; --name) NAME=${2:-}; shift 2;;
    --variant) VARIANT=${2:-}; shift 2;; --tfo) TFO=${2:-}; shift 2;;
    -h|--help) usage; exit 0;; *) die "Unknown option: $1";;
  esac
done

norm(){
  [ -n "$PROTO" ] || PROTO=snell
  case "$PROTO" in ss|shadowsocks|shadowsocks-rust) PROTO=ss2022;; snell|ss2022);; *) die "Unsupported protocol: $PROTO";; esac
  if [ "$PROTO" = snell ]; then
    VER=${VER:-6}; [ "$VER" = 5 ] || [ "$VER" = 6 ] || die "Snell version must be 5 or 6"
    [ -n "$SNVER" ] || { [ "$VER" = 6 ] && SNVER=v6.0.0 || SNVER=v5.0.1; }
  else
    VER=2022; METHOD=${METHOD:-2022-blake3-aes-128-gcm}
    case "$METHOD" in 2022-blake3-aes-128-gcm|2022-blake3-aes-256-gcm|2022-blake3-chacha20-poly1305|2022-blake3-chacha8-poly1305);; *) die "Unsupported SS2022 method: $METHOD";; esac
  fi
}

deps(){
  for b in curl openssl shuf ss sysctl systemctl tar unzip; do command -v "$b" >/dev/null 2>&1 || miss=1; done
  [ "${miss:-0}" = 0 ] && return
  log "Installing dependencies"
  if command -v apt-get >/dev/null; then apt-get update -qq; apt-get install -y ca-certificates curl unzip openssl iproute2 procps coreutils tar xz-utils
  elif command -v dnf >/dev/null; then dnf install -y ca-certificates curl unzip openssl iproute procps-ng coreutils tar xz
  elif command -v yum >/dev/null; then yum install -y ca-certificates curl unzip openssl iproute procps-ng coreutils tar xz
  elif command -v pacman >/dev/null; then pacman -Sy --noconfirm ca-certificates curl unzip openssl iproute2 procps-ng coreutils tar xz
  else die "Install curl unzip openssl iproute2 procps coreutils tar xz first"; fi
}

tag(){ curl -fsSL "$1"|grep '"tag_name":'|head -1|sed -E 's/.*"([^"]+)".*/\1/'; }
pubip(){ for u in https://api.ip.sb/ip https://ipinfo.io/ip https://api.ipify.org; do curl -fsS4 -m 8 "$u" 2>/dev/null|tr -d '[:space:]' && return 0 || true; done; }
freeport(){ for _ in $(seq 1 25); do p=$(shuf -i 20000-59999 -n 1); ss -ltnu|grep -q ":$p[[:space:]]" || { echo "$p"; return; }; done; shuf -i 20000-59999 -n 1; }
backup(){ [ -e "$1" ] && cp -a "$1" "$1.bak.$(date +%Y%m%d-%H%M%S)" || true; }
tfo(){ yes "$TFO" || return 0; grep -q '^net.ipv4.tcp_fastopen' /etc/sysctl.conf 2>/dev/null && sed -i 's/^net.ipv4.tcp_fastopen.*/net.ipv4.tcp_fastopen = 3/' /etc/sysctl.conf || echo 'net.ipv4.tcp_fastopen = 3' >> /etc/sysctl.conf; sysctl -p >/dev/null 2>&1 || true; }
openport(){ local p=$1 r=$2; command -v firewall-cmd >/dev/null && firewall-cmd --state >/dev/null 2>&1 && { firewall-cmd --add-port=$p/$r --permanent >/dev/null || true; firewall-cmd --reload >/dev/null || true; return; }; command -v ufw >/dev/null && ufw status 2>/dev/null|grep -q active && { ufw allow "$p/$r" >/dev/null || true; return; }; command -v iptables >/dev/null && { iptables -C INPUT -p "$r" --dport "$p" -j ACCEPT >/dev/null 2>&1 || iptables -I INPUT -p "$r" --dport "$p" -j ACCEPT >/dev/null 2>&1 || true; }; return 0; }

sn_arch(){ case "$(uname -m)" in x86_64) echo amd64;; aarch64|arm64) echo aarch64;; i386|i686) echo i386;; armv7l|armv7) echo armv7l;; *) die "Unsupported arch";; esac; }
open_arch(){ case "$(uname -m)" in x86_64) echo amd64;; aarch64|arm64) echo arm64;; i386|i686) echo 386;; armv7l|armv7) echo armv7;; *) die "Unsupported arch";; esac; }
ss_arch(){ case "$(uname -m)" in x86_64) echo x86_64-unknown-linux-gnu;; aarch64|arm64) echo aarch64-unknown-linux-gnu;; armv7l|armv7) echo armv7-unknown-linux-gnueabihf;; armv6l) echo arm-unknown-linux-gnueabi;; i386|i686) echo i686-unknown-linux-musl;; *) die "Unsupported arch";; esac; }

dl_snell(){
  mkdir -p "$SNDIR"; tmp=$(mktemp -d)
  if [ "$VARIANT" = opensnell ]; then
    [ "$VER" = 5 ] || die "OpenSnell only supports V5"; a=$(open_arch); tg=$(tag "$OPEN_API")
    curl -fL --progress-bar -o "$tmp/snell-server" "https://github.com/missuo/opensnell/releases/download/$tg/snell-server-linux-$a"; SNVER=$tg
  else
    a=$(sn_arch); [ "$VER" = 6 ] && [ "$a" = armv7l ] && die "Snell V6 has no armv7l build"
    curl -fL --progress-bar -o "$tmp/s.zip" "$SURGE/snell-server-$SNVER-linux-$a.zip"; unzip -q -o "$tmp/s.zip" -d "$tmp"
  fi
  install -m 0755 "$tmp/snell-server" "$SNBIN"; rm -rf "$tmp"
}

dl_ss(){
  mkdir -p "$SSDIR"; a=$(ss_arch); v=${SSVER_IN#v}
  [ -n "$v" ] || { tg=$(tag "$SSR_API"); v=${tg#v}; }
  f=shadowsocks-v$v.$a.tar.xz; tmp=$(mktemp -d)
  curl -fL --progress-bar -o "$tmp/$f" "https://github.com/shadowsocks/shadowsocks-rust/releases/download/v$v/$f"
  tar -xf "$tmp/$f" -C "$tmp"; [ -f "$tmp/ssserver" ] || die "ssserver missing"
  install -m 0755 "$tmp/ssserver" "$SSBIN"; echo "$v" > "$SSVER"; rm -rf "$tmp"
}

genpsk(){ [ "$PROTO" = ss2022 ] && { [ "$METHOD" = 2022-blake3-aes-128-gcm ] && openssl rand -base64 16 || openssl rand -base64 32; } | tr -d '\n' || openssl rand -base64 48|tr -d '/+='|cut -c1-32; }

write_conf(){
  if [ "$PROTO" = ss2022 ]; then
    mkdir -p "$SSDIR"; cat > "$SSCONF" <<EOF
{"server":"::","server_port":$PORT,"password":"$PSK","method":"$METHOD","fast_open":$(yes "$TFO"&&echo true||echo false),"mode":"tcp_and_udp","user":"nobody","timeout":300}
EOF
    chmod 600 "$SSCONF"
  else
    mkdir -p "$SNDIR"; { echo "[snell-server]"; echo "listen = 0.0.0.0:$PORT"; echo "psk = $PSK"; [ "$VER" = 6 ] && echo "dns-ip-preference = default" || echo "ipv6 = false"; } > "$SNCONF"; chmod 600 "$SNCONF"
  fi
}

write_unit(){
  if [ "$PROTO" = ss2022 ]; then
    cat > "$SSUNIT" <<EOF
[Unit]
Description=Shadowsocks Rust SS2022 Service
After=network-online.target
Wants=network-online.target systemd-networkd-wait-online.service
[Service]
Type=simple
User=root
ExecStart=$SSBIN -c $SSCONF
Restart=on-failure
RestartSec=3
LimitNOFILE=1048576
[Install]
WantedBy=multi-user.target
EOF
  else
    cat > "$SNUNIT" <<EOF
[Unit]
Description=Snell Server
After=network-online.target
Wants=network-online.target
[Service]
Type=simple
ExecStart=$SNBIN -c $SNCONF
Restart=on-failure
RestartSec=3
LimitNOFILE=65536
[Install]
WantedBy=multi-user.target
EOF
  fi
  systemctl daemon-reload
}

meta(){
  if [ "$PROTO" = ss2022 ]; then
    mkdir -p "$SSDIR"; printf "protocol=ss2022\nversion=2022\nmethod=%s\nport=%s\npsk=%s\nnode_id=%s\napi_url=%s\nreport_ip=%s\ntfo=%s\n" "$METHOD" "$PORT" "$PSK" "$ID" "$API" "$IP" "$TFO" > "$SSMETA"; chmod 600 "$SSMETA"
  else
    mkdir -p "$SNDIR"; printf "protocol=snell\nvariant=%s\nversion=%s\nsnell_version=%s\nport=%s\npsk=%s\nnode_id=%s\napi_url=%s\nreport_ip=%s\ntfo=%s\n" "$VARIANT" "$VER" "$SNVER" "$PORT" "$PSK" "$ID" "$API" "$IP" "$TFO" > "$SNMETA"; chmod 600 "$SNMETA"
  fi
}
metaget(){ [ -f "$1" ] && grep "^$2=" "$1"|head -1|cut -d= -f2- || true; }
detect(){ [ -f "$SSMETA" ] || [ -f "$SSUNIT" ] && { echo ss2022; return; }; [ -f "$SNMETA" ] || [ -f "$SNUNIT" ] && { echo snell; return; }; echo snell; }

verify_install(){
  [ -n "$API" ] && [ -n "$ID" ] && [ -n "$TOKEN" ] || return 0
  local response success='^[[:space:]]*\{[[:space:]]*"ok"[[:space:]]*:[[:space:]]*true[[:space:]]*\}[[:space:]]*$'
  response=$(curl -fsS -w '\n%{http_code}' "$API/api/nodes/$ID/verify-token?token=$TOKEN") || return $?
  [[ ${response##*$'\n'} == 200 && ${response%$'\n'*} =~ $success ]]
}
notify_failed(){
  [ -n "$API" ] && [ -n "$ID" ] && [ -n "$TOKEN" ] &&
    curl -fsS -m 15 -X POST "$API/api/nodes/$ID/install-failed?token=$TOKEN" \
      -H "Content-Type: application/json" -d "{\"error\":\"$(esc "$1")\",\"operation\":\"$2\"}" >/dev/null 2>&1 || true
}
report_failed(){
  local rc=$?; [ "$rc" -eq 0 ] && return 0
  notify_failed "install failed with exit code $rc" install
  exit "$rc"
}
register(){
  [ -n "$API" ] && [ -n "$ID" ] && [ -n "$TOKEN" ] || return 0
  mj= ij=; [ "$PROTO" = ss2022 ] && mj=",\"method\":\"$(esc "$METHOD")\""; [ -n "$IP" ] && ij=",\"ip\":\"$(esc "$IP")\""
  data="{\"protocol\":\"$PROTO\",\"port\":$PORT,\"psk\":\"$(esc "$PSK")\",\"version\":\"$VER\"$mj$ij}"
  # 捕获响应以取出长期心跳 token（register 成功才会返回）；curl -f 保证 HTTP 错误时非零退出
  resp=$(curl -fsS -X POST "$API/api/nodes/$ID/register?token=$TOKEN" -H "Content-Type: application/json" -d "$data") || return $?
  HB_TOKEN=$(printf %s "$resp" | grep -o '"heartbeat_token":"[^"]*"' | head -1 | cut -d'"' -f4)
  HB_INTERVAL=$(printf %s "$resp" | grep -o '"heartbeat_interval":[0-9]*' | head -1 | cut -d: -f2)
}
del_panel(){ [ -n "$API" ] && [ -n "$ID" ] || return 0; t=${API_TOKEN:-$TOKEN}; [ -n "$t" ] && curl -fsS -X DELETE "$API/api/nodes/$ID?token=$t" >/dev/null || true; }

# 装一个 systemd oneshot + timer，每 HB_INTERVAL 秒向面板 POST 一次健康状态。
# 心跳 token 用 Authorization: Bearer 头传，避免长期 token 落进 URL/访问日志。
setup_heartbeat(){
  [ -n "$API" ] && [ -n "$ID" ] && [ -n "${HB_TOKEN:-}" ] || { log "No heartbeat token returned; skipping heartbeat setup"; return 0; }
  local svc interval; [ "$PROTO" = ss2022 ] && svc=$SSSVC || svc=$SNSVC; interval=${HB_INTERVAL:-60}
  mkdir -p "$HBDIR"
  { echo "API_URL=$API"; echo "NODE_ID=$ID"; echo "HB_TOKEN=$HB_TOKEN"; echo "SVC=$svc"; echo "PORT=$PORT"; } > "$HBENV"; chmod 600 "$HBENV"
  cat > "$HBSH" <<'EOF'
#!/usr/bin/env bash
set -uo pipefail
. /etc/snell-panel/heartbeat.env
systemctl is-active --quiet "$SVC" && active=true || active=false
curl -fsS -m 15 -X POST "$API_URL/api/nodes/$NODE_ID/heartbeat" \
  -H "Authorization: Bearer $HB_TOKEN" -H "Content-Type: application/json" \
  -d "{\"service_active\":$active,\"port\":$PORT}" >/dev/null 2>&1 || true
EOF
  chmod 700 "$HBSH"
  cat > "$HBUNIT" <<EOF
[Unit]
Description=Snell Panel node heartbeat
After=network-online.target
Wants=network-online.target
[Service]
Type=oneshot
ExecStart=$HBSH
EOF
  cat > "$HBTIMER" <<EOF
[Unit]
Description=Snell Panel node heartbeat timer
[Timer]
OnBootSec=$interval
OnUnitActiveSec=$interval
AccuracySec=5s
[Install]
WantedBy=timers.target
EOF
  systemctl daemon-reload
  systemctl enable "$HBSVC.timer" >/dev/null 2>&1 || true
  systemctl restart "$HBSVC.timer" 2>/dev/null || log "heartbeat timer failed to start (non-fatal)"
  log "Heartbeat every ${interval}s enabled"
}
remove_heartbeat(){
  systemctl stop "$HBSVC.timer" 2>/dev/null || true; systemctl disable "$HBSVC.timer" 2>/dev/null || true
  rm -f "$HBTIMER" "$HBUNIT" "$HBSH" "$HBENV"; systemctl daemon-reload 2>/dev/null || true
}

install_node(){
  root; norm; need --api-url "$API"; need --node-id "$ID"; need --token "$TOKEN"; verify_install
  # Report nested failures and explicit exits once, only while the panel awaits registration.
  trap report_failed EXIT
  deps
  PORT=${PORT:-$(freeport)}; IP=${IP:-$(pubip || true)}; PSK=$(genpsk)
  if [ "$PROTO" = ss2022 ]; then log "Installing SS2022 $METHOD"; backup "$SSBIN"; backup "$SSCONF"; backup "$SSUNIT"; dl_ss; write_conf; tfo; write_unit; systemctl enable "$SSSVC" >/dev/null 2>&1 || true; systemctl restart "$SSSVC"; systemctl is-active --quiet "$SSSVC"; openport "$PORT" tcp; openport "$PORT" udp
  else log "Installing Snell V$VER $SNVER"; backup "$SNBIN"; backup "$SNCONF"; backup "$SNUNIT"; dl_snell; write_conf; tfo; write_unit; systemctl enable "$SNSVC" >/dev/null 2>&1 || true; systemctl restart "$SNSVC"; systemctl is-active --quiet "$SNSVC"; openport "$PORT" tcp; fi
  meta; log "Registering installed node with panel"; register
  trap - EXIT
  setup_heartbeat; ok "Installed $PROTO"; printf "Protocol: %s\nPort: %s\nPassword/PSK: %s\n" "$PROTO" "$PORT" "$PSK"; [ -n "$IP" ] && echo "IP: $IP"
}

uninstall_node(){
  root; [ -n "$PROTO" ] || PROTO=$(detect); norm
  if [ "$PROTO" = ss2022 ]; then systemctl stop "$SSSVC" 2>/dev/null || true; systemctl disable "$SSSVC" 2>/dev/null || true; rm -f "$SSUNIT" "$SSBIN"; rm -rf "$SSDIR"
  else systemctl stop "$SNSVC" 2>/dev/null || true; systemctl disable "$SNSVC" 2>/dev/null || true; rm -f "$SNUNIT" "$SNBIN"; rm -rf "$SNDIR"; fi
  systemctl daemon-reload; remove_heartbeat; del_panel; ok "Removed $PROTO"
}

status_node(){ [ -n "$PROTO" ] || { systemctl status "$SNSVC" --no-pager || true; systemctl status "$SSSVC" --no-pager || true; exit 0; }; norm; [ "$PROTO" = ss2022 ] && systemctl status "$SSSVC" --no-pager || systemctl status "$SNSVC" --no-pager; }
restart_node(){ root; [ -n "$PROTO" ] || PROTO=$(detect); norm; [ "$PROTO" = ss2022 ] && systemctl restart "$SSSVC" || systemctl restart "$SNSVC"; ok "Restarted $PROTO"; }

# Write the migrated INI to the supplied staging file; return the panel's single
# advertised port and PSK separately so multi-address listen directives stay intact.
stage_v6_config(){
  # The C locale makes length() count UTF-8 bytes rather than characters.
  LC_ALL=C awk -v output="$2" '
    function trim(s) { sub(/^[[:space:]]+/, "", s); sub(/[[:space:]]+$/, "", s); return s }
    function finish_section() {
      if (in_server && !has_preference) print "dns-ip-preference = default" > output
    }
    /^[[:space:]]*\[[^]]+\][[:space:]]*([#;].*)?$/ {
      finish_section()
      header = trim($0); sub(/\].*$/, "]", header)
      in_server = (tolower(header) == "[snell-server]")
      if (in_server) sections++
    }
    in_server && /^[[:space:]]*[[:alnum:]_-]+[[:space:]]*=/ {
      eq = index($0, "=")
      key = tolower(trim(substr($0, 1, eq - 1)))
      value = trim(substr($0, eq + 1))
      if (key == "obfs" || key == "obfs-opts" || key == "ipv6") {
        if (match(value, /[[:space:]]+[#;]/)) print trim(substr(value, RSTART)) > output
        next
      }
      if (key == "dns-ip-preference") has_preference = 1
      if (key == "listen" && port == "") {
        sub(/[[:space:]]+[#;].*$/, "", value)
        sub(/,.*/, "", value)
        if (value ~ /:[0-9]+[[:space:]]*$/) { sub(/^.*:/, "", value); port = trim(value) }
      }
      if (key == "psk") {
        sub(/[[:space:]]+[#;].*$/, "", value)
        psk = value
      }
    }
    { print $0 > output }
    END {
      finish_section()
      if (sections != 1 || length(psk) < 12 || length(psk) > 255 || port + 0 < 1 || port + 0 > 65535) exit 1
      print port + 0
      print psk
    }
  ' "$1"
}

finish_upgrade(){
  local rc=$1 staged=$2 pending=$3
  if [ -n "$staged" ]; then rm -f -- "$staged" || true; fi
  if [ "$rc" -ne 0 ] && [ "$pending" = true ]; then
    notify_failed "upgrade failed with exit code $rc" upgrade
  fi
  exit "$rc"
}

upgrade_node() (
  local PROTO=snell VER=6 panel_args="${TOKEN}${API}${ID}" config staged= values pending=false
  root; norm
  [ -f "$SNCONF" ] || die "No Snell config at $SNCONF"
  IP=${IP:-$(metaget "$SNMETA" report_ip)}; ID=${ID:-$(metaget "$SNMETA" node_id)}; API=${API:-$(metaget "$SNMETA" api_url)}
  trap 'finish_upgrade "$?" "$staged" "$pending"' EXIT
  if [ -n "$panel_args" ]; then
    need --token "$TOKEN"; need --api-url "$API"; need --node-id "$ID"
    verify_install || die "Upgrade token verification failed"
    pending=true
  fi
  config=$(readlink -f -- "$SNCONF")
  staged=$(mktemp -- "${config}.upgrade.XXXXXX")
  values=$(stage_v6_config "$config" "$staged") || die "Invalid [snell-server] listen or psk in $SNCONF (V6 requires 12-255 UTF-8 bytes)"
  PORT=${values%%$'\n'*}; PSK=${values#*$'\n'}
  deps
  backup "$SNBIN"; backup "$config"; backup "$SNUNIT"
  dl_snell; mv -f -- "$staged" "$config"; write_unit
  systemctl restart "$SNSVC"; systemctl is-active --quiet "$SNSVC"; openport "$PORT" tcp; meta
  # 注册失败不能吞掉：VPS 已是 V6，但面板仍记 V5，订阅会给 V6 服务器下发 V5 协议导致断连。
  if [ -n "$TOKEN" ]; then
    register || die "Snell 已升级到 V6，但向面板注册失败（token 可能已过期）；面板仍显示旧版本，请在面板重试升级或手动更新该节点"
    pending=false
    setup_heartbeat
  fi
  ok "Upgraded Snell to V6"
)

case "$ACT" in
  install|provision|setup) install_node;;
  uninstall) uninstall_node;;
  upgrade) upgrade_node;;
  status) status_node;;
  restart) restart_node;;
  help|-h|--help|"") usage;;
  *) die "Unknown command: $ACT";;
esac
