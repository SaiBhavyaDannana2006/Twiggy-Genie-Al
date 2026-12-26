"""All business rules live here. REST, MCP and Genie go through these functions."""
import hashlib
import json
import math
import secrets
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select, update

from . import config, safety
from .db import CartItem, Confirmation, Dish, Order, Restaurant, Session, User

STAGES = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
IST = timezone(timedelta(hours=5, minutes=30))


class CommerceError(Exception):
    pass


def travel_minutes(user: User, r: Restaurant) -> int:
    p1, p2 = math.radians(user.lat), math.radians(r.lat)
    a = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(r.lng - user.lng) / 2) ** 2)
    km = 2 * 6371 * math.asin(math.sqrt(a))
    return math.ceil(km / config.AVG_SPEED_KMPH * 60)


def is_open(r: Restaurant) -> bool:
    if not r.is_open:
        return False
    if not config.ENFORCE_OPEN_HOURS:
        return True
    start, end = r.open_hours.split("-")
    now = datetime.now(IST).strftime("%H:%M")
    return start <= now < end if start < end else now >= start or now < end


def _dish_view(d: Dish, eta: int) -> dict:
    return {"dish_id": d.id, "name": d.name, "price": d.price, "veg_type": d.veg_type,
            "jain_friendly": d.jain_friendly, "spice_level": d.spice_level,
            "allergens": d.allergens, "rating": d.rating, "eta_minutes": eta}


def search(user_id: int, query: str | None = None, cuisine: str | None = None,
           veg_only: bool = False, max_price: int | None = None, min_rating: float | None = None,
           max_eta_minutes: int | None = None, min_spice: int | None = None,
           max_spice: int | None = None, limit: int = 8) -> list[dict]:
    """Restaurants in the user's city that have at least one matching, safe dish."""
    with Session() as s:
        user = s.get(User, user_id)
        stmt = (select(Dish, Restaurant).join(Restaurant, Dish.restaurant_id == Restaurant.id)
                .where(Restaurant.city == user.city))
        if cuisine:
            stmt = stmt.where(Restaurant.cuisine.ilike(f"%{cuisine}%"))
        if min_rating:
            stmt = stmt.where(Restaurant.rating >= min_rating)
        if max_price:
            stmt = stmt.where(Dish.price <= max_price)
        rows = s.execute(stmt).all()
    words = (query or "").lower().split()
    grouped: dict[str, dict] = {}
    for d, r in rows:
        eta = d.prep_minutes + travel_minutes(user, r)
        haystack = f"{d.name} {r.name} {r.cuisine}".lower()
        if (not is_open(r) or safety.violations(d, user.diet, user.allergens)
                or (veg_only and d.veg_type != "veg")
                or (max_eta_minutes and eta > max_eta_minutes)
                or (min_spice and d.spice_level < min_spice)
                or (max_spice and d.spice_level > max_spice)
                or not all(w in haystack for w in words)):
            continue
        g = grouped.setdefault(r.id, {"restaurant_id": r.id, "name": r.name, "cuisine": r.cuisine,
                                      "rating": r.rating, "matches": []})
        g["matches"].append(_dish_view(d, eta))
    result = sorted(grouped.values(), key=lambda g: -g["rating"])[:limit]
    for g in result:
        g["matching_dishes"] = len(g["matches"])
        g["matches"] = sorted(g["matches"], key=lambda m: (-m["rating"], m["price"]))[:4]
    return result


def menu(user_id: int, restaurant_id: str) -> dict:
    with Session() as s:
        user = s.get(User, user_id)
        r = s.get(Restaurant, restaurant_id)
        if not r:
            raise CommerceError("Unknown restaurant_id")
        dishes = s.scalars(select(Dish).where(Dish.restaurant_id == r.id).order_by(Dish.id)).all()
    travel = travel_minutes(user, r)
    safe, blocked = [], []
    for d in dishes:
        why = safety.violations(d, user.diet, user.allergens)
        if why:
            blocked.append({"dish_id": d.id, "name": d.name, "reasons": why})
        else:
            safe.append(_dish_view(d, d.prep_minutes + travel))
    return {"restaurant_id": r.id, "name": r.name, "cuisine": r.cuisine,
            "open": is_open(r), "deliverable": r.city == user.city,
            "dishes": safe, "blocked_for_you": blocked}


