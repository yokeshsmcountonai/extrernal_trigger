

# Raspberry Pi — camera capture at 16fps with threaded image saving
# Camera is hardware-triggered by Pico GP4 via XTR pin; Pi captures in a timed loop
#
# Run: python3 pi_capture.py

import os
import threading
import queue
import time
import signal
from datetime import datetime

import csv
from datetime import timezone, timedelta
from picamera2 import Picamera2
from PIL import Image

IST = timezone(timedelta(hours=5, minutes=30))

# ── config ──────────────────────────────────────────────────────────────────
FPS           = 16
INTERVAL      = 1.0 / FPS          # 62.5 ms
SAVE_DIR      = "captures"
QUEUE_MAXSIZE = 200                 # max buffered frames before dropping
NUM_WORKERS   = 2                   # parallel saver threads
# ────────────────────────────────────────────────────────────────────────────

save_queue  = queue.Queue(maxsize=QUEUE_MAXSIZE)
stop_event  = threading.Event()
frame_lock  = threading.Lock()

stats = {
    "captured": 0,
    "saved":    0,
    "dropped":  0,
}


def setup_output_dir():
    ts  = datetime.now().strftime("%Y%m%d_%H%M%S")
    out = os.path.join(SAVE_DIR, ts)
    os.makedirs(out, exist_ok=True)
    return out, ts


def open_csv_log(out_dir: str, session_ts: str):
    path   = os.path.join(out_dir, f"capture_log_{session_ts}.csv")
    f      = open(path, "w", newline="")
    writer = csv.writer(f)
    writer.writerow(["timestamp", "fps", "total_captured", "total_saved", "dropped"])
    return f, writer


def save_worker(worker_id: int):
    """Pull (frame, path) from queue, create per-second folder if needed, write JPEG."""
    while not stop_event.is_set() or not save_queue.empty():
        try:
            item = save_queue.get(timeout=0.5)
        except queue.Empty:
            continue
        frame, path = item
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            Image.fromarray(frame).save(path, quality=95)
            with frame_lock:
                stats["saved"] += 1
        except Exception as e:
            print(f"[worker-{worker_id}] save error: {e}")
        finally:
            save_queue.task_done()


def fps_monitor(csv_writer):
    last_captured = 0
    last_time     = time.monotonic()
    while not stop_event.is_set():
        time.sleep(1.0)
        now       = time.monotonic()
        elapsed   = now - last_time
        with frame_lock:
            c = stats["captured"]
            d = stats["dropped"]
        fps = (c - last_captured) / elapsed
        print(
            f"fps={fps:.1f}  total={c}  saved={stats['saved']}"
            f"  dropped={d}"
        )
        csv_writer.writerow([
            datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            round(fps, 1),
            c,
            stats["saved"],
            d,
        ])
        last_captured = c
        last_time     = now


def shutdown(_signum, _frame):
    print("\nShutting down...")
    stop_event.set()


def main():
    signal.signal(signal.SIGINT,  shutdown)
    signal.signal(signal.SIGTERM, shutdown)

    out_dir, session_ts = setup_output_dir()
    csv_file, csv_writer = open_csv_log(out_dir, session_ts)
    print(f"Saving to: {out_dir}")
    print(f"FPS={FPS}  workers={NUM_WORKERS}  queue={QUEUE_MAXSIZE}")

    # start saver threads
    workers = []
    for i in range(NUM_WORKERS):
        t = threading.Thread(target=save_worker, args=(i,), daemon=True)
        t.start()
        workers.append(t)

    # start fps monitor thread
    mon = threading.Thread(target=fps_monitor, args=(csv_writer,), daemon=True)
    mon.start()

    # setup camera
    camera = Picamera2()
    config = camera.create_still_configuration(
        main={"size": (1920, 1080), "format": "RGB888"},
        buffer_count=4,
    )
    camera.configure(config)
    camera.start()
    time.sleep(1.0)     # warm-up

    print(f"Capturing at {FPS}fps (timed loop, camera triggered by Pico XTR)...")

    frame_in_sec    = 0
    current_sec     = int(time.time())
    current_sec_str = datetime.fromtimestamp(current_sec, tz=IST).strftime("%H-%M-%S")
    next_tick       = time.monotonic()

    while not stop_event.is_set():
        next_tick += INTERVAL

        frame = camera.capture_array()

        # check if we've crossed into a new second
        now_sec = int(time.time())
        if now_sec != current_sec:
            current_sec  = now_sec
            frame_in_sec = 0
            current_sec_str = datetime.fromtimestamp(current_sec, tz=IST).strftime("%H-%M-%S")

        frame_in_sec += 1

        # path: captures/<session>/<HH-MM-SS_IST>/frame_01.jpg … frame_16.jpg
        sec_dir = os.path.join(out_dir, current_sec_str)
        path    = os.path.join(sec_dir, f"frame_{frame_in_sec:02d}.jpg")

        with frame_lock:
            stats["captured"] += 1

        try:
            save_queue.put_nowait((frame, path))
        except queue.Full:
            with frame_lock:
                stats["dropped"] += 1
            print(f"WARNING: dropped frame {current_sec}/{frame_in_sec:02d} (queue full)")

        sleep = next_tick - time.monotonic()
        if sleep > 0:
            time.sleep(sleep)

    # graceful shutdown
    csv_file.close()
    camera.stop()
    print("Waiting for queue to flush...")
    save_queue.join()
    stop_event.set()

    for t in workers:
        t.join(timeout=5)

    print(
        f"Done — captured={stats['captured']}  "
        f"saved={stats['saved']}  dropped={stats['dropped']}"
    )


if __name__ == "__main__":
    main()
