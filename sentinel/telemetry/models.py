# sentinel/telemetry/models.py
# Data models for all telemetry events flowing through Sentinel

from pydantic import BaseModel, Field
from typing import Any, List, Optional
from enum import Enum
import time


class FailureType(str, Enum):
    NONE       = "none"
    API_ERROR  = "api_error"
    DELAY      = "delay"
    REJECTION  = "rejection"


class ResolutionAction(str, Enum):
    RETRY         = "retry"
    REROUTE       = "reroute"
    ENRICH_RESUBMIT = "enrich_resubmit"
    ESCALATE      = "escalate"
    TOKEN_REFRESH = "token_refresh"
    ALTERNATE_SOURCE = "alternate_source"   # out of stock → reserve at another warehouse
    RESCHEDULE    = "reschedule"            # no engineer → rebook the next free install slot
    # Act like a human operator or manager, then inform (or, if very risky, ask):
    CREDIT_REVIEW   = "credit_review"       # over the credit limit → approve a small overage
    CLOSE_DUPLICATE = "close_duplicate"     # submitted twice → keep the first, close the copy
    EXPEDITE        = "expedite"            # stage too slow → update the customer, see it through
    REBOOK_DELIVERY = "rebook_delivery"     # courier missed the date → book the next pickup
    CANCEL_REFUND   = "cancel_refund"       # can't be delivered at all → refund, release, cancel
    NONE          = "none"


class OrderEvent(BaseModel):
    order_id:     str
    service:      str
    event:        str
    timestamp:    float = Field(default_factory=time.time)
    status:       Optional[str]       = None
    status_code:  Optional[int]       = None
    error:        Optional[str]       = None
    reason:       Optional[str]       = None
    fixable:      Optional[bool]      = None
    elapsed_seconds: Optional[float]  = None
    amount:       Optional[float]     = None
    customer_id:  Optional[str]       = None
    product_id:   Optional[str]       = None
    quantity:     Optional[int]       = None
    address:      Optional[str]       = None
    message:      Optional[str]       = None
    downstream_result: Optional[Any]  = None
    result:       Optional[Any]       = None
    notification: Optional[Any]       = None
    extra:        Optional[dict]      = None


class DetectedFailure(BaseModel):
    order_id:     str
    failure_type: FailureType
    service:      str
    error_code:   Optional[int]   = None
    error_msg:    Optional[str]   = None
    timestamp:    float = Field(default_factory=time.time)
    fixable:      bool = False
    # When the failure actually began (for SLA delays: when the limit was
    # crossed) and when Sentinel detected it — used for MTTD / MTTR.
    onset_ts:     Optional[float] = None
    detected_at:  float = Field(default_factory=time.time)


class RootCause(BaseModel):
    order_id:    str
    failing_hop: str
    cause:       str
    evidence:    str
    confidence:  float  # 0.0–1.0
    suggested_action: ResolutionAction
    # Who produced this diagnosis: "rules" (knowledge base) or "claude" (LLM agent)
    source:      str = "rules"
    reasoning:   Optional[str] = None                  # LLM's short explanation
    rule_action: Optional[ResolutionAction] = None     # what the rules suggested, for comparison
    fallback_reason: Optional[str] = None              # why the LLM wasn't used, if it wasn't
    replayed:    bool = False                          # a saved LLM answer, replayed (no live LLM)
    cached:      bool = False                          # reused the diagnosis of the same failure
                                                       # seen minutes ago (no new LLM call)


class Resolution(BaseModel):
    order_id:    str
    action:      ResolutionAction
    description: str
    auto_applied: bool                 # an automated action was executed
    success:     bool = False          # the order was actually recovered
    result:      Optional[str] = None
    timestamp:   float = Field(default_factory=time.time)
    # How much autonomy was used: "auto" (fixed, nobody bothered), "inform" (fixed,
    # then the right people were told) or "ask" (a person must answer YES/NO first)
    level:       str = "auto"
    notifications: List[int] = Field(default_factory=list)   # ids in the notification centre