def _cart(s, user: User) -> dict:
    rows = s.execute(
        select(CartItem, Dish, Restaurant)
        .join(Dish, CartItem.dish_id == Dish.id)
        .join(Restaurant, Dish.restaurant_id == Restaurant.id)
        .where(CartItem.user_id == user.id).order_by(Dish.id)).all()
    items = [{"dish_id": d.id, "name": d.name, "quantity": c.quantity, "unit_price": d.price,
              "line_total": d.price * c.quantity} for c, d, _ in rows]
    total = sum(i["line_total"] for i in items)
    restaurant = rows[0][2] if rows else None
    eta = max((d.prep_minutes for _, d, _ in rows), default=0)
    return {
        "restaurant_id": restaurant.id if restaurant else None,
        "restaurant_name": restaurant.name if restaurant else None,
        "items": items, "total": total,
        "eta_minutes": eta + travel_minutes(user, restaurant) if restaurant else None,
        "budget": user.budget, "over_budget": total > user.budget,
        "delivery_address": user.address,
    }


def view_cart(user_id: int) -> dict:
    with Session() as s:
        return _cart(s, s.get(User, user_id))


def add_to_cart(user_id: int, dish_id: str, quantity: int = 1, mode: str = "add") -> dict:
    if mode not in ("add", "set"):
        raise CommerceError("mode must be 'add' or 'set'")
    if not 0 <= quantity <= 50 or (mode == "add" and quantity == 0):
        raise CommerceError("quantity must be 1-50 (0 is allowed with mode='set' to remove)")
    with Session.begin() as s:
        user = s.get(User, user_id)
        item = s.get(CartItem, (user_id, dish_id))
        if quantity == 0:
            if item:
                s.delete(item)
        else:
            dish = s.get(Dish, dish_id)
            if not dish:
                raise CommerceError("Unknown dish_id")
            r = s.get(Restaurant, dish.restaurant_id)
            why = safety.violations(dish, user.diet, user.allergens)
            if why:
                raise CommerceError(f"BLOCKED: {dish.name} is unsafe for you ({', '.join(why)}).")
            if not is_open(r):
                raise CommerceError(f"{r.name} is closed and cannot take orders.")
            if r.city != user.city:
                raise CommerceError(f"{r.name} does not deliver to {user.city}.")
            current = _cart(s, user)["restaurant_id"]
            if current and current != r.id:
                raise CommerceError("Cart has items from another restaurant. Remove them first "
                                    "(mode='set', quantity=0).")
            new_quantity = quantity if mode == "set" or not item else item.quantity + quantity
            if new_quantity > 50:
                raise CommerceError("Maximum 50 of one dish")
            if item:
                item.quantity = new_quantity
            else:
                s.add(CartItem(user_id=user_id, dish_id=dish_id, quantity=new_quantity))
        s.flush()
        return _cart(s, user)


def _hash(cart: dict) -> str:
    key = [[i["dish_id"], i["quantity"], i["unit_price"]] for i in cart["items"]]
    return hashlib.sha256(json.dumps([key, cart["delivery_address"]]).encode()).hexdigest()


def _check_orderable(s, user: User, cart: dict) -> None:
    if not cart["items"]:
        raise CommerceError("Cart is empty")
    if not is_open(s.get(Restaurant, cart["restaurant_id"])):
        raise CommerceError("Restaurant is closed and cannot take orders")
    for i in cart["items"]:
        why = safety.violations(s.get(Dish, i["dish_id"]), user.diet, user.allergens)
        if why:
            raise CommerceError(f"BLOCKED: {i['name']} ({', '.join(why)})")


def needs_reconfirmation(total: int, budget: int) -> bool:
    return total > config.HIGH_VALUE_LIMIT or total > budget


