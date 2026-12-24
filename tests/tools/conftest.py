import pytest

from app.tools.catalog import FixtureCatalogData, load_fixture


@pytest.fixture
def anyio_backend():
    # Async tests use the anyio pytest plugin (@pytest.mark.anyio), on asyncio only.
    return "asyncio"


@pytest.fixture
def ota() -> FixtureCatalogData:
    return load_fixture()
