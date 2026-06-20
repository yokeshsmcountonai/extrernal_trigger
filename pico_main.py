# Pico 2 (RP2350) — XTR trigger output to camera
# Wiring: GP4 (pin 6) -> XTR pin on camera, shared GND
#
# Sends a 1ms HIGH pulse every 62ms (16fps) to trigger the camera

import time
from machine import Pin

XTR_PIN     = 4
FPS         = 16
INTERVAL_MS = 1000 // FPS   # 62ms
PULSE_US    = 500           # 1ms pulse width

xtr = Pin(XTR_PIN, Pin.OUT)
xtr.low()

print("XTR trigger running  {}fps  pulse={}us".format(FPS, PULSE_US))

frame     = 0
fps_count = 0
fps_time  = time.ticks_ms()

while True:
    t0 = time.ticks_ms()

    # send trigger pulse to camera
    xtr.high()
    time.sleep_us(PULSE_US)
    xtr.low()
    frame += 1

    # print fps every second
    now     = time.ticks_ms()
    elapsed = time.ticks_diff(now, fps_time)
    if elapsed >= 1000:
        frames = frame - fps_count
        fps    = frames * 1000.0 / elapsed
        print("fps={:.1f}  total={}".format(fps, frame))
        fps_count = frame
        fps_time  = now

    # wait for next trigger
    spent   = time.ticks_diff(time.ticks_ms(), t0)
    wait_ms = INTERVAL_MS - spent
    if wait_ms > 0:
        time.sleep_ms(wait_ms)
