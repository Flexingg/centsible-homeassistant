"""Polls the bridge for one budget."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    CentsibleApiError,
    CentsibleAuthError,
    CentsibleClient,
    CentsibleConnectionError,
)
from .const import (
    CONF_BUDGET_ID,
    CONF_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    REPORT_INTERVAL,
    REPORT_MONTHS,
)

_LOGGER = logging.getLogger(__name__)

type CentsibleConfigEntry = ConfigEntry[CentsibleCoordinator]


@dataclass(slots=True)
class CentsibleData:
    """One poll's worth of budget data. Money is in cents, as the bridge sends it."""

    month: str
    accounts: dict[str, dict[str, Any]]
    budget: dict[str, Any] | None
    categories: dict[str, dict[str, Any]] = field(default_factory=dict)
    review_total: int | None = None
    review_more: bool = False
    reports: Reports | None = None


@dataclass(slots=True)
class Reports:
    """Chart data, fetched every few minutes rather than on every poll."""

    month: str
    fetched_at: datetime
    flows: dict[str, Any] | None = None
    cash_flow: dict[str, Any] | None = None
    net_worth: dict[str, Any] | None = None
    category_groups: list[dict[str, Any]] | None = None


class CentsibleCoordinator(DataUpdateCoordinator[CentsibleData]):
    """Fetches accounts, this month's budget and the review inbox together."""

    config_entry: CentsibleConfigEntry

    def __init__(self, hass: HomeAssistant, entry: CentsibleConfigEntry, client: CentsibleClient) -> None:
        interval = entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(seconds=interval),
        )
        self.client = client
        self.budget_id: str = entry.data[CONF_BUDGET_ID]
        self._reports: Reports | None = None

    async def _async_update_data(self) -> CentsibleData:
        month = dt_util.now().strftime("%Y-%m")
        accounts, budget, review = await asyncio.gather(
            self.client.accounts(self.budget_id),
            self.client.budget_month(self.budget_id, month),
            self.client.review_inbox(self.budget_id),
            return_exceptions=True,
        )
        for result in (accounts, budget, review):
            if isinstance(result, CentsibleAuthError):
                raise ConfigEntryAuthFailed(str(result)) from result
        if isinstance(accounts, BaseException):
            raise _update_failed(accounts)
        # The month and the inbox are extras: keep going without them.
        if isinstance(budget, BaseException):
            _LOGGER.debug("Budget month unavailable: %s", budget)
            budget = None
        if isinstance(review, BaseException):
            _LOGGER.debug("Review inbox unavailable: %s", review)
            review = None

        categories: dict[str, dict[str, Any]] = {}
        if budget:
            for group in budget.get("groups", []):
                if group.get("isIncome"):
                    continue
                for cat in group.get("categories", []):
                    categories[cat["id"]] = {
                        **cat,
                        "groupName": group["name"],
                        "groupHidden": group.get("hidden", False),
                    }

        return CentsibleData(
            reports=await self._async_reports(month),
            month=month,
            accounts={a["id"]: a for a in accounts},
            budget=budget,
            categories=categories,
            review_total=review.get("total") if review else None,
            review_more=bool(review.get("more")) if review else False,
        )

    async def _async_reports(self, month: str) -> Reports | None:
        """Refresh the reports when they're old or the month turned; keep the last good ones."""
        now = dt_util.utcnow()
        old = self._reports
        if old and old.month == month and now - old.fetched_at < REPORT_INTERVAL:
            return old
        first = _months_back(month, REPORT_MONTHS - 1)
        results = await asyncio.gather(
            self.client.flows_report(self.budget_id, month, month),
            self.client.cash_flow_report(self.budget_id, first, month),
            self.client.net_worth_report(self.budget_id, REPORT_MONTHS),
            self.client.category_groups(self.budget_id),
            return_exceptions=True,
        )
        for result in results:
            if isinstance(result, CentsibleAuthError):
                raise ConfigEntryAuthFailed(str(result)) from result
        keep = old if old and old.month == month else None

        def pick(i: int, attr: str) -> Any:
            r = results[i]
            if isinstance(r, BaseException):
                _LOGGER.debug("Report %s unavailable: %s", attr, r)
                return getattr(keep, attr) if keep else None
            return r

        self._reports = Reports(
            month=month,
            fetched_at=now,
            flows=pick(0, "flows"),
            cash_flow=pick(1, "cash_flow"),
            net_worth=pick(2, "net_worth"),
            category_groups=pick(3, "category_groups"),
        )
        return self._reports


def _months_back(month: str, n: int) -> str:
    """'2026-11' minus n months."""
    year, mon = (int(x) for x in month.split("-"))
    total = year * 12 + (mon - 1) - n
    return f"{total // 12:04d}-{total % 12 + 1:02d}"


def _update_failed(err: BaseException) -> UpdateFailed:
    if isinstance(err, CentsibleApiError) and err.code == "budget_encrypted":
        return UpdateFailed(f"The budget is end-to-end encrypted: {err.detail}")
    if isinstance(err, CentsibleApiError) and err.status == 403:
        return UpdateFailed("This member can't open the budget any more")
    if isinstance(err, (CentsibleConnectionError, CentsibleApiError)):
        return UpdateFailed(str(err))
    return UpdateFailed(f"Unexpected error: {err!r}")
