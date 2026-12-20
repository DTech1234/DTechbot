from __future__ import annotations

import io

import numpy as np
from PIL import Image

from src.vision import FrameGate, ObsCamera, thumbnail
from tests.conftest import FakeClock, make_settings


def _jpeg(level: int, noise: bool = False) -> bytes:
    arr = np.full((360, 640, 3), level, dtype=np.uint8)
    if noise:
        arr = np.random.default_rng(1).integers(0, 255, (360, 640, 3), dtype=np.uint8)
    buf = io.BytesIO()
    Image.fromarray(arr).save(buf, "JPEG", quality=65)
    return buf.getvalue()


def test_thumbnail_size_and_bad_data() -> None:
    t = thumbnail(_jpeg(128))
    assert t is not None and t.shape == (36, 64)
    assert abs(float(t.mean()) - 128) < 3
    assert thumbnail(b"not a jpeg") is None


def test_gate_dark_same_changed_and_forced() -> None:
    clock = FakeClock()
    gate = FrameGate(force_after_s=600, clock=clock)
    assert gate.check(None) == "bad"
    assert gate.check(thumbnail(_jpeg(3))) == "dark"
    grey = thumbnail(_jpeg(120))
    assert gate.check(grey) == "ok"
    gate.mark_sent(grey)
    assert gate.check(thumbnail(_jpeg(121))) == "same"
    assert gate.check(thumbnail(_jpeg(0, noise=True))) == "ok"
    clock.advance(601)
    assert gate.check(thumbnail(_jpeg(121))) == "same"  # frozen screen: no repeat comment
    assert gate.check(thumbnail(_jpeg(124))) == "ok"  # small change is enough after 10 min


async def test_camera_returns_none_when_obs_unreachable() -> None:
    cam = ObsCamera(make_settings(obs_port=1))  # nothing listens there
    assert await cam.grab(timeout_s=5) is None
    cam.close()


def test_camera_decodes_obs_data_uri() -> None:
    jpeg = _jpeg(100)

    class Resp:
        image_data = "data:image/jpeg;base64," + __import__("base64").b64encode(jpeg).decode()
        current_program_scene_name = "Jogo"

    class Client:
        def get_current_program_scene(self):
            return Resp()

        def get_source_screenshot(self, name, fmt, w, h, q):
            assert (name, fmt, w, h) == ("Jogo", "jpeg", 640, 360)
            return Resp()

    cam = ObsCamera(make_settings())
    cam._client = Client()
    assert cam._grab_sync() == jpeg


async def test_camera_backs_off_after_failure() -> None:
    cam = ObsCamera(make_settings(obs_port=1))
    calls = 0

    def fail():
        nonlocal calls
        calls += 1
        return None

    cam._grab_sync = fail
    assert await cam.grab() is None
    assert await cam.grab() is None  # within the back-off: no new attempt
    assert calls == 1
