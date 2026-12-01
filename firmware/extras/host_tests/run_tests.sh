#!/bin/sh
# Runs the firmware logic on a PC (g++) against mocks of the ESP32, WiFi,
# PubSubClient and DS18B20 APIs. Needs ArduinoJson 7: PlatformIO downloads it
# on the first build, or point ARDUINOJSON at its src folder.
set -e
HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$HERE/../.." && pwd)
AJ=${ARDUINOJSON:-$ROOT/.pio/libdeps/esp32-s3-devkitc-1/ArduinoJson/src}
TMP=$(mktemp -d)
cp "$ROOT/include/secrets_example.h" "$TMP/secrets.h"
mkdir -p "$TMP/ban"
sed 's/BAN_BOTH_VALVES_OPEN = false/BAN_BOTH_VALVES_OPEN = true/' "$ROOT/include/config.h" > "$TMP/ban/config.h"
SRCS="$HERE/test_main.cpp $ROOT/src/main.cpp $ROOT/src/sensors.cpp $ROOT/src/valves.cpp $ROOT/src/mqtt_client.cpp"
FLAGS="-std=gnu++11 -O1 -Wall -Wextra -Wno-unused-parameter -I $HERE/mocks -I $TMP -I $AJ -I $ROOT/src"
g++ $FLAGS -I "$ROOT/include" $SRCS -o "$TMP/fwtest"
g++ $FLAGS -I "$TMP/ban" -I "$ROOT/include" $SRCS -o "$TMP/fwtest_ban"
status=0
for s in boot command validation hardcap broker wifi rollover faults cadence; do
  "$TMP/fwtest" "$s" || status=1
done
"$TMP/fwtest_ban" interlock || status=1
rm -rf "$TMP"
[ $status -eq 0 ] && echo "all scenarios passed" || echo "some scenarios FAILED"
exit $status
