"""Connected Nursery Tank demo runner (off camera), same idea as the AgentHalo one.

  ./record.sh check     pre-flight: services, warm-up, phone (adb + scrcpy), OBS ready, window picked
  ./record.sh dry       every take for real, checked through the API, phone screenshots saved; nothing recorded
  ./record.sh rec       same, and OBS records each take to its own file in ~/Videos/NurseryTank
  ./record.sh rec C     only one take (A to E, or "cards")

Start the services first: ./services.sh start, then wait 15 minutes (the forecast's trend window).
You tap the phone yourself (the viewer sees the taps); the script switches the OBS scene, starts and stops
the recording, drives the simulated tank, tells you what to show and say, takes the phone screenshots
for the README (docs/assets/app/), and checks the result through the server's API.
"""
import asyncio, base64, hashlib, json, os, subprocess, sys, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
RUN = os.path.join(HERE, ".run")
API = "http://127.0.0.1:8000"
SHOTS = os.path.join(REPO, "docs", "assets", "app")
VIDEOS = os.path.expanduser("~/Videos/NurseryTank")
OBS_CFG = os.path.expanduser("~/.config/obs-studio/plugin_config/obs-websocket/config.json")
COLLECTION, PHONE_SOURCE = "Nursery Tank Demo", "Phone · scrcpy"

C = {"h": "\033[1;36m", "say": "\033[0;37m", "do": "\033[1;33m", "ok": "\033[1;32m", "bad": "\033[1;31m", "dim": "\033[2m", "x": "\033[0m"}
def head(t): print(f"\n{C['h']}━━ {t}{C['x']}")
def say(*lines): [print(f"   {C['say']}“{l}”{C['x']}") for l in lines]
def do(t): print(f"   {C['do']}▶ {t}{C['x']}")
def ok(cond, t): print(f"   {C['ok'] + '✔' if cond else C['bad'] + '✘'} {t}{C['x']}"); return bool(cond)
def dim(t): print(f"   {C['dim']}{t}{C['x']}")
def enter(t="next"): input(f"\n   {C['dim']}[Enter] {t}{C['x']}")

