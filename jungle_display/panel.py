"""Talks to the Jungle Leopard / HONGTAI display (USB VID 33C3) over a serial port.

Adapted from tzmrit-display (MIT, (c) 2026 Torsten Raudssus), see
THIRD_PARTY_NOTICES.md.

    Command  55 AA | len u16 | opcode | payload | checksum u16   (len = payload + 7)
    Image    len u32 | JPEG | checksum u16                       (firmware > 2.8)
    checksum = sum of all preceding bytes & 0xFFFF, little endian

Only two opcodes are used: read info and keepalive. The 0x03 brightness command was
tried on the 9.16" model with firmware 3.1 but the panel did not change, so app.py dims
the image instead. Never send 0x0C (firmware flashing).
"""

from __future__ import annotations

import io
import json
import logging
import threading
import time
from dataclasses import dataclass

import serial
from PIL import Image
from serial.tools import list_ports

log = logging.getLogger(__name__)

USB_VID = 0x33C3
BAUD = 2_000_000
KEEPALIVE_INTERVAL = 1.5  # without a keepalive for too long, the firmware blanks the picture

OP_INFO = 0x06
OP_KEEPALIVE = 0x11


class PanelError(RuntimeError):
    """The panel was not found, or it gave a bad reply."""


def checksum(data: bytes) -> bytes:
    return (sum(data) & 0xFFFF).to_bytes(2, "little")


def control_frame(opcode: int, payload: bytes = b"") -> bytes:
    body = b"\x55\xaa" + (len(payload) + 7).to_bytes(2, "little") + bytes([opcode]) + payload
    return body + checksum(body)


def image_frame(jpeg: bytes) -> bytes:
    body = len(jpeg).to_bytes(4, "little") + jpeg
    return body + checksum(body)


def extract_json(buf: bytes) -> dict | None:
    """Return the JSON of the first complete reply frame, skipping ack frames."""
    start = buf.find(b"\x55\xaa")
    while start != -1 and len(buf) - start >= 7:
        length = int.from_bytes(buf[start + 2:start + 4], "little")
        frame = buf[start:start + length]
        if length >= 7 and len(frame) == length and checksum(frame[:-2]) == frame[-2:]:
            try:
                reply = json.loads(frame[5:-2].decode("utf-8"))
                if isinstance(reply, dict):
                    return reply
            except ValueError:
                pass
            start = buf.find(b"\x55\xaa", start + length)
        else:
            start = buf.find(b"\x55\xaa", start + 2)
    return None


@dataclass
class PanelInfo:
    width: int = 1920
    height: int = 462
    angle: int = 270
    version: str = ""
    model: str = ""

    @property
    def uses_length_header(self) -> bool:
        try:
            return float(self.version) > 2.8
        except ValueError:
            return True

    @property
    def max_frame_bytes(self) -> int:
        """The firmware silently ignores frames that are too large."""
        return (260 if max(self.width, self.height) >= 1024 else 80) * 1024


def find_port() -> str | None:
    for port in list_ports.comports():
        if port.vid == USB_VID:
            return port.device
    return None


def encode_jpeg(img: Image.Image, limit: int) -> bytes:
    """A 4:2:0 JPEG within the limit. The firmware ignores 4:4:4 images, leaving the panel black."""
    data = b""
    for quality in (92, 86, 80, 70, 60, 48, 36):
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=quality, subsampling="4:2:0")
        data = buf.getvalue()
        if len(data) <= limit:
            return data
    raise PanelError(f"image too large for the panel ({len(data)} bytes)")


def to_wire(img: Image.Image, angle: int) -> Image.Image:
    """Rotate the image from viewing orientation to the one the firmware expects."""
    if angle == 270:
        return img.transpose(Image.Transpose.ROTATE_90)
    if angle == 90:
        return img.transpose(Image.Transpose.ROTATE_270)
    if angle == 180:
        return img.transpose(Image.Transpose.ROTATE_180)
    return img


class Panel:
    """A connected panel. Every write goes through one shared lock, because the
    keepalive thread uses the same port as the image thread."""

    def __init__(self, port: str | None = None):
        self.port = port or find_port()
        if not self.port:
            raise PanelError("panel not found (USB 33C3)")
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.info = PanelInfo()
        self._serial = serial.Serial(self.port, BAUD, timeout=0.1, write_timeout=5, exclusive=True)
        try:
            self.info = self._read_info()
        except Exception:
            self._serial.close()
            raise

    def __enter__(self) -> "Panel":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _write(self, data: bytes) -> None:
        with self._lock:
            self._serial.write(data)

    def clear(self) -> None:
        """Abort a half-sent frame and clear the picture."""
        self._write(b"\xff\xd9\xff\xd9")
        self._write(b"\x00\x00\x00\x00")

    def _read_info(self) -> PanelInfo:
        self.clear()
        time.sleep(0.3)
        with self._lock:
            self._serial.reset_input_buffer()
            self._serial.write(control_frame(OP_INFO))
            buf, deadline = b"", time.monotonic() + 3
            reply = None
            while reply is None and time.monotonic() < deadline:
                buf += self._serial.read(4096)
                reply = extract_json(buf)
        if reply is None:
            raise PanelError("the panel did not reply")
        data = reply.get("data") or reply
        return PanelInfo(
            width=int(data.get("width") or 1920),
            height=int(data.get("height") or 462),
            angle=int(data.get("angle") or 0),
            version=str(data.get("version") or ""),
            model=str(data.get("model") or ""),
        )

    def start_live(self) -> None:
        self._write(control_frame(OP_KEEPALIVE))

        def loop() -> None:
            while not self._stop.wait(KEEPALIVE_INTERVAL):
                try:
                    with self._lock:
                        self._serial.reset_input_buffer()  # drop accumulated acks
                        self._serial.write(control_frame(OP_KEEPALIVE))
                except Exception as exc:  # the image thread will hit the same error and reconnect
                    log.debug("keepalive failed: %s", exc)
                    return

        self._thread = threading.Thread(target=loop, daemon=True, name="keepalive")
        self._thread.start()

    def show(self, img: Image.Image) -> int:
        """Show an image (in viewing orientation); returns the number of JPEG bytes sent."""
        size = (self.info.width, self.info.height)
        if img.size != size:
            img = img.resize(size, Image.Resampling.LANCZOS)
        jpeg = encode_jpeg(to_wire(img, self.info.angle), self.info.max_frame_bytes)
        self._write(image_frame(jpeg) if self.info.uses_length_header else jpeg)
        return len(jpeg)

    def close(self, blank: bool = False) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=6)
        try:
            if blank:
                self.clear()
        except Exception:
            pass
        finally:
            self._serial.close()
