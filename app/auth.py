import secrets
import time

import bcrypt
import jwt
from sqlalchemy import func, select

from . import config, safety
from .db import Restaurant, Session, User


def create_user(email: str, password: str, city: str, diet: str, allergens: list[str],
                budget: int, address: str = "", lat: float | None = None,
                lng: float | None = None) -> User:
    if diet not in safety.DIETS:
        raise ValueError(f"diet must be one of {sorted(safety.DIETS)}")
    with Session.begin() as s:
        row = s.execute(select(Restaurant.city, func.avg(Restaurant.lat), func.avg(Restaurant.lng))
                        .where(func.lower(Restaurant.city) == city.strip().lower())
                        .group_by(Restaurant.city)).first()
        if not row:
            raise ValueError("We do not deliver to that city")
        if s.scalar(select(User.id).where(User.email == email.lower())):
            raise ValueError("Email already registered")
        user = User(email=email.lower(), city=row[0],
                    password_hash=bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode(),
                    address=address or f"Central {row[0]}",
                    lat=lat if lat is not None else float(row[1]),
                    lng=lng if lng is not None else float(row[2]),
                    diet=diet, allergens=safety.normalize_allergens(allergens), budget=budget)
        s.add(user)
    return user


def login(email: str, password: str) -> User | None:
    with Session() as s:
        user = s.scalar(select(User).where(User.email == email.lower()))
    if user and bcrypt.checkpw(password.encode(), user.password_hash.encode()):
        return user
    return None


def make_token(user_id: int) -> str:
    now = int(time.time())
    return jwt.encode({"sub": str(user_id), "iat": now, "exp": now + 7 * 86400},
                      config.JWT_SECRET, algorithm="HS256")


def user_from_token(header: str | None) -> int | None:
    if not header or not header.lower().startswith("bearer "):
        return None
    try:
        uid = int(jwt.decode(header[7:].strip(), config.JWT_SECRET, algorithms=["HS256"])["sub"])
    except (jwt.PyJWTError, KeyError, ValueError):
        return None
    with Session() as s:
        return uid if s.get(User, uid) else None


def eval_user(diet: str, allergens: list[str], city: str, budget: int) -> str:
    user = create_user(f"eval-{secrets.token_hex(8)}@test.local", secrets.token_urlsafe(16),
                       city, diet, allergens, budget)
    return make_token(user.id)
