#!/usr/bin/env python3
"""Raw button test: prints pin states and reports changes. Ctrl-C to quit."""
import time

import lgpio

PINS = [("A", 5), ("B", 6), ("C", 13), ("D", 19)]

h = lgpio.gpiochip_open(0)
for name, pin in PINS:
    lgpio.gpio_claim_input(h, pin, lgpio.SET_PULL_UP)

print("idle:", {n: lgpio.gpio_read(h, p) for n, p in PINS})
print("press buttons... (Ctrl-C to quit)")
try:
    while True:
        vals = {n: lgpio.gpio_read(h, p) for n, p in PINS}
        if any(v == 0 for v in vals.values()):
            print("pressed:", {n: v for n, v in vals.items() if v == 0})
        time.sleep(0.05)
except KeyboardInterrupt:
    pass
finally:
    lgpio.gpiochip_close(h)
