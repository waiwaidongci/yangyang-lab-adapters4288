from src.config.database import Base, engine
from src.models import account, audit, dataset, review, run, sku_stock, transfer_order, transfer_receipt  # noqa: F401


def bootstrap():
    Base.metadata.create_all(engine)
