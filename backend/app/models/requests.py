import re
from decimal import Decimal
from typing import Optional

from bson import ObjectId
from pydantic import BaseModel, Field, field_validator, model_validator

_VPA_PATTERN = re.compile(r"^[a-z0-9._-]{2,}@[a-z]{2,}$")


def _clean_vpa(value: str) -> str:
    cleaned = value.strip().lower()
    if not _VPA_PATTERN.fullmatch(cleaned):
        raise ValueError("VPA format is invalid. Expected something like name@bank.")
    return cleaned


def _clean_object_id(value: str, field_name: str) -> str:
    cleaned = str(value).strip()
    if not ObjectId.is_valid(cleaned):
        raise ValueError(f"Invalid {field_name} format.")
    return cleaned


class UserRegistrationRequest(BaseModel):
    phone: str = Field(min_length=10, max_length=15)
    password: str = Field(min_length=8, max_length=128)
    full_name: Optional[str] = Field(default=None, min_length=2, max_length=100)
    email: Optional[str] = Field(default=None, min_length=5, max_length=255)

    @field_validator("full_name")
    @classmethod
    def validate_full_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Full name cannot be empty.")
        return cleaned

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().lower()
        if not re.fullmatch(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$", cleaned):
            raise ValueError("Invalid email format.")
        return cleaned

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, value: str) -> str:
        cleaned = value.strip()
        if not re.fullmatch(r"^[0-9]{10,15}$", cleaned):
            raise ValueError("Phone must contain only digits and be 10 to 15 characters.")
        return cleaned


class AccountCreateRequest(BaseModel):
    user_id: str = Field(min_length=24, max_length=24)
    vpa: str = Field(min_length=5, max_length=100)
    initial_balance: Decimal = Field(
        default=Decimal("0.00"),
        ge=Decimal("0.00"),
        max_digits=14,
        decimal_places=2,
    )

    @field_validator("user_id")
    @classmethod
    def validate_user_id(cls, value: str) -> str:
        return _clean_object_id(value, "user_id")

    @field_validator("vpa")
    @classmethod
    def validate_vpa(cls, value: str) -> str:
        return _clean_vpa(value)


class TransferRequest(BaseModel):
    sender_vpa: str = Field(min_length=5, max_length=100)
    receiver_vpa: str = Field(min_length=5, max_length=100)
    amount: Decimal = Field(gt=Decimal("0.00"), max_digits=14, decimal_places=2)

    @field_validator("sender_vpa", "receiver_vpa")
    @classmethod
    def validate_vpa(cls, value: str) -> str:
        return _clean_vpa(value)

    @model_validator(mode="after")
    def validate_parties_are_different(self) -> "TransferRequest":
        if self.sender_vpa == self.receiver_vpa:
            raise ValueError("Sender and receiver VPA must be different.")
        return self


class LoginRequest(BaseModel):
    identifier: str = Field(min_length=3, max_length=100)
    password: str = Field(min_length=8, max_length=128)


class AddBalanceRequest(BaseModel):
    account_id: Optional[str] = None
    amount: Decimal = Field(gt=Decimal("0.00"), max_digits=14, decimal_places=2)

    @field_validator("account_id")
    @classmethod
    def validate_account_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _clean_object_id(value, "account_id")


class HideTransactionsRequest(BaseModel):
    vpa: str = Field(min_length=5, max_length=100)
    password: str = Field(min_length=1, max_length=128)
    transaction_ids: list[str] = Field(min_length=1)

    @field_validator("vpa")
    @classmethod
    def validate_vpa(cls, value: str) -> str:
        return _clean_vpa(value)

    @field_validator("transaction_ids")
    @classmethod
    def validate_transaction_ids(cls, values: list[str]) -> list[str]:
        return [_clean_object_id(tid, "transaction_id") for tid in values]


class UnhideTransactionsRequest(BaseModel):
    vpa: str = Field(min_length=5, max_length=100)
    password: str = Field(min_length=1, max_length=128)
    transaction_ids: list[str] = Field(min_length=1)

    @field_validator("vpa")
    @classmethod
    def validate_vpa(cls, value: str) -> str:
        return _clean_vpa(value)

    @field_validator("transaction_ids")
    @classmethod
    def validate_transaction_ids(cls, values: list[str]) -> list[str]:
        return [_clean_object_id(tid, "transaction_id") for tid in values]


class ViewHiddenTransactionsRequest(BaseModel):
    vpa: str = Field(min_length=5, max_length=100)
    password: str = Field(min_length=1, max_length=128)

    @field_validator("vpa")
    @classmethod
    def validate_vpa(cls, value: str) -> str:
        return _clean_vpa(value)
