"""Sensor platform: per-socket state, power and session data."""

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
from .coordinator import MyGridCoordinator, effective_status
from .entity import MyGridChargerEntity, MyGridSocketEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Create a sensor per socket, plus charger-level sensors."""
    coordinator = entry.runtime_data
    entities: list[SensorEntity] = []

    for charger in (coordinator.data.chargers if coordinator.data else []):
        entities.append(MyGridChargerStatusSensor(coordinator, charger))
        if charger.power_active_import is not None:
            entities.append(MyGridPowerSensor(coordinator, charger))
        for socket in charger.sockets:
            entities.append(MyGridSocketStateSensor(coordinator, charger, socket))
            entities.append(MyGridSessionEnergySensor(coordinator, charger, socket))
            if socket.max_power:
                entities.append(MyGridMaxPowerSensor(coordinator, charger, socket))

    async_add_entities(entities)


class MyGridChargerStatusSensor(MyGridChargerEntity, SensorEntity):
    """Rollup status of the charger as reported by the API."""

    _attr_translation_key = "charger_status"
    _attr_device_class = SensorDeviceClass.ENUM

    def __init__(self, coordinator: MyGridCoordinator, charger: Charger) -> None:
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


class MyGridSocketStateSensor(MyGridSocketEntity, SensorEntity):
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
        self, coordinator: MyGridCoordinator, charger: Charger, socket: Socket
    ) -> None:
        super().__init__(coordinator, charger, socket)
        self._attr_unique_id = f"{charger.device_id}_{socket.socket_id}_state"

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


class MyGridSessionEnergySensor(MyGridSocketEntity, SensorEntity):
    """Energy delivered by the running session on this socket."""

    _attr_translation_key = "session_energy"
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_state_class = SensorStateClass.TOTAL_INCREASING

    def __init__(
        self, coordinator: MyGridCoordinator, charger: Charger, socket: Socket
    ) -> None:
        super().__init__(coordinator, charger, socket)
        self._attr_unique_id = f"{charger.device_id}_{socket.socket_id}_session_energy"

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


class MyGridPowerSensor(MyGridChargerEntity, SensorEntity):
    """Current power draw of the charger."""

    _attr_translation_key = "power"
    _attr_device_class = SensorDeviceClass.POWER
    _attr_native_unit_of_measurement = UnitOfPower.KILO_WATT
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: MyGridCoordinator, charger: Charger) -> None:
        super().__init__(coordinator, charger)
        self._attr_unique_id = f"{charger.device_id}_power"

    @property
    def native_value(self) -> float | None:
        charger = self.charger
        if charger is None or charger.power_active_import is None:
            return None
        # API reports watts.
        return round(float(charger.power_active_import) / 1000.0, 2)


class MyGridMaxPowerSensor(MyGridSocketEntity, SensorEntity):
    """Rated maximum power of the socket."""

    _attr_translation_key = "max_power"
    _attr_device_class = SensorDeviceClass.POWER
    _attr_native_unit_of_measurement = UnitOfPower.KILO_WATT

    def __init__(
        self, coordinator: MyGridCoordinator, charger: Charger, socket: Socket
    ) -> None:
        super().__init__(coordinator, charger, socket)
        self._attr_unique_id = f"{charger.device_id}_{socket.socket_id}_max_power"

    @property
    def native_value(self) -> float | None:
        socket = self.socket
        if socket is None or not socket.max_power:
            return None
        return round(float(socket.max_power) / 1000.0, 1)
