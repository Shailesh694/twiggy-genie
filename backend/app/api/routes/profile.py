"""Profile, allergen preference and address management endpoints."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.database.session import get_db
from backend.app.models.allergen import AllergenCatalog
from backend.app.models.identity import (
    Address,
    User,
    UserAllergen,
    UserProfile,
)
from backend.app.schemas.profile import (
    AddressCreate,
    AddressDefaultRequest,
    AddressPublic,
    AddressUpdate,
    AllergenPreferences,
    AllergenPreferencesUpdate,
    ProfilePublic,
    ProfileUpdate,
)
from backend.app.services.auth import get_current_user


router = APIRouter(tags=["Profile and addresses"])


def _require_profile(user: User) -> UserProfile:
    if user.profile is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This account does not have a profile.",
        )
    return user.profile


def _lock_user(db: Session, user_id) -> None:
    """Serialize mutations to one user's profile/address state."""
    db.execute(
        select(User.id)
        .where(User.id == user_id)
        .with_for_update()
    )


def _get_active_address(
    db: Session,
    user_id,
    address_id,
) -> Address:
    address = db.scalar(
        select(Address)
        .where(
            Address.id == address_id,
            Address.user_id == user_id,
            Address.is_active.is_(True),
        )
        .with_for_update()
    )

    if address is None:
        # Do not reveal whether another user's address exists.
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Address not found.",
        )

    return address


def _check_version(address: Address, expected_version: int) -> None:
    if address.version != expected_version:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "message": "Address was changed by another request. "
                "Refresh it and retry.",
                "current_version": address.version,
            },
        )


def _commit_address_change(db: Session) -> None:
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The address state changed concurrently. Refresh and retry.",
        ) from None


@router.get("/api/profile", response_model=ProfilePublic)
def get_profile(
    current_user: User = Depends(get_current_user),
) -> ProfilePublic:
    profile = _require_profile(current_user)

    return ProfilePublic(
        user_id=current_user.id,
        diet=profile.diet,
        preferred_budget=profile.preferred_budget,
        updated_at=profile.updated_at,
    )


