import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np

from emgine.render import Scene


def test_closing_moves_fingertips_back_toward_the_palm():
    sc = Scene()
    open_poly, _ = sc.faces(0.0, 0.0, 0, 0, 2.0, 0, 0)
    fist_poly, _ = sc.faces(1.0, 0.0, 0, 0, 2.0, 0, 0)
    assert fist_poly[..., 0].max() < open_poly[..., 0].max() - 40  # hand gets shorter on screen


def test_back_faces_culled_and_colors_valid():
    poly, rgb = Scene().faces(0.5, 0.3, 0.5, 0.5, 2.0, 0, 0)
    total = sum(len(m.f) for m in [Scene().palm, Scene().socket, Scene().ring])
    assert 0 < len(poly) == len(rgb) and rgb.min() >= 0 and rgb.max() <= 255
    assert len(poly) < 0.75 * (total + 15 * len(Scene().fingers[0][0].f) + 3 * len(Scene().thumb[0].f))


def test_pads_brighten_with_activation():
    sc = Scene()
    _, lo = sc.faces(0, 0, 0.0, 0.0, 2.0, 0, 0)
    _, hi = sc.faces(0, 0, 1.0, 1.0, 2.0, 0, 0)
    assert not np.allclose(lo, hi)


def test_held_object_is_drawn_and_crushed_one_is_recoloured():
    sc = Scene()
    none, _ = sc.faces(0.5, 0.0, 0, 0, 2.0, 0, 0)
    held, c1 = sc.faces(0.5, 0.0, 0, 0, 2.0, 0, 0, ("ball", False))
    _, c2 = sc.faces(0.5, 0.0, 0, 0, 2.0, 0, 0, ("ball", True))
    assert len(held) > len(none) and not np.allclose(c1, c2)
