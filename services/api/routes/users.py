"""REST endpoints for TinyDB users and their linked profiles."""

from __future__ import annotations

import json
import logging
from typing import Any

from fastapi import APIRouter, HTTPException, status
from passlib.exc import MissingBackendError

from services.api.models import (
    RegistrationResponse, UserCreate, UserRead, UserSelfUpdate, UserUpdate,
)
from services.api.security import CurrentUser
from services.api.users import (
    DuplicateEmailError,
    create_user,
    delete_user,
    get_user_by_id,
    is_admin,
    list_users,
    update_user,
)

router = APIRouter(prefix="/users", tags=["users"])
logger = logging.getLogger("uvicorn.error")


@router.post(
    "", response_model=RegistrationResponse, status_code=status.HTTP_201_CREATED,
    responses={
        409: {"description": "Email already registered"},
        422: {"description": "Invalid registration fields"},
        503: {"description": "Account service unavailable"},
        500: {"description": "Unexpected registration failure"},
    },
)
def register_user(data: UserCreate) -> RegistrationResponse:
    """Public registration; the service always assigns the ``user`` role."""
    try:
        user = create_user(data)
        return RegistrationResponse(
            id=user["id"], role=user["role"], created_at=user["created_at"])
    except DuplicateEmailError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists",
        ) from exc
    except (MissingBackendError, OSError, json.JSONDecodeError) as exc:
        logger.error(json.dumps({
            "event": "user_registration_failed",
            "status_code": 503,
            "error_type": type(exc).__name__,
        }))
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Account service is temporarily unavailable",
        ) from exc
    except Exception as exc:
        logger.error(json.dumps({
            "event": "user_registration_failed",
            "status_code": 500,
            "error_type": type(exc).__name__,
        }))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to create account",
        ) from exc


@router.get("", response_model=list[UserRead])
def get_users(current_user: CurrentUser) -> list[dict[str, Any]]:
    if not is_admin(current_user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only an admin may list users",
        )
    return list_users()


@router.put("/me", response_model=UserRead)
def put_my_user(data: UserSelfUpdate, current_user: CurrentUser) -> dict[str, Any]:
    """Allow a user to update own login credentials, never the role."""
    try:
        updated = update_user(current_user["id"], data)
    except DuplicateEmailError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists",
        ) from exc
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    return updated


@router.get("/{user_id}", response_model=UserRead)
def get_user(user_id: str, current_user: CurrentUser) -> dict[str, Any]:
    user = get_user_by_id(user_id)
    if user is None or not user.get("email"):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    if user["id"] != current_user["id"] and not is_admin(current_user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="Not allowed to access this user")
    return user


@router.put("/{user_id}", response_model=UserRead)
def put_user(
    user_id: str,
    data: UserUpdate,
    current_user: CurrentUser,
) -> dict[str, Any]:
    existing = get_user_by_id(user_id)
    if existing is None or not existing.get("email"):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    if not is_admin(current_user) and existing["id"] != current_user["id"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not allowed to update this user",
        )
    if "role" in data.model_fields_set and not is_admin(current_user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="Only an admin may change roles")
    try:
        updated = update_user(user_id, data)
    except DuplicateEmailError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists",
        ) from exc
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    return updated


@router.delete("/{user_id}", response_model=None, status_code=status.HTTP_204_NO_CONTENT)
def remove_user(user_id: str, current_user: CurrentUser) -> None:
    existing = get_user_by_id(user_id)
    if existing is None or not existing.get("email"):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    if existing["id"] != current_user["id"] and not is_admin(current_user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="Not allowed to delete this user")
    if existing["id"] == current_user["id"] and is_admin(current_user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="An admin cannot delete their own account",
        )
    if not delete_user(user_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    return None
