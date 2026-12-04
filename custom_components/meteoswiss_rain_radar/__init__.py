from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry, ConfigEntryNotReady
from homeassistant.core import HomeAssistant

from .const import DOMAIN, PLATFORMS
from .coordinator import MeteoSwissRainRadarCoordinator

_LOGGER = logging.getLogger(__name__)

type MeteoSwissRainRadarConfigEntry = ConfigEntry[MeteoSwissRainRadarCoordinator]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MeteoSwissRainRadarConfigEntry,
) -> bool:
    """Set up MeteoSwiss Rain Radar."""

    coordinator = MeteoSwissRainRadarCoordinator(
        hass,
        entry,
    )

    try:
        await coordinator.async_config_entry_first_refresh()
    except ConfigEntryNotReady as err:
        # The latest radar file may legitimately not be available yet
        # (publication delay, or a changed product filename). The entry
        # must still come up: the coordinator's retry loop keeps trying
        # in the background and the entities fill in once data arrives.
        _LOGGER.warning(
            "Could not fetch the first radar image (%s); "
            "continuing setup, the coordinator will keep retrying.",
            err.__cause__ or err,
        )

    hass.data.setdefault(DOMAIN, {})
    hass.data[DOMAIN][entry.entry_id] = coordinator
    coordinator.start()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(
        entry,
        PLATFORMS,
    )
    return True


async def async_unload_entry(
    hass: HomeAssistant,
    entry: MeteoSwissRainRadarConfigEntry,
) -> bool:
    coordinator = entry.runtime_data
    await coordinator.stop()
    return await hass.config_entries.async_unload_platforms(
        entry,
        PLATFORMS,
    )