"""SQL implementation of SupportRepository (step 12e). The service and its tests don't change.

SQLAlchemy 2.x (typed `Mapped[...]` declarative models). Rows are a storage detail:
every read goes back through the pydantic domain models, so validation (ID patterns,
aware datetimes, Decimal money) is the same as for the JSON repository.

Storage choices for SQLite: money and timestamps are stored as text (SQLite has no exact
decimal and no timezone-aware datetime type); the refund, a value object, is one JSON
column. Seeding from mock_data/ only happens into an empty database, so a cancellation
survives a restart (unlike the JSON repository).

SQLite is one file per container/task. With more than one ECS task (step 15) use a
shared store (DynamoDB, or RDS/Postgres via the same SQLAlchemy code).
"""

from pathlib import Path

from pydantic import TypeAdapter
from sqlalchemy import Engine, ForeignKey, String, Text, create_engine, func, select
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker
from sqlalchemy.pool import StaticPool

from app.domain.models import Customer, Order, Refund

_ORDERS = TypeAdapter(list[Order])
_CUSTOMERS = TypeAdapter(list[Customer])


class Base(DeclarativeBase):
    pass


class CustomerRow(Base):
    __tablename__ = "customers"

    customer_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    email: Mapped[str] = mapped_column(String(320))
    tier: Mapped[str] = mapped_column(String(32))


class OrderRow(Base):
    __tablename__ = "orders"

    order_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.customer_id"), index=True)
    status: Mapped[str] = mapped_column(String(16))
    total: Mapped[str] = mapped_column(String(32))  # Decimal as text: exact
    currency: Mapped[str] = mapped_column(String(3))
    placed_at: Mapped[str] = mapped_column(String(40))  # ISO 8601 with offset
    estimated_delivery: Mapped[str | None] = mapped_column(String(40))
    refund: Mapped[str | None] = mapped_column(Text)  # Refund as JSON


def _order_row(order: Order) -> OrderRow:
    data = order.model_dump(mode="json", exclude={"refund"})
    refund = order.refund.model_dump_json() if order.refund else None
    return OrderRow(**data, refund=refund)


def _order(row: OrderRow) -> Order:
    return Order.model_validate(
        {
            "order_id": row.order_id,
            "customer_id": row.customer_id,
            "status": row.status,
            "total": row.total,
            "currency": row.currency,
            "placed_at": row.placed_at,
            "estimated_delivery": row.estimated_delivery,
            "refund": Refund.model_validate_json(row.refund) if row.refund else None,
        }
    )


def _customer(row: CustomerRow) -> Customer:
    return Customer(customer_id=row.customer_id, name=row.name, email=row.email, tier=row.tier)


def make_engine(url: str) -> Engine:
    """`sqlite://` (no path) = one shared in-memory DB (tests); anything else as given."""
    if url in ("sqlite://", "sqlite+pysqlite://"):
        return create_engine(url, poolclass=StaticPool, connect_args={"check_same_thread": False})
    if url.startswith("sqlite:///"):
        Path(url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
    return create_engine(url)


class SqlSupportRepository:
    def __init__(self, engine: Engine, *, seed_dir: Path | None = None) -> None:
        Base.metadata.create_all(engine)  # dev/test; a real schema change needs migrations
        self._sessions = sessionmaker(engine, expire_on_commit=False)
        if seed_dir is not None:
            self._seed_if_empty(seed_dir)

    @classmethod
    def from_url(cls, url: str, *, seed_dir: Path | None = None) -> "SqlSupportRepository":
        return cls(make_engine(url), seed_dir=seed_dir)

    def _seed_if_empty(self, data_dir: Path) -> None:
        orders = _ORDERS.validate_json((data_dir / "orders.json").read_bytes())
        customers = _CUSTOMERS.validate_json((data_dir / "customers.json").read_bytes())
        with self._sessions.begin() as session:
            if session.scalar(select(func.count()).select_from(CustomerRow)):
                return
            session.add_all(CustomerRow(**c.model_dump()) for c in customers)
            session.flush()  # customers first: orders reference them
            session.add_all(_order_row(o) for o in orders)

    def get_order(self, order_id: str) -> Order | None:
        with self._sessions() as session:
            row = session.get(OrderRow, order_id)
            return _order(row) if row else None

    def save_order(self, order: Order) -> None:
        with self._sessions.begin() as session:
            session.merge(_order_row(order))  # insert or update by primary key

    def get_customer(self, customer_id: str) -> Customer | None:
        with self._sessions() as session:
            row = session.get(CustomerRow, customer_id)
            return _customer(row) if row else None
