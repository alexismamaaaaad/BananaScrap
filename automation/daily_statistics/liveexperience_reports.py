import re
from html.parser import HTMLParser
from typing import Any


def _normalize_text(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


class _TableParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.rows: list[dict[str, Any]] = []
        self._table_classes: list[set[str]] = []
        self._tbody_depth = 0
        self._row: dict[str, Any] | None = None
        self._cell_parts: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if tag == "table":
            self._table_classes.append(set((attributes.get("class") or "").split()))
        elif tag == "tbody":
            self._tbody_depth += 1
        elif tag == "tr":
            table_classes = self._table_classes[-1] if self._table_classes else set()
            self._row = {
                "id": attributes.get("id", ""),
                "table_classes": table_classes,
                "in_tbody": self._tbody_depth > 0,
                "cells": [],
            }
            self.rows.append(self._row)
        elif tag in {"td", "th"} and self._row is not None:
            self._cell_parts = []

    def handle_data(self, data: str) -> None:
        if self._cell_parts is not None:
            self._cell_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag in {"td", "th"} and self._cell_parts is not None:
            self._row["cells"].append(_normalize_text(" ".join(self._cell_parts)))
            self._cell_parts = None
        elif tag == "tr":
            self._row = None
            self._cell_parts = None
        elif tag == "tbody":
            self._tbody_depth = max(0, self._tbody_depth - 1)
        elif tag == "table" and self._table_classes:
            self._table_classes.pop()


class _DashboardBadgeParser(HTMLParser):
    _ICON_BADGES = {
        "fa-user": "inscriptions",
        "fa-calendar": "reservations",
    }

    def __init__(self) -> None:
        super().__init__()
        self.values: dict[str, str] = {}
        self._pending_badge: str | None = None
        self._active_badge: str | None = None
        self._active_span_depth = 0
        self._active_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        classes = set((attributes.get("class") or "").split())

        if self._active_badge is not None:
            if tag == "span":
                self._active_span_depth += 1
            return

        if tag == "i":
            self._pending_badge = next(
                (
                    badge
                    for icon, badge in self._ICON_BADGES.items()
                    if icon in classes and badge not in self.values
                ),
                None,
            )
        elif self._pending_badge is not None:
            if tag == "span" and "badge-warning" in classes:
                self._active_badge = self._pending_badge
                self._pending_badge = None
                self._active_span_depth = 1
                self._active_parts = []
            else:
                self._pending_badge = None

    def handle_data(self, data: str) -> None:
        if self._active_badge is not None:
            self._active_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag != "span" or self._active_badge is None:
            return
        self._active_span_depth -= 1
        if self._active_span_depth == 0:
            self.values[self._active_badge] = _normalize_text(
                " ".join(self._active_parts)
            ) or "0"
            self._active_badge = None
            self._active_parts = []


def parse_payment_totals(page_html: str) -> list[str]:
    parser = _TableParser()
    parser.feed(page_html)
    rows = [row for row in parser.rows if row["id"] == "tr_encaisse"]
    if len(rows) < 3:
        raise RuntimeError(
            f"Résumé des paiements incomplet : {len(rows)} ligne(s) trouvée(s)."
        )
    return [" ".join(row["cells"]) for row in rows[:3]]


def parse_dashboard_badges(page_html: str) -> tuple[str, str]:
    parser = _DashboardBadgeParser()
    parser.feed(page_html)
    missing = {"inscriptions", "reservations"} - parser.values.keys()
    if missing:
        raise RuntimeError(
            "Compteurs du dashboard absents : " + ", ".join(sorted(missing))
        )
    return parser.values["inscriptions"], parser.values["reservations"]


def parse_cancellation_rows(page_html: str) -> list[list[str]]:
    parser = _TableParser()
    parser.feed(page_html)
    return [
        row["cells"]
        for row in parser.rows
        if row["in_tbody"] and "table-striped" in row["table_classes"]
    ]
