"""Hard food-safety rules. Pure functions: no LLM, no database, easy to test."""

ALLERGENS = {"dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"}
SYNONYMS = {
    "milk": ["dairy"], "lactose": ["dairy"], "wheat": ["gluten"], "soya": ["soy"],
    "peanuts": ["peanut"], "groundnut": ["peanut"], "groundnuts": ["peanut"],
    "tree_nuts": ["tree_nut"], "treenut": ["tree_nut"], "nut": ["peanut", "tree_nut"],
    "nuts": ["peanut", "tree_nut"], "eggs": ["egg"], "prawn": ["shellfish"],
    "prawns": ["shellfish"], "seafood": ["shellfish"],
}
DIETS = {"veg", "jain", "eggetarian", "nonveg"}


def normalize_allergens(values: list[str]) -> list[str]:
    out: set[str] = set()
    for raw in values or []:
        key = raw.strip().lower().replace(" ", "_").replace("-", "_")
        if not key:
            continue
        if key in ALLERGENS:
            out.add(key)
        elif key in SYNONYMS:
            out.update(SYNONYMS[key])
        else:
            # Fail closed: silently dropping an unknown allergy would be unsafe.
            raise ValueError(f"Unsupported allergen '{raw}'. Supported: {sorted(ALLERGENS)}")
    return sorted(out)


def violations(dish, diet: str, allergens: list[str]) -> list[str]:
    """Reasons why this dish is unsafe for this person. Empty list means allowed."""
    found = set(dish.allergens)
    if dish.veg_type == "egg":
        found.add("egg")
    problems = [f"contains {a}" for a in sorted(found & set(allergens))]
    if diet == "veg" and dish.veg_type != "veg":
        problems.append("not vegetarian")
    elif diet == "jain" and not (dish.veg_type == "veg" and dish.jain_friendly):
        problems.append("not Jain-friendly")
    elif diet == "eggetarian" and dish.veg_type == "nonveg":
        problems.append("not eggetarian")
    return problems
