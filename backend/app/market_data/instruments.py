from __future__ import annotations

import csv
import hashlib
from decimal import Decimal
from pathlib import Path
from typing import Iterable

from pydantic import BaseModel, ConfigDict


class Instrument(BaseModel):
    """NSE cash equity instrument master record with versioned token and ISIN."""

    model_config = ConfigDict(frozen=True)

    instrument_id: str
    exchange: str = "NSE"
    symbol: str
    name: str
    token: int
    token_version: int = 1
    series: str = "EQ"
    isin: str | None = None
    tick_size: Decimal = Decimal("0.05")
    lot_size: int = 1
    sector: str = "Equities"
    reference_price: Decimal
    universes: tuple[str, ...]


DEFAULT_INSTRUMENTS: tuple[Instrument, ...] = (
    Instrument(
        instrument_id="NSE:RELIANCE",
        symbol="RELIANCE",
        name="Reliance Industries Limited",
        token=2885,
        sector="Energy",
        reference_price=Decimal("2945.50"),
        universes=("NSE_CASH_LIQUID", "NIFTY_50", "NSE_ALL_EQ", "NSE_ALL_LISTED"),
    ),
    Instrument(
        instrument_id="NSE:TCS",
        symbol="TCS",
        name="Tata Consultancy Services Limited",
        token=11536,
        sector="IT",
        reference_price=Decimal("4120.00"),
        universes=("NSE_CASH_LIQUID", "NIFTY_50", "BANKING_IT", "NSE_ALL_EQ", "NSE_ALL_LISTED"),
    ),
    Instrument(
        instrument_id="NSE:INFY",
        symbol="INFY",
        name="Infosys Limited",
        token=1594,
        sector="IT",
        reference_price=Decimal("1865.25"),
        universes=("NSE_CASH_LIQUID", "NIFTY_50", "BANKING_IT", "NSE_ALL_EQ", "NSE_ALL_LISTED"),
    ),
    Instrument(
        instrument_id="NSE:HDFCBANK",
        symbol="HDFCBANK",
        name="HDFC Bank Limited",
        token=1333,
        sector="Banking",
        reference_price=Decimal("1742.80"),
        universes=("NSE_CASH_LIQUID", "NIFTY_50", "BANKING_IT", "NSE_ALL_EQ", "NSE_ALL_LISTED"),
    ),
    Instrument(
        instrument_id="NSE:ICICIBANK",
        symbol="ICICIBANK",
        name="ICICI Bank Limited",
        token=4963,
        sector="Banking",
        reference_price=Decimal("1298.40"),
        universes=("NSE_CASH_LIQUID", "NIFTY_50", "BANKING_IT", "NSE_ALL_EQ", "NSE_ALL_LISTED"),
    ),
    Instrument(
        instrument_id="NSE:SBIN",
        symbol="SBIN",
        name="State Bank of India",
        token=3045,
        sector="Banking",
        reference_price=Decimal("824.15"),
        universes=("NSE_CASH_LIQUID", "NIFTY_50", "BANKING_IT", "NSE_ALL_EQ", "NSE_ALL_LISTED"),
    ),
    Instrument(
        instrument_id="NSE:TATAMOTORS",
        symbol="TATAMOTORS",
        name="Tata Motors Limited",
        token=3456,
        sector="Auto",
        reference_price=Decimal("935.60"),
        universes=("NSE_CASH_LIQUID", "NIFTY_50", "NSE_ALL_EQ", "NSE_ALL_LISTED"),
    ),
    Instrument(
        instrument_id="NSE:BAJFINANCE",
        symbol="BAJFINANCE",
        name="Bajaj Finance Limited",
        token=317,
        sector="Financials",
        reference_price=Decimal("7180.00"),
        universes=("NSE_CASH_LIQUID", "NIFTY_50", "NSE_ALL_EQ", "NSE_ALL_LISTED"),
    ),
    Instrument(
        instrument_id="NSE:ITC",
        symbol="ITC",
        name="ITC Limited",
        token=1660,
        sector="FMCG",
        reference_price=Decimal("492.30"),
        universes=("NSE_CASH_LIQUID", "NIFTY_50", "NSE_ALL_EQ", "NSE_ALL_LISTED"),
    ),
    Instrument(
        instrument_id="NSE:BHARTIARTL",
        symbol="BHARTIARTL",
        name="Bharti Airtel Limited",
        token=10604,
        sector="Telecom",
        reference_price=Decimal("1624.90"),
        universes=("NSE_CASH_LIQUID", "NIFTY_50", "NSE_ALL_EQ", "NSE_ALL_LISTED"),
    ),
    Instrument(
        instrument_id="NSE:LT",
        symbol="LT",
        name="Larsen & Toubro Limited",
        token=11483,
        sector="Infrastructure",
        reference_price=Decimal("3640.75"),
        universes=("NSE_CASH_LIQUID", "NIFTY_50", "NSE_ALL_EQ", "NSE_ALL_LISTED"),
    ),
    Instrument(
        instrument_id="NSE:AXISBANK",
        symbol="AXISBANK",
        name="Axis Bank Limited",
        token=5900,
        sector="Banking",
        reference_price=Decimal("1168.45"),
        universes=("NSE_CASH_LIQUID", "NIFTY_50", "BANKING_IT", "NSE_ALL_EQ", "NSE_ALL_LISTED"),
    ),
)

