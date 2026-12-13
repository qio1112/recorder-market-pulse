"""Option parquet data API routes."""

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from main.data_source.option_format_conversion import (
    DEFAULT_WORKERS,
    REPO_ROOT,
    combine_expired_parquet_files,
    convert_csv_to_parquet,
)
from main.data_source.option_parquet_reader import OptionParquetReader
from main.llm.security import require_symbol_admin
from main.utils.logger_utils import setup_logging


router = APIRouter(prefix="/options", tags=["options"])
logger = setup_logging("option_api")
option_reader = OptionParquetReader()

OPTION_CSV_TO_PARQUET_ROOTS = {
    "": (
        REPO_ROOT / "resources" / "option_data",
        REPO_ROOT / "resources" / "option_data_parquet",
    ),
    "noon": (
        REPO_ROOT / "resources" / "option_data_noon",
        REPO_ROOT / "resources" / "option_data_noon_parquet",
    ),
    "open": (
        REPO_ROOT / "resources" / "option_data_open",
        REPO_ROOT / "resources" / "option_data_open_parquet",
    ),
}


class EmptyRequest(BaseModel):
    pass


class ExpiryDatesRequest(BaseModel):
    symbol: str = Field(..., description="Option underlying symbol.")
    today: Optional[str] = Field(
        None, description="Optional YYYY-MM-DD date override for expiry checks."
    )


class OptionHistoryRequest(BaseModel):
    symbol: str = Field(..., description="Option underlying symbol.")
    expiry: str = Field(..., description="Option expiry date in YYYY-MM-DD format.")
    option_type: str = Field(..., description="Option type: call or put.")


@router.post("/symbols")
def get_option_symbols(_: EmptyRequest):
    try:
        symbols = option_reader.get_all_tracked_symbols()
    except Exception as exc:  # pragma: no cover - surface runtime errors to clients
        logger.exception("getting tracked option symbols failed")
        raise HTTPException(
            status_code=500, detail=f"getting tracked option symbols failed: {exc}"
        ) from exc

    return {"symbols": symbols}


@router.post("/expiry-dates")
def get_option_expiry_dates(payload: ExpiryDatesRequest):
    try:
        expiries = option_reader.get_expiry_dates(
            payload.symbol,
            today=payload.today,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # pragma: no cover - surface runtime errors to clients
        logger.exception("getting option expiry dates failed")
        raise HTTPException(
            status_code=500, detail=f"getting option expiry dates failed: {exc}"
        ) from exc

    return {"symbol": payload.symbol, "expiry_dates": expiries}


@router.post("/history")
def get_option_history(payload: OptionHistoryRequest):
    try:
        return option_reader.get_option_history(
            payload.symbol,
            payload.expiry,
            payload.option_type,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # pragma: no cover - surface runtime errors to clients
        logger.exception("getting option history failed")
        raise HTTPException(
            status_code=500, detail=f"getting option history failed: {exc}"
        ) from exc


@router.get("/convert-csv-to-parquet")
def convert_all_option_csv_to_parquet(source_data_folder_name: str = ""):
    roots = OPTION_CSV_TO_PARQUET_ROOTS.get(source_data_folder_name)
    if roots is None:
        raise HTTPException(
            status_code=400,
            detail="source_data_folder_name must be empty, noon, or open",
        )
    source_root, target_root = roots

    try:
        converted_count = convert_csv_to_parquet(
            source_root=source_root,
            target_root=target_root,
            clean_target=False,
            workers=DEFAULT_WORKERS,
        )
    except Exception as exc:  # pragma: no cover - surface runtime errors to clients
        logger.exception("converting option CSV files to parquet failed")
        raise HTTPException(
            status_code=500, detail=f"converting option CSV files to parquet failed: {exc}"
        ) from exc

    return {
        "converted_count": converted_count,
        "clean_target": False,
        "workers": DEFAULT_WORKERS,
        "source_data_folder_name": source_data_folder_name,
        "source_root": str(source_root),
        "target_root": str(target_root),
    }


@router.post("/combine-expired-parquet", dependencies=[Depends(require_symbol_admin)])
def combine_selected_option_parquet(symbols: list[str]):
    if not symbols:
        raise HTTPException(400, "Select at least one option symbol.")
    return _combine_expired(set(symbols))


@router.get("/combine-expired-parquet")
def combine_expired_option_parquet():
    return _combine_expired(None)


def _combine_expired(symbols):
    try:
        combined_count = combine_expired_parquet_files(symbols=symbols)
    except Exception as exc:  # pragma: no cover - surface runtime errors to clients
        logger.exception("combining expired option parquet files failed")
        raise HTTPException(
            status_code=500, detail=f"combining expired option parquet files failed: {exc}"
        ) from exc

    return {
        "combined_count": combined_count,
    }
