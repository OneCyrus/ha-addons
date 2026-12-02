"""Sensor platform: per-socket state, power, session and tariff data.

Field shapes verified against the live API - see API-NOTES.md.
"""

from __future__ import annotations

from typing import ClassVar

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    UnitOfEnergy,
    UnitOfPower,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api import Charger, Socket
from .coordinator import EnoteaCoordinator, effective_status
from .entity import EnoteaChargerEntity, EnoteaSocketEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Create a sensor per socket, plus charger-level sensors."""
    coordinator = entry.runtime_data
    entities: list[SensorEntity] = []

    for charger in (coordinator.data.chargers if coordinator.data else []):
        entities.append(EnoteaChargerStatusSensor(coordinator, charger))
        entities.append(EnoteaPriceSensor(coordinator, charger))
        entities.append(EnoteaLifetimeEnergySensor(coordinator, charger))
        if charger.power_active_import is not None:
            entities.append(EnoteaPowerSensor(coordinator, charger))
        for socket in charger.sockets:
            entities.append(EnoteaSocketStateSensor(coordinator, charger, socket))
            entities.append(EnoteaSessionEnergySensor(coordinator, charger, socket))
            if socket.max_power:
                entities.append(EnoteaMaxPowerSensor(coordinator, charger, socket))

    async_add_entities(entities)


class EnoteaChargerStatusSensor(EnoteaChargerEntity, SensorEntity):
    """Rollup status of the charger as reported by the API."""

    _attr_translation_key = "charger_status"
    _attr_device_class = SensorDeviceClass.ENUM

    def __init__(self, coordinator: EnoteaCoordinator, charger: Charger) -> None:
        super().__init__(coordinator, charger)
        self._attr_unique_id = f"{charger.device_id}_charger_status"
        self._attr_options = [
            "Available",
            "Charging",
            "Preparing",
            "Finishing",
            "SuspendedCAR",
            "SuspendedCHARGER",
            "Offline",
            "Unavailable",
            "Error",
            "Unknown",
        ]

    @property
    def native_value(self) -> str | None:
        charger = self.charger
        if charger is None:
            return None
        return charger.status


class EnoteaSocketStateSensor(EnoteaSocketEntity, SensorEntity):
    """Authoritative per-socket state."""

    _attr_translation_key = "socket_state"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options: ClassVar[list[str]] = [
        "Available",
        "Charging",
        "Preparing",
        "Finishing",
        "SuspendedCAR",
        "SuspendedCHARGER",
        "Offline",
        "Unavailable",
        "Error",
        "Unknown",
    ]

    def __init__(
        self, coordinator: EnoteaCoordinator, charger: Charger, socket: Socket
    ) -> None:
        super().__init__(coordinator, charger, socket)
        self._attr_unique_id = f"{charger.device_id}_{socket.socket_id}_state"
        self._attr_translation_placeholders = {"socket": socket.name or str(socket.socket_id)}

    @property
    def native_value(self) -> str | None:
        charger = self.charger
        socket = self.socket
        if charger is None or socket is None:
            return None
        return effective_status(charger, socket.status, socket.status_report)

    @property
    def extra_state_attributes(self) -> dict[str, object]:
        socket = self.socket
        if socket is None:
            return {}
        return {
            **super().extra_state_attributes,
            "raw_status": socket.status,
            "last_reported_status": socket.last_reported_status,
            "status_report": socket.status_report,
            "socket_type": socket.type,
            "outlet": socket.outlet,
        }


class EnoteaSessionEnergySensor(EnoteaSocketEntity, SensorEntity):
    """Energy delivered by the running session on this socket."""

    _attr_translation_key = "session_energy"
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_state_class = SensorStateClass.TOTAL_INCREASING

    def __init__(
        self, coordinator: EnoteaCoordinator, charger: Charger, socket: Socket
    ) -> None:
        super().__init__(coordinator, charger, socket)
        self._attr_unique_id = f"{charger.device_id}_{socket.socket_id}_session_energy"
        self._attr_translation_placeholders = {"socket": socket.name or str(socket.socket_id)}

    @property
    def native_value(self) -> float | None:
        charger = self.charger
        socket = self.socket
        if charger is None or socket is None:
            return None
        live = self.coordinator.data.live_for(charger.device_id, socket.socket_id)
        return live.energy_kwh if live else None

    @property
    def extra_state_attributes(self) -> dict[str, object]:
        charger = self.charger
        socket = self.socket
        if charger is None or socket is None:
            return {}
        live = self.coordinator.data.live_for(charger.device_id, socket.socket_id)
        if live is None:
            return {}
        return {
            **super().extra_state_attributes,
            "transaction_id": live.transaction_id,
            "session_start": live.start,
        }


class EnoteaPowerSensor(EnoteaChargerEntity, SensorEntity):
    """Current power draw of the charger."""

    _attr_translation_key = "power"
    _attr_device_class = SensorDeviceClass.POWER
    _attr_native_unit_of_measurement = UnitOfPower.KILO_WATT
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: EnoteaCoordinator, charger: Charger) -> None:
        super().__init__(coordinator, charger)
        self._attr_unique_id = f"{charger.device_id}_power"

    @property
    def native_value(self) -> float | None:
        charger = self.charger
        if charger is None or charger.power_active_import is None:
            return None
        # API reports watts.
        return round(float(charger.power_active_import) / 1000.0, 2)


class EnoteaMaxPowerSensor(EnoteaSocketEntity, SensorEntity):
    """Rated maximum power of the socket."""

    _attr_translation_key = "max_power"
    _attr_device_class = SensorDeviceClass.POWER
    _attr_native_unit_of_measurement = UnitOfPower.KILO_WATT

    def __init__(
        self, coordinator: EnoteaCoordinator, charger: Charger, socket: Socket
    ) -> None:
        super().__init__(coordinator, charger, socket)
        self._attr_unique_id = f"{charger.device_id}_{socket.socket_id}_max_power"
        self._attr_translation_placeholders = {"socket": socket.name or str(socket.socket_id)}

    @property
    def native_value(self) -> float | None:
        socket = self.socket
        if socket is None or not socket.max_power:
            return None
        return round(float(socket.max_power) / 1000.0, 1)


class EnoteaPriceSensor(EnoteaChargerEntity, SensorEntity):
    """Current energy price for this charger, per kWh including VAT."""

    _attr_translation_key = "price_per_kwh"
    _attr_icon = "mdi:currency-chf"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: EnoteaCoordinator, charger: Charger) -> None:
        super().__init__(coordinator, charger)
        self._attr_unique_id = f"{charger.device_id}_price_per_kwh"

    @property
    def native_unit_of_measurement(self) -> str | None:
        tariff = self.coordinator.data.tariff(self._device_id)
        currency = (tariff.currency if tariff else None) or "CHF"
        return f"{currency}/kWh"

    @property
    def native_value(self) -> float | None:
        tariff = self.coordinator.data.tariff(self._device_id)
        if tariff is not None and tariff.energy_price_per_kwh is not None:
            return tariff.energy_price_per_kwh
        # /chargers/{id}/tariff answers 404 "Charger not found" for this account,
        # so fall back to the rate the charger is actually billing at, which the
        # live and history payloads carry as pricePerUnitEnergy.
        return self.coordinator.data.effective_price(self._device_id)

    @property
    def extra_state_attributes(self) -> dict[str, object]:
        tariff = self.coordinator.data.tariff(self._device_id)
        if tariff is None:
            price, source = self.coordinator.data.effective_price_with_source(
                self._device_id
            )
            return {"price_source": source} if price is not None else {}
        return {
            "price_source": "tariff",
            "session_fee": tariff.session_fee,
            "valid_from": tariff.valid_from,
            "valid_to": tariff.valid_to,
            "price_elements": [
                {
                    "type": el.type,
                    "price": el.price,
                    "unit": el.price_unit,
                    "tax_percent": el.tax,
                }
                for el in tariff.price_elements
            ],
        }


class EnoteaLifetimeEnergySensor(EnoteaChargerEntity, SensorEntity):
    """Lifetime energy from the charger's own meter counter."""

    _attr_translation_key = "lifetime_energy"
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_icon = "mdi:counter"

    def __init__(self, coordinator: EnoteaCoordinator, charger: Charger) -> None:
        super().__init__(coordinator, charger)
        self._attr_unique_id = f"{charger.device_id}_lifetime_energy"

    @property
    def native_value(self) -> float | None:
        value = self.coordinator.data.lifetime_energy(self._device_id)
        return round(value, 3) if value is not None else None
