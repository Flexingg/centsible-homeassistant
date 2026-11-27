"""Fixtures: a fake bridge served by aioclient_mock."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.centsible.const import (
    CONF_ACCESS_EXPIRES_AT,
    CONF_ACCESS_TOKEN,
    CONF_BRIDGE_URL,
    CONF_BUDGET_ID,
    CONF_BUDGET_NAME,
    CONF_CF_CLIENT_ID,
    CONF_CF_CLIENT_SECRET,
    CONF_DEVICE_ID,
    CONF_MEMBER_NAME,
    CONF_REFRESH_TOKEN,
    DOMAIN,
)

URL = "https://budget-api.example.com"
BUDGET = "budget-1"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Load custom_components/ in every test."""


@pytest.fixture(autouse=True)
def json_content_type(monkeypatch: pytest.MonkeyPatch) -> None:
    """The bridge labels JSON as JSON (the client relies on it to spot Cloudflare's login page)."""
    original = AiohttpClientMocker.request

    def request(self, method, url, *args, json=None, headers=None, **kwargs):  # type: ignore[no-untyped-def]
        if json is not None and not headers:
            headers = {"Content-Type": "application/json"}
        return original(self, method, url, *args, json=json, headers=headers, **kwargs)

    monkeypatch.setattr(AiohttpClientMocker, "request", request)


def token_response(n: int = 1) -> dict[str, Any]:
    return {
        "accessToken": f"access-{n}",
        "refreshToken": f"refresh-{n}",
        "expiresIn": 3600,
        "member": {
            "id": "m1",
            "displayName": "Home Assistant",
            "role": "viewer",
            "disabled": False,
            "budgetIds": [BUDGET],
        },
        "device": {"id": "dev-1", "name": "Home Assistant", "platform": "other", "createdAt": "2026-11-14T00:00:00Z"},
    }


ACCOUNTS = {
    "items": [
        {
            "id": "a1",
            "name": "Checking",
            "offBudget": False,
            "closed": False,
            "balance": 123456,
            "syncSource": "simpleFin",
            "lastSync": None,
        },
        {"id": "a2", "name": "Visa", "offBudget": False, "closed": False, "balance": -20000},
        {"id": "a3", "name": "Old savings", "offBudget": False, "closed": True, "balance": 0},
    ]
}


def month(m: str) -> dict[str, Any]:
    return {
        "month": m,
        "budgetType": "envelope",
        "toBudget": 5000,
        "incomeAvailable": 0,
        "lastMonthOverspent": 0,
        "forNextMonth": 0,
        "fromLastMonth": 0,
        "totalBudgeted": 300000,
        "totalIncome": 400000,
        "totalSpent": -150000,
        "totalBalance": 150000,
        "groups": [
            {
                "id": "g1",
                "name": "Everyday",
                "isIncome": False,
                "hidden": False,
                "budgeted": 0,
                "spent": 0,
                "balance": 0,
                "received": 0,
                "categories": [
                    {
                        "id": "c1",
                        "name": "Groceries",
                        "hidden": False,
                        "budgeted": 60000,
                        "spent": -45000,
                        "balance": 15000,
                        "received": 0,
                        "carryover": False,
                    },
                    {
                        "id": "c2",
                        "name": "Dining",
                        "hidden": False,
                        "budgeted": 10000,
                        "spent": -12500,
                        "balance": -2500,
                        "received": 0,
                        "carryover": False,
                    },
                    {
                        "id": "c3",
                        "name": "Secret",
                        "hidden": True,
                        "budgeted": 0,
                        "spent": 0,
                        "balance": 0,
                        "received": 0,
                        "carryover": False,
                    },
                ],
            },
            {
                "id": "g2",
                "name": "Income",
                "isIncome": True,
                "hidden": False,
                "budgeted": 0,
                "spent": 0,
                "balance": 0,
                "received": 400000,
                "categories": [
                    {
                        "id": "i1",
                        "name": "Salary",
                        "hidden": False,
                        "budgeted": 0,
                        "spent": 0,
                        "balance": 0,
                        "received": 400000,
                        "carryover": False,
                    }
                ],
            },
        ],
    }


