from fastapi import APIRouter, HTTPException, status

from app.core.service_errors import ServiceError
from app.models.requests import AccountCreateRequest, AddBalanceRequest
from app.services.accounts import add_balance, create_account, get_account_details

router = APIRouter()


@router.post("/create", status_code=status.HTTP_201_CREATED)
def create(payload: AccountCreateRequest) -> dict[str, object]:
    try:
        account_id = create_account(payload)
    except ServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    return {
        "message": "Account created successfully.",
        "account_id": account_id,
    }


@router.get("/{account_id}")
def get_account(account_id: str) -> dict[str, object]:
    """Get account details including current balance."""
    try:
        return get_account_details(account_id)
    except ServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.post("/{account_id}/add-balance")
def add_balance_to_account(account_id: str, payload: AddBalanceRequest) -> dict[str, object]:
    """Add balance to an account (for testing/demo purposes)."""
    if payload.account_id is not None and payload.account_id != account_id:
        raise HTTPException(status_code=400, detail="Path account_id does not match request body.")

    try:
        result = add_balance(account_id, payload.amount)
        return {
            "message": "Balance added successfully.",
            **result,
        }
    except ServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
