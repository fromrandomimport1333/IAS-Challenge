"""Renders the demo video overlays to PNG with headless Chrome:  python3 demo/overlays/make_overlays.py

Full cards are 1920x1080. Take cards are 1000x900 and sit right of the phone in OBS. Every number on
the proof card comes from the Phase 2 report (docs/TSYP14_Phase2_Report_Connected_Nursery_Tank.pdf).
"""
import os, shutil, subprocess, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CHROME = shutil.which("google-chrome") or shutil.which("chromium") or "google-chrome"

CSS = """<style>
*{box-sizing:border-box;margin:0} html,body{overflow:hidden}
body{font-family:'Ubuntu Sans','Inter','Helvetica Neue',Arial,sans-serif;color:#e7f1ef;background:#0d3b3a}
.waves{position:absolute;left:0;right:0;bottom:0;height:200px;background:
  radial-gradient(120% 80px at 50% 0,transparent 60%,#0d5c5833 61%) 0 0/480px 120px repeat-x,
  linear-gradient(#0d3b3a00,#0d5c5866)}
.center{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center;padding:0 160px}
.k{font-size:24px;letter-spacing:5px;color:#8fc9c2;font-weight:700}
.m{color:#8fc9c2} .w{color:#f0b24a} .r{color:#ff7a6b} .g{color:#7fe0a0}
.card{position:absolute;inset:0;padding:64px 70px;border-radius:28px;background:#0f4544;border:2px solid #1e6a66}
.card h1{font-size:54px;line-height:1.12;margin:18px 0 30px;font-weight:800;color:#fff}
.card li{font-size:31px;line-height:1.45;margin:0 0 18px 0;list-style:none;padding-left:44px;position:relative}
.card li:before{content:'';position:absolute;left:4px;top:15px;width:16px;height:16px;border-radius:50%;background:#8fc9c2}
.foot{position:absolute;left:70px;right:70px;bottom:46px;font-size:21px;color:#8fc9c2;border-top:1px solid #1e6a66;padding-top:18px}
.badge{position:absolute;inset:0;border-radius:0;background:#f0b24a;color:#0d3b3a;font-weight:800;font-size:24px;display:flex;align-items:center;justify-content:center}
</style>"""
FOOT = '<div class="foot">Simulated tank in real time, waits cut · real server · real app on a real phone</div>'

def take(letter, title, points):
    lis = "".join(f"<li>{p}</li>" for p in points)
    return (1000, 900, f'<div class="card"><div class="k">TAKE {letter}</div><h1>{title}</h1><ul>{lis}</ul>{FOOT}</div>')

ASSETS = {
    "bg": (1920, 1080, '<div class="waves"></div>'),
    "title": (1920, 1080, '''<div class="waves"></div><div class="center">
        <div class="k">IEEE IAS TSYP14 · TECHNICAL CHALLENGE</div>
        <div style="font-size:112px;font-weight:800;color:#fff;margin-top:26px;letter-spacing:-2px">Connected Nursery Tank</div>
        <div style="font-size:38px;margin-top:22px">Forecast oxygen. Stay safe without software.<br>Stop each meal when the fish stop eating.</div>
        <div class="m" style="font-size:24px;margin-top:60px">Industrial partner: Aquaculture Tunisienne · nursery tank N1</div></div>'''),
    "problem": (1920, 1080, '''<div class="waves"></div><div class="center">
        <div class="k">THE PROBLEM · TANK N1 TODAY</div>
        <div style="font-size:58px;font-weight:800;line-height:1.25;margin-top:30px;color:#fff">The water is read by hand <span class="w">every 2 hours</span>.<br>
        One oxygen failure can kill a batch <span class="r">before the next round</span>.</div>
        <div style="font-size:32px;margin-top:44px">Up to 500 kg of juveniles per tank · meals on a fixed plan · leftovers never checked</div>
        <div class="m" style="font-size:21px;margin-top:60px">July 2024: one oxygen-supply failure killed about 200,000 juvenile fish on a Norwegian farm (Salmon Business)</div></div>'''),
    "cap-A": take("A", "A healthy tank, read every few seconds",
                  ["DO, temperature and pH from the tank node", "Colour per level: ok, warning, critical",
                   "Node online: the server heard it in the last 3 min", "<b>1,440 readings a day</b> instead of at most 12"]),
    "cap-B": take("B", "A meal by appetite",
                  ["The gate checks the water before the meal", "The camera scores every feeder pulse",
                   "Fish stop eating near <b>14 g</b>: that is the appetite", "Shadow mode: the stop is recorded, not yet applied"]),
    "cap-C": take("C", "Oxygen failure: <span class='w'>warned before</span> the limit",
                  ["The node reacts first: air boost, then pure O₂", "Forecast: <b>time left</b> before the critical limit",
                   "Meals suspended by the feeding gate", "Critical alert in the app and on Telegram; escalates after 3 min"]),
    "cap-D": take("D", "Back to normal",
                  ["Supply fixed: DO climbs back", "The node closes the valves by itself",
                   "Alerts clear after 10 min back in range"]),
    "cap-E": take("E", "Link lost: the system <span class='r'>says it is blind</span>",
                  ["The server's link to the broker is cut", "The app shows <b>No link to the broker</b> at once, not old values",
                   "Meanwhile the node regulates alone", "Wired fail-safes protect the fish with no software"]),
    "proof": (1920, 1080, '''<div class="waves"></div><div class="center" style="padding:0 220px">
        <div class="k">MEASURED, NOT CLAIMED</div>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:34px 70px;margin-top:46px;text-align:left;font-size:31px;line-height:1.35">
          <div><div style="font-size:64px;font-weight:800;color:#fff">79</div>automated tests, end to end with a real broker</div>
          <div><div style="font-size:64px;font-weight:800;color:#fff">&lt; 1 s</div>to show a lost broker; 30.4 s for a frozen link</div>
          <div><div style="font-size:64px;font-weight:800;color:#fff">96.6 %</div>of real meal stops caught by the camera model</div>
          <div><div style="font-size:64px;font-weight:800;color:#fff">+10.5 %</div>DO forecast vs persistence at 30 min</div>
        </div>
        <div class="m" style="font-size:22px;margin-top:56px">Vision and forecast tested on sessions and periods never seen in training · details in the Phase 2 report</div></div>'''),
    "closing": (1920, 1080, '''<div class="waves"></div><div class="center">
        <div style="font-size:84px;font-weight:800;color:#fff">Software can only add safety.</div>
        <div style="font-size:34px;margin-top:30px">Next: real probes on a fishless tank, then shadow mode on N1 with the biologist.</div>
        <div class="m" style="font-size:28px;margin-top:70px">github.com/fromrandomimport1333/IAS-Challenge</div></div>'''),
    "cut": (300, 60, '<div class="badge">waits cut · edited</div>'),
}

def render(name, w, h, body):
    with tempfile.NamedTemporaryFile("w", suffix=".html", delete=False) as f:
        f.write(f'<!doctype html><html><head><meta charset="utf-8">{CSS}</head><body style="width:{w}px;height:{h}px;position:relative">{body}</body></html>')
    out = os.path.join(HERE, f"{name}.png")
    subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
                    f"--window-size={w},{h}", f"--screenshot={out}", "file://" + f.name],
                   check=True, capture_output=True)
    os.unlink(f.name)
    print("wrote", os.path.relpath(out))

if __name__ == "__main__":
    for name, (w, h, body) in ASSETS.items():
        render(name, w, h, body)
