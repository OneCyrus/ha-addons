"""Base entities for the enotea integration."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import Charger, Socket
from .const import DOMAIN
from .coordinator import EnoteaCoordinator


class EnoteaBaseEntity(CoordinatorEntity[EnoteaCoordinator]):
    """Common wiring for every entity."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: EnoteaCoordinator) -> None:
        super().__init__(coordinator)


class EnoteaChargerEntity(EnoteaBaseEntity):
    """An entity belonging to a charger device."""

    def __init__(self, coordinator: EnoteaCoordinator, charger: Charger) -> None:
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
    def extra_state_attributes(self) -> dict[str, object]:
        """Surface the site address without baking it into entity ids."""
        charger = self.charger
        attrs: dict[str, object] = {}
        if charger and charger.address:
            attrs["site_address"] = charger.address
        return attrs

    @property
    def device_info(self) -> DeviceInfo:
        charger = self.charger
        return DeviceInfo(
            identifiers={(DOMAIN, self._device_id)},
            name=self._device_name,
            manufacturer=(charger.manufacturer if charger else None) or "enotea",
            model=charger.model if charger else None,
            serial_number=charger.serial_number if charger else None,
            sw_version=charger.firmware_version if charger else None,
            # No suggested_area on purpose. HA prefixes entity_ids with the area
            # slug, and this API's charger names already contain the full site
            # address ("IMMO302 CPV Pilatusstrasse 12 4663 Aarburg PRK 63-0"),
            # which produced ids like
            # sensor.pilatusstrasse_12_4663_aarburg_immo302_cpv_pilatusstrasse_...
            # The address is exposed as an attribute so the user can assign an
            # area themselves without doubling it into every entity_id.
            suggested_area=None,
        )

    @property
    def available(self) -> bool:
        if not super().available:
            return False
        charger = self.charger
        return charger is not None and charger.active_connection


class EnoteaSocketEntity(EnoteaChargerEntity):
    """An entity belonging to one socket of a charger."""

    def __init__(
        self, coordinator: EnoteaCoordinator, charger: Charger, socket: Socket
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
    def extra_state_attributes(self) -> dict[str, object]:
        """Expose the socket label without putting it in the entity name.

        Naming is left entirely to Home Assistant: the device name plus the
        entity's translation key. Multi-socket chargers distinguish their
        sockets through this attribute and through the per-entity translation
        keys below, not by overriding Entity.name (which would break the
        translation lookup and leave every socket entity unnamed).
        """
        return {
            **super().extra_state_attributes,
            "socket": self._socket_name,
            "socket_id": self._socket_id,
        }
