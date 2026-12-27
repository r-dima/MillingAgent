import pytest

from milling_agent.core.stock import Allowance, Size, calculate_stock

PART = Size(x=100, y=60, z=20)
ALLOWANCE = Allowance(side=2, top=1, bottom=5)


def test_rounds_up_and_picks_stock_thickness() -> None:
    stock = calculate_stock(PART, ALLOWANCE, density_g_cm3=2.7, thicknesses_mm=(40, 20, 30, 25))
    assert (stock.size.x, stock.size.y, stock.size.z) == (105, 65, 30)
    assert stock.mass_kg == pytest.approx(0.5528, abs=1e-4)
    assert stock.utilization == pytest.approx(0.586, abs=1e-3)


def test_exact_size_is_not_rounded_further() -> None:
    zero = Allowance(side=0, top=0, bottom=0)
    assert calculate_stock(PART, zero, density_g_cm3=2.7).size == PART


def test_fails_when_no_thickness_fits() -> None:
    with pytest.raises(ValueError, match="Нет толщины"):
        calculate_stock(PART, ALLOWANCE, density_g_cm3=2.7, thicknesses_mm=(10, 20))
