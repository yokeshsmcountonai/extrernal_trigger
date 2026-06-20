# Raspberry Pi 4 — frame capture script (XTR hardware trigger mode)
# Timing is driven by the Pico 2 sending 1ms pulses to the camera XTR pin.
#
# REQUIRED in /boot/firmware/config.txt (already applied):
#   camera_auto_detect=0
#   dtoverlay=imx296,sync-sink,always-on
#
# Run with:   python3 rpi_capture.py
#
# Requires picamera2: sudo apt install python3-picamera2

import time
import os
import csv

LOG_DIR    = "/home/edgecam/captures"
RESOLUTION = (1456, 1088)
LOG_FILE   = os.path.join(LOG_DIR, "frame_log.csv")
TARGET_MS  = 50.0   # expected interval from Pico (20fps = 50ms)
LATE_MS    = 10.0   # flag as LATE if interval exceeds TARGET + this

os.makedirs(LOG_DIR, exist_ok=True)

try:
    from picamera2 import Picamera2
except ImportError:
    raise SystemExit("ERROR: install picamera2 before running:  sudo apt install python3-picamera2")

print("Mode         : XTR hardware trigger  (Pico -> camera XTR pin)")
print("Log file     :", LOG_FILE)
print("Resolution   : {}x{}".format(*RESOLUTION))
print("Expected fps : {:.0f}  ({:.0f}ms interval from Pico)".format(1000/TARGET_MS, TARGET_MS))
print()

# ---- initialise camera ----
print("[INIT] Starting camera...")
cam = Picamera2()

# print sensor modes so we know what's available
print("[INIT] Sensor modes available:")
fastest_mode = None
for i, mode in enumerate(cam.sensor_modes):
    fps  = mode.get("fps", 0)
    size = mode.get("size", ("?", "?"))
    print("  [{}] {}x{}  fps={:.1f}  crop={}".format(
        i, size[0], size[1], fps, mode.get("crop_limits", "?")))
    if fastest_mode is None or fps > cam.sensor_modes[fastest_mode].get("fps", 0):
        fastest_mode = i

best = cam.sensor_modes[fastest_mode]
print("[INIT] Selected mode [{}]: {}x{}  fps={:.1f}".format(
    fastest_mode, best["size"][0], best["size"][1], best.get("fps", 0)))

cam.configure(cam.create_video_configuration(
    sensor={"output_size": best["size"], "bit_depth": best.get("bit_depth", 10)},
    main={"size": RESOLUTION, "format": "RGB888"},
    raw={"size": best["size"]},   # raw stream bypasses ISP — much faster grab
))
print("[INIT] Camera configured — trigger mode, raw+RGB streams")
cam.start()

# In trigger mode the Pico controls frame duration — set limits wide so the
# driver does not time out waiting between pulses.
# AeEnable=True so auto-exposure adapts to lighting automatically.
cam.set_controls({
    "FrameDurationLimits": (1000, 1000000),   # 1ms – 1s, Pico decides actual interval
    "AeEnable": True,
})

print("[INIT] Waiting for first XTR pulse from Pico...")

# ---- verify what the sensor settled on ----
init_req = cam.capture_request()   # blocks until first trigger pulse arrives
settled  = init_req.get_metadata()
init_req.release()
print("[INIT] First trigger received.")
print("[INIT] Sensor ExposureTime  : {}us".format(settled.get("ExposureTime", "?")))
print("[INIT] Sensor FrameDuration : {}us".format(settled.get("FrameDuration", "?")))
print("[INIT] Sensor AnalogueGain  : {}".format(settled.get("AnalogueGain", "?")))
print("[INIT] Camera ready\n")

def capture():
    t_grab_start = time.monotonic()
    request = cam.capture_request()   # pulls next completed frame in queue order — no skipping
    t_grab_end = time.monotonic()

    arr  = request.make_array("raw")
    meta = request.get_metadata()
    request.release()

    sensor_ts_ns  = meta.get("SensorTimestamp", 0)
    read_ns       = time.monotonic_ns()
    buffer_age_ms = (read_ns - sensor_ts_ns) / 1_000_000 if sensor_ts_ns else 0.0

    grab_ms = (t_grab_end - t_grab_start) * 1000
    size_kb = arr.nbytes / 1024
    return grab_ms, buffer_age_ms, size_kb

def release():
    cam.stop()

# ---- open CSV log ----
log_f = open(LOG_FILE, "w", newline="")
log_w = csv.writer(log_f)
log_w.writerow(["frame", "epoch", "buffer_age_ms", "grab_ms", "sleep_ms", "total_ms", "interval_ms", "size_kb", "status"])

_acc = {"buffer": 0.0, "grab": 0.0, "sleep": 0.0, "total": 0.0, "interval": 0.0, "count": 0}

print("{:<8}  {:>7}  {:>12}  {:>9}  {:>9}  {:>10}  {:>10}  {:>9}".format(
    "frame", "KB", "buffer_age", "grab_ms", "sleep_ms", "total_ms", "interval_ms", "status"))
print("-" * 95)

frame        = 0
t_loop_start = time.monotonic()

try:
    while True:
        t0 = time.monotonic()
        interval_ms  = (t0 - t_loop_start) * 1000 if frame > 0 else 0.0
        t_loop_start = t0

        grab_ms, buffer_age_ms, size_kb = capture()

        total_ms = grab_ms   # no disk write in trigger mode
        sleep_ms = 0.0       # hardware trigger paces the loop, no software sleep needed

        # status based on actual interval from Pico
        if frame == 0:
            status = "OK"
        elif interval_ms > TARGET_MS + LATE_MS:
            status = "LATE {:.1f}ms".format(interval_ms - TARGET_MS)
        elif interval_ms < TARGET_MS - LATE_MS:
            status = "FAST {:.1f}ms".format(TARGET_MS - interval_ms)
        else:
            status = "OK"

        print("{:<8}  {:>6.1f}K  {:>10.2f}ms  {:>7.2f}ms  {:>7.2f}ms  {:>8.2f}ms  {:>9.2f}ms  {}".format(
            frame, size_kb, buffer_age_ms, grab_ms, sleep_ms, total_ms, interval_ms, status))

        log_w.writerow([
            frame,
            "{:.6f}".format(time.time()),
            "{:.2f}".format(buffer_age_ms),
            "{:.2f}".format(grab_ms),
            "{:.2f}".format(sleep_ms),
            "{:.2f}".format(total_ms),
            "{:.2f}".format(interval_ms),
            "{:.1f}".format(size_kb),
            status
        ])
        log_f.flush()

        _acc["buffer"]   += buffer_age_ms
        _acc["grab"]     += grab_ms
        _acc["sleep"]    += sleep_ms
        _acc["total"]    += total_ms
        _acc["interval"] += interval_ms
        _acc["count"]    += 1

        frame += 1

        if frame % 20 == 0:
            n = _acc["count"]
            print()
            print("  [avg/20]  buffer={:.2f}ms  grab={:.2f}ms  sleep={:.2f}ms  total={:.2f}ms  interval={:.2f}ms  ({} frames)".format(
                _acc["buffer"]   / n,
                _acc["grab"]     / n,
                _acc["sleep"]    / n,
                _acc["total"]    / n,
                _acc["interval"] / n,
                n))
            print()
            _acc = {"buffer": 0.0, "grab": 0.0, "sleep": 0.0, "total": 0.0, "interval": 0.0, "count": 0}

except KeyboardInterrupt:
    log_f.close()
    release()
    print("\nStopped.  {} frames captured.".format(frame))
    print("Timing log : {}".format(LOG_FILE))
