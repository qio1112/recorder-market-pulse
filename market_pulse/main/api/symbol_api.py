"""Admin editing of the tracked symbol files used by manual data jobs."""

import fcntl
import hashlib
import os
import stat
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from main.data_source.news_inputs import TICKER, news_rows, parse_news_file
from main.llm.security import require_symbol_admin
from main.utils.path_utils import get_resources_path

FILES = {"stock": "symbols.txt", "option": "option_symbols.txt", "news": "news_symbols.txt"}
JOB_FILES = {
    "STOCK_OPTION_DATA_UPDATE": ("option",),
    "STOCK_DAILY_HISTORY_UPDATE": ("stock",),
    "STOCK_AFTER_CLOSE_REFRESH": ("stock", "option"),
    "MARKET_NEWS_SUMMARY_RECORD": ("news",),
    "COMBINE_EXPIRED_OPTION_PARQUET": ("option",),
}
ROOT = Path(get_resources_path("symbols"))


router = APIRouter(prefix="/admin/job-symbols", dependencies=[Depends(require_symbol_admin)])


class Edit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: str = Field(pattern=r"^[a-f0-9]{64}$")
    original: list[str]
    symbols: list[str]
    selected: list[str]


def keys(job_type: str):
    if job_type not in JOB_FILES:
        raise HTTPException(400, "This job has no editable symbol list.")
    return JOB_FILES[job_type]


@contextmanager
def locked_files():
    # Lock a stable inode shared by all workers, even as the text files are replaced.
    with (ROOT / ".symbols.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def read_file(key: str):
    path = ROOT / FILES[key]
    if not path.is_file() or path.is_symlink():
        raise HTTPException(409, f"{path.name} is missing or unavailable. Reload before saving.")
    data = path.read_bytes()
    if key == "news":
        try:
            symbols = parse_news_file(data)
        except ValueError as exc:
            raise HTTPException(409, f"Invalid entry in {path.name}. {exc}") from exc
    else:
        symbols = list(dict.fromkeys(line.strip().upper() for line in data.decode().splitlines() if line.strip()))
    return data, dict(filename=path.name, version=hashlib.sha256(data).hexdigest(), symbols=symbols)


def replace_file(path: Path, data: bytes):
    with NamedTemporaryFile(dir=ROOT, delete=False) as temp:
        staged = Path(temp.name)
        try:
            temp.write(data)
            temp.flush()
            os.fchmod(temp.fileno(), stat.S_IMODE(path.stat().st_mode))
            os.replace(staged, path)
        finally:
            staged.unlink(missing_ok=True)


@router.get("/{job_type}")
def get_job_symbols(job_type: str):
    names = keys(job_type)
    with locked_files():
        return {key: read_file(key)[1] for key in names}


@router.put("/{job_type}")
def save_job_symbols(job_type: str, edits: dict[str, Edit]):
    names = keys(job_type)
    # A selection is required only when Spring queues a run. A standalone
    # save writes the entire list, including entries left unchecked.
    if set(edits) != set(names):
        raise HTTPException(400, "Supply the job's symbol lists.")
    for key, edit in edits.items():
        # The checked values are also stored by Spring for retries. Require
        # canonical rows so both sides retain the same keys after a save.
        if key == "news":
            try:
                canonical = news_rows(edit.symbols)
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
            if canonical != edit.symbols:
                raise HTTPException(400, "Use unique tickers and topics without extra spaces.")
        elif not all(TICKER.fullmatch(row) for row in edit.symbols):
            raise HTTPException(400, "Enter a valid ticker.")
        if len(set(edit.symbols)) != len(edit.symbols) or len(set(edit.selected)) != len(edit.selected):
            raise HTTPException(400, "Duplicate symbol in a list.")
        if not set(edit.selected).issubset(edit.symbols):
            raise HTTPException(400, "Selected symbols must be in the saved list.")

    with locked_files():
        conflicts = []
        changes = []
        versions = {}
        for key in names:
            edit = edits[key]
            original, snapshot = read_file(key)
            versions[key] = snapshot["version"]
            current = snapshot["symbols"]
            if edit.version != snapshot["version"] or edit.original != current:
                added = sorted(set(current) - set(edit.original))
                removed = sorted(set(edit.original) - set(current))
                diff = []
                if added:
                    diff.append("added " + ", ".join(added))
                if removed:
                    diff.append("removed " + ", ".join(removed))
                conflicts.append(
                    FILES[key] + " changed (" + (", ".join(diff) or "order or formatting changed") + ")."
                )
            elif edit.symbols != current:
                content = "".join(symbol + "\n" for symbol in edit.symbols).encode()
                changes.append((ROOT / FILES[key], original, content))
                # Return this exact revision so the editor can save again
                # without a second read racing another administrator's edits.
                versions[key] = hashlib.sha256(content).hexdigest()
        if conflicts:
            raise HTTPException(
                409,
                " ".join(conflicts)
                + " No changes saved. Reload the latest lists and review your edits.",
            )
        written = []
        try:
            for path, original, content in changes:
                replace_file(path, content)
                written.append((path, original))
        except OSError:
            for path, original in reversed(written):
                replace_file(path, original)
            raise
    return {"saved": True, "versions": versions}
