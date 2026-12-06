"""12e: what only the SQL repository does: persistence, seeding once, exact round-trips.

Mocking plan: no doubles. A real SQLite database, in memory or in tmp_path, seeded from
tests/data/domain. Behaviour shared with the JSON repository is covered by the
parametrized `repo` fixture in conftest.py.
"""

from decimal import Decimal
from pathlib import Path

from app.config import Settings
from app.domain.models import OrderStatus
from app.domain.repository import JsonSupportRepository
from app.domain.service import SupportService
from app.domain.sql_repository import SqlSupportRepository
from app.mcp.server import build_repository
from tests.data import DOMAIN_DATA_DIR
from tests.data.ids import CUST_A, ORD_PLACED, ORD_REFUNDED


def file_url(tmp_path: Path) -> str:
    return f"sqlite:///{tmp_path / 'db' / 'support.sqlite'}"


def test_reads_match_the_json_repository_exactly() -> None:
    json_repo = JsonSupportRepository(DOMAIN_DATA_DIR)
    sql_repo = SqlSupportRepository.from_url("sqlite://", seed_dir=DOMAIN_DATA_DIR)
    for order_id in (ORD_PLACED, ORD_REFUNDED):
        assert sql_repo.get_order(order_id) == json_repo.get_order(order_id)
    assert sql_repo.get_customer(CUST_A) == json_repo.get_customer(CUST_A)
    refunded = sql_repo.get_order(ORD_REFUNDED)
    assert refunded is not None and refunded.refund is not None
    assert isinstance(refunded.refund.amount, Decimal)  # money stays exact
    assert refunded.placed_at.tzinfo is not None  # timezone survives the text column


def test_a_cancellation_survives_a_restart(tmp_path: Path) -> None:
    first = SupportService(
        SqlSupportRepository.from_url(file_url(tmp_path), seed_dir=DOMAIN_DATA_DIR)
    )
    first.cancel_order(ORD_PLACED, CUST_A, confirm=True)

    reopened = SqlSupportRepository.from_url(file_url(tmp_path), seed_dir=DOMAIN_DATA_DIR)
    order = reopened.get_order(ORD_PLACED)
    assert order is not None
    assert order.status is OrderStatus.CANCELLED  # seeding didn't overwrite it


def test_seed_only_into_an_empty_database(tmp_path: Path) -> None:
    SqlSupportRepository.from_url(file_url(tmp_path), seed_dir=DOMAIN_DATA_DIR)
    repo = SqlSupportRepository.from_url(file_url(tmp_path), seed_dir=DOMAIN_DATA_DIR)
    assert repo.get_customer(CUST_A) is not None  # no duplicate-key error on the 2nd seed


def test_unseeded_database_is_empty() -> None:
    repo = SqlSupportRepository.from_url("sqlite://")
    assert repo.get_order(ORD_PLACED) is None


def test_settings_pick_the_repository(tmp_path: Path) -> None:
    assert isinstance(build_repository(Settings()), JsonSupportRepository)
    sql = build_repository(
        Settings(repository="sql", database_url=file_url(tmp_path), mock_data_dir=DOMAIN_DATA_DIR)
    )
    assert isinstance(sql, SqlSupportRepository)
    assert sql.get_order(ORD_PLACED) is not None
