"""Provider-free verifier PID 1. The manager owns all exec dispatch."""
import signal
import time

signal.signal(signal.SIGTERM, lambda *_: exit(0))
signal.signal(signal.SIGINT, lambda *_: exit(0))
while True:
    time.sleep(1)
