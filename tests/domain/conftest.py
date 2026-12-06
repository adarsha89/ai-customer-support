import pytest

from app.domain.repository import JsonSupportRepository, SupportRepository
from app.domain.service import SupportService
from app.domain.sql_repository import SqlSupportRepository
from tests.data import DOMAIN_DATA_DIR


@pytest.fixture(params=["json", "sql"])
def repo(request: pytest.FixtureRequest) -> SupportRepository:
    """Fresh copy of the test data for every test (no shared state).

    12e: every repository/service test runs against BOTH implementations and must pass
    unchanged. sql = a fresh in-memory SQLite database seeded from the same files.
    """
    if request.param == "sql":
        return SqlSupportRepository.from_url("sqlite://", seed_dir=DOMAIN_DATA_DIR)
    return JsonSupportRepository(DOMAIN_DATA_DIR)


@pytest.fixture
def service(repo: SupportRepository) -> SupportService:
    return SupportService(repo)
