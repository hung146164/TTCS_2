#!/usr/bin/env bash
set -euo pipefail

mkdir -p /root/.android /adb-keys

# 1. Share a deterministic ADB keypair with the orchestrator web container (uid=1000)
if [ ! -f /adb-keys/adbkey ] || [ ! -f /adb-keys/adbkey.pub ]; then
  echo "[android-emulator] Generating shared ADB keypair in /adb-keys..."
  adb keygen /adb-keys/adbkey
fi
chmod 644 /adb-keys/adbkey /adb-keys/adbkey.pub
cp -f /adb-keys/adbkey /root/.android/adbkey
cp -f /adb-keys/adbkey.pub /root/.android/adbkey.pub
chmod 600 /root/.android/adbkey
chmod 644 /root/.android/adbkey.pub

# 2. Forward internal Docker network :5556 -> emulator ADB :5555
echo "[android-emulator] Starting socat TCP proxy 0.0.0.0:5556 -> 127.0.0.1:5555"
socat TCP-LISTEN:5556,bind=0.0.0.0,fork,reuseaddr TCP:127.0.0.1:5555 &
SOCAT_PID=$!

# 3. Background post-boot helper: disable animations & keep screen awake for crisp QA screenshots
(
  for _ in $(seq 1 90); do
    if adb -s emulator-5554 shell getprop sys.boot_completed 2>/dev/null | tr -d '\r' | grep -qx '1'; then
      echo "[android-emulator] Boot completed! Tuning display/animations for QA..."
      adb -s emulator-5554 shell settings put global window_animation_scale 0 || true
      adb -s emulator-5554 shell settings put global transition_animation_scale 0 || true
      adb -s emulator-5554 shell settings put global animator_duration_scale 0 || true
      adb -s emulator-5554 shell settings put system screen_off_timeout 1800000 || true
      adb -s emulator-5554 shell input keyevent 82 || true
      adb -s emulator-5554 shell wm dismiss-keyguard || true
      echo "[android-emulator] Ready for ADB QA on port 5556 (ABIs: $(adb -s emulator-5554 shell getprop ro.product.cpu.abilist | tr -d '\r'))"
      break
    fi
    sleep 2
  done
) &

# 4. Determine KVM acceleration
ACCEL_ARGS=()
if [ -e /dev/kvm ] && [ -r /dev/kvm ] && [ -w /dev/kvm ]; then
  echo "[android-emulator] KVM acceleration ENABLED (/dev/kvm)"
else
  echo "[android-emulator] WARNING: /dev/kvm not accessible — falling back to software emulation"
  ACCEL_ARGS+=("-no-accel")
fi

trap 'kill "$SOCAT_PID" 2>/dev/null || true' EXIT

exec emulator \
  -avd qa_pixel \
  -no-window \
  -no-boot-anim \
  -gpu swiftshader_indirect \
  -memory "${EMULATOR_MEMORY_MB:-2048}" \
  -cores "${EMULATOR_CORES:-3}" \
  -ports 5554,5555 \
  -no-snapshot-save \
  -no-metrics \
  "${ACCEL_ARGS[@]}"
