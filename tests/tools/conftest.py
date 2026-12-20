import pytest

from app.tools.hotel_data import FixtureHotelData, load_fixture


@pytest.fixture
def anyio_backend():
    # Async tests use the anyio pytest plugin (@pytest.mark.anyio), on asyncio only.
    return "asyncio"


@pytest.fixture
def hotel() -> FixtureHotelData:
    return load_fixture()
