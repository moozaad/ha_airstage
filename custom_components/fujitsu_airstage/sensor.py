"""Sensor platform for Airstage integration."""

from __future__ import annotations

from decimal import Decimal

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory, UnitOfTemperature
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import slugify
from pyairstage.constants import CAPABILITY_NOT_AVAILABLE, ACParameter

from .const import DOMAIN as AIRSTAGE_DOMAIN
from .entity import AirstageAcEntity
from .models import AirstageData
from .service import SERVICE_FIELDS, VERSIONS, number, text_value


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Airstage sensor platform."""
    instance: AirstageData = hass.data[AIRSTAGE_DOMAIN][config_entry.entry_id]

    entities: list[SensorEntity] = []
    if devices := instance.coordinator.data:
        for ac_key in devices:
            data = {x["name"]: x for x in devices[ac_key]["parameters"]}
            if (
                data.get(ACParameter.INDOOR_TEMPERATURE, {}).get(
                    "value", CAPABILITY_NOT_AVAILABLE
                )
                != CAPABILITY_NOT_AVAILABLE
            ):
                entities.append(
                    AirstageTemp(
                        instance,
                        ac_key,
                        ACParameter.INDOOR_TEMPERATURE,
                        "Indoor",
                    )
                )
            if (
                data.get(ACParameter.OUTDOOR_TEMPERATURE, {}).get(
                    "value", CAPABILITY_NOT_AVAILABLE
                )
                != CAPABILITY_NOT_AVAILABLE
            ):
                entities.append(
                    AirstageTemp(
                        instance,
                        ac_key,
                        ACParameter.OUTDOOR_TEMPERATURE,
                        "Outdoor",
                    )
                )

            if instance.diagnostics:
                entities.append(
                    AirstageDiagnostic(
                        instance, ac_key, "iu_err_code", "Reported error code"
                    )
                )
                if (
                    number(data.get(ACParameter.POWER_CONSUMPTION, {}).get("value"))
                    is not None
                ):
                    entities.append(
                        AirstageDiagnostic(
                            instance, ac_key, "iu_pow_cons", "Consumption counter (raw)"
                        )
                    )

    async_add_entities(entities)
    if not devices or not instance.diagnostics:
        return

    pending = set(devices)
    unsubscribe = None

    @callback
    def stop_discovery() -> None:
        """Remove the temporary listener once, on recovery or entry unload."""
        nonlocal unsubscribe
        pending.clear()
        if unsubscribe is not None:
            unsubscribe()
            unsubscribe = None

    @callback
    def add_discovered_sensors() -> None:
        """Register optional entities once, including after a failed first read."""
        diagnostics = instance.diagnostics
        if not pending or not diagnostics or not diagnostics.metadata:
            return
        labels = {
            key: label
            for key, label in VERSIONS.items()
            if text_value(diagnostics.metadata.get(key))
        }
        if diagnostics.supported:
            labels.update(
                {key: f"{label} (raw)" for key, label in SERVICE_FIELDS.items()}
            )
        if labels:
            async_add_entities(
                [
                    AirstageDiagnostic(instance, ac_key, key, label)
                    for ac_key in pending
                    for key, label in labels.items()
                ]
            )
        stop_discovery()

    add_discovered_sensors()
    if pending:
        unsubscribe = instance.coordinator.async_add_listener(add_discovered_sensors)
        config_entry.async_on_unload(stop_discovery)


class AirstageDiagnostic(AirstageAcEntity, SensorEntity):
    """Local diagnostics without inferred units or long-term statistics."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self, instance: AirstageData, ac_key: str, key: str, label: str
    ) -> None:
        super().__init__(instance, ac_key)
        self.key = key
        self._attr_unique_id = f"{ac_key}-{key}"
        self._attr_name = label
        self._attr_entity_registry_enabled_default = (
            key not in SERVICE_FIELDS and key != "iu_pow_cons"
        )
        self.coordinator_context = key

    @property
    def native_value(self) -> int | str | None:
        diagnostics = self.instance.diagnostics
        if diagnostics is None:
            return None
        if self.key in VERSIONS:
            return text_value(diagnostics.metadata.get(self.key))
        if self.key in SERVICE_FIELDS:
            sample = diagnostics.sample(self.key)
            return sample[0] if sample else None
        parameters = self.coordinator.data.get(self.ac_key, {}).get("parameters", [])
        raw = next(
            (p.get("value") for p in parameters if p.get("name") == self.key), None
        )
        if self.key == "iu_pow_cons":
            count = number(raw)
            return count if count is not None and count >= 0 else None
        return text_value(raw)

    @property
    def available(self) -> bool:
        return super().available and self.native_value is not None

    @property
    def extra_state_attributes(self) -> dict:
        diagnostics = self.instance.diagnostics
        if diagnostics and (sample := diagnostics.sample(self.key)):
            return {"last_observed_refresh": sample[1].isoformat()}
        return {}


class AirstageTemp(AirstageAcEntity, SensorEntity):
    """Representation of Airstage temperature sensor."""

    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self,
        instance: AirstageData,
        ac_key: str,
        parameter: ACParameter,
        name: str,
    ) -> None:
        """Initialize an Airstage Temp Sensor."""
        super().__init__(instance, ac_key)
        self.parameter = parameter
        self._attr_name = f"{name} temperature"
        self._attr_unique_id += f"{slugify(name)}-temp"

    @property
    def native_value(self) -> Decimal | None:
        """Return the current value of the measured temperature."""
        if self.parameter is ACParameter.INDOOR_TEMPERATURE:
            value = self._ac.get_display_temperature()
            return Decimal(value) if value is not None else None

        if self.parameter is ACParameter.OUTDOOR_TEMPERATURE:
            value = self._ac.get_outdoor_temperature()
            return Decimal(value) if value is not None else None
