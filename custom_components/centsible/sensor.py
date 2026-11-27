"""Sensors: account balances, this month's budget, envelopes, the review inbox, and chart data."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import charts
from .const import CONF_BUDGET_NAME, CONF_CURRENCY, DOMAIN
from .coordinator import CentsibleConfigEntry, CentsibleCoordinator, CentsibleData

PARALLEL_UPDATES = 0


def money(cents: int | None) -> Decimal | None:
    """Bridge amounts are integer cents."""
    return None if cents is None else Decimal(cents) / 100


@dataclass(frozen=True, kw_only=True)
class BudgetSensorDescription(SensorEntityDescription):
    """A sensor computed from the whole poll."""

    value_fn: Callable[[CentsibleData], Any]
    attrs_fn: Callable[[CentsibleData], dict[str, Any]] | None = None
    is_money: bool = True
    needs_month: bool = False


def _month(key: str, sign: int = 1) -> Callable[[CentsibleData], Decimal | None]:
    def value(data: CentsibleData) -> Decimal | None:
        if data.budget is None or key not in data.budget:
            return None
        return money(sign * data.budget[key])

    return value


def _overspent(data: CentsibleData) -> list[dict[str, Any]]:
    return [c for c in data.categories.values() if c["balance"] < 0 and not _hidden(c)]


def _hidden(cat: dict[str, Any]) -> bool:
    return bool(cat.get("hidden") or cat.get("groupHidden"))


def _net_worth(data: CentsibleData) -> Decimal:
    return money(sum(a["balance"] for a in data.accounts.values() if not a["closed"])) or Decimal(0)


BUDGET_SENSORS: tuple[BudgetSensorDescription, ...] = (
    BudgetSensorDescription(
        key="net_worth",
        translation_key="net_worth",
        state_class=SensorStateClass.TOTAL,
        value_fn=_net_worth,
    ),
    BudgetSensorDescription(
        key="to_budget",
        translation_key="to_budget",
        state_class=SensorStateClass.TOTAL,
        needs_month=True,
        value_fn=_month("toBudget"),
    ),
    BudgetSensorDescription(
        key="budgeted",
        translation_key="budgeted",
        state_class=SensorStateClass.TOTAL,
        needs_month=True,
        value_fn=_month("totalBudgeted"),
    ),
    BudgetSensorDescription(
        key="spent",
        translation_key="spent",
        state_class=SensorStateClass.TOTAL,
        needs_month=True,
        # Outflows are negative in the ledger; show spending as a positive amount.
        value_fn=_month("totalSpent", sign=-1),
    ),
    BudgetSensorDescription(
        key="income",
        translation_key="income",
        state_class=SensorStateClass.TOTAL,
        needs_month=True,
        value_fn=_month("totalIncome"),
    ),
    BudgetSensorDescription(
        key="available",
        translation_key="available",
        state_class=SensorStateClass.TOTAL,
        needs_month=True,
        value_fn=_month("totalBalance"),
    ),
    BudgetSensorDescription(
        key="overspent_categories",
        translation_key="overspent_categories",
        is_money=False,
        state_class=SensorStateClass.MEASUREMENT,
        needs_month=True,
        value_fn=lambda d: len(_overspent(d)),
        attrs_fn=lambda d: {
            "categories": [
                {"name": c["name"], "group": c["groupName"], "overspent": float(-money(c["balance"]))}  # type: ignore[operator]
                for c in _overspent(d)
            ]
        },
    ),
    BudgetSensorDescription(
        key="to_review",
        translation_key="to_review",
        is_money=False,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: d.review_total,
        attrs_fn=lambda d: {"more_than_500": d.review_more},
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CentsibleConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add sensors, and more whenever an account or category appears."""
    coordinator = entry.runtime_data
    async_add_entities(CentsibleBudgetSensor(coordinator, d) for d in BUDGET_SENSORS)
    async_add_entities(CentsibleChartSensor(coordinator, d) for d in CHART_SENSORS)

    known_accounts: set[str] = set()
    known_categories: set[str] = set()

    @callback
    def add_new() -> None:
        data = coordinator.data
        new: list[SensorEntity] = []
        for acc_id, acc in data.accounts.items():
            if acc_id not in known_accounts and not acc["closed"]:
                known_accounts.add(acc_id)
                new.append(CentsibleAccountSensor(coordinator, acc_id))
        for cat_id, cat in data.categories.items():
            if cat_id not in known_categories and not _hidden(cat):
                known_categories.add(cat_id)
                new.append(CentsibleCategorySensor(coordinator, cat_id))
        if new:
            async_add_entities(new)

    add_new()
    entry.async_on_unload(coordinator.async_add_listener(add_new))


