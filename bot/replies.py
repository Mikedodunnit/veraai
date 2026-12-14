"""Deterministic reply engine for /v1/reply.

Routes an incoming merchant/customer message into one of:
auto-reply -> wait/end, opt-out/hostile -> end, commitment -> deliver the
next step, slot pick -> confirm, off-topic -> polite redirect, busy -> wait,
question -> answer from context, otherwise a gentle one-CTA nudge.
"""
import re
from typing import Any, Dict, Optional

from composer import (biz, catalog_offer, humanize, live_offers, owner, perf, peer,
                      salutation, slug, audience_anchor, n)

AUTO_PATTERNS = [
    "thank you for contacting", "thanks for contacting", "will respond shortly", "will get back to you",
    "out of office", "auto-reply", "auto reply", "automated", "this is an automated", "our team will",
    "we will get back", "currently unavailable", "business hours", "aapka sandesh", "dhanyavad",
    "dhanyavaad", "hamari team", "jald hi sampark", "shortly",
]
STOP_PATTERNS = [
    "stop messaging", "stop message", "stop sending", "don't message", "dont message", "do not message",
    "not interested", "no interest", "unsubscribe", "leave me alone", "spam", "useless", "stop it",
    "remove me", "remove my number", "band karo", "mat bhejo", "mat karo", "disturb mat", "block",
    "waste of time", "idiot", "stupid", "shut up", "nonsense", "bakwas", "fuck", "bloody", "harass",
]
YES_PATTERNS = [
    "yes", "yeah", "yep", "sure", "ok", "okay", "go ahead", "do it", "let's do", "lets do", "let us do",
    "send", "proceed", "sounds good", "confirm", "haan", "ha ", "kar do", "karo", "bhej do", "theek hai",
    "chalega", "please do", "agreed", "book it", "what's next", "whats next", "next step",
]
OFFTOPIC = ["gst", "income tax", "itr", "tax return", "loan", "insurance", "legal", "lawyer", "court",
            "visa", "politic", "election", "cricket score", "weather", "joke", "recipe", "astrology",
            "stock", "crypto", "bitcoin", "passport", "salary", "recruit", "hiring", "invoice software"]
BUSY = ["busy", "later", "call me", "tomorrow", "next week", "baad mein", "baad me", "abhi nahi", "not now",
        "in a meeting", "driving", "kal baat", "thodi der"]
QUESTION_PAT = ["how much", "price", "cost", "kitna", "what is", "what's", "how does", "how do", "why", "kya ",
                "kaise", "details", "tell me more", "explain", "who are you", "who is this"]


