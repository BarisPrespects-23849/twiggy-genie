"""Profile and address operations. Every function takes the owner's user_id and filters by it,
so another user's row is indistinguishable from a missing one (404, never 403)."""

import uuid

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.domain.constants import CITY_CENTRES, MAX_ADDRESS_DISTANCE_KM
from app.domain.geo import haversine_km
from app.models import Address, User, UserProfile
from app.schemas.user import AddressIn, AddressOut, AddressPatch, MeOut, ProfileOut, ProfilePatch


def validate_coordinates(city: str, lat: float, lng: float) -> None:
    centre = CITY_CENTRES[city]
    if haversine_km(lat, lng, *centre) > MAX_ADDRESS_DISTANCE_KM:
        raise AppError(
            422,
            "ADDRESS_OUTSIDE_CITY",
            f"That location is more than {MAX_ADDRESS_DISTANCE_KM:g} km from {city}'s centre.",
        )


def _owned_address(db: Session, user_id: uuid.UUID, address_id: uuid.UUID) -> Address:
    address = db.scalar(select(Address).where(Address.id == address_id, Address.user_id == user_id))
    if address is None:
        raise AppError(404, "NOT_FOUND", "Address not found.")
    return address


def get_me(db: Session, user_id: uuid.UUID) -> MeOut:
    user = db.get(User, user_id)
    if user is None:  # token outlived its user; treat as unauthenticated upstream
        raise AppError(401, "UNAUTHENTICATED", "Authentication required.")
    addresses = list(
        db.scalars(select(Address).where(Address.user_id == user_id).order_by(Address.created_at))
    )
    default = next((a for a in addresses if a.is_default), None)
    profile = user.profile
    return MeOut(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        is_eval=user.is_eval,
        profile=ProfileOut(
            diet=profile.diet,
            allergens=profile.allergens,
            extra_allergens=profile.extra_allergens,
            default_budget=profile.default_budget,
            city=default.city if default else None,
        ),
        default_address=AddressOut.model_validate(default) if default else None,
        addresses=[AddressOut.model_validate(a) for a in addresses],
    )


def update_profile(db: Session, user_id: uuid.UUID, patch: ProfilePatch) -> MeOut:
    profile = db.get(UserProfile, user_id)
    user = db.get(User, user_id)
    if profile is None or user is None:
        raise AppError(404, "NOT_FOUND", "Profile not found.")
    if patch.diet is not None:
        profile.diet = patch.diet
    if patch.allergens is not None:
        profile.allergens = patch.allergens.canonical
        profile.extra_allergens = patch.allergens.extra
    if patch.default_budget is not None:
        profile.default_budget = patch.default_budget
    if "display_name" in patch.model_fields_set:
        user.display_name = patch.display_name
    db.commit()
    return get_me(db, user_id)


def add_address(db: Session, user_id: uuid.UUID, data: AddressIn, make_default: bool) -> AddressOut:
    if data.lat is None or data.lng is None:
        lat, lng = CITY_CENTRES[data.city]
    else:
        lat, lng = data.lat, data.lng
        validate_coordinates(data.city, lat, lng)
    if make_default:
        _clear_default(db, user_id)
    address = Address(
        user_id=user_id,
        label=data.label,
        line1=data.line1,
        city=data.city,
        lat=lat,
        lng=lng,
        is_default=make_default,
    )
    db.add(address)
    db.commit()
    return AddressOut.model_validate(address)


def update_address(db: Session, user_id: uuid.UUID, address_id: uuid.UUID, patch: AddressPatch) -> AddressOut:
    address = _owned_address(db, user_id, address_id)
    if (patch.lat is None) != (patch.lng is None):
        raise AppError(422, "VALIDATION_ERROR", "Provide both lat and lng, or neither.")
    if patch.lat is not None and patch.lng is not None:
        validate_coordinates(address.city, patch.lat, patch.lng)
        address.lat, address.lng = patch.lat, patch.lng
    if patch.label is not None:
        address.label = patch.label
    if patch.line1 is not None:
        address.line1 = patch.line1
    db.commit()
    return AddressOut.model_validate(address)


def _clear_default(db: Session, user_id: uuid.UUID) -> None:
    db.execute(update(Address).where(Address.user_id == user_id, Address.is_default).values(is_default=False))
    db.flush()


def set_default_address(db: Session, user_id: uuid.UUID, address_id: uuid.UUID) -> AddressOut:
    address = _owned_address(db, user_id, address_id)
    _clear_default(db, user_id)
    address.is_default = True
    db.commit()
    return AddressOut.model_validate(address)


def delete_address(db: Session, user_id: uuid.UUID, address_id: uuid.UUID) -> None:
    address = _owned_address(db, user_id, address_id)
    if address.is_default:
        raise AppError(
            409,
            "DEFAULT_ADDRESS",
            "This is your delivery address. Make another address the default before deleting it.",
        )
    db.delete(address)
    db.commit()
