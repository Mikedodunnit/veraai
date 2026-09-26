from fastapi import FastAPI
from models import ContextRequest, ContextResponse, TickRequest, TickResponse, ReplyRequest, ReplyResponse
from state import state
from llm_strategy import evaluate_tick, evaluate_reply
import time
import os
from dotenv import load_dotenv

load_dotenv()

app = FastAPI(title="Vera Candidate Bot")

start_time = time.time()

@app.get("/v1/healthz")
async def healthz():
    uptime = int(time.time() - start_time)
    return {
        "status": "ok",
        "uptime_seconds": uptime,
        "contexts_loaded": state.scope_counts
    }

@app.get("/v1/metadata")
async def metadata():
    return {
        "team_name": "Antigravity Alpha",
        "team_members": ["Antigravity"],
        "model": "gemini-2.5-pro",
        "approach": "Zero-shot JSON prompt with context injection and dynamic calculation",
        "contact_email": "bot@example.com",
        "version": "1.0.0",
        "submitted_at": "2026-09-26T12:00:00Z"
    }

@app.post("/v1/context", response_model=ContextResponse)
async def push_context(req: ContextRequest):
    return state.push_context(req)

@app.post("/v1/tick", response_model=TickResponse)
async def tick(req: TickRequest):
    actions = await evaluate_tick(req.now, req.available_triggers)
    return TickResponse(actions=actions)

@app.post("/v1/reply", response_model=ReplyResponse)
async def reply(req: ReplyRequest):
    result = await evaluate_reply(req.conversation_id, req.message, req.merchant_id, req.customer_id)
    return ReplyResponse(**result)

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8080)
