"""Base entities for the mygrid integration."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import Charger, Socket
from .const import DOMAIN
from .coordinator import MyGridCoordinator


class MyGridBaseEntity(CoordinatorEntity[MyGridCoordinator]):
    """Common wiring for every entity."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: MyGridCoordinator) -> None:
        super().__init__(coordinator)


class MyGridChargerEntity(MyGridBaseEntity):
    """An entity belonging to a charger device."""

    def __init__(self, coordinator: MyGridCoordinator, charger: Charger) -> None:
        super().__init__(coordinator)
        self._device_id = charger.device_id
        self._device_name = charger.name

    @property
    def charger(self) -> Charger | None:
        """Always read live state from the coordinator, not a stale copy."""
        if self.coordinator.data is None:
            return None
        return self.coordinator.data.charger(self._device_id)

    @property
    def device_info(self) -> DeviceInfo:
        charger = self.charger
        return DeviceInfo(
            identifiers={(DOMAIN, self._device_id)},
            name=self._device_name,
            manufacturer=(charger.manufacturer if charger else None) or "mygrid",
            model=charger.model if charger else None,
            serial_number=charger.serial_number if charger else None,
            sw_version=charger.firmware_version if charger else None,
            suggested_area=charger.address if charger else None,
        )

    @property
    def available(self) -> bool:
        if not super().available:
            return False
        charger = self.charger
        return charger is not None and charger.active_connection


class MyGridSocketEntity(MyGridChargerEntity):
    """An entity belonging to one socket of a charger."""

    def __init__(
        self, coordinator: MyGridCoordinator, charger: Charger, socket: Socket
    ) -> None:
        super().__init__(coordinator, charger)
        self._socket_id = socket.socket_id
        self._socket_name = socket.name

    @property
    def socket(self) -> Socket | None:
        """Return the current socket object from the coordinator."""
        charger = self.charger
        if charger is None:
            return None
        for socket in charger.sockets:
            if socket.socket_id == self._socket_id:
                return socket
        return None

    @property
    def name(self) -> str | None:
        """Do not override name.

        Home Assistant composes the entity name from the device name plus the
        translation key. Overriding it fights that and produces names like
        "Garage LP1 LP1". The socket label is exposed as an attribute instead.
        """
        return None

    @property
    def extra_state_attributes(self) -> dict[str, object]:
        return {"socket": self._socket_name, "socket_id": self._socket_id}