class CentsibleEntity(CoordinatorEntity[CentsibleCoordinator]):
    """Common device and naming for one budget."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: CentsibleCoordinator, key: str) -> None:
        super().__init__(coordinator)
        entry = coordinator.config_entry
        budget_id = coordinator.budget_id
        self._attr_unique_id = f"{budget_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, budget_id)},
            name=entry.data.get(CONF_BUDGET_NAME) or entry.title,
            manufacturer="Centsible",
            model="Actual budget",
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def _currency(self) -> str:
        return self.coordinator.config_entry.options.get(CONF_CURRENCY) or self.hass.config.currency


class CentsibleMoneySensor(CentsibleEntity, SensorEntity):
    """Shared money formatting."""

    _attr_suggested_display_precision = 2

    @property
    def native_unit_of_measurement(self) -> str | None:
        if self.device_class == SensorDeviceClass.MONETARY:
            return self._currency
        return super().native_unit_of_measurement


class CentsibleBudgetSensor(CentsibleMoneySensor):
    """A total for the budget or this month."""

    entity_description: BudgetSensorDescription

    def __init__(self, coordinator: CentsibleCoordinator, description: BudgetSensorDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description
        if description.is_money:
            self._attr_device_class = SensorDeviceClass.MONETARY
        else:
            self._attr_suggested_display_precision = None

    @property
    def available(self) -> bool:
        if not super().available:
            return False
        if self.entity_description.needs_month and self.coordinator.data.budget is None:
            return False
        return self.entity_description.value_fn(self.coordinator.data) is not None

    @property
    def native_value(self) -> Any:
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        attrs: dict[str, Any] = {}
        if self.entity_description.needs_month:
            attrs["month"] = self.coordinator.data.month
        if self.entity_description.attrs_fn:
            attrs.update(self.entity_description.attrs_fn(self.coordinator.data))
        return attrs or None


class CentsibleAccountSensor(CentsibleMoneySensor):
    """One account's balance."""

    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_translation_key = "account"

    def __init__(self, coordinator: CentsibleCoordinator, account_id: str) -> None:
        super().__init__(coordinator, f"account_{account_id}")
        self._id = account_id
        self._attr_translation_placeholders = {"name": self._account["name"]}

    @property
    def _account(self) -> dict[str, Any]:
        return self.coordinator.data.accounts.get(self._id) or {}

    @property
    def available(self) -> bool:
        acc = self._account
        return super().available and bool(acc) and not acc.get("closed")

    @property
    def native_value(self) -> Decimal | None:
        return money(self._account.get("balance"))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        acc = self._account
        return {
            "account_id": self._id,
            "off_budget": acc.get("offBudget"),
            "bank_sync": acc.get("syncSource"),
            "last_bank_sync": acc.get("lastSync"),
        }


class CentsibleCategorySensor(CentsibleMoneySensor):
    """What's left in one envelope this month."""

    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_translation_key = "category"

    def __init__(self, coordinator: CentsibleCoordinator, category_id: str) -> None:
        super().__init__(coordinator, f"category_{category_id}")
        self._id = category_id
        self._attr_translation_placeholders = {"name": self._category["name"]}

    @property
    def _category(self) -> dict[str, Any]:
        return self.coordinator.data.categories.get(self._id) or {}

    @property
    def available(self) -> bool:
        cat = self._category
        return super().available and bool(cat) and not _hidden(cat)

    @property
    def native_value(self) -> Decimal | None:
        return money(self._category.get("balance"))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        cat = self._category
        spent = cat.get("spent")
        return {
            "category_id": self._id,
            "group": cat.get("groupName"),
            "month": self.coordinator.data.month,
            "budgeted": float(money(cat.get("budgeted")) or 0),
            "spent": float(-(money(spent) or 0)),
            "overspent": (cat.get("balance") or 0) < 0,
            "rollover_overspending": cat.get("carryover"),
        }


# -- chart sensors -------------------------------------------------------------------


def _flows_ready(data: CentsibleData) -> bool:
    return data.reports is not None and data.reports.flows is not None


def _groups(data: CentsibleData) -> list[dict[str, Any]]:
    assert data.reports is not None and data.reports.flows is not None
    return charts.spending_by_group(data.reports.flows, data.reports.category_groups)


