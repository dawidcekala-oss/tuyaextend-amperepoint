import assert from "node:assert/strict";
import test from "node:test";
import { dirname, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

globalThis.HTMLElement = class {};
globalThis.customElements = {
  elements: new Map(),
  get(name) {
    return this.elements.get(name);
  },
  define(name, element) {
    this.elements.set(name, element);
  },
};
globalThis.window = { customCards: [] };
Object.defineProperty(globalThis, "navigator", { configurable: true, value: { language: "pl" } });
globalThis.document = { activeElement: null, scrollingElement: null, querySelectorAll: () => [] };
globalThis.requestAnimationFrame = () => 0;

const here = dirname(fileURLToPath(import.meta.url));
await import(pathToFileURL(resolve(here, "../custom_components/tuyaextend_amperepoint/frontend/amperepoint-q22-card.js")));
const Card = customElements.get("amperepoint-q22-card");

const NO_EXTRAS = { car_soc: null, house_phases: [null, null, null], main_fuse_a: null, circuit_power: null, history: false };

function render({ extras = NO_EXTRAS, states = {}, entities = {}, page } = {}) {
  const card = new Card();
  card.setConfig({
    language: "pl",
    entities: {
      rawDp: "sensor.prime_raw_dp",
      power: "sensor.prime_power",
      chargingMode: "select.prime_mode",
      planner: "sensor.prime_planner",
      ...entities,
    },
  });
  card.querySelector = () => null;
  card.querySelectorAll = () => [];
  card.getBoundingClientRect = () => ({ width: 1200 });
  card.style = {};
  card._hass = {
    language: "pl",
    entities: {},
    devices: {},
    states: {
      "sensor.prime_raw_dp": { state: "18", attributes: { source_type: "amperepoint_local", source_online: true, extras } },
      "sensor.prime_power": { state: "0.0", attributes: {} },
      "select.prime_mode": { state: "charge_now", attributes: { options: ["charge_now", "charge_energy", "charge_schedule"] } },
      "sensor.prime_planner": { state: "disabled", attributes: { enabled: false, windows: [], car_soc_configured: Boolean(extras.car_soc) } },
      ...states,
    },
  };
  if (page) card._page = page;
  card.render();
  return [card, String(card.innerHTML)];
}

test("an ordinary charger shows none of the extras", () => {
  const [, html] = render();
  for (const text of ["Bateria auta", "Fazy w domu", "Obwód wallboxa", "history-toggle", "Ładuj do % baterii", "Do zadanego % baterii"]) {
    assert.doesNotMatch(html, new RegExp(text.replace(/[%]/g, "\\$&")), text);
  }
});

test("the car battery chip shows the external reading", () => {
  const [, html] = render({
    extras: { ...NO_EXTRAS, car_soc: "sensor.car_battery" },
    states: { "sensor.car_battery": { state: "62.4", attributes: { unit_of_measurement: "%" } } },
  });
  assert.match(html, /Bateria auta: <b>62%<\/b>/);
  assert.match(html, /mdi:battery-60/);
  assert.match(html, /Ładuj do % baterii/); // the planner offers the battery goal
  const [, missing] = render({
    extras: { ...NO_EXTRAS, car_soc: "sensor.car_battery" },
    states: { "sensor.car_battery": { state: "unavailable", attributes: {} } },
  });
  assert.match(missing, /Bateria auta: <b>brak odczytu<\/b>/);
});

test("house phases appear with a bar only when the main fuse is set", () => {
  const states = {
    "sensor.l1": { state: "12.5", attributes: { unit_of_measurement: "A" } },
    "sensor.l2": { state: "2300", attributes: { unit_of_measurement: "W" } },
  };
  const [, plain] = render({ extras: { ...NO_EXTRAS, house_phases: ["sensor.l1", "sensor.l2", null] }, states });
  assert.match(plain, /Fazy w domu/);
  assert.match(plain, /12\.5 A/);
  assert.match(plain, /2\.30 kW/);
  assert.doesNotMatch(plain, /house-phase[^"]*"[\s\S]*?class="bar"/);
  const [, fused] = render({ extras: { ...NO_EXTRAS, house_phases: ["sensor.l1", "sensor.l2", null], main_fuse_a: 25 }, states });
  assert.match(fused, /50% z 25 A/);   // 12.5 A of 25 A
  assert.match(fused, /40% z 25 A/);   // 2300 W / 230 V = 10 A of 25 A
  assert.doesNotMatch(fused, />L3</);
});

test("the circuit meter shows standby draw in watts", () => {
  const [, html] = render({
    extras: { ...NO_EXTRAS, circuit_power: "sensor.wallbox_circuit" },
    states: { "sensor.wallbox_circuit": { state: "4.6", attributes: { unit_of_measurement: "W" } } },
  });
  assert.match(html, /Obwód wallboxa/);
  assert.match(html, /5<span>W<\/span>/);
});

test("battery mode adds its target field and explains the reading", () => {
  const [, html] = render({
    extras: { ...NO_EXTRAS, car_soc: "sensor.car_battery" },
    entities: { targetSoc: "number.prime_target_soc" },
    states: {
      "sensor.car_battery": { state: "41", attributes: { unit_of_measurement: "%" } },
      "select.prime_mode": { state: "charge_soc", attributes: { options: ["charge_now", "charge_energy", "charge_schedule", "charge_soc"] } },
      "number.prime_target_soc": { state: "80", attributes: { min: 10, max: 100, step: 1 } },
    },
  });
  assert.match(html, /<option value="charge_soc" selected>Do zadanego % baterii<\/option>/);
  assert.match(html, /class="target-soc"[^>]*value="80"/);
  assert.match(html, /Ładowanie zatrzyma się, gdy integracja auta pokaże cel/);
});

test("history is a separate page opened from the header", () => {
  const history = {
    state: "11.5",
    attributes: {
      recording_since: "2026-12-01T10:00:00+01:00",
      open_session: null,
      months: [{ month: "2026-12", sessions: 1, kwh: 11.5, cost: 9.9, currency: "PLN", pv_kwh: 0 }],
      sessions: [{ start: "2026-12-14T21:00:00+01:00", end: "2026-12-14T23:01:00+01:00", kwh: 11.5, cost: 9.9, currency: "PLN", soc_start: 35, soc_end: 78 }],
    },
  };
  const options = {
    extras: { ...NO_EXTRAS, history: true },
    entities: { history: "sensor.prime_history" },
    states: { "sensor.prime_history": history },
  };
  const [, main] = render(options);
  assert.match(main, /class="history-toggle"[^>]*>[\s\S]*?Historia<\/button>/);
  assert.doesNotMatch(main, /Sumy miesięczne/);
  const [, page] = render({ ...options, page: "history" });
  assert.match(page, /Sumy miesięczne/);
  assert.match(page, /grudzień 2026|grudnia 2026/);
  assert.match(page, /11,50 kWh/);
  assert.match(page, /9,90 PLN/);
  assert.match(page, /2 h 1 min/);
  assert.match(page, /35% → 78%/);
  assert.doesNotMatch(page, /class="dashboard/); // the main dashboard is replaced
  assert.doesNotMatch(page, /history-toggle/);    // one way back: the button above the tables
  assert.match(page, /class="history-back"/);
});

test("the history page falls back to the dashboard when the entity disappears", () => {
  const [card, html] = render({ page: "history" });
  assert.equal(card._page, "main");
  assert.doesNotMatch(html, /Sumy miesięczne/);
});

test("the planner banner follows a battery goal", () => {
  const card = new Card();
  card.setConfig({ language: "pl", entities: {} });
  card._hass = { language: "pl", states: {}, entities: {}, devices: {} };
  assert.match(card.plannerOverrideBanner({ mode: "soc", target_soc: 80, last_soc: 61.6 }, { car_soc_pct: 61.6 }), /Ładowanie do 80% baterii[\s\S]*teraz 62%/);
  assert.match(card.plannerOverrideBanner({ mode: "soc", target_soc: 80, last_soc: 61 }, { car_soc_pct: null }), /czekam na odczyt baterii auta/);
  assert.match(card.plannerOverrideBanner({ mode: "pause", reason: "soc_target_reached", target_soc: 80, soc: 81 }), /Cel baterii osiągnięty[\s\S]*81% ≥ 80%/);
  assert.match(card.plannerOverrideBanner({ mode: "pause", reason: "soc_ready" }), /Gotowe do ładowania do % baterii/);
  assert.equal(card.plannerStateLabel("soc_no_data"), "czekam na odczyt baterii auta");
  assert.equal(card.plannerEffectiveNext({ override: { mode: "soc", target_soc: 90, last_soc: 50 } }).text, "Stop przy 90% baterii");
});
