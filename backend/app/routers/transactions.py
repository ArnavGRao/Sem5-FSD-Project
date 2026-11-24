from fastapi import APIRouter, HTTPException

from app.core.service_errors import ServiceError
from app.models.requests import (
    HideTransactionsRequest,
    TransferRequest,
    UnhideTransactionsRequest,
    ViewHiddenTransactionsRequest,
)
from app.services.transactions import (
    get_hidden_transactions,
    get_transaction_history,
    hide_transactions,
    process_transfer,
    unhide_transactions,
)

router = APIRouter()


def _fetch_history(vpa: str):
    try:
        return get_transaction_history(vpa)
    except ServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.post("/transfer")
def transfer(payload: TransferRequest) -> dict[str, str]:
    try:
        transaction_id = process_transfer(payload)
    except ServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    return {
        "message": "Transfer successful",
        "transaction_id": transaction_id,
    }


@router.get("/history/")
def get_history(vpa: str):
    return _fetch_history(vpa)


@router.get("/history/{vpa}")
def get_history_legacy(vpa: str):
    return _fetch_history(vpa)


@router.post("/hide")
def hide(payload: HideTransactionsRequest) -> dict[str, object]:
    try:
        return hide_transactions(payload)
    except ServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.post("/unhide")
def unhide(payload: UnhideTransactionsRequest) -> dict[str, object]:
    try:
        return unhide_transactions(payload)
    except ServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.post("/hidden")
def view_hidden(payload: ViewHiddenTransactionsRequest) -> list[dict[str, object]]:
    try:
        return get_hidden_transactions(payload)
    except ServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
