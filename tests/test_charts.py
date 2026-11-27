"""Chart sensors: money flow (Sankey), spending breakdown, net worth history, cash flow."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.centsible import charts
from custom_components.centsible.coordinator import _months_back

from .conftest import CATEGORY_GROUPS, flows, mock_bridge


def _node(sankey: dict, label_start: str) -> int:
    return next(i for i, label in enumerate(sankey["labels"]) if label.startswith(label_start))


def test_sankey_matches_the_app() -> None:
    s = charts.sankey(flows("2026-11"), CATEGORY_GROUPS["items"])
    # Spending (4110) is more than income (3000): the gap comes from savings.
    assert s["labels"][:3] == ["Salary<br>$3,000", "From savings<br>$1,110", "Money in<br>$4,110"]
    hub = _node(s, "Money in")
    needs, wants = _node(s, "Needs"), _node(s, "Wants")
    links = {(a, b): v for a, b, v in zip(s["source"], s["target"], s["value"], strict=True)}
    assert links[(hub, needs)] == 3050.0
    assert links[(hub, wants)] == 1000.0
    assert links[(hub, _node(s, "Uncategorized"))] == 60.0
    # Costco rolls up into Groceries.
    assert links[(needs, _node(s, "Groceries"))] == 1000.0
    # Gas and Water are each under 1.5% of the month: folded into Other.
    assert links[(needs, _node(s, "Other"))] == 50.0
    assert not any(label.startswith(("Gas", "Water", "Saved")) for label in s["labels"])
    assert len(s["colors"]) == len(s["labels"]) and len(s["link_colors"]) == len(s["value"])


def test_sankey_saved_when_income_exceeds_spending() -> None:
    f = flows("2026-11")
    f["income"][0]["amount"] = 500000
    s = charts.sankey(f, CATEGORY_GROUPS["items"])
    assert not any(label.startswith("From savings") for label in s["labels"])
    assert s["value"][s["target"].index(_node(s, "Saved"))] == 890.0


def test_sankey_empty() -> None:
    assert charts.sankey({"income": [], "spending": []}, None)["labels"] == []


def test_months_back() -> None:
    assert _months_back("2026-11", 11) == "2025-12"
    assert _months_back("2026-01", 1) == "2025-12"


async def test_chart_sensors(
    hass: HomeAssistant, mock_entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    hass.config.currency = "USD"
    m = dt_util.now().strftime("%Y-%m")
    mock_bridge(aioclient_mock, m, reports=True)
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()

    flow = hass.states.get("sensor.family_money_flow")
    assert float(flow.state) == 4110.0
    assert flow.attributes["income"] == 3000.0
    assert flow.attributes["labels"][0] == "Salary<br>$3,000"

    breakdown = hass.states.get("sensor.family_spending_breakdown")
    assert [g["name"] for g in breakdown.attributes["groups"]] == ["Needs", "Wants", "Uncategorized"]
    assert breakdown.attributes["parents"][:2] == ["", "g:g1"]

    nw = hass.states.get("sensor.family_net_worth_history")
    assert float(nw.state) == 4300.0
    assert nw.attributes["liabilities"] == [1000.0, 900.0]

    cash = hass.states.get("sensor.family_cash_flow")
    assert float(cash.state) == -1110.0
    assert cash.attributes["expenses"] == [2500.0, 4110.0]


async def test_reports_missing_leaves_charts_unavailable(
    hass: HomeAssistant, mock_entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    mock_bridge(aioclient_mock, dt_util.now().strftime("%Y-%m"))
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.family_money_flow").state == "unavailable"
    assert float(hass.states.get("sensor.family_net_worth").state) == 1034.56
