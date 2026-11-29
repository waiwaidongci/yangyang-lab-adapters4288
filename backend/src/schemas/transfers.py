from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field
from typing import Any


class StockInit(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    sku: str = Field(min_length=1, max_length=64)
    on_hand: int = Field(ge=0)
    on_order: int = Field(ge=0)
    backorders: int = Field(ge=0)


class StockInfo(BaseModel):
    sku: str
    on_hand: int
    on_order: int
    backorders: int
    reserved: int
    pending_recovery: int
    upper_bound: int | None
    bound_run_id: int | None
    bound_published_at: str | None
    retained: int
    transferable: int | None


class BoundPublish(BaseModel):
    model_config = ConfigDict(extra='forbid')
    dataset_id: int = Field(gt=0)
    settings: dict[str, Any] = Field(default_factory=dict, max_length=20)
    note: str = Field(default='', max_length=500)


class BoundInfo(BaseModel):
    sku: str
    upper_bound: int
    previous_bound: int | None
    forecast_course_week: float
    error_allowance: int
    windows_used: int
    missing_days: int
    recalled_order_ids: list[int]


class TransferCreate(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    sku: str = Field(min_length=1, max_length=64)
    target_school: str = Field(min_length=2, max_length=120)
    quantity: int = Field(gt=0)
    note: str = Field(default='', max_length=500)


class TransferReview(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    decision: str = Field(pattern='^(approved|rejected)$')
    note: str = Field(default='', max_length=500)


class ReceiptCreate(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    client_ref: str = Field(min_length=2, max_length=80)
    quantity: int = Field(gt=0)
    picked_up_at: datetime


class RecoveryCreate(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    client_ref: str = Field(min_length=2, max_length=80)


class ReceiptInfo(BaseModel):
    id: int
    order_id: int
    client_ref: str
    quantity: int
    picked_up_at: str
    recorded_at: str
    status: str
    recovered_at: str | None
    idempotent: bool = False

class TransferInfo(BaseModel):
    id: int
    order_no: str
    sku: str
    target_school: str
    quantity: int
    status: str
    upper_bound_at_creation: int
    created_at: str
    approved_at: str | None
    rejected_at: str | None
    recalled_at: str | None
    closed_at: str | None
    written_off_qty: int
    recovered_qty: int
    note: str | None
