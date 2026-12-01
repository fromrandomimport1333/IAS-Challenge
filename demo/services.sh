#!/usr/bin/env bash
# Demo services, run off camera:
#   ./services.sh start          fresh demo: link :1885, server :8000, simulated tank (new database, new login)
#   ./services.sh stop | status
#   ./services.sh link-cut       cut the server's link to the broker (take E)
#   ./services.sh link-restore   bring it back
#   ./services.sh cmd drop       live command to the simulated tank: drop, fix, hot, cool
#
# Broker: the system Mosquitto on :1883 (sudo apt install mosquitto; it starts as a service). Ubuntu
# confines Mosquitto with AppArmor, so the demo never starts or kills a broker itself: the server goes
# through link.py (:1885), and cutting that relay is the "link lost" take.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(dirname "$HERE")
RUN="$HERE/.run"
PY="$REPO/server/.venv/bin/python"
BROKER_PORT=1883
LINK_PORT=1885
API_PORT=8000
mkdir -p "$RUN"

say() { printf '\033[1;36m%s\033[0m\n' "$*"; }
pid_alive() { [ -f "$1" ] && kill -0 "$(cat "$1")" 2>/dev/null; }
port_open() { (echo > "/dev/tcp/127.0.0.1/$1") 2>/dev/null; }

setup() {
  if [ ! -x "$PY" ]; then
    say "Creating server/.venv (once)"
    python3 -m venv "$REPO/server/.venv"
    "$PY" -m pip install -q -r "$REPO/server/requirements.txt"
  fi
  port_open $BROKER_PORT || { echo "No broker on :$BROKER_PORT. Start it: sudo systemctl start mosquitto" >&2; exit 1; }
}

write_config() {
  # The example config, pointed at the link relay and a fresh database. Telegram is on if
  # TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are set in the environment.
  sed -e "s|^host = \"192.168.1.10\".*|host = \"127.0.0.1\"|" \
      -e "s|^port = 1883|port = $LINK_PORT|" \
      -e "s|^database = \"aqua.db\".*|database = \"$RUN/demo.db\"|" \
      -e "s|^access_log = true.*|access_log = false|" \
      -e "s|^client_id = \"aqua-server\"|client_id = \"aqua-server-demo\"|" \
      -e "s|^prefix = \"hatchery/n1\"|prefix = \"demo/hatchery/n1\"|" \
      "$REPO/server/config.example.toml" > "$RUN/config.toml"
  if [ -n "${TELEGRAM_BOT_TOKEN:-}" ] && [ -n "${TELEGRAM_CHAT_ID:-}" ]; then
    sed -i -e "s|^bot_token = \"\".*|bot_token = \"$TELEGRAM_BOT_TOKEN\"|" \
           -e "s|^chat_ids = \[\].*|chat_ids = [\"$TELEGRAM_CHAT_ID\"]|" "$RUN/config.toml"
  fi
}

link_restore() {
  pid_alive "$RUN/link.pid" && return 0
  python3 "$HERE/link.py" $LINK_PORT 127.0.0.1 $BROKER_PORT > "$RUN/link.log" 2>&1 < /dev/null &
  echo $! > "$RUN/link.pid"
  for _ in $(seq 20); do port_open $LINK_PORT && { say "link :$LINK_PORT -> broker :$BROKER_PORT up"; return 0; }; sleep 0.1; done
  echo "link did not start, see $RUN/link.log" >&2; return 1
}

link_cut() {
  if pid_alive "$RUN/link.pid"; then kill "$(cat "$RUN/link.pid")"; say "link to the broker cut"; fi
  rm -f "$RUN/link.pid"
}

start() {
  setup
  stop quiet
  rm -f "$RUN"/demo.db* "$RUN/login.json" "$RUN/node.cmd"
  write_config
  link_restore

  local pw; pw=$(python3 -c 'import secrets; print(secrets.token_urlsafe(9))')
  (cd "$REPO/server" && "$PY" -m aquaserver.manage --config "$RUN/config.toml" add-user \
     --email demo@nursery.tank --name "Demo Operator" --role operator --password "$pw" > /dev/null)
  printf '{"email": "demo@nursery.tank", "password": "%s"}\n' "$pw" > "$RUN/login.json"
  chmod 600 "$RUN/login.json"

  (cd "$REPO/server" && exec "$PY" -m aquaserver --config "$RUN/config.toml") > "$RUN/server.log" 2>&1 < /dev/null &
  echo $! > "$RUN/server.pid"
  for _ in $(seq 40); do curl -sf "http://127.0.0.1:$API_PORT/api/health" > /dev/null && break; sleep 0.25; done
  say "server :$API_PORT up"

  # The simulated tank reads live commands (drop, fix, hot, cool) from node.cmd: ./services.sh cmd drop
  : > "$RUN/node.cmd"
  (cd "$REPO/server" && exec sh -c "tail -n 0 -f '$RUN/node.cmd' | '$PY' -u tools/fake_node.py --host 127.0.0.1 \
     --port $BROKER_PORT --prefix demo/hatchery/n1 --speed 1 --interval 2 --appetite-g 14 --seed 7 --commands") \
     > "$RUN/node.log" 2>&1 < /dev/null &
  echo $! > "$RUN/node.pid"
  say "simulated tank started (real speed, readings every 2 s, fish want about 14 g a meal)"
  echo
  status
  echo
  say "The forecast looks at the last 15 minutes: start recording at $(date -d '+15 min' +%H:%M) at the earliest."
}

stop() {
  for name in node server; do
    if pid_alive "$RUN/$name.pid"; then pkill -P "$(cat "$RUN/$name.pid")" 2>/dev/null || true; kill "$(cat "$RUN/$name.pid")" 2>/dev/null || true; fi
    rm -f "$RUN/$name.pid"
  done
  pkill -f "tail -n 0 -f $RUN/node.cmd" 2>/dev/null || true
  link_cut > /dev/null
  [ "${1:-}" = quiet ] || say "demo services stopped"
}

status() {
  local ip; ip=$(hostname -I | awk '{print $1}')
  port_open $BROKER_PORT && echo "  ✔ broker :$BROKER_PORT (system Mosquitto)" || echo "  ✘ broker :$BROKER_PORT"
  for name in link server node; do
    if pid_alive "$RUN/$name.pid"; then echo "  ✔ $name"; else echo "  ✘ $name"; fi
  done
  echo "  health: $(curl -s "http://127.0.0.1:$API_PORT/api/health" || echo 'no answer')"
  if [ -f "$RUN/login.json" ]; then
    echo "  phone app: server http://$ip:$API_PORT · $(python3 -c "import json;d=json.load(open('$RUN/login.json'));print(d['email'],'·',d['password'])")"
  fi
}

case "${1:-}" in
  start) start ;;
  stop) stop ;;
  status) status ;;
  link-cut) link_cut ;;
  link-restore) link_restore ;;
  cmd) shift; echo "$*" >> "$RUN/node.cmd"; sleep 0.5; grep -v "^\[fake-node\] DO " "$RUN/node.log" | tail -n 1 ;;
  *) sed -n '2,12p' "$0" ;;
esac
