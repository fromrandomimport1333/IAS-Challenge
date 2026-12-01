# Demo video kit

A 2:30 demo of the Connected Nursery Tank: the real server and the real staff app on a real phone, with the simulated tank playing the water in real time (waits are cut in the edit). The runner drives each take, switches OBS, records one file per take, checks the result through the API, and saves phone screenshots for the README.

| File | What it is |
|---|---|
| `services.sh` | Starts the demo: link relay :1885 → system Mosquitto :1883, server :8000 with a fresh database, simulated tank |
| `record.sh` / `record.py` | The runner: `check`, `dry`, `rec`, `rec C` |
| `link.py` | TCP relay between the server and the broker; cutting it is take E |
| `overlays/make_overlays.py` | Renders the cards in `overlays/*.png` (headless Chrome) |
| `make_obs_scenes.py` | Builds `NurseryTank_Demo.json`, the OBS scene collection |
| `phone_row.py` | Turns the saved phone screenshots into `docs/assets/app-screens.png` for the README |

## 0. The runner

| Command | What it does |
|---|---|
| `./services.sh start` | Fresh tank and login. **Wait 15 minutes** before recording: the forecast's trend window |
| `./record.sh check` | Pre-flight: server, broker link, tank online, forecast ready, no alert, phone on adb, scrcpy, OBS collection, 1080p, window picked. Prints the phone login |
| `./record.sh dry` | Every take for real, checked through the API, screenshots saved to `docs/assets/app/`, **nothing recorded** |
| `./record.sh rec` | Same, and OBS records each take to `~/Videos/NurseryTank/take-A.mp4` … and the cards to `card-01.mp4` … |
| `./record.sh rec C` | Redo one take (`A` to `E`, or `cards`) |
| `./services.sh cmd drop` | Live command to the simulated tank: `drop`, `fix`, `hot`, `cool` (also handy during the live pitch) |

Takes run in order: B needs healthy water, D follows C, and C needs a tank with no active alert. To redo C, run `./services.sh start` again and wait 15 minutes.

## 1. Storyboard (2:30)

| Time | OBS scene (key) | On screen / what you do | Voice-over |
|---|---|---|---|
| 0:00–0:06 | **01 Title** (F1) | Title card | "Connected Nursery Tank: forecast oxygen, stay safe without software, stop each meal when the fish stop eating." |
| 0:06–0:19 | **02 Problem** (F2) | Problem card | "In the nursery, tank N1 is read by hand every two hours. One oxygen failure can kill a batch before the next round." |
| 0:19–0:31 | **03 Live** (F3) | Take A: Live tab, three readings, Node online | "This is tank N1 on the staff phone. Oxygen, temperature and pH, from the tank every minute instead of every two hours." |
| 0:31–1:00 | **04 Meal** (F4) | Take B: Feeding tab → Start a meal, 30 g → Confirm → pulses, stop line near 14 g | "Before each meal, the gate checks the water. During the meal, the camera scores every feeder pulse. Here the fish stopped eating at about 14 grams. In this proof of concept the stop is recorded, not yet applied." |
| 1:00–1:45 | **05 Oxygen drop** (F5), `cut` badge on | Take C: Live (valves switch on) → Forecast ("Critical limit in about … min") → Feeding (Suspended) → bell → Acknowledge | "Now the oxygen supply fails. The node reacts first: air boost, then pure oxygen. The server sees the trend and warns before the limit, with the time left. Meals are suspended. When DO crosses the critical limit, the staff get a red alert and a Telegram message. Unacknowledged, it escalates after 3 minutes." |
| 1:45–1:55 | **06 Recovery** (F6) | Take D: Live tab, DO climbs, valves close | "Supply fixed: the water recovers and the node closes the valves. Alerts clear after ten minutes back in range." |
| 1:55–2:12 | **07 Link lost** (F7) | Take E: chip "No link to the broker", then back to "Node online" | "If the network fails, the app says so at once instead of showing old values. Meanwhile the node keeps regulating, and the wired fail-safes protect the fish without any software." |
| 2:12–2:23 | **08 Proof** (F8) | Proof card | "79 automated tests. A lost broker link shown in under a second. The camera catches 96.6 percent of real stops." |
| 2:23–2:30 | **09 Closing** (F9) | Closing card | "Software can only add safety. Thank you." |

Every take card says "Simulated tank in real time, waits cut · real server · real app on a real phone". Take C lasts about 15 real minutes (the oxygen falls at real speed); keep the forecast line, the gate and the red banner, cut the rest. Show the `cut` badge (eye icon in OBS) on any clip where you cut waiting time.

## 2. Before recording (once)

**Machine**
- [ ] Do Not Disturb on the laptop and the phone; close Messenger, Spotify and Telegram desktop.
- [ ] `sudo apt install mosquitto` (it runs as a service on :1883). The demo never starts or stops it, because Ubuntu's AppArmor profile blocks that.
- [ ] Laptop and phone on the same Wi-Fi.

**Phone**
- [ ] USB debugging on, phone plugged in: `adb devices` lists it.
- [ ] The app installed (see `app/README.md`). After `./services.sh start`, log in with the address, e-mail and password that `./record.sh check` prints.
- [ ] Mirror it: `scrcpy --window-title 'Phone · Nursery Tank' --show-touches --stay-awake --no-audio`.

**OBS**
1. `python3 demo/overlays/make_overlays.py` then `python3 demo/make_obs_scenes.py` (only after changing a card).
2. Scene Collection → **Import** → `demo/NurseryTank_Demo.json` → switch to "Nursery Tank Demo".
3. Double-click **Phone · scrcpy** and pick the scrcpy window (Wayland asks once).
4. Settings → Video: base and output **1920×1080**, 30 fps. Output: "Indistinguishable quality", Hybrid MP4.
5. Tools → WebSocket Server Settings → **Enable** (the runner reads the password from OBS's config and never prints it).
6. The mic has noise suppression, a compressor and a limiter. Or record the voice afterwards over the edit.

## 3. Record
```bash
./services.sh start      # then wait 15 min
./record.sh check        # all ✔
./record.sh dry          # rehearsal; also saves the phone screenshots
./services.sh start      # fresh tank again, wait 15 min
./record.sh rec
```

## 4. Edit (Kdenlive)
1. Clips in storyboard order. In take C, cut the waiting between the steps and turn on the `cut` badge for that clip.
2. Never cut inside the forecast line ("Critical limit in about … min"), the gate reasons or the red banner: those are what the jury must read.
3. Subtitles: one line per voice-over sentence.
4. Export MP4 H.264 1080p 30 fps, check the length, and watch it once from start to end.

Quick speed-up for one clip: `ffmpeg -i take-B.mp4 -filter:v "setpts=PTS/2" -an take-B-x2.mp4`.

## Honest by design
- The water is simulated, at real speed; everything else is the real code: server, alerts, forecast, gate, app. (A sped-up tank would distort the forecast, which works in real minutes.)
- Camera stops are in shadow mode, as in the report: recorded, not applied.
- The runner checks each take through the API (✔/✘), so a take that did not really happen does not pass.
