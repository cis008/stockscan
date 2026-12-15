from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field

from app.market_data.models import Timeframe

ScanStatus = Literal[
    "DISABLED",
    "STARTING",
    "ACTIVE",
    "PAUSED",
    "STALE",
    "ERROR",
    "DELETED",
]

EvaluationMode = Literal["intrabar", "candle_close"]

MatchState = Literal[
    "ENTERED",
    "STILL_MATCHING",
    "EXITED",
    "RE-ENTERED",
    "INVALIDATED",
]


class IndicatorOperand(BaseModel):
    model_config = ConfigDict(extra="forbid")

    indicator: str
    period: int = 14
    fast_period: int = 12
    slow_period: int = 26
    signal_period: int = 9
    timeframe: Timeframe | None = None


class ConstantOperand(BaseModel):
    model_config = ConfigDict(extra="forbid")

    constant: float


Operand = Union[IndicatorOperand, ConstantOperand]


class GroupExpr(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["AND", "OR"]
    children: list["ExpressionNode"]


class NotExpr(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["NOT"]
    child: "ExpressionNode"


class BinaryExpr(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["GT", "GTE", "LT", "LTE", "EQ", "NE", "CROSS_ABOVE", "CROSS_BELOW"]
    left: Operand
    right: Operand


class BetweenExpr(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["BETWEEN"]
    operand: Operand
    low: float
    high: float


class PctChangeExpr(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["PCT_CHANGE"]
    operand: IndicatorOperand
    lookback: int = Field(default=1, ge=1, le=30)
    comparator: Literal["GT", "GTE", "LT", "LTE"] = "GT"
    threshold: float


class DirectionalExpr(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["RISING", "FALLING"]
    operand: IndicatorOperand
    bars: int = Field(default=3, ge=2, le=20)


ExpressionNode = Annotated[
    Union[GroupExpr, NotExpr, BinaryExpr, BetweenExpr, PctChangeExpr, DirectionalExpr],
    Field(discriminator="op"),
]

GroupExpr.model_rebuild()
NotExpr.model_rebuild()


class ScanCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)
    universe: str = "NSE_CASH_LIQUID"
    timeframe: Timeframe = "1m"
    evaluation: EvaluationMode = "intrabar"
    expression: ExpressionNode
    enabled: bool = True


class ScanUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    universe: str | None = None
    timeframe: Timeframe | None = None
    evaluation: EvaluationMode | None = None
    expression: ExpressionNode | None = None


class ScanDefinition(BaseModel):
    scan_id: str
    user_id: str
    name: str
    description: str = ""
    version: int = 1
    status: ScanStatus = "ACTIVE"
    universe: str
    timeframe: Timeframe
    evaluation: EvaluationMode
    expression: ExpressionNode
    last_error: str | None = None
    last_evaluated_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class MatchRecord(BaseModel):
    scan_id: str
    scan_version: int
    user_id: str
    instrument_id: str
    symbol: str
    timeframe: Timeframe
    state: MatchState
    event_key: str
    idempotency_key: str
    ltp: float
    volume: int
    indicator_values: dict[str, float]
    reason: str
    evaluation_mode: EvaluationMode
    finality: str
    vendor_timestamp: datetime
    observed_at: datetime
    sequence: int | None = None