# ───────────── server API ─────────────
TOKEN = None
def api(path, method="GET", body=None):
    req = urllib.request.Request(API + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json", **({"Authorization": f"Bearer {TOKEN}"} if TOKEN else {})})
    with urllib.request.urlopen(req, timeout=5) as r:
        return json.loads(r.read() or "null")

def login():
    global TOKEN
    creds = json.load(open(os.path.join(RUN, "login.json")))
    TOKEN = api("/api/login", "POST", creds)["token"]
    return creds

def tank(): return api("/api/tank")
def alerts(active=None): return api("/api/alerts" + ("" if active is None else f"?active={'true' if active else 'false'}"))
def feeding(): return api("/api/feeding")
def forecast(): return api("/api/forecast?quantity=do_pct")
def services(*args): subprocess.run([os.path.join(HERE, "services.sh"), *args], check=True)

def status_line():
    t, f = tank(), feeding()
    do_ = t["readings"].get("do_pct", {})
    on = [k for k, v in (t.get("actuators") or {}).items() if v]
    fc = (forecast().get("crossing") or {}) if do_ else {}
    return (f"DO {do_.get('value', '?')} % ({do_.get('level', '?')}) · node {t['node']['state']} · broker "
            f"{'up' if t['broker']['connected'] else 'DOWN'} · gate {f['gate']['decision']} · alerts {t['active_alerts']}"
            f" ({t['active_critical']} critical) · on: {', '.join(on) or 'none'}"
            + (f" · critical in {fc['in_min']:.0f} min" if fc.get("in_min") is not None else ""))

def wait_for(cond, what, timeout=600):
    """Poll until cond() is true, with a live status line. Returns the time it took, or None."""
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        try:
            if cond():
                print(); return time.monotonic() - t0
            line = status_line()
        except Exception as e:
            line = f"(API: {e.__class__.__name__})"
        print(f"\r   {C['dim']}waiting: {what} · {line}{C['x']}\033[K", end="", flush=True)
        time.sleep(1)
    print(); return None

# ───────────── phone ─────────────
def adb_ok():
    out = subprocess.run(["adb", "devices"], capture_output=True, text=True).stdout.splitlines()[1:]
    return any(l.strip().endswith("device") for l in out)

def shot(name):
    os.makedirs(SHOTS, exist_ok=True)
    path = os.path.join(SHOTS, f"{name}.png")
    png = subprocess.run(["adb", "exec-out", "screencap", "-p"], capture_output=True).stdout
    if png[:4] == b"\x89PNG":
        open(path, "wb").write(png); dim(f"phone screenshot → {os.path.relpath(path, REPO)}")
    else:
        ok(False, "phone screenshot failed (is the phone connected with USB debugging on?)")

# ───────────── OBS (obs-websocket v5, password read from OBS's config, never printed) ─────────────
class OBS:
    def __init__(self): self.ws = None; self.n = 0
    async def __aenter__(self):
        import websockets
        c = json.load(open(OBS_CFG))
        self.ws = await websockets.connect(f"ws://127.0.0.1:{c['server_port']}", max_size=2**26)
        hello = json.loads(await self.ws.recv())["d"]; ident = {"rpcVersion": 1}
        if "authentication" in hello:
            a = hello["authentication"]
            s = base64.b64encode(hashlib.sha256((c["server_password"] + a["salt"]).encode()).digest()).decode()
            ident["authentication"] = base64.b64encode(hashlib.sha256((s + a["challenge"]).encode()).digest()).decode()
        await self.ws.send(json.dumps({"op": 1, "d": ident})); await self.ws.recv()
        return self
    async def __aexit__(self, *a): await self.ws.close()
    async def call(self, req, data=None):
        self.n += 1; rid = str(self.n)
        await self.ws.send(json.dumps({"op": 6, "d": {"requestType": req, "requestId": rid, "requestData": data or {}}}))
        while True:
            m = json.loads(await self.ws.recv())
            if m["op"] == 7 and m["d"]["requestId"] == rid:
                if not m["d"]["requestStatus"]["result"]:
                    raise RuntimeError(f"OBS {req}: {m['d']['requestStatus'].get('comment')}")
                return m["d"].get("responseData", {})
    async def scene(self, name): await self.call("SetCurrentProgramScene", {"sceneName": name})
    async def window_ok(self, name):
        try:
            r = await self.call("GetSourceScreenshot", {"sourceName": name, "imageFormat": "png", "imageWidth": 64})
        except RuntimeError:
            return False
        return len(base64.b64decode(r["imageData"].split(",", 1)[1])) > 1500
    async def stop_to(self, name):
        out = (await self.call("StopRecord")).get("outputPath")
        if out and os.path.exists(out):
            dest = os.path.join(VIDEOS, f"{name}{os.path.splitext(out)[1]}")
            os.replace(out, dest); dim(f"saved {dest}")

# ───────────── pre-flight ─────────────
async def preflight(obs):
    head("Pre-flight")
    good = True
    try:
        h = api("/api/health")
        good &= ok(h.get("mqtt_connected"), "server :8000 up and connected to the broker (through the demo link :1885)")
        creds = login()
        t = tank()
        good &= ok(t["node"]["state"] == "online", f"simulated tank online ({t['node']['state']})")
        f = forecast()
        good &= ok(f.get("note") is None and f.get("forecast"), "forecast ready (wait 15 min after start for a full window)" if f.get("note") is None
                   else f"forecast not ready yet: {f.get('note')}")
        good &= ok(t["active_alerts"] == 0, f"no active alert ({t['active_alerts']}); else ./services.sh start for a fresh tank")
        ip = subprocess.run(["hostname", "-I"], capture_output=True, text=True).stdout.split()[0]
        dim(f"phone app login: http://{ip}:8000 · {creds['email']} · {creds['password']}")
    except Exception as e:
        good &= ok(False, f"server not reachable ({e.__class__.__name__}): run ./services.sh start")
    good &= ok(adb_ok(), "phone connected over adb (USB debugging on)")
    good &= ok(subprocess.run(["pgrep", "-x", "scrcpy"], capture_output=True).returncode == 0,
               "scrcpy running (scrcpy --window-title 'Phone · Nursery Tank' --show-touches --stay-awake --no-audio)")
    if obs:
        cur = (await obs.call("GetSceneCollectionList"))["currentSceneCollectionName"]
        good &= ok(cur == COLLECTION, f"OBS scene collection: {cur}")
        vs = await obs.call("GetVideoSettings")
        good &= ok((vs["outputWidth"], vs["outputHeight"]) == (1920, 1080), f"OBS output {vs['outputWidth']}×{vs['outputHeight']}")
        good &= ok(await obs.window_ok(PHONE_SOURCE), f"OBS window picked: {PHONE_SOURCE} (double-click it in OBS → pick the scrcpy window)")
    do("Phone: Do Not Disturb on, brightness up, app logged in, Live tab open.")
    print(f"\n   {C['ok'] + 'READY' if good else C['bad'] + 'NOT READY: fix the ✘ lines first'}{C['x']}")
    return good

# ───────────── takes ─────────────
# A step: (what you do on the phone, condition to wait for, screenshot name or None)
def node_ok(): t = tank(); return t["node"]["state"] == "online" and t["readings"]["do_pct"]["level"] == "ok"
def last_meal(): return feeding().get("meal") or {}
def has_alert(kind, level=None, acked=None):
    for a in alerts(True):
        if a["kind"] == kind and (level is None or a["level"] == level) and (acked is None or bool(a["acknowledged_at"]) == acked):
            return a
    return None

def check_A(ctx):
    t = tank(); return t["node"]["state"] == "online" and t["active_alerts"] == 0, f"node {t['node']['state']}, {t['active_alerts']} alerts"
def check_B(ctx):
    m = last_meal(); a = m.get("appetite_g")
    return m.get("status") == "done" and a is not None and 6 <= a <= 24, \
        f"meal {m.get('status')}, camera stop at {m.get('stop_g')} g, appetite {a} g, delivered {m.get('delivered_g')} g ({m.get('end_reason')})"
def check_C(ctx):
    every = alerts()
    fc = [a for a in every if a["kind"] == "forecast"]
    crit = [a for a in every if a["kind"] == "threshold" and a["quantity"] == "do_pct" and a["level"] == "critical"]
    lead = (min(c["opened_at"] for c in crit) - min(f["opened_at"] for f in fc)) if fc and crit else None
    acked = any(a["acknowledged_at"] for a in crit)
    good = lead is not None and lead > 0 and ctx.get("suspended") and acked
    return good, (f"forecast alert {lead:.0f} s (real time) before DO went critical; "
                  if lead is not None else "no forecast-then-critical pair; ") + \
        f"gate suspended: {bool(ctx.get('suspended'))}; acknowledged: {acked}"
def check_D(ctx):
    t = tank(); back = [a for a in alerts(True) if a["kind"] == "threshold" and a["in_range_since"]]
    return t["readings"]["do_pct"]["value"] >= 80, f"DO {t['readings']['do_pct']['value']} %, {len(back)} alert(s) back in range (they clear after 10 min)"
def check_E(ctx):
    d = ctx.get("detect_s")
    return d is not None and d < 3 and tank()["node"]["state"] == "online", \
        f"link loss shown after {d:.1f} s; node online again" if d is not None else "link loss not detected"

def pre_C(ctx):
    if not node_ok() or alerts(True):
        ok(False, "the tank must be healthy with no active alert: ./services.sh start, wait 15 min, then rec C")
        return False
    services("cmd", "drop"); return True
def pre_D(ctx): services("cmd", "fix"); return True
def pre_E(ctx):
    t0 = time.monotonic(); services("link-cut")
    w = wait_for(lambda: not tank()["broker"]["connected"], "server sees the link lost", 20)
    ctx["detect_s"] = None if w is None else time.monotonic() - t0
    return True

def broker_back(ctx):
    if not ctx.get("restarted"):
        services("link-restore"); ctx["restarted"] = True
    return tank()["node"]["state"] == "online"

def gate_suspended(ctx):
    if feeding()["gate"]["decision"] == "suspend":
        ctx["suspended"] = True; return True
    return False

TAKES = {
  "A": dict(scene="03 Live", title="A · A healthy tank, read every few seconds", pre=None,
            steps=[("Live tab. Hold still 4 s on the three readings and the 'Node online' chip.", lambda c: node_ok(), "live")],
            say=["This is tank N1 on the staff phone. Oxygen, temperature and pH, from the tank every minute instead of every two hours."],
            check=check_A),
  "B": dict(scene="04 Meal", title="B · A meal by appetite (camera in shadow mode)", pre=None,
            steps=[("Feeding tab: the gate says Allow. Tap Start a meal, cap 30 g, read the summary, Confirm.", lambda c: last_meal().get("status") in ("feeding", "done"), None),
                   ("Watch the pulses. The camera's stop line appears near 14 g. Wait for the end.", lambda c: last_meal().get("status") == "done", "meal")],
            say=["Before each meal, the gate checks the water. During the meal, the camera scores every feeder pulse.",
                 "Here the fish stopped eating at about 14 grams. In this proof of concept the stop is recorded, not yet applied."],
            check=check_B),
  "C": dict(scene="05 Oxygen drop", title="C · Oxygen failure: warned before the limit", pre=pre_C,
            steps=[("Live tab: DO falls; air boost, then the O2 valve switch on by themselves.", lambda c: tank()["actuators"].get("o2_valve"), None),
                   ("Forecast tab: wait for 'Critical limit in about … min'.", lambda c: has_alert("forecast"), "forecast"),
                   ("Feeding tab: the gate is Suspended, with its reasons.", gate_suspended, "gate"),
                   ("Wait for the red banner (DO under 60 %). Open the bell: the alerts list.", lambda c: has_alert("threshold", "critical"), "alerts"),
                   ("Tap Acknowledge on the critical alert.", lambda c: has_alert("threshold", "critical", acked=True), None)],
            say=["Now the oxygen supply fails. The node reacts first: air boost, then pure oxygen.",
                 "The server sees the trend and warns before the limit, with the time left. Meals are suspended.",
                 "When DO crosses the critical limit, the staff get a red alert and a Telegram message. Unacknowledged, it escalates after 3 minutes."],
            check=check_C),
  "D": dict(scene="06 Recovery", title="D · Back to normal", pre=pre_D,
            steps=[("Live tab: DO climbs back, the valves close by themselves.", lambda c: tank()["readings"]["do_pct"]["value"] >= 80, None)],
            say=["Supply fixed: the water recovers and the node closes the valves. Alerts clear after ten minutes back in range."],
            check=check_D),
  "E": dict(scene="07 Link lost", title="E · Link to the broker cut: the system says it is blind", pre=pre_E,
            steps=[("Live tab: the chip says 'No link to the broker'.", lambda c: not tank()["broker"]["connected"], "broker"),
                   ("(the runner restores the link) The chip goes back to 'Node online'.", broker_back, None)],
            say=["If the network fails, the app says so at once instead of showing old values.",
                 "Meanwhile the node keeps regulating, and the wired fail-safes protect the fish without any software."],
            check=check_E),
}
CARDS = [("01 Title", 6, "Connected Nursery Tank: forecast oxygen, stay safe without software, stop each meal when the fish stop eating."),
         ("02 Problem", 13, "In the nursery, tank N1 is read by hand every two hours. One oxygen failure can kill a batch before the next round."),
         ("08 Proof", 11, "79 automated tests. A lost broker link shown in under a second. The camera catches 96.6 percent of real stops."),
         ("09 Closing", 8, "Software can only add safety. Thank you.")]

async def take(obs, key, rec):
    t = TAKES[key]; ctx = {}
    head(t["title"])
    enter("ready: start the take")
    if obs: await obs.scene(t["scene"])
    if obs and rec: await obs.call("StartRecord"); print(f"   {C['bad']}● REC{C['x']}")
    t0 = time.monotonic()
    if t["pre"] and not t["pre"](ctx):
        if obs and rec: await obs.stop_to(f"take-{key}-failed")
        return False
    say(*t["say"])
    for action, cond, name in t["steps"]:
        do(action)
        if wait_for(lambda: cond(ctx), action.split(":")[0], 1800) is None:
            ok(False, "timed out"); break
        if name:
            input(f"   {C['dim']}[Enter] when the phone shows it (screenshot: {name}){C['x']}"); shot(name)
    enter("end of the take")
    if obs and rec: await obs.stop_to(f"take-{key}")
    good, why = t["check"](ctx)
    ok(good, f"{why} · {time.monotonic() - t0:.0f} s")
    if not good: do("Redo this take: ./record.sh rec " + key)
    return good

async def cards(obs, rec):
    head("Cards (title, problem, proof, closing)")
    for scene, secs, line in CARDS:
        if obs: await obs.scene(scene)
        if obs and rec: await obs.call("StartRecord")
        say(line); time.sleep(secs)
        if obs and rec: await obs.stop_to("card-" + scene.split()[0])

async def main():
    mode = (sys.argv[1:] or ["check"])[0]; only = sys.argv[2].upper() if len(sys.argv) > 2 else None
    if mode not in ("check", "dry", "rec") or (only and only not in TAKES and only != "CARDS"):
        print(__doc__); return
    os.makedirs(VIDEOS, exist_ok=True)
    obs = None
    try: obs = await OBS().__aenter__()
    except Exception as e: print(f"{C['bad']}OBS not reachable ({e.__class__.__name__}): Tools → WebSocket Server Settings → Enable + Apply{C['x']}")
    try:
        ready = await preflight(obs)
        if mode == "check": return
        if not ready and input("\n   Not ready. Continue anyway? [y/N] ").lower() != "y": return
        rec = mode == "rec"
        keys = [only] if only and only != "CARDS" else ([] if only == "CARDS" else list(TAKES))
        results = {k: await take(obs, k, rec) for k in keys}
        if not only or only == "CARDS": await cards(obs, rec)
        head("Summary"); [ok(v, f"take {k}") for k, v in results.items()]
        if rec: dim(f"clips in {VIDEOS}; edit them in Kdenlive (see demo/README.md)")
    finally:
        if obs: await obs.__aexit__()

if __name__ == "__main__":
    try: asyncio.run(main())
    except KeyboardInterrupt: print()