def _money_flow_attrs(data: CentsibleData) -> dict[str, Any]:
    assert data.reports is not None and data.reports.flows is not None
    flows = data.reports.flows
    return {
        "month": data.reports.month,
        "income": charts.money(int(flows.get("totalIncome") or 0)),
        "spending": charts.money(-int(flows.get("totalSpending") or 0)),
        **charts.sankey(flows, data.reports.category_groups),
    }


def _breakdown_attrs(data: CentsibleData) -> dict[str, Any]:
    groups = _groups(data)
    return {
        "month": data.reports.month if data.reports else None,
        "groups": [
            {
                "name": g["name"],
                "amount": charts.money(g["amount"]),
                "categories": [{"name": c["name"], "amount": charts.money(c["amount"])} for c in g["categories"]],
            }
            for g in groups
        ],
        **charts.breakdown(groups),
    }


def _net_worth_points(data: CentsibleData) -> list[dict[str, Any]]:
    if data.reports is None or not data.reports.net_worth:
        return []
    return data.reports.net_worth.get("points") or []


def _net_worth_attrs(data: CentsibleData) -> dict[str, Any]:
    points = _net_worth_points(data)
    return {
        "months": [p["month"] for p in points],
        "net_worth": [charts.money(p["netWorth"]) for p in points],
        "assets": [charts.money(p["assets"]) for p in points],
        "liabilities": [charts.money(-p["liabilities"]) for p in points],
    }


def _cash_flow_months(data: CentsibleData) -> list[dict[str, Any]]:
    if data.reports is None or not data.reports.cash_flow:
        return []
    return data.reports.cash_flow.get("months") or []


def _cash_flow_attrs(data: CentsibleData) -> dict[str, Any]:
    months = _cash_flow_months(data)
    return {
        "months": [m["month"] for m in months],
        "income": [charts.money(m["income"]) for m in months],
        "expenses": [charts.money(-m["expenses"]) for m in months],
        "net": [charts.money(m["net"]) for m in months],
    }


@dataclass(frozen=True, kw_only=True)
class ChartSensorDescription(SensorEntityDescription):
    """A sensor whose attributes carry a chart's data."""

    value_fn: Callable[[CentsibleData], Any]
    attrs_fn: Callable[[CentsibleData], dict[str, Any]]
    ready_fn: Callable[[CentsibleData], bool]


CHART_SENSORS: tuple[ChartSensorDescription, ...] = (
    ChartSensorDescription(
        key="money_flow",
        translation_key="money_flow",
        state_class=SensorStateClass.TOTAL,
        ready_fn=_flows_ready,
        value_fn=lambda d: charts.money(sum(g["amount"] for g in _groups(d))),
        attrs_fn=_money_flow_attrs,
    ),
    ChartSensorDescription(
        key="spending_breakdown",
        translation_key="spending_breakdown",
        state_class=SensorStateClass.TOTAL,
        ready_fn=_flows_ready,
        value_fn=lambda d: charts.money(sum(g["amount"] for g in _groups(d))),
        attrs_fn=_breakdown_attrs,
    ),
    ChartSensorDescription(
        key="net_worth_history",
        translation_key="net_worth_history",
        state_class=SensorStateClass.TOTAL,
        ready_fn=lambda d: bool(_net_worth_points(d)),
        value_fn=lambda d: charts.money(_net_worth_points(d)[-1]["netWorth"]),
        attrs_fn=_net_worth_attrs,
    ),
    ChartSensorDescription(
        key="cash_flow",
        translation_key="cash_flow",
        state_class=SensorStateClass.TOTAL,
        ready_fn=lambda d: bool(_cash_flow_months(d)),
        value_fn=lambda d: charts.money(_cash_flow_months(d)[-1]["net"]),
        attrs_fn=_cash_flow_attrs,
    ),
)


class CentsibleChartSensor(CentsibleMoneySensor):
    """A headline figure, with the chart's data in its attributes."""

    _attr_device_class = SensorDeviceClass.MONETARY
    # The chart arrays change every poll and are large: keep them out of the recorder.
    _unrecorded_attributes = frozenset(
        {
            "labels",
            "colors",
            "kinds",
            "source",
            "target",
            "value",
            "link_colors",
            "groups",
            "ids",
            "parents",
            "values",
            "months",
            "net_worth",
            "assets",
            "liabilities",
            "income",
            "expenses",
            "net",
            "spending",
        }
    )

    entity_description: ChartSensorDescription

    def __init__(self, coordinator: CentsibleCoordinator, description: ChartSensorDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def available(self) -> bool:
        return super().available and self.entity_description.ready_fn(self.coordinator.data)

    @property
    def native_value(self) -> Any:
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return self.entity_description.attrs_fn(self.coordinator.data)