CATEGORY_GROUPS = {
    "items": [
        {
            "id": "g1",
            "name": "Needs",
            "isIncome": False,
            "hidden": False,
            "categories": [
                {"id": "c1", "name": "Groceries", "groupId": "g1", "parentId": None},
                {"id": "c1a", "name": "Costco", "groupId": "g1", "parentId": "c1"},
                {"id": "c4", "name": "Mortgage", "groupId": "g1", "parentId": None},
                {"id": "c5", "name": "Gas", "groupId": "g1", "parentId": None},
                {"id": "c6", "name": "Water", "groupId": "g1", "parentId": None},
            ],
        },
        {
            "id": "g3",
            "name": "Wants",
            "isIncome": False,
            "hidden": False,
            "categories": [{"id": "c2", "name": "Dining", "groupId": "g3", "parentId": None}],
        },
    ]
}


def flows(month_str: str) -> dict[str, Any]:
    def spend(cat: str, name: str, group: str, group_name: str, amount: int, parent: str | None = None) -> dict:
        return {
            "categoryId": cat,
            "name": name,
            "groupId": group,
            "groupName": group_name,
            "parentId": parent,
            "amount": -amount,
        }

    return {
        "start": month_str,
        "end": month_str,
        "totalIncome": 300000,
        "totalSpending": -411000,
        "income": [
            {
                "categoryId": "i1",
                "name": "Salary",
                "groupId": "g2",
                "groupName": "Income",
                "parentId": None,
                "amount": 300000,
            }
        ],
        "spending": [
            spend("c4", "Mortgage", "g1", "Needs", 200000),
            spend("c1", "Groceries", "g1", "Needs", 60000),
            spend("c1a", "Costco", "g1", "Needs", 40000, parent="c1"),
            spend("c5", "Gas", "g1", "Needs", 3000),
            spend("c6", "Water", "g1", "Needs", 2000),
            spend("c2", "Dining", "g3", "Wants", 100000),
            {
                "categoryId": None,
                "name": "Uncategorized",
                "groupId": None,
                "groupName": None,
                "parentId": None,
                "amount": -6000,
            },
        ],
    }


def mock_bridge(
    aioclient_mock: AiohttpClientMocker, month_str: str, *, review_total: int = 3, reports: bool = False
) -> None:
    if reports:
        aioclient_mock.get(f"{URL}/v1/budgets/{BUDGET}/reports/flows", json=flows(month_str))
        aioclient_mock.get(f"{URL}/v1/budgets/{BUDGET}/category-groups", json=CATEGORY_GROUPS)
        aioclient_mock.get(
            f"{URL}/v1/budgets/{BUDGET}/reports/cash-flow",
            json={
                "months": [
                    {"month": "2026-10", "income": 300000, "expenses": -250000, "net": 50000},
                    {"month": month_str, "income": 300000, "expenses": -411000, "net": -111000},
                ]
            },
        )
        aioclient_mock.get(
            f"{URL}/v1/budgets/{BUDGET}/reports/net-worth",
            json={
                "points": [
                    {"month": "2026-10", "assets": 500000, "liabilities": -100000, "netWorth": 400000},
                    {"month": month_str, "assets": 520000, "liabilities": -90000, "netWorth": 430000},
                ],
                "accounts": [],
            },
        )
    aioclient_mock.get(f"{URL}/v1/budgets/{BUDGET}/accounts", json=ACCOUNTS)
    aioclient_mock.get(f"{URL}/v1/budgets/{BUDGET}/months/{month_str}", json=month(month_str))
    aioclient_mock.get(
        f"{URL}/v1/budgets/{BUDGET}/review",
        json={"items": [], "total": review_total, "more": False, "since": "2026-11-01T00:00:00Z"},
    )


@pytest.fixture
def mock_entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=BUDGET,
        title="Family",
        data={
            CONF_BRIDGE_URL: URL,
            CONF_CF_CLIENT_ID: "cf-id",
            CONF_CF_CLIENT_SECRET: "cf-secret",
            CONF_BUDGET_ID: BUDGET,
            CONF_BUDGET_NAME: "Family",
            CONF_DEVICE_ID: "dev-1",
            CONF_MEMBER_NAME: "Home Assistant",
            CONF_ACCESS_TOKEN: "access-0",
            CONF_REFRESH_TOKEN: "refresh-0",
            CONF_ACCESS_EXPIRES_AT: "2999-01-01T00:00:00+00:00",
        },
    )
    entry.add_to_hass(hass)
    return entry
