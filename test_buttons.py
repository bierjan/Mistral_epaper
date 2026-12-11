#!/usr/bin/env python3
"""Raw button test with gpiod v2 API. Prints pin states; Ctrl-C to quit."""
import time

import gpiod
from gpiod.line import Bias, Direction, Value

HEADER_PINS = [2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27]

req = gpiod.request_lines(
    "/dev/gpiochip0",
    consumer="button-test",
    config={
        pin: gpiod.LineSettings(direction=Direction.INPUT, bias=Bias.PULL_UP)
        for pin in HEADER_PINS
    },
)

print("idle:", {p: str(req.get_value(p)) for p in HEADER_PINS})
print("press buttons... (Ctrl-C to quit)")
try:
    while True:
        low = [p for p in HEADER_PINS if req.get_value(p) == Value.INACTIVE]
        if low:
            print("LOW pins:", low)
        time.sleep(0.05)
except KeyboardInterrupt:
    pass
