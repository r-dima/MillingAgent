import pytest

from milling_agent.core.cutting import drilling, milling, tapping
from milling_agent.core.machine import Machine


def test_milling_formula(machine: Machine) -> None:
    result = milling(vc_m_min=200, fz_mm=0.05, diameter_mm=10, teeth=3, machine=machine)
    assert result.rpm == 6366
    assert result.feed_mm_min == pytest.approx(954.9)
    assert result.limited_by == ()


def test_spindle_limit_lowers_actual_speed(machine: Machine) -> None:
    result = milling(vc_m_min=400, fz_mm=0.02, diameter_mm=3, teeth=2, machine=machine)
    assert result.rpm == machine.max_rpm
    assert result.limited_by == ("max_rpm",)
    assert result.vc_m_min == pytest.approx(113.1, abs=0.1)


def test_drilling_uses_feed_per_revolution(machine: Machine) -> None:
    result = drilling(vc_m_min=80, fn_mm=0.15, diameter_mm=8, machine=machine)
    assert result.feed_mm_min == pytest.approx(result.rpm * 0.15)


def test_tapping_feed_always_matches_pitch(machine: Machine) -> None:
    slow = machine.model_copy(update={"max_feed_mm_min": 100.0})
    result = tapping(vc_m_min=15, pitch_mm=1.0, diameter_mm=6, machine=slow)
    assert result.feed_mm_min == result.rpm * 1.0 <= 100


@pytest.mark.parametrize("bad", [0, -1, float("nan")])
def test_rejects_bad_catalog_values(machine: Machine, bad: float) -> None:
    with pytest.raises(ValueError):
        milling(vc_m_min=bad, fz_mm=0.05, diameter_mm=10, teeth=3, machine=machine)
