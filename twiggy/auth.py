import secrets
import time
from hashlib import sha256
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pwdlib import PasswordHash
from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from .db import AccessToken, CartItem, Session, User, write_session

router = APIRouter(prefix="/api")
passwords = PasswordHash.recommended()
bearer = HTTPBearer(auto_error=False)

# Eval profiles contain a city but no street address. Use the catalogue centroid.
CITY_CENTERS = {
    "Bengaluru": (12.96801, 77.58710),
    "Chennai": (13.06893, 80.27467),
    "Delhi": (28.62248, 77.21457),
    "Hyderabad": (17.38923, 78.48036),
    "Mumbai": (19.05897, 72.87822),
    "Pune": (18.51159, 73.87447),
}
ALLERGENS = {"dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut"}


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    memory: bool = True
    city: str
    diet: Literal["veg", "jain", "eggetarian", "nonveg"]
    allergens: list[str] = Field(default_factory=list, max_length=20)
    budget: int = Field(default=500, gt=0, le=1_000_000, strict=True)
    address: str = Field(default="", max_length=300)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)

    @field_validator("city")
    @classmethod
    def known_city(cls, value):
        city = value.strip().title()
        if city not in CITY_CENTERS:
            raise ValueError("Choose one of the six supported cities")
        return city

    @field_validator("allergens")
    @classmethod
    def normalize_allergens(cls, values):
        aliases = {"peanuts": "peanut", "eggs": "egg", "tree_nuts": "tree_nut"}
        normalized = set()
        for value in values:
            key = value.strip().lower().replace(" ", "_")
            normalized.add(aliases.get(key, key))
        if normalized - ALLERGENS:
            raise ValueError("Unknown allergen. Use the catalogue allergen labels.")
        return sorted(normalized)

    @model_validator(mode="after")
    def coordinates(self):
        if (self.lat is None) != (self.lng is None):
            raise ValueError("Supply both latitude and longitude")
        return self


class Credentials(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class Signup(Credentials):
    profile: Profile


class Token(BaseModel):
    token: str


def digest(token: str):
    return sha256(token.encode()).hexdigest()


def issue(db, user: User) -> Token:
    db.add(user)
    db.flush()
    token = secrets.token_urlsafe(32)
    db.add(AccessToken(digest=digest(token), user_id=user.id, expires_at=int(time.time()) + 86400))
    return Token(token=token)


def identify(token: str) -> str:
    with Session() as db:
        row = db.get(AccessToken, digest(token))
        if row and row.expires_at > time.time():
            return row.user_id
    raise HTTPException(
        401, "Missing or expired bearer token", headers={"WWW-Authenticate": "Bearer"}
    )


def current_user(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]):
    return identify(credentials.credentials if credentials else "")


UserID = Annotated[str, Depends(current_user)]


@router.post("/eval/token")
def eval_token(profile: Profile) -> Token:
    with Session.begin() as db:
        return issue(db, User(profile=profile.model_dump()))


@router.post("/auth/signup", status_code=201)
def signup(body: Signup) -> Token:
    user = User(
        email=body.email.lower(),
        password_hash=passwords.hash(body.password),
        profile=body.profile.model_dump(),
    )
    try:
        with Session.begin() as db:
            return issue(db, user)
    except IntegrityError as exc:
        raise HTTPException(409, "Email already registered") from exc


@router.post("/auth/login")
def login(body: Credentials) -> Token:
    with Session.begin() as db:
        user = db.scalar(select(User).where(User.email == body.email.lower()))
        if not user or not passwords.verify(body.password, user.password_hash):
            raise HTTPException(401, "Invalid email or password")
        return issue(db, user)


@router.get("/profile")
def profile(user_id: UserID) -> Profile:
    with Session() as db:
        return Profile.model_validate(db.get(User, user_id).profile)


@router.put("/profile")
def update_profile(body: Profile, user_id: UserID) -> Profile:
    with write_session() as db:
        user = db.get(User, user_id, with_for_update=True)
        if db.scalar(select(CartItem).where(CartItem.user_id == user_id).limit(1)):
            raise HTTPException(409, "Clear the cart before changing your profile")
        user.profile = body.model_dump()
        user.cart_version += 1
        return body
