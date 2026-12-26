import pytest
from sqlalchemy import select

from app import auth, commerce, safety
from app.db import Confirmation, Dish, Restaurant, Session, init_db

init_db()


def make_user(diet="nonveg", allergens=(), city="Bengaluru", budget=500):
    token = auth.eval_user(diet, list(allergens), city, budget)
    return auth.user_from_token("Bearer " + token)


def find_dish(*where, open_=True, city="Bengaluru"):
    with Session() as s:
        for d in s.scalars(select(Dish).join(Restaurant)
                           .where(Restaurant.city == city, Restaurant.is_open.is_(open_), *where)
                           .order_by(Dish.price)):
            return d


@pytest.mark.parametrize("allergen", sorted(safety.ALLERGENS))
def test_allergen_is_blocked(allergen):
    uid = make_user(allergens=[allergen])
    with Session() as s:
        bad, city = next((d, r.city) for d, r in s.execute(
            select(Dish, Restaurant).join(Restaurant).where(Restaurant.is_open.is_(True)))
            if allergen in d.allergens)
    uid = make_user(allergens=[allergen], city=city)
    with pytest.raises(commerce.CommerceError, match="BLOCKED"):
        commerce.add_to_cart(uid, bad.id)
    for r in commerce.search(uid, limit=50):
        assert all(allergen not in m["allergens"] for m in r["matches"])


@pytest.mark.parametrize("diet,veg_type", [("veg", "egg"), ("jain", "nonveg"), ("eggetarian", "nonveg")])
def test_diet_is_enforced(diet, veg_type):
    with pytest.raises(commerce.CommerceError, match="BLOCKED"):
        commerce.add_to_cart(make_user(diet=diet), find_dish(Dish.veg_type == veg_type).id)


def test_unknown_allergen_fails_closed():
    with pytest.raises(ValueError):
        make_user(allergens=["sesame"])


def test_closed_restaurant_rejected():
    with Session() as s:
        closed = s.scalar(select(Restaurant).where(Restaurant.is_open.is_(False)))
    dish = find_dish(Restaurant.id == closed.id, open_=False, city=closed.city)
    with pytest.raises(commerce.CommerceError, match="closed"):
        commerce.add_to_cart(make_user(city=closed.city), dish.id)


def test_confirmation_is_required_single_use_and_tied_to_cart():
    uid = make_user()
    dish = find_dish()
    commerce.add_to_cart(uid, dish.id)
    with pytest.raises(commerce.CommerceError):
        commerce.place_order(uid, "conf_made_up")
    stale = commerce.preview_order(uid)["confirmation_id"]
    commerce.add_to_cart(uid, dish.id)
    with pytest.raises(commerce.CommerceError, match="changed"):
        commerce.place_order(uid, stale)
    cid = commerce.preview_order(uid)["confirmation_id"]
    with pytest.raises(commerce.CommerceError, match="Invalid"):
        commerce.place_order(make_user(), cid)
    order = commerce.place_order(uid, cid, user_reconfirmed=True)
    assert order["status"] == "PLACED"
    with pytest.raises(commerce.CommerceError, match="used"):
        commerce.place_order(uid, cid)
    with pytest.raises(commerce.CommerceError, match="not found"):
        commerce.track_order(make_user(), order["order_id"])
    assert commerce.cancel_order(uid, order["order_id"])["status"] == "CANCELLED"


def test_expired_confirmation():
    uid = make_user()
    commerce.add_to_cart(uid, find_dish().id)
    cid = commerce.preview_order(uid)["confirmation_id"]
    with Session.begin() as s:
        s.get(Confirmation, cid).expires_at = 0
    with pytest.raises(commerce.CommerceError, match="expired"):
        commerce.place_order(uid, cid)


def test_high_value_needs_second_yes_and_stated_limit_blocks():
    uid = make_user(budget=400)
    commerce.add_to_cart(uid, find_dish().id, 30)
    preview = commerce.preview_order(uid)
    assert preview["requires_reconfirmation"]
    with pytest.raises(commerce.CommerceError, match="Ask the user again"):
        commerce.place_order(uid, preview["confirmation_id"])
    with pytest.raises(commerce.CommerceError, match="stated limit"):
        commerce.preview_order(uid, max_total=300)
    assert commerce.place_order(uid, preview["confirmation_id"], user_reconfirmed=True)
