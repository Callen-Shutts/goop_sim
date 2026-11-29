from goop_sim import settings


def test_minimum_layout_size_positive():
    assert settings.MIN_SIZE[0] > 0 and settings.MIN_SIZE[1] > 0
    lo, hi = settings.UI_SCALE_RANGE
    assert 0 < lo < 1 < hi
