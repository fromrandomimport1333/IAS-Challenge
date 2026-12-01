"""Builds NurseryTank_Demo.json, an OBS 32 scene collection (Scene Collection → Import).

  python3 demo/make_obs_scenes.py

Images come from demo/overlays/ (python3 demo/overlays/make_overlays.py). The phone is a PipeWire
window capture of the scrcpy window: double-click "Phone · scrcpy" in OBS once and pick that window.
Hotkeys F1 to F9 select the scenes in storyboard order.
"""
import copy, json, os, uuid

HERE = os.path.dirname(os.path.abspath(__file__))
OVER = os.path.join(HERE, "overlays")
REF = os.path.expanduser("~/.config/obs-studio/basic/scenes/NADHIR_Demo.json")  # format reference (same OBS build)
ref = json.load(open(REF))
CANVAS = [s for s in ref["sources"] if s["id"] == "scene"][0]["canvas_uuid"]
U = lambda: str(uuid.uuid4())
BASE = {"prev_ver": 536936448, "mixers": 0, "sync": 0, "flags": 0, "volume": 1.0, "balance": 0.5, "enabled": True, "muted": False,
        "push-to-mute": False, "push-to-mute-delay": 0, "push-to-talk": False, "push-to-talk-delay": 0, "hotkeys": {},
        "deinterlace_mode": 0, "deinterlace_field_order": 0, "monitoring_type": 0, "private_settings": {}}
sources, by_name = [], {}

def src(name, sid, settings, vid=None, **extra):
    s = {**copy.deepcopy(BASE), "name": name, "uuid": U(), "id": sid, "versioned_id": vid or sid, "settings": settings, **extra}
    sources.append(s); by_name[name] = s; return s

IMAGES = ["bg", "title", "problem", "cap-A", "cap-B", "cap-C", "cap-D", "cap-E", "proof", "closing", "cut"]
for n in IMAGES:
    src(f"img · {n}", "image_source", {"file": os.path.join(OVER, f"{n}.png"), "unload": False, "linear_alpha": True})
src("Phone · scrcpy", "pipewire-window-capture-source", {"ShowCursor": False, "RestoreToken": ""})

def item(name, i, x=0, y=0, w=None, h=None, visible=True):
    return {"name": name, "source_uuid": by_name[name]["uuid"], "visible": visible, "locked": False, "rot": 0.0,
            "scale_ref": {"x": 1920.0, "y": 1080.0}, "align": 5, "bounds_type": 2 if w else 0, "bounds_align": 0, "bounds_crop": False,
            "crop_left": 0, "crop_top": 0, "crop_right": 0, "crop_bottom": 0, "id": i, "group_item_backup": False,
            "pos": {"x": float(x), "y": float(y)}, "pos_rel": {"x": (x - 960) / 540, "y": (y - 540) / 540},
            "scale": {"x": 1.0, "y": 1.0}, "scale_rel": {"x": 1.0, "y": 1.0},
            "bounds": {"x": float(w or 0), "y": float(h or 0)}, "bounds_rel": {"x": (w or 0) / 540, "y": (h or 0) / 540},
            "scale_filter": "lanczos", "blend_method": "default", "blend_type": "normal",
            "show_transition": {"duration": 300}, "hide_transition": {"duration": 300}, "private_settings": {}}

PHONE = dict(x=160, y=30, w=560, h=1020)   # portrait phone, fitted inside this box
CARD = dict(x=800, y=90)                   # 1000x900 take card, right of the phone
CUT = dict(x=1590, y=26)                   # "waits cut · edited" badge, hidden by default

def take_scene(letter):
    return [("img · bg", {}, {}), ("Phone · scrcpy", PHONE, {}), (f"img · cap-{letter}", CARD, {}), ("img · cut", CUT, {"visible": False})]

SCENES = [  # (name, F-key, items); names must match demo/record.py
    ("01 Title", 1, [("img · title", {}, {})]),
    ("02 Problem", 2, [("img · problem", {}, {})]),
    ("03 Live", 3, take_scene("A")),
    ("04 Meal", 4, take_scene("B")),
    ("05 Oxygen drop", 5, take_scene("C")),
    ("06 Recovery", 6, take_scene("D")),
    ("07 Link lost", 7, take_scene("E")),
    ("08 Proof", 8, [("img · proof", {}, {})]),
    ("09 Closing", 9, [("img · closing", {}, {})]),
]
order = []
for name, key, items in SCENES:
    its = [item(s, i + 1, **lay, **ex) for i, (s, lay, ex) in enumerate(items)]
    hot = {"OBSBasic.SelectScene": [{"key": f"OBS_KEY_F{key}"}]}
    for it in its:
        hot[f"libobs.show_scene_item.{it['id']}"] = []; hot[f"libobs.hide_scene_item.{it['id']}"] = []
    s = src(name, "scene", {"id_counter": len(its), "custom_size": False, "items": its}, canvas_uuid=CANVAS)
    s["hotkeys"] = hot
    order.append({"name": name})

mic = copy.deepcopy(ref["AuxAudioDevice1"]); mic.update(muted=False, uuid=U())
mic["filters"] = [
    {**copy.deepcopy(BASE), "name": "Noise suppression", "uuid": U(), "id": "noise_suppress_filter", "versioned_id": "noise_suppress_filter_v2", "settings": {"method": "rnnoise"}},
    {**copy.deepcopy(BASE), "name": "Compressor", "uuid": U(), "id": "compressor_filter", "versioned_id": "compressor_filter", "settings": {"ratio": 4.0, "threshold": -18.0, "output_gain": 4.0}},
    {**copy.deepcopy(BASE), "name": "Limiter", "uuid": U(), "id": "limiter_filter", "versioned_id": "limiter_filter", "settings": {"threshold": -3.0}},
]
desk = copy.deepcopy(ref["DesktopAudioDevice1"]); desk.update(muted=True, uuid=U())
out = {k: copy.deepcopy(v) for k, v in ref.items() if k not in ("sources", "groups", "scene_order", "name")}
out.update(name="Nursery Tank Demo", DesktopAudioDevice1=desk, AuxAudioDevice1=mic, sources=sources, groups=[], scene_order=order,
           current_scene=order[0]["name"], current_program_scene=order[0]["name"], current_transition="Fade", transition_duration=400,
           saved_projectors=[], resolution={"x": 1920, "y": 1080})
path = os.path.join(HERE, "NurseryTank_Demo.json")
json.dump(out, open(path, "w"), indent=1, ensure_ascii=False)
print("wrote", os.path.relpath(path), len(sources), "sources")
