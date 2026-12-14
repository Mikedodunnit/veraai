import datetime
import glob
import json
import os
from typing import Any, Dict, Optional

SCOPES = ("category", "merchant", "customer", "trigger")


class StateManager:
    """In-memory context store, idempotent by (scope, context_id, version).

    A read-only `seed` layer (the starter dataset, if present on disk) is used
    as a fallback when the judge has not pushed a record yet. Seeds are not
    counted in /healthz and are always overridden by pushed contexts.
    """

    def __init__(self):
        self.contexts: Dict[tuple, Dict[str, Any]] = {}
        self.seed: Dict[tuple, Dict[str, Any]] = {}
        self._load_seed()

    # ---- seed -----------------------------------------------------------
    def _load_seed(self):
        here = os.path.dirname(os.path.abspath(__file__))
        for base in (os.path.join(here, "..", "expanded"), os.path.join(here, "expanded")):
            if not os.path.isdir(base):
                continue
            for scope, folder, idkey in (("merchant", "merchants", "merchant_id"), ("customer", "customers", "customer_id"),
                                         ("trigger", "triggers", "id")):
                for f in glob.glob(os.path.join(base, folder, "*.json")):
                    try:
                        d = json.load(open(f))
                        self.seed[(scope, d[idkey])] = d
                    except Exception:
                        pass
            for f in glob.glob(os.path.join(base, "categories", "*.json")):
                try:
                    d = json.load(open(f))
                    self.seed[("category", d["slug"])] = d
                except Exception:
                    pass
            break

    # ---- push -----------------------------------------------------------
    def push(self, scope: str, context_id: str, version: int, payload: Dict[str, Any]):
        """Returns (status_code, body)."""
        if scope not in SCOPES:
            return 400, {"accepted": False, "reason": "invalid_scope", "details": f"scope must be one of {list(SCOPES)}"}
        key = (scope, context_id)
        cur = self.contexts.get(key)
        if cur and version == cur["version"]:  # idempotent re-post: no-op
            return 200, {"accepted": True, "ack_id": f"ack_{context_id}_v{version}", "stored_at": cur.get("stored_at", ""), "noop": True}
        if cur and version < cur["version"]:
            return 409, {"accepted": False, "reason": "stale_version", "current_version": cur["version"]}
        stored = datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")
        self.contexts[key] = {"version": version, "payload": payload, "stored_at": stored}
        return 200, {"accepted": True, "ack_id": f"ack_{context_id}_v{version}", "stored_at": stored}

    # ---- read -----------------------------------------------------------
    def get(self, scope: str, context_id: Optional[str]) -> Optional[Dict[str, Any]]:
        if not context_id:
            return None
        cur = self.contexts.get((scope, context_id))
        if cur:
            return cur["payload"]
        return self.seed.get((scope, context_id))

    @property
    def scope_counts(self) -> Dict[str, int]:
        counts = {s: 0 for s in SCOPES}
        for (scope, _) in self.contexts:
            counts[scope] += 1
        return counts


state = StateManager()
