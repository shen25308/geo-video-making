"""Behavioral checks for the enhanced presenter compositor (synthetic frames)."""
import pathlib
import sys
import unittest

import numpy as np

sys.path.insert(0, str(pathlib.Path(__file__).parents[1] / "studio"))
import person_composite as pc  # noqa: E402

H, W = 96, 72
RED = np.array([0.8, 0.2, 0.2], np.float32)
WALL = np.array([0.6, 0.6, 0.6], np.float32)
NEW_BG = np.array([0.1, 0.3, 0.8], np.float32)


def soft_edge():
    """Person on the left, a 16 px soft edge, the old wall on the right."""
    ramp = np.clip((40 - np.arange(W, dtype=np.float32)) / 16 + 0.5, 0, 1)
    alpha = np.tile(ramp, (H, 1))
    image = alpha[..., None] * RED + (1 - alpha[..., None]) * WALL
    return image.astype(np.float32), alpha.astype(np.float32)


def plain(p=None, **override):
    """Parameters with only the named effects switched on."""
    value = dict(pc.params(), harmonize=0.0, background_blur=0.0, shadow=0.0,
                 light_wrap=0.0, temporal=0.0, alpha_floor=0.0, alpha_ceiling=1.0)
    value.update(override)
    return pc.params(value)


class Parameters(unittest.TestCase):
    def test_defaults_validate_and_typos_are_rejected(self):
        self.assertEqual(pc.params(), pc.DEFAULTS)
        with self.assertRaises(ValueError):
            pc.params({"shadw": 0.1})
        with self.assertRaises(ValueError):
            pc.params({"shadow": 2})
        with self.assertRaises(ValueError):
            pc.params({"decontaminate": 1})
        with self.assertRaises(ValueError):
            pc.params({"alpha_floor": 0.1, "alpha_ceiling": 0.8, "temporal": float("nan")})


class Alpha(unittest.TestCase):
    def test_haze_removed_without_eroding_the_core(self):
        alpha = np.array([[0.0, 0.02, 0.5, 0.98, 1.0]], np.float32)
        refined = pc.refine_alpha(alpha, None, pc.params())
        self.assertEqual(refined[0, 1], 0)
        self.assertAlmostEqual(float(refined[0, 2]), 0.5, places=5)
        self.assertEqual(refined[0, 3], 1)
        self.assertEqual(refined[0, 4], 1)

    def test_small_flicker_is_smoothed_but_motion_is_not(self):
        p = pc.params({"alpha_floor": 0.0, "alpha_ceiling": 1.0})
        previous = np.array([[0.5, 0.0]], np.float32)
        current = np.array([[0.55, 1.0]], np.float32)  # flicker, then a hand arriving
        refined = pc.refine_alpha(current, previous, p)
        self.assertLess(abs(float(refined[0, 0]) - 0.5), 0.05)
        self.assertEqual(float(refined[0, 1]), 1.0)


class Foreground(unittest.TestCase):
    def test_edge_colour_moves_from_old_wall_to_person(self):
        image, alpha = soft_edge()
        fg = pc.estimate_foreground(image, alpha)
        band = (alpha > 0.1) & (alpha < 0.9)
        before = np.abs(image[band] - RED).mean()
        after = np.abs(fg[band] - RED).mean()
        self.assertLess(after, before * 0.5)

    def test_solid_person_pixels_are_unchanged(self):
        image, alpha = soft_edge()
        fg = pc.estimate_foreground(image, alpha)
        solid = alpha == 1
        np.testing.assert_allclose(fg[solid], image[solid], atol=1e-5)

    def test_composite_shows_no_old_wall_in_the_edge(self):
        image, alpha = soft_edge()
        background = np.broadcast_to(NEW_BG, (H, W, 3)).astype(np.float32)
        basic = alpha[..., None] * image + (1 - alpha[..., None]) * background
        enhanced = pc.Compositor(background, plain()).frame(image, alpha)
        ideal = alpha[..., None] * RED + (1 - alpha[..., None]) * NEW_BG
        band = (alpha > 0.1) & (alpha < 0.9)
        self.assertLess(np.abs(enhanced - ideal)[band].mean(), np.abs(basic - ideal)[band].mean() * 0.5)


class Colour(unittest.TestCase):
    def test_gains_follow_background_white_balance_and_keep_luma(self):
        warm, cool = [0.8, 0.7, 0.6], [0.6, 0.7, 0.8]
        gains = pc.harmonize_gains(warm, cool, 0.5)
        self.assertLess(gains[0], 1)
        self.assertGreater(gains[2], 1)
        luma = np.dot(pc.LUMA, warm)
        self.assertAlmostEqual(float(np.dot(pc.LUMA, np.array(warm) * gains)), float(luma), places=2)

    def test_gains_are_clamped(self):
        gains = pc.harmonize_gains([0.9, 0.2, 0.1], [0.1, 0.2, 0.9], 1.0)
        self.assertTrue(np.all(gains >= pc.GAIN_RANGE[0]) and np.all(gains <= pc.GAIN_RANGE[1]))

    def test_neutral_mask_ignores_skin_and_clipped_white(self):
        pixels = np.array([[[0.7, 0.7, 0.68], [0.8, 0.5, 0.4], [1.0, 1.0, 1.0], [0.05, 0.05, 0.05]]],
                          np.float32)
        self.assertEqual(pc.neutral_mask(pixels).tolist(), [[True, False, False, False]])


class Composite(unittest.TestCase):
    def test_background_only_where_alpha_is_zero_and_person_where_one(self):
        image, alpha = soft_edge()
        background = np.broadcast_to(NEW_BG, (H, W, 3)).astype(np.float32)
        out = pc.Compositor(background, plain()).frame(image, alpha)
        np.testing.assert_allclose(out[alpha == 1], image[alpha == 1], atol=1e-5)
        np.testing.assert_allclose(out[alpha == 0], background[alpha == 0], atol=1e-5)

    def test_shadow_darkens_only_the_background_near_the_person(self):
        image, alpha = soft_edge()
        background = np.broadcast_to(NEW_BG, (H, W, 3)).astype(np.float32)
        out = pc.Compositor(background, plain(shadow=0.3, shadow_radius=8.0)).frame(image, alpha)
        near, far = out[H // 2, 52], out[H // 2, W - 1]
        self.assertLess(near.sum(), background[0, 0].sum())
        self.assertLess(near.sum(), far.sum())

    def test_parallel_composite_matches_sequential_frame(self):
        image, alpha = soft_edge()
        background = np.broadcast_to(NEW_BG, (H, W, 3)).astype(np.float32)
        one = pc.Compositor(background, pc.params())
        two = pc.Compositor(background, pc.params())
        np.testing.assert_array_equal(one.frame(image, alpha), two.composite(image, two.next_alpha(alpha)))


if __name__ == "__main__":
    unittest.main()
