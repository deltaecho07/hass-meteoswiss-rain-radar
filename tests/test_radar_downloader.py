"""Tests for RadarDownloader.

Requires: pip install pytest pytest-asyncio
          pytest-homeassistant-custom-component

"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from io import BytesIO

import pytest
from aiohttp.client_exceptions import ClientResponseError
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from custom_components.meteoswiss_rain_radar.const import METEOSWISS_API_BASE_URL
from custom_components.meteoswiss_rain_radar.radar_downloader import (
    PRECIP_SUFFIXES,
    WALKBACK_MAX_STEPS,
    RadarDownloader,
)

# A fixed timestamp used across tests so the generated filename/url is deterministic.
TEST_DT = datetime(2024, 3, 5, 14, 30, tzinfo=UTC)  # 2024, day-of-year 065 (%j), 14:30
EXPECTED_FILENAME = "rzc240651430ul.001.h5"
EXPECTED_URL = f"{METEOSWISS_API_BASE_URL}20240305-ch/{EXPECTED_FILENAME}"


def url_for(dt: datetime, suffix: str) -> str:
    """Build the same URL the downloader would for (dt, suffix)."""
    filename = RadarDownloader.build_filename(dt, suffix)
    return f"{METEOSWISS_API_BASE_URL}{dt:%Y%m%d}-ch/{filename}"


@pytest.fixture
def downloader(hass, aioclient_mock) -> RadarDownloader:
    """Provide a RadarDownloader wired to HA's shared (mocked) session."""
    return RadarDownloader(
        async_get_clientsession(hass),
    )


# ---------------------------------------------------------------------------
# Pure helper methods - no HTTP involved
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("suffix", PRECIP_SUFFIXES)
def test_build_filename(suffix: str):
    filename = RadarDownloader.build_filename(TEST_DT, suffix)

    assert filename == f"rzc240651430{suffix}.001.h5"


@pytest.mark.parametrize("suffix", PRECIP_SUFFIXES)
def test_build_url(suffix: str):
    filename, url = RadarDownloader.build_url(TEST_DT, suffix)

    assert filename == RadarDownloader.build_filename(TEST_DT, suffix)
    assert url == url_for(TEST_DT, suffix)


# ---------------------------------------------------------------------------
# radar_exists
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_radar_exists_true(downloader, aioclient_mock):
    aioclient_mock.head(EXPECTED_URL)

    exists = await downloader.radar_exists(TEST_DT, "ul")

    assert exists is True
    assert aioclient_mock.call_count == 1
    method, url, _data, headers = aioclient_mock.mock_calls[0]
    assert method.upper() == "HEAD"
    assert str(url) == EXPECTED_URL
    assert headers["Cache-Control"] == "no-cache"


@pytest.mark.asyncio
async def test_radar_exists_false(downloader, aioclient_mock):
    aioclient_mock.head(EXPECTED_URL, status=404)

    exists = await downloader.radar_exists(TEST_DT, "ul")

    assert exists is False


# ---------------------------------------------------------------------------
# fetch_radar
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_fetch_radar_success(downloader, aioclient_mock):
    fake_content = b"fake-h5-binary-data"
    aioclient_mock.get(EXPECTED_URL, content=fake_content)

    result = await downloader.fetch_radar(TEST_DT, "ul")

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
        await downloader.fetch_radar(TEST_DT, "ul")


# ---------------------------------------------------------------------------
# find_available_radar
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_find_available_radar_found_at_expected_timestamp(
    downloader,
    aioclient_mock,
):
    # The preferred suffix exists for the expected timestamp: a single
    # HEAD request is enough, no walkback.
    aioclient_mock.head(url_for(TEST_DT, "ul"))
    aioclient_mock.head(url_for(TEST_DT, "vl"), status=404)

    found = await downloader.find_available_radar(TEST_DT)

    assert found == (TEST_DT, "ul")
    assert aioclient_mock.call_count == 1


@pytest.mark.asyncio
async def test_find_available_radar_falls_back_to_other_suffix(
    downloader,
    aioclient_mock,
):
    # "ul" is missing but "vl" exists for the same timestamp (the product
    # code switched between the two on 2026-12-04 and may switch back).
    aioclient_mock.head(url_for(TEST_DT, "ul"), status=404)
    aioclient_mock.head(url_for(TEST_DT, "vl"))

    found = await downloader.find_available_radar(TEST_DT)

    assert found == (TEST_DT, "vl")
    assert aioclient_mock.call_count == 2


@pytest.mark.asyncio
async def test_find_available_radar_walks_back_in_time(
    downloader,
    aioclient_mock,
):
    # Publication delay: the expected file is missing but the previous
    # 5-minute file is available.
    earlier = TEST_DT - timedelta(minutes=5)
    for suffix in PRECIP_SUFFIXES:
        aioclient_mock.head(url_for(TEST_DT, suffix), status=404)
    aioclient_mock.head(url_for(earlier, "ul"), status=404)
    aioclient_mock.head(url_for(earlier, "vl"))

    found = await downloader.find_available_radar(TEST_DT)

    assert found == (earlier, "vl")
    assert aioclient_mock.call_count == 4


@pytest.mark.asyncio
async def test_find_available_radar_returns_none_when_nothing_published(
    downloader,
    aioclient_mock,
):
    # Every candidate in the walkback window (6 timestamps x 2 suffixes)
    # is a 404.
    for step in range(WALKBACK_MAX_STEPS):
        for suffix in PRECIP_SUFFIXES:
            aioclient_mock.head(
                url_for(TEST_DT - step * timedelta(minutes=5), suffix),
                status=404,
            )

    found = await downloader.find_available_radar(TEST_DT)

    assert found is None
    assert aioclient_mock.call_count == WALKBACK_MAX_STEPS * len(PRECIP_SUFFIXES)


@pytest.mark.asyncio
async def test_find_available_radar_respects_max_steps(
    downloader,
    aioclient_mock,
):
    # max_steps=1 only checks the expected timestamp itself.
    for suffix in PRECIP_SUFFIXES:
        aioclient_mock.head(url_for(TEST_DT, suffix), status=404)

    found = await downloader.find_available_radar(TEST_DT, max_steps=1)

    assert found is None
    assert aioclient_mock.call_count == len(PRECIP_SUFFIXES)
