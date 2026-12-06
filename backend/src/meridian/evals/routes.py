"""The Evals page: results of the agent eval runs, read from the result files (never edited here)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel

from meridian.api.deps import AppSettings, CurrentUser
from meridian.core.errors import AppError

router = APIRouter(prefix="/api/evals", tags=["evals"])
NAME = re.compile(r"^[a-z0-9-]+-\d{8}T\d{4}\.json$")


class RunSummary(BaseModel):
    file: str
    mode: str
    mode_label: str
    strategy: str
    models: str
    finished: str
    complete: bool
    summary: dict[str, Any]


class EvalRuns(BaseModel):
    directory_configured: bool
    runs: list[RunSummary]


def _folder(settings: Any) -> Path | None:
    folder = Path(settings.evals_results_dir) if settings.evals_results_dir else None
    return folder if folder and folder.is_dir() else None


@router.get("", response_model=EvalRuns)
async def list_runs(_: CurrentUser, settings: AppSettings) -> EvalRuns:
    folder = _folder(settings)
    runs: list[RunSummary] = []
    for path in sorted(folder.glob("*.json"), reverse=True) if folder else []:
        if not NAME.match(path.name):
            continue
        try:
            data = json.loads(path.read_text())
            runs.append(
                RunSummary(file=path.name, **{k: data[k] for k in RunSummary.model_fields if k != "file"})
            )
        except (ValueError, KeyError, TypeError):
            continue  # a partial or foreign file is skipped, not fatal
    return EvalRuns(directory_configured=folder is not None, runs=runs)


@router.get("/{file}")
async def get_run(file: str, _: CurrentUser, settings: AppSettings) -> dict[str, Any]:
    folder = _folder(settings)
    if folder is None or not NAME.match(file) or not (folder / file).is_file():
        raise AppError(404, "Eval run not found")
    data: dict[str, Any] = json.loads((folder / file).read_text())
    return data
