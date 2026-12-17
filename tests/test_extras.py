"""Extra features: off by default, set in their own options item."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent))
from support import install_homeassistant_stubs, load_integration_module  # noqa: E402

SELECTOR = SimpleNamespace(
    EntitySelector=lambda config: ("entity", tuple(config["domain"])),
    EntitySelectorConfig=lambda **kw: kw,
    TextSelector=lambda config: str, TextSelectorConfig=lambda **kw: kw,
    TextSelectorType=SimpleNamespace(PASSWORD="password"))

install_homeassistant_stubs()
if not hasattr(sys.modules["homeassistant.helpers"], "selector"):
    sys.modules["homeassistant.helpers"].selector = SELECTOR
extras_flow = load_integration_module("extras_flow")
const = load_integration_module("const")
local_planner = load_integration_module("local_planner")
coordinator_module = load_integration_module("coordinator")
ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components/tuyaextend_amperepoint"
LAN_DATA = {"source_integration": "amperepoint_local", "local_host": "192.168.1.50",
            "name": "Test PRIME"}
TUYA_DATA = {"source_integration": "tuya", "source_device_id": "device"}


class _Registry:
    def __init__(self, entity_ids):
        self.entity_ids = dict(entity_ids)
        self.removed = []

    def async_get_entity_id(self, platform, domain, unique_id):
        return self.entity_ids.get((platform, domain, unique_id))

    def async_remove(self, entity_id):
        self.removed.append(entity_id)


class Options(extras_flow.ExtrasOptionsMixin):
    def __init__(self, data, options=None):
        self.changes, self.reloaded = [], []

        async def reload(entry_id):
            self.reloaded.append(entry_id)

        self._config_entry = SimpleNamespace(entry_id="entry", data=data, options=options or {})
        self.hass = SimpleNamespace(config_entries=SimpleNamespace(
            async_update_entry=lambda entry, **kw: self.changes.append(kw), async_reload=reload))

    def async_show_form(self, **kw): return {"type": "form", **kw}
    def async_abort(self, **kw): return {"type": "abort", **kw}


class ExtrasOptionsTests(unittest.IsolatedAsyncioTestCase):
    async def test_form_lists_every_extra_and_starts_empty(self):
        with patch.object(extras_flow, "selector", SELECTOR):
            form = await Options(LAN_DATA).async_step_extras()
        keys = [str(marker) for marker in form["data_schema"].schema]
        self.assertEqual(keys, [const.CONF_EXTRA_CAR_SOC, *const.EXTRA_HOUSE_KEYS,
                                const.CONF_EXTRA_MAIN_FUSE, const.CONF_EXTRA_CIRCUIT_POWER,
                                const.CONF_EXTRA_HISTORY])
        values = form["data_schema"]({})
        # Nothing is switched on by default.
        self.assertEqual(values, {const.CONF_EXTRA_HISTORY: False})

    async def test_saved_values_are_suggested_so_they_can_be_cleared(self):
        data = {**LAN_DATA, const.CONF_EXTRA_CAR_SOC: "sensor.car_battery"}
        with patch.object(extras_flow, "selector", SELECTOR):
            form = await Options(data).async_step_extras()
        marker = next(m for m in form["data_schema"].schema if str(m) == const.CONF_EXTRA_CAR_SOC)
        self.assertEqual(marker.description, {"suggested_value": "sensor.car_battery"})
        self.assertNotIn(const.CONF_EXTRA_CAR_SOC, form["data_schema"]({}))

    async def test_lan_entry_saves_into_data_and_reloads(self):
        flow = Options({**LAN_DATA, const.CONF_EXTRA_CIRCUIT_POWER: "sensor.old"},
                       options={const.CONF_EXTRA_CAR_SOC: "sensor.stale", "other": 1})
        with patch.object(extras_flow.er, "async_get", lambda hass: _Registry({})):
            result = await flow.async_step_extras({
            const.CONF_EXTRA_CAR_SOC: " sensor.car_battery ",
            const.CONF_EXTRA_HOUSE_L1: "sensor.house_l1",
            const.CONF_EXTRA_MAIN_FUSE: "25",
            const.CONF_EXTRA_HISTORY: True,
            })
        self.assertEqual(result["reason"], "extras_updated")
        data = flow.changes[0]["data"]
        self.assertEqual(data[const.CONF_EXTRA_CAR_SOC], "sensor.car_battery")
        self.assertEqual(data[const.CONF_EXTRA_HOUSE_L1], "sensor.house_l1")
        self.assertEqual(data[const.CONF_EXTRA_MAIN_FUSE], 25)
        self.assertIs(data[const.CONF_EXTRA_HISTORY], True)
        self.assertNotIn(const.CONF_EXTRA_CIRCUIT_POWER, data)  # cleared
        self.assertEqual(data["local_host"], "192.168.1.50")
        # An option copy would override the value in data.
        self.assertEqual(flow.changes[0]["options"], {"other": 1})
        self.assertEqual(flow.reloaded, ["entry"])

    async def test_switching_everything_off_leaves_no_extra_keys(self):
        flow = Options({**TUYA_DATA, const.CONF_EXTRA_HISTORY: True,
                        const.CONF_EXTRA_CAR_SOC: "sensor.car_battery"})
        registry = _Registry({
            ("sensor", const.DOMAIN, "entry_charging_history"): "sensor.prime_charging_history",
            ("number", const.DOMAIN, "entry_target_soc"): "number.prime_target_battery_level",
        })
        with patch.object(extras_flow.er, "async_get", lambda hass: registry):
            await flow.async_step_extras({const.CONF_EXTRA_HISTORY: False})
        data = flow.changes[0]["data"]
        self.assertFalse(set(const.EXTRA_KEYS) & set(data))
        # Their entities leave with them instead of staying unavailable.
        self.assertEqual(sorted(registry.removed),
                         ["number.prime_target_battery_level", "sensor.prime_charging_history"])
        # Tuya entries reload through their update listener, not here.
        self.assertEqual(flow.reloaded, [])

    async def test_entities_of_extras_still_set_are_kept(self):
        flow = Options(dict(TUYA_DATA))
        registry = _Registry({
            ("sensor", const.DOMAIN, "entry_charging_history"): "sensor.prime_charging_history",
        })
        with patch.object(extras_flow.er, "async_get", lambda hass: registry):
            await flow.async_step_extras({const.CONF_EXTRA_HISTORY: True,
                                          const.CONF_EXTRA_CAR_SOC: "sensor.car_battery"})
        self.assertEqual(registry.removed, [])

    def test_both_options_menus_offer_the_extras(self):
        config_flow = (COMPONENT / "config_flow.py").read_text(encoding="utf-8")
        self.assertIn('menu_options=["settings", "extras"]', config_flow)
        self.assertIn("ExtrasOptionsMixin", config_flow)
        local_flow = (COMPONENT / "local_flow.py").read_text(encoding="utf-8")
        self.assertIn('["local_connection", "local_tariff", "extras"]', local_flow)

    def test_translations_describe_every_field(self):
        fields = {const.CONF_EXTRA_CAR_SOC, *const.EXTRA_HOUSE_KEYS, const.CONF_EXTRA_MAIN_FUSE,
                  const.CONF_EXTRA_CIRCUIT_POWER, const.CONF_EXTRA_HISTORY}
        for path in ("strings.json", "translations/en.json", "translations/pl.json"):
            translations = json.loads((COMPONENT / path).read_text(encoding="utf-8"))
            steps = translations["options"]["step"]
            self.assertIn("extras", steps["init"]["menu_options"])
            self.assertIn("extras", steps["local_options"]["menu_options"])
            self.assertEqual(set(steps["extras"]["data"]), fields)
            self.assertEqual(set(steps["extras"]["data_description"]), fields)
            self.assertIn("extras_updated", translations["options"]["abort"])
            self.assertIn("target_soc", translations["entity"]["number"])
            self.assertIn("charging_history", translations["entity"]["sensor"])
        services = (COMPONENT / "services.yaml").read_text(encoding="utf-8")
        self.assertIn("- soc", services)
        self.assertIn("soc_pct:", services)


def _state(value, unit=None, updated=None):
    return SimpleNamespace(state=value, attributes={"unit_of_measurement": unit} if unit else {},
                           last_reported=updated, last_updated=updated)


def _coordinator(data, states):
    coordinator = coordinator_module.AmperePointCoordinator.__new__(
        coordinator_module.AmperePointCoordinator)
    coordinator.config_entry = SimpleNamespace(data=data, options={})
    coordinator.hass = SimpleNamespace(states=SimpleNamespace(get=states.get))
    return coordinator


class CoordinatorExtrasTests(unittest.TestCase):
    def test_nothing_is_read_without_extras(self):
        coordinator = _coordinator({}, {})
        data = coordinator._extras_data()
        self.assertIsNone(data["car_soc_pct"])
        self.assertEqual(data["extras"], {"car_soc": None, "house_phases": [None, None, None],
                                          "main_fuse_a": None, "circuit_power": None,
                                          "history": False})
        self.assertFalse(coordinator.car_soc_configured)

    def test_car_battery_reading_with_its_time(self):
        updated = datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)
        coordinator = _coordinator(
            {const.CONF_EXTRA_CAR_SOC: "sensor.car_battery", const.CONF_EXTRA_MAIN_FUSE: 25,
             const.CONF_EXTRA_HOUSE_L2: "sensor.l2"},
            {"sensor.car_battery": _state("62.4", "%", updated)})
        data = coordinator._extras_data()
        self.assertEqual(data["car_soc_pct"], 62.4)
        self.assertEqual(data["car_soc_updated_at"], updated.isoformat())
        self.assertEqual(data["extras"]["house_phases"], [None, "sensor.l2", None])
        self.assertEqual(data["extras"]["main_fuse_a"], 25)
        self.assertTrue(coordinator.car_soc_configured)

    def test_unreadable_or_impossible_battery_levels_are_no_reading(self):
        for value in ("unavailable", "unknown", "abc", "101", "-1"):
            coordinator = _coordinator({const.CONF_EXTRA_CAR_SOC: "sensor.car_battery"},
                                       {"sensor.car_battery": _state(value, "%")})
            self.assertIsNone(coordinator._extras_data()["car_soc_pct"], value)


class _LanCoordinator:
    def __init__(self, soc_entity=True, soc=40.0):
        self.data = dict(source_online=True, work_mode="charge_now", current_limit_a=16,
                         switch_enabled=False, local_session_energy_kwh=0, car_soc_pct=soc)
        self.model_limits = SimpleNamespace(min_current_a=6, max_current_a=16)
        self.car_soc_configured = soc_entity
        self.commands = []

    def dp_definition(self, code):
        return {"max": 16}

    async def async_set_charging(self, enabled):
        self.commands.append(("switch", enabled))
        self.data["switch_enabled"] = enabled

    async def async_set_current_limit(self, value):
        self.commands.append(("current", value))
        self.data["current_limit_a"] = value

    async def async_request_refresh(self):
        pass


def _planner(**kwargs):
    return local_planner.AmperePointLocalPlanner(
        SimpleNamespace(), SimpleNamespace(entry_id="test"), _LanCoordinator(**kwargs))


class BatteryTargetTests(unittest.IsolatedAsyncioTestCase):
    async def test_mode_is_offered_only_with_a_car_battery_entity(self):
        self.assertEqual(_planner(soc_entity=False).modes, local_planner.MODES)
        self.assertEqual(_planner().modes, [*local_planner.MODES, "charge_soc"])
        planner = _planner(soc_entity=False)
        with self.assertRaises(local_planner.PlannerConfigError):
            await planner.async_set_mode("charge_soc")
        with self.assertRaises(local_planner.PlannerConfigError):
            await planner.async_set_override("soc", soc_pct=80)
        self.assertEqual(planner.coordinator.commands, [])

    async def test_charges_from_start_until_the_car_reports_the_target(self):
        planner = _planner()
        await planner.async_set_mode("charge_soc")
        self.assertEqual(planner.override["reason"], "soc_ready")
        self.assertEqual(planner.coordinator.commands, [])  # waits for Start
        await planner.async_set_target_soc(80)
        await planner.async_user_charging(True)
        self.assertTrue(planner.coordinator.data["switch_enabled"])
        self.assertEqual(planner.charging_mode, "charge_soc")
        planner.coordinator.data["car_soc_pct"] = 79.0
        await planner.async_evaluate("reading")
        self.assertTrue(planner.coordinator.data["switch_enabled"])
        planner.coordinator.data["car_soc_pct"] = 80.0
        await planner.async_evaluate("reading")
        self.assertFalse(planner.coordinator.data["switch_enabled"])
        self.assertEqual(planner.override["reason"], "soc_target_reached")
        self.assertEqual(planner.charging_mode, "charge_soc")
        self.assertEqual(planner.snapshot()["target_soc_pct"], 80)

    async def test_start_needs_a_battery_reading(self):
        planner = _planner(soc=None)
        await planner.async_set_mode("charge_soc")
        with self.assertRaises(local_planner.PlannerConfigError):
            await planner.async_user_charging(True)
        self.assertEqual(planner.coordinator.commands, [])

    async def test_lost_reading_continues_for_a_while_then_waits_and_resumes(self):
        planner = _planner()
        now = [datetime(2026, 12, 17, 18, 0, tzinfo=timezone.utc)]
        planner_dt = sys.modules[local_planner.AmperePointPlanner.__module__].dt_util
        with patch.object(planner_dt, "now", lambda: now[0]):
            await planner.async_set_override("soc", soc_pct=90)
            self.assertTrue(planner.coordinator.data["switch_enabled"])
            planner.coordinator.data["car_soc_pct"] = None
            now[0] += timedelta(minutes=29)
            await planner.async_evaluate("reading")
            self.assertTrue(planner.coordinator.data["switch_enabled"])
            now[0] += timedelta(minutes=2)
            await planner.async_evaluate("reading")
            self.assertFalse(planner.coordinator.data["switch_enabled"])
            await planner.async_evaluate("readback")  # the stop is confirmed
            self.assertEqual(planner.state, "soc_no_data")
            self.assertEqual(planner.override["mode"], "soc")  # the goal is kept
            planner.coordinator.data["car_soc_pct"] = 70.0
            now[0] += timedelta(minutes=1)
            await planner.async_evaluate("reading")
            await planner.async_evaluate("reading")
        self.assertTrue(planner.coordinator.data["switch_enabled"])

    async def test_removing_the_battery_entity_ends_the_goal(self):
        planner = _planner()
        await planner.async_set_override("soc", soc_pct=90)
        self.assertTrue(planner.coordinator.data["switch_enabled"])
        planner.coordinator.car_soc_configured = False
        await planner.async_evaluate("reading")
        self.assertIsNone(planner.override)
        self.assertFalse(planner.coordinator.data["switch_enabled"])
        self.assertEqual(planner.charging_mode, "charge_now")

    async def test_target_is_validated_and_survives_a_restart(self):
        planner = _planner()
        for value in (9, 101, 55.5, float("nan")):
            with self.assertRaises(local_planner.PlannerConfigError):
                await planner.async_set_target_soc(value)
        await planner.async_set_target_soc(65)
        await planner.async_set_mode("charge_soc")
        restored = _planner()
        restored._store = planner._store
        await restored.async_load()
        self.assertEqual(restored.target_soc_pct, 65)
        self.assertEqual(restored.charging_mode, "charge_soc")
        without_entity = _planner(soc_entity=False)
        without_entity._store = planner._store
        await without_entity.async_load()
        self.assertEqual(without_entity.charging_mode, "charge_now")

    async def test_target_number_and_mode_select_use_the_planner(self):
        number = load_integration_module("number")
        select = load_integration_module("select")
        planner = _planner()
        coordinator = planner.coordinator
        coordinator.config_entry = planner.entry
        coordinator.planner = planner
        target = number.AmperePointTargetSocNumber(coordinator)
        await target.async_set_native_value(70)
        self.assertEqual(target.native_value, 70)
        self.assertEqual((target._attr_native_min_value, target._attr_native_max_value), (10, 100))
        mode = select.AmperePointChargingModeSelect(coordinator)
        self.assertIn("charge_soc", mode.options)


class EntityCreationTests(unittest.IsolatedAsyncioTestCase):
    async def _entities(self, platform, coordinator):
        module = load_integration_module(platform)
        added = []
        hass = SimpleNamespace(data={const.DOMAIN: {"entry": coordinator}})
        entry = SimpleNamespace(entry_id="entry", data={}, options={})
        await module.async_setup_entry(hass, entry, added.extend)
        return added

    def _coordinator(self, **attributes):
        defaults = dict(
            config_entry=SimpleNamespace(entry_id="entry", data={}, options={}, title="PRIME"),
            data={}, planner=None, history=None, supports_surplus=False,
            car_soc_configured=False, native_source=None,
            can_write_dp=lambda code: False,
        )
        return SimpleNamespace(**{**defaults, **attributes})

    async def test_no_extra_entities_by_default(self):
        coordinator = self._coordinator(planner=SimpleNamespace())
        sensors = await self._entities("sensor", coordinator)
        numbers = await self._entities("number", coordinator)
        keys = {entity.entity_description.key for entity in sensors + numbers}
        self.assertNotIn("charging_history", keys)
        self.assertNotIn("target_soc", keys)

    async def test_extra_entities_follow_the_options(self):
        history = SimpleNamespace(snapshot=lambda now: {"sessions": []})
        coordinator = self._coordinator(planner=SimpleNamespace(), history=history,
                                        car_soc_configured=True)
        sensors = await self._entities("sensor", coordinator)
        numbers = await self._entities("number", coordinator)
        keys = {entity.entity_description.key for entity in sensors + numbers}
        self.assertIn("charging_history", keys)
        self.assertIn("target_soc", keys)
        history_sensor = next(e for e in sensors if e.entity_description.key == "charging_history")
        self.assertIn("sessions", history_sensor._unrecorded_attributes)


if __name__ == "__main__":
    unittest.main()
