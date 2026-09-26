import datetime
from fastapi import HTTPException
from models import ContextRequest, ContextResponse

class StateManager:
    def __init__(self):
        # Maps context_id -> { "version": int, "payload": dict, "scope": str }
        self.contexts = {}
        # Count by scope
        self.scope_counts = {
            "category": 0,
            "merchant": 0,
            "customer": 0,
            "trigger": 0
        }
        
        # Track active conversations for deduplication and context
        self.conversations = {}

    def push_context(self, req: ContextRequest) -> ContextResponse:
        current = self.contexts.get(req.context_id)
        if current:
            if req.version == current["version"]:
                raise HTTPException(status_code=409, detail="stale_version")
            if req.version < current["version"]:
                # The prompt says: "Re-pushing exact version returns 409 Conflict. Bumping version overwrites atomically."
                # We'll also reject older versions.
                raise HTTPException(status_code=409, detail="stale_version")
        else:
            self.scope_counts[req.scope] += 1

        self.contexts[req.context_id] = {
            "version": req.version,
            "payload": req.payload,
            "scope": req.scope
        }

        now_str = datetime.datetime.utcnow().isoformat() + "Z"
        return ContextResponse(
            accepted=True,
            ack_id=f"ack_{req.context_id}_v{req.version}",
            stored_at=now_str
        )
    
    def get_context(self, context_id: str):
        return self.contexts.get(context_id, {}).get("payload")

state = StateManager()
