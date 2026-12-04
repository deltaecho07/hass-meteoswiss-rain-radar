from __future__ import annotations

from datetime import datetime
from io import BytesIO

import aiohttp

from .const import METEOSWISS_API_BASE_URL

REQUEST_TIMEOUT = 30


class RadarDownloader:
    """Download radar files via Home Assistant's shared aiohttp session."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
    ):
        self._session = session

    @staticmethod
    def build_filename(dt: datetime) -> str:
        year = dt.strftime("%y")
        day = dt.strftime("%j")
        time = dt.strftime("%H%M")

        return f"rzc{year}{day}{time}vl.001.h5"

    @staticmethod
    def build_url(
        timestamp: datetime,
    ) -> tuple[str, str]:
        folder = timestamp.strftime("%Y%m%d")
        filename = RadarDownloader.build_filename(timestamp)
        url = METEOSWISS_API_BASE_URL + folder + "-ch/" + filename
        return filename, url

    async def radar_exists(
        self,
        timestamp: datetime,
    ) -> bool:
        _, url = self.build_url(timestamp)
        async with self._session.head(
            url,
            headers={"Cache-Control": "no-cache"},
            timeout=REQUEST_TIMEOUT,
        ) as response:
            return response.status == 200

    async def fetch_radar(
        self,
        timestamp: datetime,
    ) -> BytesIO:
        _, url = self.build_url(timestamp)
        async with self._session.get(
            url,
            headers={"Cache-Control": "no-cache"},
            timeout=REQUEST_TIMEOUT,
        ) as response:
            response.raise_for_status()
            content = await response.read()
        return BytesIO(content)
