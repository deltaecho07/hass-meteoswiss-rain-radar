from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import CONF_RADIUS, CONF_THRESHOLD, DOMAIN
from .detector import RainDetector
from .models import RadarResult
from .radar import RadarData
from .radar_downloader import RadarDownloader

_LOGGER = logging.getLogger(__name__)


class MeteoSwissRainRadarCoordinator(DataUpdateCoordinator[RadarResult]):
    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
    ):
        super().__init__(
            hass,
            logger=_LOGGER,
            name=DOMAIN,
        )
        self.entry = entry
        self.downloader = RadarDownloader(
            async_get_clientsession(hass),
        )
        self.detector = RainDetector()
        self.result_data: RadarResult | None = None
        self._remove_listener = None

    def start(self):
        self._schedule_next_update()

    async def stop(self):
        # The shared aiohttp session is owned by Home Assistant, so there
        # is nothing to close here: just remove the time listener.
        if self._remove_listener:
            self._remove_listener()
            self._remove_listener = None

    def _schedule_next_update(
        self,
        retry: bool = False,
    ):

        if self._remove_listener:
            self._remove_listener()

        now = datetime.now(UTC)

        if retry:
            when = now + timedelta(seconds=15)

        else:
            minute = ((now.minute // 5) + 1) * 5
            if minute == 60:
                when = now.replace(
                    minute=0,
                    second=50,
                    microsecond=0,
                ) + timedelta(hours=1)
            else:
                when = now.replace(
                    minute=minute,
                    second=50,
                    microsecond=0,
                )

        _LOGGER.debug(
            "Next radar update: %s",
            when,
        )

        self._remove_listener = async_track_point_in_utc_time(
            self.hass,
            self._scheduled_refresh,
            when,
        )

    async def _scheduled_refresh(
        self,
        _now,
    ):
        await self.async_refresh()

    def _expected_timestamp(self):
        now = datetime.now(UTC)

        minute = (now.minute // 5) * 5

        return now.replace(
            minute=minute,
            second=0,
            microsecond=0,
            tzinfo=UTC,
        )

    async def _async_update_data(
        self,
    ) -> RadarResult:
        expected = self._expected_timestamp()

        retry = False
        try:
            available = await self.downloader.find_available_radar(expected)

            if available is None:
                retry = True

                if self.result_data is not None:
                    _LOGGER.debug(
                        "No radar data available for %s, keeping the last result.",
                        expected,
                    )
                    return self.result_data

                raise UpdateFailed(
                    "Radar data for "
                    f"{expected:%Y-%m-%d %H:%M} UTC not available, "
                    "retrying in 15 seconds."
                )

            timestamp, suffix = available

            if timestamp != expected:
                _LOGGER.info(
                    "Radar data for %s not available, using the latest "
                    "published file from %s instead.",
                    expected,
                    timestamp,
                )

            radar_bytes = await self.downloader.fetch_radar(
                timestamp,
                suffix,
            )

            # h5 decoding (h5py) and rain mask detection are CPU-bound;
            # run them in the executor so the event loop is not blocked.
            radar_data = await self.hass.async_add_executor_job(
                RadarData.from_bytes,
                radar_bytes,
                self.entry.options.get(
                    CONF_THRESHOLD,
                    self.entry.data[CONF_THRESHOLD],
                ),
            )

            rain, distance = await self.hass.async_add_executor_job(
                self.detector.detect,
                radar_data,
                self.entry.data["latitude"],
                self.entry.data["longitude"],
                self.entry.options.get(
                    CONF_RADIUS,
                    self.entry.data[CONF_RADIUS],
                ),
            )

            self.result_data = RadarResult(
                radar=radar_data,
                rain=rain,
                distance_km=distance,
                last_update=timestamp,
            )
            return self.result_data
        except UpdateFailed:
            retry = True
            raise
        except Exception as err:
            # Connection errors, timeouts, HTTP 5xx and decode errors must
            # not kill the update loop: mark the update as failed after
            # the retry has been scheduled in the finally block.
            retry = True
            _LOGGER.debug(
                "Error fetching radar data: %s",
                err,
            )
            raise UpdateFailed(f"Error fetching radar data: {err}") from err
        finally:
            # Re-arm the schedule exactly once on every path: a 15 s retry
            # after a failure, the next 5-minute mark after a success.
            self._schedule_next_update(retry=retry)
