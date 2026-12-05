# sentinel/resolution/autonomy.py
# How much Sentinel may do on its own, decided by risk, like a good operations
# manager would decide:
#
#   AUTO    fix it and log it; nobody needs to hear about it
#   INFORM  fix it first, then tell the responsible person what was done and why
#   ASK     very risky: prepare everything, send one clear YES/NO question, and
#           take the safe option if nobody answers
#
# The thresholds below are the business's risk appetite. They are settings
# (environment variables), not code, so a business can tune them.

import os

AUTO, INFORM, ASK = "auto", "inform", "ask"

# Credit: approve an order up to this share over the customer's limit
CREDIT_AUTO_OVERAGE = float(os.environ.get("SENTINEL_CREDIT_AUTO_OVERAGE", "0.10"))
# Refunds: refund automatically up to this amount (same currency as the orders)
REFUND_AUTO_LIMIT = float(os.environ.get("SENTINEL_REFUND_AUTO_LIMIT", "500"))
# Duplicates: an identical order from the same customer this recently is a duplicate
DUPLICATE_WINDOW_S = float(os.environ.get("SENTINEL_DUPLICATE_WINDOW_S", "600"))
# Outages: once this many orders hit the same failure, page the on-call engineer
OUTAGE_ORDERS = int(os.environ.get("SENTINEL_OUTAGE_ORDERS", "5"))


def credit_level(total: float, limit: float) -> tuple:
    """(level, why) for letting an order through above the credit limit."""
    if limit <= 0:
        return ASK, "the customer has no credit limit on record"
    over = (total - limit) / limit
    if over <= CREDIT_AUTO_OVERAGE:
        return INFORM, (f"the order is {over:.0%} over the limit, within the "
                        f"{CREDIT_AUTO_OVERAGE:.0%} Sentinel may approve")
    return ASK, (f"the order is {over:.0%} over the limit, more than the "
                 f"{CREDIT_AUTO_OVERAGE:.0%} Sentinel may approve on its own")


def refund_level(amount: float) -> tuple:
    """(level, why) for refunding a customer."""
    if amount <= REFUND_AUTO_LIMIT:
        return INFORM, f"{amount:.2f} is within the {REFUND_AUTO_LIMIT:.0f} automatic refund limit"
    return ASK, f"{amount:.2f} is above the {REFUND_AUTO_LIMIT:.0f} automatic refund limit"
