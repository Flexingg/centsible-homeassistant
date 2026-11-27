"""Chart data built from the bridge's reports, shaped for dashboard cards.

The money-flow Sankey follows the app's own (``Sankey.kt``): income categories flow into
the month's money, from savings too when spending was more than income, then into each
category group (and "Saved" when not all of it was spent), then into the group's
top-level categories. Small flows within a group are folded into "Other".
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

# One color per group, in order of spending (the app picks from a similar palette).
GROUP_COLORS = ("#f0b45a", "#b9a3ec", "#7fb3f5", "#5dd39e", "#f28b82", "#ffd166", "#80cbc4", "#ce93d8")
INCOME_COLOR = "#3ecf8e"
FROM_SAVINGS_COLOR = "#f0b45a"
HUB_COLOR = "#b0b6bf"
SAVED_COLOR = "#3ecf8e"
UNCATEGORIZED_COLOR = "#8a9099"

MIN_SHARE = 0.015


def money(cents: int) -> float:
    return round(cents / 100, 2)


def _parents(category_groups: Iterable[dict[str, Any]] | None) -> dict[str, dict[str, Any]]:
    """Category id -> {name, parentId, groupId}, from the category-groups listing."""
    out: dict[str, dict[str, Any]] = {}
    for group in category_groups or []:
        for cat in group.get("categories", []):
            out[cat["id"]] = {
                "name": cat.get("name"),
                "parentId": cat.get("parentId"),
                "groupId": cat.get("groupId") or group.get("id"),
            }
    return out


def _root(cat_id: str, tree: dict[str, dict[str, Any]], fallback_parent: str | None) -> str:
    """The top-level category a category rolls up to."""
    seen = {cat_id}
    current = cat_id
    parent = tree.get(cat_id, {}).get("parentId", fallback_parent)
    while parent and parent not in seen:
        seen.add(parent)
        current = parent
        parent = tree.get(parent, {}).get("parentId")
    return current


def spending_by_group(flows: dict[str, Any], category_groups: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Spending per group, then per top-level category, as positive amounts in cents.

    Groups and categories come out largest first; uncategorized money is its own group.
    """
    tree = _parents(category_groups)
    groups: dict[str, dict[str, Any]] = {}
    uncategorized = 0
    for f in flows.get("spending", []):
        amount = -int(f.get("amount") or 0)
        cat_id = f.get("categoryId")
        group_id = ((tree.get(cat_id) or {}).get("groupId") or f.get("groupId")) if cat_id else None
        if not cat_id or not group_id:
            uncategorized += amount
            continue
        root = _root(cat_id, tree, f.get("parentId"))
        name = (tree.get(root) or {}).get("name") or (f.get("name") if root == cat_id else root)
        g = groups.setdefault(group_id, {"id": group_id, "name": f.get("groupName") or group_id, "categories": {}})
        c = g["categories"].setdefault(root, {"id": root, "name": name, "amount": 0})
        c["amount"] += amount

    out: list[dict[str, Any]] = []
    for g in groups.values():
        cats = [c for c in g["categories"].values() if c["amount"] > 0]
        cats.sort(key=lambda c: c["amount"], reverse=True)
        total = sum(c["amount"] for c in cats)
        if total > 0:
            out.append({"id": g["id"], "name": g["name"], "amount": total, "categories": cats})
    out.sort(key=lambda g: g["amount"], reverse=True)
    if uncategorized > 0:
        out.append({"id": None, "name": "Uncategorized", "amount": uncategorized, "categories": []})
    return out