NIFTY_50_SYMBOLS: frozenset[str] = frozenset(
    {
        "ADANIENT", "ADANIPORTS", "APOLLOHOSP", "ASIANPAINT", "AXISBANK",
        "BAJAJ-AUTO", "BAJAJFINSV", "BAJFINANCE", "BEL", "BHARTIARTL",
        "BPCL", "BRITANNIA", "CIPLA", "COALINDIA", "DRREDDY",
        "EICHERMOT", "ETERNAL", "GRASIM", "HCLTECH", "HDFCBANK",
        "HDFCLIFE", "HEROMOTOCO", "HINDALCO", "HINDUNILVR", "ICICIBANK",
        "INDUSINDBK", "INFY", "ITC", "JIOFIN", "JSWSTEEL",
        "KOTAKBANK", "LT", "M&M", "MARUTI", "NESTLEIND",
        "NTPC", "ONGC", "POWERGRID", "RELIANCE", "SBILIFE",
        "SBIN", "SHRIRAMFIN", "SUNPHARMA", "TATACONSUM", "TATAMOTORS",
        "TATASTEEL", "TCS", "TECHM", "TITAN", "TRENT",
        "ULTRACEMCO", "WIPRO",
    }
)

MASTER_CSV_PATH = Path(__file__).resolve().parent / "nse_equity_master.csv"


def _synthetic_reference_price(symbol: str) -> Decimal:
    digest = int(hashlib.md5(symbol.encode("utf-8")).hexdigest()[:8], 16)
    rupees = 80 + (digest % 3920)
    paise = (digest % 20) * 5
    return Decimal(f"{rupees}.{paise:02d}")


def load_nse_equity_master(csv_path: Path = MASTER_CSV_PATH) -> list[Instrument]:
    """
    Combine curated flagship instruments with the full official NSE equity master CSV
    (EQUITY_L.csv). Preserves DEFAULT_INSTRUMENTS tokens/prices while adding all remaining
    NSE-listed cash equities into NSE_ALL_EQ / NSE_ALL_LISTED / NIFTY_50 universes.
    """
    defaults_by_symbol = {inst.symbol.upper(): inst for inst in DEFAULT_INSTRUMENTS}
    out: dict[str, Instrument] = {inst.symbol.upper(): inst for inst in DEFAULT_INSTRUMENTS}

    if not csv_path.exists():
        return list(out.values())

    with csv_path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for idx, row in enumerate(reader, start=1):
            symbol = (row.get("SYMBOL") or "").strip().upper()
            if not symbol:
                continue
            name = (row.get("NAME OF COMPANY") or symbol).strip()
            series = (row.get(" SERIES") or row.get("SERIES") or "EQ").strip().upper()
            isin = (row.get("ISIN NUMBER") or "").strip() or None
            lot_raw = (row.get(" MARKET LOT") or row.get("MARKET LOT") or "1").strip()
            lot_size = int(lot_raw) if lot_raw.isdigit() else 1

            if symbol in defaults_by_symbol:
                base = defaults_by_symbol[symbol]
                out[symbol] = base.model_copy(update={"isin": isin, "name": name, "lot_size": lot_size})
                continue

            universes: list[str] = ["NSE_ALL_LISTED"]
            if series == "EQ":
                universes.append("NSE_ALL_EQ")
            if symbol in NIFTY_50_SYMBOLS:
                universes.append("NIFTY_50")

            out[symbol] = Instrument(
                instrument_id=f"NSE:{symbol}",
                symbol=symbol,
                name=name,
                token=100_000 + idx,
                series=series,
                isin=isin,
                lot_size=lot_size,
                sector="NSE Equity",
                reference_price=_synthetic_reference_price(symbol),
                universes=tuple(universes),
            )
    return list(out.values())


class InstrumentRegistry:
    """In-memory lookup index for instruments, tokens, and scan universes."""

    def __init__(self, instruments: Iterable[Instrument] | None = None) -> None:
        items = list(instruments) if instruments is not None else load_nse_equity_master()
        self._by_id: dict[str, Instrument] = {}
        self._by_symbol: dict[str, Instrument] = {}
        self._by_token: dict[int, Instrument] = {}
        self._by_universe: dict[str, list[Instrument]] = {}
        for inst in items:
            self._by_id[inst.instrument_id] = inst
            self._by_symbol[inst.symbol.upper()] = inst
            self._by_token[inst.token] = inst
            for universe in inst.universes:
                self._by_universe.setdefault(universe, []).append(inst)

    def get(self, instrument_id: str) -> Instrument | None:
        return self._by_id.get(instrument_id)

    def get_by_symbol(self, symbol: str) -> Instrument | None:
        return self._by_symbol.get(symbol.upper())

    def get_by_token(self, token: int) -> Instrument | None:
        return self._by_token.get(token)

    def list_all(self) -> list[Instrument]:
        return list(self._by_id.values())

    def list_universes(self) -> list[str]:
        return sorted(self._by_universe.keys())

    def universe_counts(self) -> dict[str, int]:
        return {u: len(items) for u, items in sorted(self._by_universe.items())}

    def get_universe(self, universe: str) -> list[Instrument]:
        return list(self._by_universe.get(universe, ()))

    def universe_ids(self, universe: str) -> set[str]:
        return {inst.instrument_id for inst in self._by_universe.get(universe, ())}

    def search(self, query: str = "", universe: str | None = None, limit: int = 200) -> list[Instrument]:
        pool = self.get_universe(universe) if universe else self.list_all()
        q = query.strip().lower()
        if not q:
            return pool[:limit]
        prefix_hits: list[Instrument] = []
        other_hits: list[Instrument] = []
        for inst in pool:
            sym_l = inst.symbol.lower()
            if sym_l.startswith(q):
                prefix_hits.append(inst)
            elif q in sym_l or q in inst.name.lower() or q in inst.sector.lower() or q in inst.instrument_id.lower():
                other_hits.append(inst)
        return (prefix_hits + other_hits)[:limit]
