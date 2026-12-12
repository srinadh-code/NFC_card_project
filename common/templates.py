"""Profile template registry shared by profile serialization and plan resolution.

CUSTOM owns the five Custom templates; WOODEN retains the Classic tier.
orders.services resolves entitlements from recipient allocations, owned
physical cards and historical paid purchases, independently of who paid.
The same template list is returned by the profile API and checked on save.
"""

# Plan id -> template ids included with that plan. Disjoint sets (an id
# never appears under more than one plan) — 1 + 3 + 5 = 9 templates total.
PLAN_TEMPLATES = {
    "classic": ["classic"],
    "premium": ["signature", "creative", "executive"],
    "custom": ["luxury", "future", "nature", "glass", "impact"],
}

ALL_TEMPLATE_IDS = [tid for ids in PLAN_TEMPLATES.values() for tid in ids]
TEMPLATE_CHOICES = [(tid, tid) for tid in ALL_TEMPLATE_IDS]

DEFAULT_PLAN = "classic"
DEFAULT_TEMPLATE = "classic"
# The plan whose five templates are available to Custom card recipients.
CUSTOM_PLAN = "custom"

# Higher rank = more templates included; used to pick the best plan when a
# customer's paid orders span more than one tier.
PLAN_RANK = {"classic": 0, "premium": 1, "custom": 2}

# NfcCard.CardType value -> plan id. CLASSIC/PREMIUM removed: those values
# can no longer occur (the enum no longer defines them, and no OrderItem row
# can carry them), so mapping them here would be dead code.
CARD_TYPE_TO_PLAN = {
    "CUSTOM": "custom",
    "WOODEN": "classic",
}


def templates_for_plan(plan):
    return PLAN_TEMPLATES.get(plan, PLAN_TEMPLATES[DEFAULT_PLAN])