def preview_order(user_id: int, max_total: int | None = None) -> dict:
    with Session.begin() as s:
        user = s.get(User, user_id)
        cart = _cart(s, user)
        _check_orderable(s, user, cart)
        if max_total is not None and cart["total"] > max_total:
            raise CommerceError(f"BLOCKED: total ₹{cart['total']} exceeds the stated limit ₹{max_total}")
        cid = "conf_" + secrets.token_urlsafe(18)
        s.add(Confirmation(id=cid, user_id=user_id, cart_hash=_hash(cart), total=cart["total"],
                           max_total=max_total, used=False,
                           expires_at=time.time() + config.CONFIRMATION_TTL_SECONDS))
    again = needs_reconfirmation(cart["total"], cart["budget"])
    return {**cart, "confirmation_id": cid,
            "expires_in_seconds": config.CONFIRMATION_TTL_SECONDS,
            "requires_reconfirmation": again,
            "message": ("Total is above ₹2,000 or your budget. Ask the user to confirm the amount "
                        "explicitly, then call place_order with user_reconfirmed=true."
                        if again else "Show this preview and wait for the user's yes.")}


def place_order(user_id: int, confirmation_id: str, user_reconfirmed: bool = False) -> dict:
    with Session.begin() as s:
        user = s.get(User, user_id)
        c = s.get(Confirmation, confirmation_id)
        if not c or c.user_id != user_id:
            raise CommerceError("Invalid confirmation_id. Call preview_order first.")
        if c.used:
            raise CommerceError("confirmation_id already used")
        if c.expires_at < time.time():
            raise CommerceError("confirmation_id expired. Call preview_order again.")
        cart = _cart(s, user)
        if _hash(cart) != c.cart_hash:
            raise CommerceError("Cart changed after the preview. Call preview_order again.")
        _check_orderable(s, user, cart)
        if needs_reconfirmation(cart["total"], user.budget) and not user_reconfirmed:
            raise CommerceError(f"₹{cart['total']} is above ₹2,000 or your ₹{user.budget} budget. "
                                "Ask the user again, then retry with user_reconfirmed=true.")
        # Atomic single use: of two parallel calls only one updates a row.
        claimed = s.execute(update(Confirmation).where(
            Confirmation.id == confirmation_id, Confirmation.used.is_(False)).values(used=True))
        if claimed.rowcount != 1:
            raise CommerceError("confirmation_id already used")
        order = Order(id="ord_" + secrets.token_hex(8), user_id=user_id,
                      restaurant_id=cart["restaurant_id"], items=cart["items"], total=cart["total"],
                      eta_minutes=cart["eta_minutes"], placed_at=time.time(), cancelled=False)
        s.add(order)
        s.execute(delete(CartItem).where(CartItem.user_id == user_id))
    return _order_view(order)


def _status(o: Order) -> str:
    """Simulator: status is derived from elapsed time, so it survives restarts."""
    if o.cancelled:
        return "CANCELLED"
    step = int((time.time() - o.placed_at) // config.ORDER_STAGE_SECONDS)
    return STAGES[min(step, len(STAGES) - 1)]


def _order_view(o: Order) -> dict:
    return {"order_id": o.id, "status": _status(o), "restaurant_id": o.restaurant_id,
            "items": o.items, "total": o.total, "eta_minutes": o.eta_minutes}


def _own_order(s, user_id: int, order_id: str) -> Order:
    o = s.get(Order, order_id)
    if not o or o.user_id != user_id:
        raise CommerceError("Order not found")
    return o


def track_order(user_id: int, order_id: str) -> dict:
    with Session() as s:
        return _order_view(_own_order(s, user_id, order_id))


def cancel_order(user_id: int, order_id: str) -> dict:
    with Session.begin() as s:
        o = _own_order(s, user_id, order_id)
        if _status(o) not in ("PLACED", "ACCEPTED"):
            raise CommerceError(f"Cannot cancel an order that is {_status(o)}")
        o.cancelled = True
        return _order_view(o)


def history(user_id: int, limit: int = 3) -> list[dict]:
    with Session() as s:
        orders = s.scalars(select(Order).where(Order.user_id == user_id, Order.cancelled.is_(False))
                           .order_by(Order.placed_at.desc()).limit(limit)).all()
    return [_order_view(o) for o in orders]
