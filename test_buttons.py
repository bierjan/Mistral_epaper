#!/usr/bin/env python3
"""Scan all GPIO header pins; print which go low when pressed. Ctrl-C to quit."""
import time

import lgpio

HEADER_PINS = [2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27]

h = lgpio.gpiochip_open(0)
claimed = []
for pin in HEADER_PINS:
    try:
        lgpio.gpio_claim_input(h, pin, lgpio.SET_PULL_UP)
        claimed.append(pin)
    except lgpio.error:
        pass

print("claimed pins:", claimed)
print("idle:", {p: lgpio.gpio_read(h, p) for p in claimed})
print("press buttons... (Ctrl-C to quit)")
try:
    while True:
        low = [p for p in claimed if lgpio.gpio_read(h, p) == 0]
        if low:
            print("LOW pins:", low)
        time.sleep(0.05)
except KeyboardInterrupt:
    pass
finally:
    lgpio.gpiochip_close(h)