def norm(msg: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", "", (msg or "").lower()).strip()


class ReplyEngine:
    def __init__(self):
        self.auto_counts: Dict[str, int] = {}
        self.turns: Dict[str, int] = {}
        self.delivered: Dict[str, int] = {}
        self.ended: set = set()
        self.last_body: Dict[str, str] = {}

    def handle(self, req: Dict[str, Any], conv: Optional[Dict[str, Any]], merchant, category, customer) -> Dict[str, Any]:
        cid = req["conversation_id"]
        msg = req.get("message", "") or ""
        low = msg.lower()
        key = f"{req.get('merchant_id')}|{norm(msg)}"
        self.turns[cid] = self.turns.get(cid, 0) + 1

        # 1. auto-reply (canned WhatsApp Business text, or same text repeated)
        is_auto = any(p in low for p in AUTO_PATTERNS) and "?" not in msg
        if is_auto:
            self.auto_counts[key] = self.auto_counts.get(key, 0) + 1
            c = self.auto_counts[key]
            if c == 1:
                return {"action": "wait", "wait_seconds": 14400,
                        "rationale": "Canned auto-reply detected (WhatsApp Business style). Backing off 4h for the owner to see it."}
            if c == 2:
                return {"action": "wait", "wait_seconds": 86400,
                        "rationale": "Same auto-reply again: owner not at phone. Waiting 24h before any retry."}
            self.ended.add(cid)
            return {"action": "end", "rationale": "Auto-reply 3x with zero human engagement. Closing conversation to avoid spam."}

        # 2. opt-out / hostile
        if any(p in low for p in STOP_PATTERNS):
            self.ended.add(cid)
            return {"action": "end",
                    "rationale": "Merchant opted out or was hostile. Apologise silently, stop messaging, and do not re-contact on this thread."}

        merchant = merchant or {}
        category = category or {}
        sal = salutation(category, merchant) if merchant else "there"
        kind = (conv or {}).get("kind")
        offers = live_offers(merchant)
        offer = offers[0] if offers else catalog_offer(category)

        # 3. off-topic -> stay on mission
        if any(re.search(r"\b" + re.escape(p), low) for p in OFFTOPIC):
            ret = (f"Back to your listing: want me to draft a Google post around '{offer}'?" if offer
                   else "Back to your listing: want me to draft a Google post for you?")
            return {"action": "send", "cta": "binary_yes_no",
                    "body": f"That one's outside what I can help with, {sal} — I stick to growing your magicpin presence (listing, offers, replies). {ret}",
                    "rationale": "Off-topic request: politely declined and steered back to one concrete on-mission step."}

        # 4. slot pick (1 / 2 / weekday names) on a customer conversation
        slots = ((conv or {}).get("payload") or {}).get("available_slots") or ((conv or {}).get("payload") or {}).get("next_session_options") or []
        m = re.fullmatch(r"\s*([12])\s*[.!]?\s*", msg)
        if slots and m and int(m.group(1)) <= len(slots):
            s = slots[int(m.group(1)) - 1]
            return {"action": "send", "cta": "none",
                    "body": f"Done — you're booked for {s['label']} at {biz(merchant)}. We'll send a reminder the day before. See you then!",
                    "rationale": "Customer picked a slot; confirmed immediately without further questions."}

        # 5. busy / later
        if any(p in low for p in BUSY) and not any(p in low for p in ("yes", "ok", "go ahead")):
            return {"action": "wait", "wait_seconds": 1800,
                    "rationale": "Merchant asked for time. Backing off 30 minutes."}

        # 6. commitment -> action mode (never ask another qualifying question)
        words = set(re.findall(r"[a-z']+", low))
        said_yes = bool(words & {"yes", "yeah", "yep", "sure", "ok", "okay", "haan", "karo", "proceed", "confirm", "agreed", "theek", "chalega"}) \
            or any(p in low for p in ("go ahead", "do it", "let's do", "lets do", "sounds good", "kar do", "bhej do", "whats next", "what's next", "please do", "send it", "send me"))
        if said_yes:
            stage = self.delivered.get(cid, 0)
            self.delivered[cid] = stage + 1
            body = self._deliver(kind, conv, merchant, category, customer, stage, sal, offer)
            return {"action": "send", "body": body, "cta": "binary_yes_no" if stage == 0 else "none",
                    "rationale": "Merchant committed: switched from qualifying to delivering the concrete next artifact."}

        # 7. questions -> answer from context
        if "?" in msg or any(p in low for p in QUESTION_PAT):
            return {"action": "send", "cta": "binary_yes_no", "body": self._answer(low, sal, merchant, category, offer, kind),
                    "rationale": "Answered the question from known context and closed with a single yes/no step."}

        # 8. default nudge
        stage = self.turns.get(cid, 1)
        if stage >= 4:
            self.ended.add(cid)
            return {"action": "end", "rationale": "Several turns without a clear intent. Ending politely to respect the merchant's time."}
        return {"action": "send", "cta": "binary_yes_no",
                "body": f"Got it, {sal}. To keep it simple: shall I draft the first version for you to review? Just reply YES.",
                "rationale": "Ambiguous reply: restate a single low-effort next step."}

    # ------------------------------------------------------------------
    def _deliver(self, kind, conv, merchant, category, customer, stage, sal, offer) -> str:
        name = biz(merchant)
        loc = (merchant.get("identity") or {}).get("locality", "")
        if stage >= 1:
            return (f"Done, {sal} — it's queued and I'll share the first numbers in 48 hours. "
                    "If you want a tweak, reply with it here and I'll update the draft.")
        if kind == "research_digest" and slug(category, merchant) == "dentists":
            return (f"Sending the abstract now, {sal}. Here's a draft patient-ed WhatsApp: "
                    "\"A 3-month fluoride recall can lower repeat cavities for people with a history of decay. "
                    f"Book your recall at {name}.\" Reply YES and I'll send it to your high-risk list.")
        if kind in ("supply_alert",):
            return (f"Pulling the affected-customer list now, {sal}. Draft message: \"Please check your medicine batch — "
                    f"{name} will swap it free of cost if affected.\" Reply YES to send it.")
        if kind in ("regulation_change",):
            return (f"Here's the audit checklist, {sal}: 1) list every X-ray unit 2) note film/sensor type 3) record dose settings "
                    "4) keep a dated log 5) flag any unit to replace. Reply YES and I'll format it for your staff.")
        if kind == "active_planning_intent":
            return (f"Great — drafting it now, {sal}. Here's the WhatsApp announcement: \"New at {name}"
                    + (f" ({loc})" if loc else "") + (f": {offer}" if offer else "") + ". Limited slots — reply to book.\" Reply YES and I'll publish it.")
        post = (f"New at {name}" + (f", {loc}" if loc else "") + (f": {offer}" if offer else "") + ". Call or message us to book.")
        return f"Done — here's the draft Google post, {sal}: \"{post}\" Reply YES and I'll publish it now."

    def _answer(self, low, sal, merchant, category, offer, kind) -> str:
        name = biz(merchant)
        if any(p in low for p in ("price", "cost", "how much", "kitna")) and offer:
            return f"Your live offer is {offer}, {sal}. Want me to feature it in a post today?"
        if any(p in low for p in ("who are you", "who is this", "kaun")):
            return f"I'm Vera, magicpin's assistant for {name} — I help with your listing, offers and customer replies. Want me to draft this week's post?"
        calls, pc = perf(merchant, "calls"), peer(category, "avg_calls_30d")
        extra = f" For context, your listing had {n(calls)} calls in 30 days vs a peer average of {n(pc)}." if calls is not None and pc else ""
        return f"Happy to explain, {sal} — in short, I draft the post and message, you approve it, and I publish.{extra} Want me to start with one draft?"


engine = ReplyEngine()