def sankey(flows: dict[str, Any], category_groups: list[dict[str, Any]] | None) -> dict[str, Any]:
    """Nodes and links for a Sankey, with amounts in currency units.

    ``labels``, ``colors``, ``source``, ``target``, ``value`` and ``link_colors`` drop
    straight into a Plotly sankey trace.
    """
    tree = _parents(category_groups)

    income: dict[str, dict[str, Any]] = {}
    for f in flows.get("income", []):
        amount = int(f.get("amount") or 0)
        if amount <= 0:
            continue
        cat_id = f.get("categoryId")
        root = _root(cat_id, tree, f.get("parentId")) if cat_id else None
        key = root or "none"
        name = (tree.get(root) or {}).get("name") if root else None
        entry = income.setdefault(key, {"name": name or f.get("name") or "Income", "amount": 0})
        entry["amount"] += amount
    total_income = sum(i["amount"] for i in income.values())

    groups = spending_by_group(flows, category_groups)
    total_spending = sum(g["amount"] for g in groups)
    if total_income <= 0 and total_spending <= 0:
        return {"labels": [], "colors": [], "kinds": [], "source": [], "target": [], "value": [], "link_colors": []}

    labels: list[str] = []
    colors: list[str] = []
    kinds: list[str] = []
    source: list[int] = []
    target: list[int] = []
    value: list[float] = []
    link_colors: list[str] = []

    def node(label: str, color: str, kind: str) -> int:
        labels.append(label)
        colors.append(color)
        kinds.append(kind)
        return len(labels) - 1

    def link(a: int, b: int, cents: int, color: str) -> None:
        source.append(a)
        target.append(b)
        value.append(money(cents))
        link_colors.append(_fade(color))

    hub_value = max(total_income, total_spending)
    incoming = [(i["name"], i["amount"], INCOME_COLOR, "income") for i in income.values()]
    incoming.sort(key=lambda i: i[1], reverse=True)
    if total_spending > total_income:
        incoming.append(("From savings", total_spending - total_income, FROM_SAVINGS_COLOR, "from_savings"))
    hub_index = None
    pending: list[tuple[int, int, str]] = []
    for name, cents, color, kind in incoming:
        idx = node(f"{name}<br>{_fmt(cents)}", color, kind)
        pending.append((idx, cents, color))
    hub_index = node(f"Money in<br>{_fmt(hub_value)}", HUB_COLOR, "hub")
    for idx, cents, color in pending:
        link(idx, hub_index, cents, color)

    cutoff = hub_value * MIN_SHARE
    palette = iter(GROUP_COLORS * 4)
    for g in groups:
        color = UNCATEGORIZED_COLOR if g["id"] is None else next(palette)
        g_idx = node(f"{g['name']}<br>{_fmt(g['amount'])}", color, "uncategorized" if g["id"] is None else "group")
        link(hub_index, g_idx, g["amount"], color)
        big = [c for c in g["categories"] if c["amount"] >= cutoff]
        small = [c for c in g["categories"] if c["amount"] < cutoff]
        shown = big if len(small) > 1 else g["categories"]
        for c in shown:
            c_idx = node(f"{c['name']}<br>{_fmt(c['amount'])}", color, "category")
            link(g_idx, c_idx, c["amount"], color)
        if len(small) > 1:
            rest = sum(c["amount"] for c in small)
            o_idx = node(f"Other<br>{_fmt(rest)}", color, "other")
            link(g_idx, o_idx, rest, color)
    if total_income > total_spending:
        s_idx = node(f"Saved<br>{_fmt(total_income - total_spending)}", SAVED_COLOR, "saved")
        link(hub_index, s_idx, total_income - total_spending, SAVED_COLOR)

    return {
        "labels": labels,
        "colors": colors,
        "kinds": kinds,
        "source": source,
        "target": target,
        "value": value,
        "link_colors": link_colors,
    }


def breakdown(groups: list[dict[str, Any]]) -> dict[str, Any]:
    """Groups and their categories as Plotly sunburst arrays (ids, labels, parents, values)."""
    ids: list[str] = []
    labels: list[str] = []
    parents: list[str] = []
    values: list[float] = []
    colors: list[str] = []
    palette = iter(GROUP_COLORS * 4)
    for g in groups:
        color = UNCATEGORIZED_COLOR if g["id"] is None else next(palette)
        gid = f"g:{g['id']}"
        ids.append(gid)
        labels.append(g["name"])
        parents.append("")
        values.append(money(g["amount"]))
        colors.append(color)
        for c in g["categories"]:
            ids.append(f"c:{c['id']}")
            labels.append(c["name"])
            parents.append(gid)
            values.append(money(c["amount"]))
            colors.append(color)
    return {"ids": ids, "labels": labels, "parents": parents, "values": values, "colors": colors}


def _fmt(cents: int) -> str:
    return f"${cents / 100:,.0f}"


def _fade(hex_color: str, alpha: float = 0.45) -> str:
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i : i + 2], 16) for i in (0, 2, 4))
    return f"rgba({r},{g},{b},{alpha})"
