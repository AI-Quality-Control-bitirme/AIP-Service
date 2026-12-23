import pytest

from app.tools.ota_data import FixtureOtaData, load_fixture


@pytest.fixture
def anyio_backend():
    # Async tests use the anyio pytest plugin (@pytest.mark.anyio), on asyncio only.
    return "asyncio"


@pytest.fixture
def ota() -> FixtureOtaData:
    return load_fixture()
