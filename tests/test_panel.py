import io

import pytest
from PIL import Image

from jungle_display import panel


def test_info_frame_matches_the_bytes_the_real_panel_answered():
    assert panel.control_frame(panel.OP_INFO) == bytes.fromhex("55aa0700060c01")


def test_image_frame_has_length_and_checksum():
    frame = panel.image_frame(b"\x01\x02")
    assert frame == b"\x02\x00\x00\x00\x01\x02" + (5).to_bytes(2, "little")


def test_extract_json_skips_noise_acks_and_waits_for_full_frame():
    reply = panel.control_frame(6, b'{"data":{"width":1920}}')
    ack = panel.control_frame(0x11, b"\x00")
    assert panel.extract_json(b"\x00\x00" + ack + reply) == {"data": {"width": 1920}}
    assert panel.extract_json(reply[:-1]) is None
    assert panel.extract_json(reply[:-1] + b"\xff") is None


def test_jpeg_is_420_and_within_limit():
    img = Image.effect_noise((1920, 462), 90).convert("RGB")
    data = panel.encode_jpeg(img, 700 * 1024)
    assert len(data) <= 700 * 1024
    layers = Image.open(io.BytesIO(data)).layer
    assert [layer[1:3] for layer in layers] == [(2, 2), (1, 1), (1, 1)]
    with pytest.raises(panel.PanelError):
        panel.encode_jpeg(img, 1000)


def test_wire_rotation_for_270_puts_top_right_first():
    img = Image.new("RGB", (4, 2))
    img.putpixel((3, 0), (255, 0, 0))
    wire = panel.to_wire(img, 270)
    assert wire.size == (2, 4)
    assert wire.getpixel((0, 0)) == (255, 0, 0)


class FakeSerial:
    def __init__(self, *args, **kwargs):
        self.sent, self.closed = [], False

    def write(self, data):
        self.sent.append(data)

    def reset_input_buffer(self):
        pass

    def read(self, n):
        return panel.control_frame(6, b'{"data":{"width":1920,"height":462,"angle":270,"version":"3.1"}}')

    def close(self):
        self.closed = True


def test_panel_reads_info_and_wraps_frames(monkeypatch):
    monkeypatch.setattr(panel.serial, "Serial", FakeSerial)
    p = panel.Panel("COM_TEST")
    assert (p.info.angle, p.info.uses_length_header) == (270, True)
    size = p.show(Image.new("RGB", (1920, 462), "red"))
    sent = p._serial.sent[-1]
    assert int.from_bytes(sent[:4], "little") == size == len(sent) - 6
    assert Image.open(io.BytesIO(sent[4:-2])).size == (462, 1920)
    p.close()
    assert p._serial.closed
