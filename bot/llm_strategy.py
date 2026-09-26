import os
import json
from typing import Dict, Any, List, Optional
from openai import AsyncOpenAI
from models import Action
from state import state

# Using the Gemini API key provided
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")

client = AsyncOpenAI(
    base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
    api_key=GEMINI_API_KEY,
)

# Use Gemini 3.5 Flash Lite
MODEL = "gemini-3.5-flash-lite"

# To avoid repeating messages
sent_suppression_keys = set()
conversation_history = {} # conv_id -> list of messages

async def evaluate_tick(now: str, available_triggers: List[str]) -> List[Action]:
    import asyncio
    
    triggers_to_process = []
    for trigger_id in available_triggers:
        trigger_context = state.get_context(trigger_id)
        if not trigger_context:
            continue
        suppression_key = trigger_context.get("suppression_key")
        if suppression_key in sent_suppression_keys:
            continue
        triggers_to_process.append((trigger_id, trigger_context))
        
    if not triggers_to_process:
        return []

    # Build a combined prompt
    prompt = "You are an AI generating outreach messages for merchants or their customers. Your goal is to maximize the score out of 50 points based on Specificity (10), Category Fit (10), Merchant Fit (10), Trigger Relevance (10), and Engagement Compulsion (10).\n\n"
    prompt += "Follow these CRITICAL GUIDELINES to maximize your score:\n"
    prompt += "1. Source Grounding: Research and compliance triggers must cite sources (e.g., JIDA issue/page, DCI circular number, recall batch IDs). Omission caps the category score at 7/10.\n"
    prompt += "2. Context-Derived Arithmetic: Always calculate patient/customer counts or revenue from MerchantContext data rather than using generic placeholders.\n"
    prompt += "3. Single-Action CTAs: Limit requests to a single, ultra-low-friction next step (e.g., 'Want me to draft X? Live in 10 min'). Avoid multi-part queries that induce choice paralysis.\n"
    prompt += "4. Adaptive Persona & Register: Match language and formality to the target customer profile (e.g., Hinglish for urban young adults, respectful Hindi/Namaste for senior refills).\n"
    prompt += "5. Data-Driven Contrarian Guidance: Do not merely echo triggers; synthesize signals to save merchants from bad decisions (e.g., reallocating ad spend during seasonal lulls or pivoting match-day promos to delivery).\n\n"
    prompt += "Generate an array of JSON objects, one for each trigger. Output ONLY a JSON array, nothing else. The array must contain exactly " + str(len(triggers_to_process)) + " objects in the same order as the triggers.\n\n"
    
    schema = """{
      "body": "The text content delivered to recipient. NO URLs (starts with http).",
      "cta": "open_ended|binary_yes_no|multi_choice_slot|binary_confirm_cancel|none",
      "rationale": "Explanation detailing strategy and CTA justification.",
      "send_as": "vera|merchant_on_behalf"
    }"""
    
    prompt += f"Each object must match this schema exactly:\n{schema}\n\n"
    
    for i, (tid, ctx) in enumerate(triggers_to_process):
        mid = ctx.get("merchant_id")
        cid = ctx.get("customer_id")
        m = state.get_context(mid) if mid else {}
        c = state.get_context(cid) if cid else {}
        cat = state.get_context(ctx.get("payload", {}).get("category", "")) if "payload" in ctx else {}
        
        prompt += f"--- ITEM {i+1} ---\n"
        prompt += f"Trigger: {json.dumps(ctx)}\n"
        prompt += f"Merchant: {json.dumps(m)}\n"
        prompt += f"Customer: {json.dumps(c)}\n"
        prompt += f"Category: {json.dumps(cat)}\n\n"

    try:
        response = await client.chat.completions.create(
            model=MODEL,
            messages=[
                {"role": "system", "content": "You are a specialized JSON-array-only agent. Output a JSON list `[...]`"},
                {"role": "user", "content": prompt}
            ],
            response_format={"type": "json_object"}
        )
        
        content = response.choices[0].message.content.strip()
        # the response might be wrapped in an object if the LLM forced a dictionary, e.g. {"responses": [...]}
        # Try to parse it carefully
        try:
            parsed = json.loads(content)
            if isinstance(parsed, dict) and "responses" in parsed:
                results = parsed["responses"]
            elif isinstance(parsed, dict) and len(parsed) == 1:
                results = list(parsed.values())[0]
            else:
                results = parsed
        except Exception:
            # Fallback regex extraction if it failed
            import re
            match = re.search(r'\[.*\]', content, re.DOTALL)
            results = json.loads(match.group(0)) if match else []

        actions = []
        for i, (tid, ctx) in enumerate(triggers_to_process):
            if i >= len(results):
                break
            result = results[i]
            
            if "http" in result.get("body", ""):
                result["body"] = result["body"].replace("http", "hxxp")
                
            mid = ctx.get("merchant_id")
            cid = ctx.get("customer_id")
            suppression_key = ctx.get("suppression_key")
            conv_id = f"conv_{mid}_{suppression_key}"
            
            action = Action(
                conversation_id=conv_id,
                merchant_id=mid,
                customer_id=cid,
                send_as=result.get("send_as", "vera"),
                trigger_id=tid,
                template_name="dynamic_v1",
                template_params=[],
                body=result.get("body", ""),
                cta=result.get("cta", "open_ended"),
                suppression_key=suppression_key,
                rationale=result.get("rationale", "")
            )
            
            sent_suppression_keys.add(suppression_key)
            conversation_history[conv_id] = [{"role": result.get("send_as", "vera"), "content": result.get("body", "")}]
            actions.append(action)
            
        return actions
    except Exception as e:
        print(f"Error generating batched actions: {e}")
        return []

