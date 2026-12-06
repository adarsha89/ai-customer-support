class SupportError(Exception):
    """Expected business failure. Adapters map it to a safe message; never a 500."""


class CustomerNotFound(SupportError):
    def __init__(self, customer_id: str) -> None:
        super().__init__(f"Customer {customer_id} not found")
        self.customer_id = customer_id


class OrderNotFound(SupportError):
    def __init__(self, order_id: str) -> None:
        super().__init__(f"Order {order_id} not found")
        self.order_id = order_id


class NotAuthorized(SupportError):
    """The order exists but belongs to another customer (map to 'not found' in adapters)."""

    def __init__(self, order_id: str) -> None:
        super().__init__(f"Order {order_id} does not belong to this customer")
        self.order_id = order_id


class InvalidOrderState(SupportError):
    def __init__(self, order_id: str, status: str) -> None:
        super().__init__(f"Order {order_id} is {status} and cannot be cancelled")
        self.order_id = order_id
        self.status = status
