"""Tests for RadarDownloader.

Requires: pip install pytest pytest-asyncio
          pytest-homeassistant-custom-component

"""

from __future__ import annotations

from datetime import UTC, datetime
from io import BytesIO

import pytest
from aiohttp.client_exceptions import ClientResponseError
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from custom_components.meteoswiss_rain_radar.const import METEOSWISS_API_BASE_URL
from custom_components.meteoswiss_rain_radar.radar_downloader import RadarDownloader

# A fixed timestamp used across tests so the generated filename/url is deterministic.
TEST_DT = datetime(2024, 3, 5, 14, 30, tzinfo=UTC)  # 2024, day-of-year 065 (%j), 14:30
EXPECTED_FILENAME = "rzc240651430vl.001.h5"
EXPECTED_URL = f"{METEOSWISS_API_BASE_URL}20240305-ch/{EXPECTED_FILENAME}"


@pytest.fixture
def downloader(hass, aioclient_mock) -> RadarDownloader:
    """Provide a RadarDownloader wired to HA's shared (mocked) session."""
    return RadarDownloader(
        async_get_clientsession(hass),
    )


# ---------------------------------------------------------------------------
# Pure helper methods - no HTTP involved
# ---------------------------------------------------------------------------


def test_build_filename():
    filename = RadarDownloader.build_filename(TEST_DT)
    assert filename == EXPECTED_FILENAME


def test_build_url():
    filename, url = RadarDownloader.build_url(TEST_DT)
    assert filename == EXPECTED_FILENAME
    assert url == EXPECTED_URL


# ---------------------------------------------------------------------------
# radar_exists
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_radar_exists_true(downloader, aioclient_mock):
    aioclient_mock.head(EXPECTED_URL)

    exists = await downloader.radar_exists(TEST_DT)

    assert exists is True
    assert aioclient_mock.call_count == 1
    method, url, _data, headers = aioclient_mock.mock_calls[0]
    assert method.upper() == "HEAD"
    assert str(url) == EXPECTED_URL
    assert headers["Cache-Control"] == "no-cache"


@pytest.mark.asyncio
async def test_radar_exists_false(downloader, aioclient_mock):
    aioclient_mock.head(EXPECTED_URL, status=404)

    exists = await downloader.radar_exists(TEST_DT)

    assert exists is False


# ---------------------------------------------------------------------------
# fetch_radar
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_fetch_radar_success(downloader, aioclient_mock):
    fake_content = b"fake-h5-binary-data"
    aioclient_mock.get(EXPECTED_URL, content=fake_content)

    result = await downloader.fetch_radar(TEST_DT)

    assert isinstance(result, BytesIO)
    assert result.read() == fake_content
    method, url, _data, headers = aioclient_mock.mock_calls[0]
    assert method.upper() == "GET"
    assert str(url) == EXPECTED_URL
    assert headers["Cache-Control"] == "no-cache"


@pytest.mark.asyncio
async def test_fetch_radar_raises_on_http_error(downloader, aioclient_mock):
    aioclient_mock.get(EXPECTED_URL, status=500)

    with pytest.raises(ClientResponseError):
        await downloader.fetch_radar(TEST_DT)