async def evaluate_reply(conv_id: str, message: str, merchant_id: str, customer_id: Optional[str]) -> Dict[str, Any]:
    # Auto-reply detection
    auto_reply_heuristics = ["thank you for contacting", "will respond shortly", "out of office"]
    if any(h in message.lower() for h in auto_reply_heuristics):
        return {
            "action": "wait",
            "wait_seconds": 14400,
            "rationale": "Detected auto-reply. Backing off to wait for human."
        }
        
    merchant = state.get_context(merchant_id) if merchant_id else {}
    customer = state.get_context(customer_id) if customer_id else {}
    
    history = conversation_history.get(conv_id, [])
    
    prompt = f"""
You are an AI responding to a conversation turn. Maximize scoring dimensions (Specificity, Category Fit, Merchant Fit, Trigger Relevance, Engagement).

Context:
Merchant: {json.dumps(merchant)}
Customer: {json.dumps(customer)}

History:
{json.dumps(history)}

New Message: "{message}"

Decide what to do next. Output ONLY valid JSON matching this schema exactly:
{{
  "action": "send|wait|end",
  "body": "The text content if sending. (Skip if wait/end). NO URLs.",
  "cta": "open_ended|binary_yes_no|multi_choice_slot|binary_confirm_cancel|none",
  "wait_seconds": 0,
  "rationale": "Explanation"
}}
    """
    
    try:
        response = await client.chat.completions.create(
            model=MODEL,
            messages=[
                {"role": "system", "content": "You are a specialized JSON-only agent."},
                {"role": "user", "content": prompt}
            ],
            response_format={"type": "json_object"}
        )
        
        result = json.loads(response.choices[0].message.content)
        
        if result.get("action") == "send":
            history.append({"role": "user", "content": message})
            history.append({"role": "vera", "content": result.get("body", "")})
            conversation_history[conv_id] = history
            
        return result
    except Exception as e:
        print(f"Error generating reply: {e}")
        return {
            "action": "end",
            "rationale": "Error generating response, ending conversation."
        }
