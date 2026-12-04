from __future__ import annotations

from datetime import datetime, timedelta
from io import BytesIO

import aiohttp

from .const import METEOSWISS_API_BASE_URL

REQUEST_TIMEOUT = 30

# The PRECIP composite is published as rzc<yy><jjj><HHMM><KK>.001.h5,
# where the two-letter KK code depends on which radar stations were used
# for the composite (see the how/nodes metadata in each file). MeteoSwiss
# may change the code without notice - it switched from "vl" (5 stations)
# to "ul" (4 stations) on 2026-12-04 07:00 UTC - so the known codes are
# tried in order of preference instead of hard-coding a single one.
PRECIP_SUFFIXES = ("ul", "vl")

# How far back, in 5-minute steps, to search for the latest published
# file when the expected one is not available yet (30 minutes at the
# default).
WALKBACK_MAX_STEPS = 6

FIVE_MINUTES = timedelta(minutes=5)


class RadarDownloader:
    """Download radar files via Home Assistant's shared aiohttp session."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
    ):
        self._session = session

    @staticmethod
    def build_filename(
        dt: datetime,
        suffix: str,
    ) -> str:
        year = dt.strftime("%y")
        day = dt.strftime("%j")
        time = dt.strftime("%H%M")

        return f"rzc{year}{day}{time}{suffix}.001.h5"

    @staticmethod
    def build_url(
        timestamp: datetime,
        suffix: str,
    ) -> tuple[str, str]:
        folder = timestamp.strftime("%Y%m%d")
        filename = RadarDownloader.build_filename(timestamp, suffix)
        url = METEOSWISS_API_BASE_URL + folder + "-ch/" + filename
        return filename, url

    async def radar_exists(
        self,
        timestamp: datetime,
        suffix: str,
    ) -> bool:
        _, url = self.build_url(timestamp, suffix)
        async with self._session.head(
            url,
            headers={"Cache-Control": "no-cache"},
            timeout=REQUEST_TIMEOUT,
        ) as response:
            return response.status == 200

    async def fetch_radar(
        self,
        timestamp: datetime,
        suffix: str,
    ) -> BytesIO:
        _, url = self.build_url(timestamp, suffix)
        async with self._session.get(
            url,
            headers={"Cache-Control": "no-cache"},
            timeout=REQUEST_TIMEOUT,
        ) as response:
            response.raise_for_status()
            content = await response.read()
        return BytesIO(content)

    async def find_available_radar(
        self,
        timestamp: datetime,
        max_steps: int = WALKBACK_MAX_STEPS,
    ) -> tuple[datetime, str] | None:
        """Find the latest published radar file at or before `timestamp`.

        The expected file may not be published yet (publication delay) or
        may have a changed product suffix, so the expected timestamp is
        checked first and then walked back in 5-minute steps, trying every
        known product suffix at each step. Returns the matching
        ``(file_timestamp, suffix)`` pair, or ``None`` if no file was
        found within `max_steps` steps.
        """
        candidate = timestamp

        for _ in range(max_steps):
            for suffix in PRECIP_SUFFIXES:
                if await self.radar_exists(candidate, suffix):
                    return candidate, suffix
            candidate -= FIVE_MINUTES

        return None
