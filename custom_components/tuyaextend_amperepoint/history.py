"""Charging sessions seen by Home Assistant, with monthly sums.

A session runs from plugging the vehicle in to unplugging it. Its energy is the
growth of the integration's charging-energy meter meanwhile, so it agrees with
the HA Energy dashboard, and its cost adds every increase at the tariff valid
at that moment. Sessions while Home Assistant was not running are not seen;
one already running when HA starts is marked as partial.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import Any

from homeassistant.helpers.storage import Store

from .const import DOMAIN

HISTORY_STORAGE_VERSION = 1
# Sessions kept in storage; the monthly sums keep older ones.
MAX_SESSIONS = 300
SNAPSHOT_SESSIONS = 30
SNAPSHOT_MONTHS = 24
# A plug-in that delivered less is no charging session.
MIN_SESSION_KWH = 0.05
# Without readings for this long, an open session ends where it was last
# seen: Home Assistant was stopped and what happened meanwhile is unknown.
MAX_GAP = timedelta(hours=6)
# An unplug seen within this time of the previous reading ends the session at
# that reading's time; after a longer gap the end is only known to lie between.
END_PRECISION = timedelta(minutes=5)
SAVE_INTERVAL = timedelta(minutes=5)
# A meter step this large is no charging (a restored backup, a new source).
MAX_STEP_KWH = 200.0


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


def _parse(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else None


class SessionHistory:
    """Record charging sessions and keep monthly sums."""

    def __init__(self, hass: Any, entry_id: str) -> None:
        self._store = Store(
            hass,
            HISTORY_STORAGE_VERSION,
            f"{DOMAIN}.{entry_id}.history",
            atomic_writes=True,
        )
        self.sessions: list[dict[str, Any]] = []  # oldest first
        self.months: dict[str, dict[str, Any]] = {}
        self.open: dict[str, Any] | None = None
        self.since: str | None = None
        self._first_update = True
        self._unsaved = False
        self._save_now = False
        self._saved_at: datetime | None = None

    async def async_load(self) -> None:
        stored = await self._store.async_load()
        if not isinstance(stored, dict):
            return
        sessions = stored.get("sessions")
        self.sessions = [
            dict(item) for item in sessions if isinstance(item, dict)
        ][-MAX_SESSIONS:] if isinstance(sessions, list) else []
        months = stored.get("months")
        self.months = (
            {str(key): dict(value) for key, value in months.items() if isinstance(value, dict)}
            if isinstance(months, dict)
            else {}
        )
        session = stored.get("open")
        self.open = dict(session) if isinstance(session, dict) else None
        since = stored.get("since")
        self.since = since if isinstance(since, str) else None

    def update(
        self,
        now: datetime,
        *,
        connected: bool,
        meter_kwh: Any,
        tariff: Any,
        currency: Any,
        pv_kwh: Any = None,
        soc: Any = None,
    ) -> None:
        """Follow one reading. ``now`` must be local time with its offset."""
        unseen_start, self._first_update = self._first_update, False
        if self.since is None:
            self.since = now.isoformat()
            self._save_now = True
        session = self.open
        if session is not None:
            last_seen = _parse(session.get("last_seen"))
            if last_seen is None or not timedelta(0) <= now - last_seen <= MAX_GAP:
                self._close(last_seen or now, end_estimated=True)
                session = None
                unseen_start = True
        if session is not None:
            self._add_energy(session, meter_kwh, tariff)
            if connected:
                session["last_seen"] = now.isoformat()
                self._follow_session(session, pv_kwh, soc)
                self._unsaved = True
            else:
                gap = now - last_seen
                if gap <= END_PRECISION:
                    self._close(now, end_estimated=False)
                else:
                    self._close(last_seen, end_estimated=True)
                session = None
        if session is None and connected:
            meter = _number(meter_kwh)
            soc_value = _number(soc)
            self.open = {
                "start": now.isoformat(),
                "last_seen": now.isoformat(),
                "meter_last": meter,
                "kwh": 0.0,
                "cost": 0.0,
                "currency": currency,
                "soc_start": soc_value,
                "soc_end": soc_value,
                "pv_kwh": None,
                # HA started, or readings returned, during this session: its
                # beginning was not seen.
                "partial": unseen_start,
            }
            self._save_now = True

    def _add_energy(self, session: dict[str, Any], meter_kwh: Any, tariff: Any) -> None:
        meter = _number(meter_kwh)
        if meter is None:
            return
        last = _number(session.get("meter_last"))
        session["meter_last"] = meter
        if last is None:
            return
        step = meter - last
        # A meter that went back or jumped only sets a new reference.
        if step <= 0 or step > MAX_STEP_KWH:
            return
        session["kwh"] = float(session.get("kwh") or 0) + step
        price = _number(tariff)
        if price is not None:
            session["cost"] = float(session.get("cost") or 0) + step * price
        self._unsaved = True

    @staticmethod
    def _follow_session(session: dict[str, Any], pv_kwh: Any, soc: Any) -> None:
        soc_value = _number(soc)
        if soc_value is not None:
            if session.get("soc_start") is None:
                session["soc_start"] = soc_value
            session["soc_end"] = soc_value
        pv = _number(pv_kwh)
        if pv is not None:
            session["pv_kwh"] = pv

    def _close(self, end: datetime, *, end_estimated: bool) -> None:
        session, self.open = self.open, None
        self._save_now = True
        if session is None:
            return
        kwh = round(float(session.get("kwh") or 0), 3)
        if kwh < MIN_SESSION_KWH:
            return
        record: dict[str, Any] = {
            "start": session.get("start"),
            "end": end.isoformat(),
            "kwh": kwh,
            "cost": round(float(session.get("cost") or 0), 2),
            "currency": session.get("currency"),
        }
        if session.get("soc_start") is not None and session.get("soc_end") is not None:
            record["soc_start"] = session["soc_start"]
            record["soc_end"] = session["soc_end"]
        pv = _number(session.get("pv_kwh"))
        if pv is not None and pv > 0:
            record["pv_kwh"] = round(min(pv, kwh), 3)
        if session.get("partial") or end_estimated:
            record["partial"] = True
        self.sessions.append(record)
        del self.sessions[:-MAX_SESSIONS]
        month = str(record["start"])[:7]
        totals = self.months.setdefault(
            month, {"sessions": 0, "kwh": 0.0, "cost": 0.0, "pv_kwh": 0.0}
        )
        totals["sessions"] = int(totals.get("sessions", 0)) + 1
        totals["kwh"] = round(float(totals.get("kwh", 0)) + kwh, 3)
        totals["cost"] = round(float(totals.get("cost", 0)) + record["cost"], 2)
        totals["pv_kwh"] = round(float(totals.get("pv_kwh", 0)) + record.get("pv_kwh", 0), 3)
        previous = totals.get("currency")
        if previous and previous != record["currency"]:
            totals["mixed_currency"] = True
        totals["currency"] = record["currency"]

    def _data(self) -> dict[str, Any]:
        return {
            "since": self.since,
            "sessions": self.sessions,
            "months": self.months,
            "open": self.open,
        }

    async def async_save(self, now: datetime | None = None, *, force: bool = False) -> None:
        """Write what changed: at once after a start or an end, else every 5 min."""
        due = self._save_now or force or (
            self._unsaved
            and (self._saved_at is None or now is None or now - self._saved_at >= SAVE_INTERVAL)
        )
        if not due:
            if self._unsaved:
                # A stop of Home Assistant still writes the latest state.
                self._store.async_delay_save(self._data, SAVE_INTERVAL.total_seconds())
            return
        await self._store.async_save(self._data())
        self._saved_at = now
        self._unsaved = False
        self._save_now = False

    def month_kwh(self, now: datetime) -> float:
        """Energy charged in the current month, the open session included."""
        month = now.isoformat()[:7]
        total = float(self.months.get(month, {}).get("kwh", 0))
        if self.open and str(self.open.get("start", ""))[:7] == month:
            total += float(self.open.get("kwh") or 0)
        return round(total, 3)

    def snapshot(self, now: datetime) -> dict[str, Any]:
        open_session = None
        if self.open is not None:
            open_session = {
                key: self.open.get(key)
                for key in ("start", "currency", "soc_start", "soc_end", "partial")
            }
            open_session["kwh"] = round(float(self.open.get("kwh") or 0), 3)
            open_session["cost"] = round(float(self.open.get("cost") or 0), 2)
        months = [
            {"month": month, **totals}
            for month, totals in sorted(self.months.items(), reverse=True)[:SNAPSHOT_MONTHS]
        ]
        return {
            "recording_since": self.since,
            "month": now.isoformat()[:7],
            "open_session": open_session,
            "sessions": list(reversed(self.sessions[-SNAPSHOT_SESSIONS:])),
            "months": months,
            "stored_sessions": len(self.sessions),
        }
