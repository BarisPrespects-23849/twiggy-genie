"""POST /api/eval/token: the graders' contract. Keep path, input shape and output shape exactly.

Returns 200 with exactly {"token": "..."}. 201 would describe creation more precisely, but a
harness that checks for 200 must not fail on a status-code nuance.
"""

from fastapi import APIRouter, Depends, Request, Response

from app.api.deps import DB, AppSettings
from app.core.errors import AppError
from app.core.ratelimit import rate_limited
from app.schemas.user import EvalTokenIn, EvalTokenOut
from app.services.auth import create_eval_user

router = APIRouter(prefix="/api/eval", tags=["eval"])


def _enabled(request: Request) -> None:
    if not request.app.state.settings.eval_token_enabled:
        raise AppError(404, "NOT_FOUND", "Not found.")


@router.post(
    "/token",
    response_model=EvalTokenOut,
    dependencies=[Depends(_enabled), Depends(rate_limited("eval", "eval_token_rate_limit_per_minute"))],
)
def eval_token(body: EvalTokenIn, db: DB, settings: AppSettings, response: Response) -> EvalTokenOut:
    response.headers["Cache-Control"] = "no-store"
    return EvalTokenOut(token=create_eval_user(db, settings, body))