@router.patch("/api/profile", response_model=ProfilePublic)
def update_profile(
    payload: ProfileUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ProfilePublic:
    _lock_user(db, current_user.id)
    profile = _require_profile(current_user)

    changes = payload.model_dump(exclude_unset=True)

    if "diet" in changes:
        changes["diet"] = changes["diet"].value

    for field, value in changes.items():
        setattr(profile, field, value)

    db.commit()
    db.refresh(profile)

    return ProfilePublic(
        user_id=current_user.id,
        diet=profile.diet,
        preferred_budget=profile.preferred_budget,
        updated_at=profile.updated_at,
    )


@router.get(
    "/api/profile/allergens",
    response_model=AllergenPreferences,
)
def get_allergen_preferences(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AllergenPreferences:
    codes = db.scalars(
        select(UserAllergen.allergen_code)
        .where(UserAllergen.user_id == current_user.id)
        .order_by(UserAllergen.allergen_code)
    ).all()

    return AllergenPreferences(allergens=list(codes))


@router.put(
    "/api/profile/allergens",
    response_model=AllergenPreferences,
)
def replace_allergen_preferences(
    payload: AllergenPreferencesUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AllergenPreferences:
    _lock_user(db, current_user.id)

    # Normalize codes before validating against the authoritative DB catalog.
    codes = sorted({code.strip().lower() for code in payload.allergens})

    if any(not code for code in codes):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Allergen codes cannot be blank.",
        )

    if codes:
        known_codes = set(
            db.scalars(
                select(AllergenCatalog.code).where(
                    AllergenCatalog.code.in_(codes)
                )
            ).all()
        )
        unknown_codes = sorted(set(codes) - known_codes)

        if unknown_codes:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={
                    "message": "Unsupported allergen codes.",
                    "unknown_codes": unknown_codes,
                },
            )

    db.execute(
        delete(UserAllergen).where(
            UserAllergen.user_id == current_user.id
        )
    )

    db.add_all(
        [
            UserAllergen(
                user_id=current_user.id,
                allergen_code=code,
            )
            for code in codes
        ]
    )

    db.commit()

    return AllergenPreferences(allergens=codes)


@router.get(
    "/api/addresses",
    response_model=list[AddressPublic],
)
def list_addresses(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[AddressPublic]:
    addresses = db.scalars(
        select(Address)
        .where(
            Address.user_id == current_user.id,
            Address.is_active.is_(True),
        )
        .order_by(
            Address.is_default.desc(),
            Address.created_at.desc(),
            Address.id.asc(),
        )
    ).all()

    return [AddressPublic.model_validate(item) for item in addresses]


@router.post(
    "/api/addresses",
    response_model=AddressPublic,
    status_code=status.HTTP_201_CREATED,
)
def create_address(
    payload: AddressCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AddressPublic:
    _lock_user(db, current_user.id)

    existing = db.scalars(
        select(Address)
        .where(
            Address.user_id == current_user.id,
            Address.is_active.is_(True),
        )
        .with_for_update()
    ).all()

    has_default = any(item.is_default for item in existing)
    make_default = payload.is_default or not has_default

    if make_default:
        for item in existing:
            if item.is_default:
                item.is_default = False
                item.version += 1

        # Release the partial unique index before inserting the new default.
        db.flush()

    values = payload.model_dump(exclude={"is_default"})
    address = Address(
        user_id=current_user.id,
        **values,
        is_default=make_default,
        is_active=True,
        version=1,
    )

    db.add(address)
    _commit_address_change(db)
    db.refresh(address)

    return AddressPublic.model_validate(address)


@router.patch(
    "/api/addresses/{address_id}",
    response_model=AddressPublic,
)
def update_address(
    address_id: UUID,
    payload: AddressUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AddressPublic:
    _lock_user(db, current_user.id)
    address = _get_active_address(db, current_user.id, address_id)
    _check_version(address, payload.version)

    changes = payload.model_dump(
        exclude_unset=True,
        exclude={"version"},
    )

    for field, value in changes.items():
        setattr(address, field, value)

    address.version += 1
    _commit_address_change(db)
    db.refresh(address)

    return AddressPublic.model_validate(address)


@router.put(
    "/api/addresses/{address_id}/default",
    response_model=AddressPublic,
)
def set_default_address(
    address_id: UUID,
    payload: AddressDefaultRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AddressPublic:
    _lock_user(db, current_user.id)
    target = _get_active_address(db, current_user.id, address_id)
    _check_version(target, payload.version)

    if target.is_default:
        return AddressPublic.model_validate(target)

    old_default = db.scalar(
        select(Address)
        .where(
            Address.user_id == current_user.id,
            Address.is_active.is_(True),
            Address.is_default.is_(True),
            Address.id != target.id,
        )
        .with_for_update()
    )

    if old_default is not None:
        old_default.is_default = False
        old_default.version += 1

        # Flush the previous default before assigning the new one.
        db.flush()

    target.is_default = True
    target.version += 1

    _commit_address_change(db)
    db.refresh(target)

    return AddressPublic.model_validate(target)


@router.delete("/api/addresses/{address_id}")
def deactivate_address(
    address_id: UUID,
    version: int = Query(ge=1),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    _lock_user(db, current_user.id)
    address = _get_active_address(db, current_user.id, address_id)
    _check_version(address, version)

    was_default = address.is_default

    # Soft deletion preserves the address for historical order records.
    address.is_active = False
    address.is_default = False
    address.version += 1

    # Release the default slot before promoting a replacement.
    db.flush()

    promoted_default_id = None

    if was_default:
        replacement = db.scalar(
            select(Address)
            .where(
                Address.user_id == current_user.id,
                Address.is_active.is_(True),
                Address.id != address.id,
            )
            .order_by(Address.created_at.asc(), Address.id.asc())
            .with_for_update()
        )

        if replacement is not None:
            replacement.is_default = True
            replacement.version += 1
            promoted_default_id = replacement.id

    _commit_address_change(db)

    return {
        "deactivated": True,
        "address_id": address.id,
        "promoted_default_id": promoted_default_id,
    }