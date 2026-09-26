from pydantic import BaseModel, Field
from typing import Any, Dict, List, Optional, Literal

class ContextRequest(BaseModel):
    scope: Literal["category", "merchant", "customer", "trigger"]
    context_id: str
    version: int
    delivered_at: str
    payload: Dict[str, Any]

class ContextResponse(BaseModel):
    accepted: bool
    ack_id: str
    stored_at: str

class TickRequest(BaseModel):
    now: str
    available_triggers: List[str]

class Action(BaseModel):
    conversation_id: str
    merchant_id: str
    customer_id: Optional[str]
    send_as: Literal["vera", "merchant_on_behalf"]
    trigger_id: str
    template_name: str
    template_params: List[str]
    body: str
    cta: Literal["open_ended", "binary_yes_no", "multi_choice_slot", "binary_confirm_cancel", "none"]
    suppression_key: str
    rationale: str

class TickResponse(BaseModel):
    actions: List[Action]

class ReplyRequest(BaseModel):
    conversation_id: str
    merchant_id: str
    customer_id: Optional[str]
    from_role: Literal["merchant", "customer"]
    message: str
    received_at: str
    turn_number: int

class ReplyResponse(BaseModel):
    action: Literal["send", "wait", "end"]
    body: Optional[str] = None
    cta: Optional[Literal["open_ended", "binary_yes_no", "multi_choice_slot", "binary_confirm_cancel", "none"]] = None
    wait_seconds: Optional[int] = None
    rationale: str
