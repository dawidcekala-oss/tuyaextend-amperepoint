"""Session history: what Home Assistant saw, with honest monthly sums."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).parent))
from support import load_integration_module  # noqa: E402

history_module = load_integration_module("history")
WARSAW = timezone(timedelta(hours=1))
START = datetime(2026, 12, 14, 21, 0, tzinfo=WARSAW)


def make():
    return history_module.SessionHistory(None, "entry")


def feed(history, minutes, *, connected=True, meter=None, tariff=1.0, soc=None, pv=None):
    history.update(START + timedelta(minutes=minutes), connected=connected,
                   meter_kwh=meter, tariff=tariff, currency="PLN", soc=soc, pv_kwh=pv)


class SessionHistoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_session_from_plug_in_to_unplug_with_cost_at_each_tariff(self):
        history = make()
        history._first_update = False  # HA was running before the plug-in
        feed(history, 0, meter=100.0, soc=35)   # plugged in
        await history.async_save(START)
        feed(history, 60, meter=105.0, tariff=1.2, soc=55)
        feed(history, 120, meter=111.0, tariff=0.6, soc=78)  # cheaper night rate
        feed(history, 121, connected=False, meter=111.5, tariff=0.6)
        self.assertIsNone(history.open)
        [session] = history.sessions
        self.assertEqual(session["kwh"], 11.5)
        # 5 kWh at 1.20 + 6 kWh at 0.60 + 0.5 kWh at 0.60 = 6.00 + 3.60 + 0.30
        self.assertEqual(session["cost"], 9.9)
        self.assertEqual((session["soc_start"], session["soc_end"]), (35, 78))
        self.assertEqual(session["end"], (START + timedelta(minutes=121)).isoformat())
        self.assertNotIn("partial", session)
        self.assertEqual(history.months["2026-12"]["sessions"], 1)
        self.assertEqual(history.months["2026-12"]["kwh"], 11.5)

    async def test_plug_in_without_charging_is_not_a_session(self):
        history = make()
        feed(history, 0, meter=50.0)
        feed(history, 30, meter=50.02)
        feed(history, 31, connected=False, meter=50.02)
        self.assertEqual(history.sessions, [])
        self.assertEqual(history.months, {})

    async def test_session_running_when_ha_starts_is_marked_partial(self):
        history = make()
        feed(history, 0, meter=10.0)
        feed(history, 30, meter=13.0)
        feed(history, 31, connected=False, meter=13.0)
        self.assertTrue(history.sessions[0]["partial"])
        # The next plug-in is seen from its start.
        feed(history, 600, meter=13.0)
        feed(history, 660, meter=20.0)
        feed(history, 661, connected=False, meter=20.0)
        self.assertNotIn("partial", history.sessions[1])

    async def test_restart_continues_the_open_session(self):
        history = make()
        history.update(START - timedelta(days=1), connected=False, meter_kwh=0.0,
                       tariff=1.0, currency="PLN")
        feed(history, 0, meter=10.0)
        feed(history, 20, meter=12.0)
        await history.async_save(START + timedelta(minutes=20), force=True)
        restored = make()
        restored._store = history._store
        await restored.async_load()
        restored.update(START + timedelta(minutes=25), connected=True, meter_kwh=13.0,
                        tariff=1.0, currency="PLN")
        restored.update(START + timedelta(minutes=26), connected=False, meter_kwh=13.0,
                        tariff=1.0, currency="PLN")
        [session] = restored.sessions
        self.assertEqual(session["kwh"], 3.0)
        self.assertNotIn("partial", session)

    async def test_long_gap_ends_the_session_where_it_was_last_seen(self):
        history = make()
        history._first_update = False
        feed(history, 0, meter=10.0)
        feed(history, 30, meter=14.0)
        feed(history, 30 + 7 * 60, meter=30.0)  # seven hours without readings
        first = history.sessions[0]
        self.assertEqual(first["end"], (START + timedelta(minutes=30)).isoformat())
        self.assertEqual(first["kwh"], 4.0)
        self.assertTrue(first["partial"])
        # A new session starts, but its beginning was not seen either.
        self.assertTrue(history.open["partial"])

    async def test_unplug_after_a_gap_ends_at_the_last_reading(self):
        history = make()
        history._first_update = False
        feed(history, 0, meter=1.0)
        feed(history, 40, meter=4.0)
        feed(history, 100, connected=False, meter=4.0)
        session = history.sessions[0]
        self.assertEqual(session["end"], (START + timedelta(minutes=40)).isoformat())
        self.assertTrue(session["partial"])

    async def test_meter_that_goes_back_only_sets_a_new_reference(self):
        history = make()
        history._first_update = False
        feed(history, 0, meter=20.0)
        feed(history, 10, meter=22.0)
        feed(history, 11, meter=0.0)     # restored backup
        feed(history, 12, meter=1.0)
        feed(history, 13, meter=None)    # meter missing: nothing counted
        feed(history, 14, connected=False, meter=1.5)
        self.assertEqual(history.sessions[0]["kwh"], 3.5)

    async def test_month_follows_local_start_and_open_session_counts_this_month(self):
        history = make()
        history._first_update = False
        late = datetime(2026, 11, 30, 23, 30, tzinfo=WARSAW)
        history.update(late, connected=True, meter_kwh=0.0, tariff=1.0, currency="PLN")
        history.update(late + timedelta(hours=2), connected=True, meter_kwh=8.0,
                       tariff=1.0, currency="PLN")
        history.update(late + timedelta(hours=2, minutes=1), connected=False, meter_kwh=8.0,
                       tariff=1.0, currency="PLN")
        self.assertIn("2026-11", history.months)  # started in November local time
        december = datetime(2026, 12, 3, 18, 0, tzinfo=WARSAW)
        history.update(december, connected=True, meter_kwh=8.0, tariff=1.0, currency="PLN")
        history.update(december + timedelta(hours=1), connected=True, meter_kwh=11.0,
                       tariff=1.0, currency="PLN")
        self.assertEqual(history.month_kwh(december + timedelta(hours=1)), 3.0)
        snapshot = history.snapshot(december + timedelta(hours=1))
        self.assertEqual(snapshot["open_session"]["kwh"], 3.0)
        self.assertEqual(snapshot["months"][0]["month"], "2026-11")

    async def test_old_sessions_leave_storage_but_monthly_sums_stay(self):
        history = make()
        history._first_update = False
        meter = 0.0
        for day in range(history_module.MAX_SESSIONS + 5):
            at = START + timedelta(days=day)
            history.update(at, connected=True, meter_kwh=meter, tariff=1.0, currency="PLN")
            meter += 1.0
            history.update(at + timedelta(hours=1), connected=True, meter_kwh=meter,
                           tariff=1.0, currency="PLN")
            history.update(at + timedelta(hours=1, minutes=1), connected=False,
                           meter_kwh=meter, tariff=1.0, currency="PLN")
        self.assertEqual(len(history.sessions), history_module.MAX_SESSIONS)
        total = sum(month["sessions"] for month in history.months.values())
        self.assertEqual(total, history_module.MAX_SESSIONS + 5)
        snapshot = history.snapshot(START)
        self.assertEqual(len(snapshot["sessions"]), history_module.SNAPSHOT_SESSIONS)
        self.assertGreater(snapshot["sessions"][0]["start"], snapshot["sessions"][1]["start"])

    async def test_saving_waits_between_progress_writes(self):
        history = make()
        writes = []
        original = history._store.async_save

        async def counted(data):
            writes.append(data)
            await original(data)

        history._store.async_save = counted
        feed(history, 0, meter=0.0)
        await history.async_save(START)              # start: written at once
        feed(history, 1, meter=0.2)
        await history.async_save(START + timedelta(minutes=1))   # progress: waits
        feed(history, 6, meter=1.0)
        await history.async_save(START + timedelta(minutes=6))   # five minutes later
        feed(history, 7, connected=False, meter=1.0)
        await history.async_save(START + timedelta(minutes=7))   # end: at once
        self.assertEqual(len(writes), 3)


if __name__ == "__main__":
    unittest.main()
