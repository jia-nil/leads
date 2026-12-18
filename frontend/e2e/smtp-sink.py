"""Local SMTP server for browser tests: writes every message it receives to e2e/.mail/<n>.eml."""
import pathlib, shutil, sys, time
from aiosmtpd.controller import Controller

box = pathlib.Path(__file__).parent / ".mail"
shutil.rmtree(box, ignore_errors=True); box.mkdir()

class Sink:
    n = 0
    async def handle_DATA(self, server, session, envelope):
        Sink.n += 1; (box / f"{Sink.n:04d}.eml").write_bytes(envelope.content); return "250 OK"

Controller(Sink(), hostname="127.0.0.1", port=8025).start()
print("smtp sink ready", flush=True)
while True: time.sleep(3600)
