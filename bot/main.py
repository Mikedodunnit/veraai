import time
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from composer import compose, parse_dt
from replies import engine
from state import state

app = FastAPI(title="Vera message engine")
START = time.time()

sent_keys: set = set()                      # suppression keys already used
conversations: Dict[str, Dict[str, Any]] = {}  # conv_id -> {merchant_id, customer_id, kind, payload}


class CtxBody(BaseModel):
    scope: str
    context_id: str
    version: int
    payload: Dict[str, Any]
    delivered_at: Optional[str] = None


class TickBody(BaseModel):
    now: Optional[str] = None
    available_triggers: List[str] = []


@app.get("/v1/healthz")
async def healthz():
    return {"status": "ok", "uptime_seconds": int(time.time() - START), "contexts_loaded": state.scope_counts}


@app.get("/v1/metadata")
async def metadata():
    return {
        "team_name": "Vera Rules Engine",
        "team_members": ["Arpit Rawat"],
        "model": "none at runtime (deterministic rules engine)",
        "approach": "Trigger-kind router: picks the single strongest signal from trigger + merchant + category (+ customer), "
                    "fills grounded templates with real numbers/offers/dates, one CTA, rule-based reply handling.",
        "contact_email": "bot@example.com",
        "version": "2.0.0",
        "submitted_at": "2026-12-14T00:00:00Z",
    }


@app.post("/v1/context")
async def push_context(body: CtxBody):
    code, resp = state.push(body.scope, body.context_id, body.version, body.payload)
    return JSONResponse(status_code=code, content=resp)


@app.post("/v1/tick")
async def tick(body: TickBody):
    now = parse_dt(body.now)
    cands = []
    for tid in body.available_triggers:
        trg = state.get("trigger", tid)
        if not trg:
            continue
        mid = trg.get("merchant_id")
        merchant = state.get("merchant", mid)
        if not merchant:
            continue
        cands.append((-int(trg.get("urgency", 1)), tid, trg, merchant))
    cands.sort(key=lambda x: (x[0], x[1]))  # urgent first, stable

    actions = []
    for _, tid, trg, merchant in cands:
        if len(actions) >= 20:
            break
        sup = trg.get("suppression_key") or tid
        if sup in sent_keys:
            continue
        category = state.get("category", merchant.get("category_slug"))
        cid = trg.get("customer_id")
        customer = state.get("customer", cid) if cid else None
        try:
            out = compose(category, merchant, trg, customer, now)
        except Exception as e:  # never fail the whole tick
            print(f"compose failed for {tid}: {e}")
            continue
        conv_id = f"conv_{trg.get('merchant_id')}_{tid}"
        conversations[conv_id] = {"merchant_id": trg.get("merchant_id"), "customer_id": cid,
                                  "kind": trg.get("kind"), "payload": trg.get("payload") or {}}
        sent_keys.add(sup)
        actions.append({
            "conversation_id": conv_id,
            "merchant_id": trg.get("merchant_id"),
            "customer_id": cid,
            "send_as": out["send_as"],
            "trigger_id": tid,
            "template_name": out["template_name"],
            "template_params": out["template_params"],
            "body": out["body"],
            "cta": out["cta"],
            "suppression_key": out["suppression_key"],
            "rationale": out["rationale"],
        })
    return {"actions": actions}


@app.post("/v1/reply")
async def reply(request: Request):
    req = await request.json()
    cid = req.get("conversation_id", "")
    conv = conversations.get(cid)
    mid = req.get("merchant_id") or (conv or {}).get("merchant_id")
    merchant = state.get("merchant", mid)
    category = state.get("category", (merchant or {}).get("category_slug"))
    cust_id = req.get("customer_id") or (conv or {}).get("customer_id")
    customer = state.get("customer", cust_id) if cust_id else None
    try:
        return engine.handle(req, conv, merchant, category, customer)
    except Exception as e:
        print(f"reply failed: {e}")
        return {"action": "end", "rationale": "internal error; closing conversation safely"}


if __name__ == "__main__":
    import os
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8080")))
