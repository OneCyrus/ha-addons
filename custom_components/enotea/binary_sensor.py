"""Binary sensors: cable connection and charging activity."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api import Charger, Socket
from .const import (
    STATUS_CHARGING,
    STATUS_FINISHING,
    STATUS_PREPARING,
    STATUS_SUSPENDED_CAR,
    STATUS_SUSPENDED_CHARGER,
)
from .coordinator import EnoteaCoordinator, effective_status
from .entity import EnoteaSocketEntity

# A car is considered plugged in from the moment the socket leaves Available
# until it finishes.
PLUGGED_STATES = frozenset(
    {
        STATUS_CHARGING,
        STATUS_PREPARING,
        STATUS_SUSPENDED_CAR,
        STATUS_SUSPENDED_CHARGER,
        STATUS_FINISHING,
    }
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Create one binary sensor per socket."""
    coordinator = entry.runtime_data
    entities: list[BinarySensorEntity] = []

    for charger in (coordinator.data.chargers if coordinator.data else []):
        for socket in charger.sockets:
            entities.append(EnoteaChargingBinarySensor(coordinator, charger, socket))
            entities.append(EnoteaPluggedBinarySensor(coordinator, charger, socket))

    async_add_entities(entities)


class EnoteaChargingBinarySensor(EnoteaSocketEntity, BinarySensorEntity):
    """On while the socket is actively charging."""

    _attr_translation_key = "charging"
    _attr_device_class = BinarySensorDeviceClass.BATTERY_CHARGING

    def __init__(
        self, coordinator: EnoteaCoordinator, charger: Charger, socket: Socket
    ) -> None:
        super().__init__(coordinator, charger, socket)
        self._attr_unique_id = f"{charger.device_id}_{socket.socket_id}_charging"
        self._attr_translation_placeholders = {"socket": socket.name or str(socket.socket_id)}

    @property
    def is_on(self) -> bool | None:
        charger = self.charger
        socket = self.socket
        if charger is None or socket is None:
            return None
        return (
            effective_status(charger, socket.status, socket.status_report)
            == STATUS_CHARGING
        )


class EnoteaPluggedBinarySensor(EnoteaSocketEntity, BinarySensorEntity):
    """On while a vehicle is connected to the socket."""

    _attr_translation_key = "plugged"
    _attr_device_class = BinarySensorDeviceClass.PLUG

    def __init__(
        self, coordinator: EnoteaCoordinator, charger: Charger, socket: Socket
    ) -> None:
        super().__init__(coordinator, charger, socket)
        self._attr_unique_id = f"{charger.device_id}_{socket.socket_id}_plugged"
        self._attr_translation_placeholders = {"socket": socket.name or str(socket.socket_id)}

    @property
    def is_on(self) -> bool | None:
        charger = self.charger
        socket = self.socket
        if charger is None or socket is None:
            return None
        status = effective_status(charger, socket.status, socket.status_report)
        return status in PLUGGED_STATES
