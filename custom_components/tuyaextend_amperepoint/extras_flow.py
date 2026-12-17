"""Options step for the optional extras: nothing shows until it is set here."""
from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.helpers import entity_registry as er, selector

from .const import (
    CONF_EXTRA_CAR_SOC,
    CONF_EXTRA_CIRCUIT_POWER,
    CONF_EXTRA_HISTORY,
    CONF_EXTRA_MAIN_FUSE,
    DOMAIN,
    EXTRA_ENTITY_KEYS,
    EXTRA_HOUSE_KEYS,
    EXTRA_KEYS,
)
from .local_source import LOCAL_SOURCE

# Entities from other integrations. The car battery may also come from a
# number or input_number some car integrations use.
_DOMAINS = {
    CONF_EXTRA_CAR_SOC: ["sensor", "input_number", "number"],
    **{key: ["sensor"] for key in EXTRA_HOUSE_KEYS},
    CONF_EXTRA_CIRCUIT_POWER: ["sensor"],
}

# Entities that exist only while their extra is set: (platform, key, extra).
_EXTRA_ENTITIES = (
    ("sensor", "charging_history", CONF_EXTRA_HISTORY),
    ("number", "target_soc", CONF_EXTRA_CAR_SOC),
)


def _suggested(key: str, value: Any) -> vol.Optional:
    # A suggested value, unlike a default, lets the user clear the field.
    if value in (None, ""):
        return vol.Optional(key)
    return vol.Optional(key, description={"suggested_value": value})


def extras_schema(current: dict[str, Any]) -> vol.Schema:
    fields: dict[Any, Any] = {}
    for key in EXTRA_ENTITY_KEYS:
        if key == CONF_EXTRA_CIRCUIT_POWER:
            fields[_suggested(CONF_EXTRA_MAIN_FUSE, current.get(CONF_EXTRA_MAIN_FUSE))] = vol.All(
                vol.Coerce(int), vol.Range(min=6, max=630)
            )
        fields[_suggested(key, current.get(key))] = selector.EntitySelector(
            selector.EntitySelectorConfig(domain=_DOMAINS[key])
        )
    fields[
        vol.Required(CONF_EXTRA_HISTORY, default=bool(current.get(CONF_EXTRA_HISTORY, False)))
    ] = bool
    return vol.Schema(fields)


class ExtrasOptionsMixin:
    """The "Extra features" item of the integration's options."""

    async def async_step_extras(self, user_input: dict[str, Any] | None = None):
        entry = self._config_entry
        current = {**entry.data, **entry.options}
        if user_input is None:
            return self.async_show_form(step_id="extras", data_schema=extras_schema(current))

        data = {key: value for key, value in entry.data.items() if key not in EXTRA_KEYS}
        for key in EXTRA_ENTITY_KEYS:
            value = str(user_input.get(key) or "").strip()
            if value:
                data[key] = value
        fuse = user_input.get(CONF_EXTRA_MAIN_FUSE)
        if fuse not in (None, ""):
            data[CONF_EXTRA_MAIN_FUSE] = int(fuse)
        if user_input.get(CONF_EXTRA_HISTORY):
            data[CONF_EXTRA_HISTORY] = True
        # The extras live in data, where the main options form cannot drop
        # them; an option copy would override the new value.
        options = {key: value for key, value in entry.options.items() if key not in EXTRA_KEYS}
        # An extra switched off takes its entity along instead of leaving an
        # unavailable leftover. Stored history stays for a later switch-on.
        registry = er.async_get(self.hass)
        for platform, key, extra in _EXTRA_ENTITIES:
            if data.get(extra):
                continue
            entity_id = registry.async_get_entity_id(platform, DOMAIN, f"{entry.entry_id}_{key}")
            if entity_id:
                registry.async_remove(entity_id)
        self.hass.config_entries.async_update_entry(entry, data=data, options=options)
        if entry.data.get("source_integration") == LOCAL_SOURCE:
            # LAN entries have no update listener: reload them here. Other
            # entries reload through their listener.
            await self.hass.config_entries.async_reload(entry.entry_id)
        return self.async_abort(reason="extras_updated")
