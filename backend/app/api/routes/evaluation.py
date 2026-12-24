"""Evaluation token provisioning endpoint."""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from backend.app.database.session import get_db
from backend.app.schemas.evaluation import (
    EvaluationTokenRequest,
    EvaluationTokenResponse,
)
from backend.app.services.evaluation import (
    UnsupportedEvaluationAllergens,
    provision_evaluation_identity,
)


router = APIRouter(prefix="/api/eval", tags=["Evaluation"])


@router.post(
    "/token",
    response_model=EvaluationTokenResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_evaluation_token(
    payload: EvaluationTokenRequest,
    db: Session = Depends(get_db),
) -> EvaluationTokenResponse:
    try:
        raw_token = provision_evaluation_identity(
            db,
            diet=payload.diet,
            allergens=payload.allergens,
            city=payload.city,
            budget=payload.budget,
        )
    except UnsupportedEvaluationAllergens as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "message": "Unsupported allergen codes.",
                "unknown_codes": exc.codes,
            },
        ) from None

    return EvaluationTokenResponse(token=raw_token)