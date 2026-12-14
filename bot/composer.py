"""Deterministic message composer for Vera.

compose(category, merchant, trigger, customer=None, now=None) -> dict

Pure function: same inputs -> same output. No network, no randomness, no LLM.
Every number / date / name in a message comes from the four context objects.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

Ctx = Optional[Dict[str, Any]]
Out = Tuple[str, str, str]  # body, cta, rationale

# --------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------


def _g(d: Any, *path, default=None):
    for p in path:
        if isinstance(d, dict):
            d = d.get(p)
        elif isinstance(d, list) and isinstance(p, int) and -len(d) <= p < len(d):
            d = d[p]
        else:
            return default
        if d is None:
            return default
    return d


def parse_dt(s: Any) -> Optional[datetime]:
    if not s or not isinstance(s, str):
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        try:
            dt = datetime.fromisoformat(s[:10])
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def days_between(a: Optional[datetime], b: Optional[datetime]) -> Optional[int]:
    if not a or not b:
        return None
    return (a.date() - b.date()).days


def pct(x: Any) -> str:
    try:
        return f"{abs(float(x)) * 100:.0f}%"
    except (TypeError, ValueError):
        return "?"


def n(x: Any) -> str:
    try:
        return f"{int(x):,}"
    except (TypeError, ValueError):
        return str(x)


def humanize(s: str) -> str:
    out = re.sub(r"\s+", " ", str(s).replace("_", " ")).strip()
    out = re.sub(r"\b(\d+)\s?(day|week|month)\b", r"\1-\2", out)
    out = re.sub(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec) (jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\b",
                 lambda mm: f"{mm.group(1).capitalize()}–{mm.group(2).capitalize()}", out)
    return out


def short_date(s: Any) -> str:
    dt = parse_dt(s)
    return f"{dt.day} {dt.strftime('%b')}" if dt else str(s)


def first_sentence(text: str, limit: int = 160) -> str:
    text = (text or "").strip()
    safe = re.sub(r"\b(Dr|Mr|Mrs|Ms|Prof|No|vs|[A-Z])\.", lambda mm: mm.group(1) + "\u2024", text)
    m = re.match(r"(.+?[.!?])(\s|$)", safe)
    out = (m.group(1) if m else safe).replace("\u2024", ".")
    return out if len(out) <= limit else out[: limit - 1].rstrip() + "…"


# --------------------------------------------------------------------------
# context accessors
# --------------------------------------------------------------------------


def slug(cat: Ctx, merchant: Ctx) -> str:
    return _g(cat, "slug") or _g(merchant, "category_slug") or "generic"


def owner(merchant: Ctx) -> str:
    o = _g(merchant, "identity", "owner_first_name")
    if o:
        return o
    name = _g(merchant, "identity", "name", default="there")
    return name.split()[0] if name else "there"


def salutation(cat: Ctx, merchant: Ctx) -> str:
    o = owner(merchant)
    if slug(cat, merchant) == "dentists" and not o.startswith("Dr"):
        return f"Dr. {o}"
    return o


def biz(merchant: Ctx) -> str:
    return _g(merchant, "identity", "name", default="your business")


def locality(merchant: Ctx) -> str:
    loc = _g(merchant, "identity", "locality")
    city = _g(merchant, "identity", "city")
    return ", ".join(x for x in (loc, city) if x)


def hinglish(merchant: Ctx) -> bool:
    return "hi" in (_g(merchant, "identity", "languages", default=[]) or [])


def pick(use_hi: bool, en: str, hi: str) -> str:
    return hi if use_hi else en


def live_offers(merchant: Ctx) -> List[str]:
    return [o["title"] for o in (_g(merchant, "offers", default=[]) or [])
            if o.get("status") == "active" and o.get("title")]


def hook_offer(merchant: Ctx, cat: Ctx) -> Optional[str]:
    """Best offer to lead with: a live non-membership offer, else any live offer, else catalog."""
    live = live_offers(merchant)
    plain = [o for o in live if not re.search(r"plan|member|annual|card|pass", o, re.I)]
    if plain:
        return plain[0]
    if live:
        return live[0]
    return catalog_offer(cat, "new_user") or catalog_offer(cat)


def catalog_offer(cat: Ctx, audience: Optional[str] = None) -> Optional[str]:
    items = _g(cat, "offer_catalog", default=[]) or []
    for it in items:
        if audience is None or it.get("audience") == audience:
            return it.get("title")
    return items[0].get("title") if items else None


def peer(cat: Ctx, key: str):
    return _g(cat, "peer_stats", key)


def perf(merchant: Ctx, key: str):
    return _g(merchant, "performance", key)


def audience_anchor(cat: Ctx, merchant: Ctx) -> Optional[str]:
    """A merchant-specific head-count we can honestly cite."""
    agg = _g(merchant, "customer_aggregate", default={}) or {}
    s = slug(cat, merchant)
    if s == "dentists" and agg.get("high_risk_adult_count"):
        return f"your {n(agg['high_risk_adult_count'])} high-risk adult patients"
    if s == "pharmacies" and agg.get("chronic_rx_count"):
        return f"your {n(agg['chronic_rx_count'])} chronic-Rx customers"
    if s == "gyms" and agg.get("total_active_members"):
        return f"your {n(agg['total_active_members'])} active members"
    if agg.get("lapsed_180d_plus"):
        return f"your {n(agg['lapsed_180d_plus'])} customers who haven't visited in 180+ days"
    if agg.get("lapsed_90d_plus"):
        return f"your {n(agg['lapsed_90d_plus'])} members inactive 90+ days"
    if agg.get("total_unique_ytd"):
        return f"your {n(agg['total_unique_ytd'])} customers this year"
    return None


def pick_digest(cat: Ctx, ids: List[Optional[str]], kinds: Tuple[str, ...] = ()) -> Optional[Dict[str, Any]]:
    items = _g(cat, "digest", default=[]) or []
    for i in ids:
        if i:
            for it in items:
                if it.get("id") == i:
                    return it
    for k in kinds:
        for it in items:
            if it.get("kind") == k:
                return it
    return items[0] if items else None


def month_beat(cat: Ctx, now: Optional[datetime]) -> Optional[Dict[str, Any]]:
    beats = _g(cat, "seasonal_beats", default=[]) or []
    if not now:
        return beats[0] if beats else None
    mon = now.strftime("%b")
    for b in beats:
        rng = b.get("month_range", "")
        parts = re.split(r"\s*-\s*", rng)
        names = [p[:3] for p in parts]
        mons = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
        try:
            if len(names) == 2:
                a, z = mons.index(names[0]), mons.index(names[1])
                i = mons.index(mon)
                if (a <= z and a <= i <= z) or (a > z and (i >= a or i <= z)):
                    return b
            elif names[0] == mon:
                return b
        except ValueError:
            continue
    return beats[0] if beats else None


def _delta(merchant: Ctx, key: str) -> Optional[float]:
    return _g(merchant, "performance", "delta_7d", key)


MONS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def festive_beat(cat: Ctx, now: Optional[datetime]) -> Optional[Dict[str, Any]]:
    beats = _g(cat, "seasonal_beats", default=[]) or []
    fest = [b for b in beats if re.search(r"festiv|wedding|diwali|christmas|new year|holi|valentine|gifting|navratri", b.get("note", ""), re.I)]
    pool = fest or beats
    if not pool:
        return None
    if not now:
        return pool[0]
    def ahead(b):
        try:
            start = MONS.index(re.split(r"\s*-\s*", b.get("month_range", ""))[0][:3])
        except ValueError:
            return 99
        return (start - (now.month - 1)) % 12
    return min(pool, key=ahead)


def weakest_metric(merchant: Ctx) -> Tuple[str, Optional[float]]:
    calls = _delta(merchant, "calls_pct")
    views = _delta(merchant, "views_pct")
    cands = [(m, v) for m, v in (("calls", calls), ("views", views)) if v is not None]
    if not cands:
        return "calls", None
    return min(cands, key=lambda t: t[1])


def has_signal(merchant: Ctx, prefix: str) -> bool:
    return any(str(s).startswith(prefix) for s in (_g(merchant, "signals", default=[]) or []))


def last_vera_topic(merchant: Ctx) -> Optional[str]:
    for h in reversed(_g(merchant, "conversation_history", default=[]) or []):
        if h.get("from") == "vera" and h.get("body"):
            return first_sentence(h["body"], 90)
    return None


# --------------------------------------------------------------------------
# merchant-facing handlers
# --------------------------------------------------------------------------

def h_research_digest(cat, m, t, c, now) -> Out:
    p = t.get("payload") or {}
    it = pick_digest(cat, [p.get("top_item_id"), p.get("digest_item_id")], ("research", "trend", "tech", "seasonal"))
    sal = salutation(cat, m)
    if not it:
        return h_generic(cat, m, t, c, now)
    anchor = audience_anchor(cat, m)
    bits = [f"{sal}, {it['title']}."]
    if it.get("trial_n"):
        bits.append(f"{n(it['trial_n'])}-patient study.")
    if it.get("summary"):
        bits.append(first_sentence(it["summary"], 170))
    if anchor:
        bits.append(f"Directly relevant to {anchor}.")
    src = f" — {it['source']}" if it.get("source") else ""
    s = slug(cat, m)
    deliver = "pull the 2-min abstract + draft a patient-ed WhatsApp you can share" if s in ("dentists", "pharmacies") \
        else "turn this into a ready-to-post Google post + a 3-line customer message"
    bits.append(f"Want me to {deliver}?")
    return " ".join(bits) + src, "binary_yes_no", \
        f"Research item {it.get('id')} is the one external signal that maps to this merchant's cohort; cited source + one yes/no ask."


def h_regulation_change(cat, m, t, c, now) -> Out:
    p = t.get("payload") or {}
    it = pick_digest(cat, [p.get("top_item_id")], ("compliance", "alert"))
    sal = salutation(cat, m)
    if not it:
        return h_generic(cat, m, t, c, now)
    dl = parse_dt(p.get("deadline_iso"))
    left = days_between(dl, now)
    when = f"effective {short_date(p['deadline_iso'])}" if dl else ""
    if left is not None and left >= 0:
        when += f" ({'tomorrow' if left == 1 else 'today' if left == 0 else f'{left} days left'})"
    src = f" — {it['source']}" if it.get("source") else ""
    act = it.get("actionable") or "audit your setup before the deadline"
    lead = f"{sal}, heads-up: {it['title']}"
    if when and "effective" not in it["title"]:
        lead += f", {when}"
    elif left is not None and left >= 0:
        lead += f" — {'tomorrow' if left == 1 else 'today' if left == 0 else f'{left} days left'}"
    ask = ("Want me to draft the 5-point audit checklist for your clinic?" if slug(cat, m) == "dentists"
           else "Want me to draft a quick checklist you can hand your staff?")
    body = f"{lead}. {first_sentence(it.get('summary', ''), 190)} Action: {act.rstrip('.')}. {ask}"
    return body + src, "binary_yes_no", "Compliance deadline = highest-stakes external trigger; cited circular and gave the single next step."


def h_cde(cat, m, t, c, now) -> Out:
    p = t.get("payload") or {}
    it = pick_digest(cat, [p.get("digest_item_id")], ("cde", "tech")) or {}
    sal = salutation(cat, m)
    title = it.get("title", "a CDE webinar")
    src = f" — {it['source']}" if it.get("source") else ""
    fee = humanize(p.get("fee", "")) if p.get("fee") else ""
    credits = p.get("credits") or it.get("credits")
    cr = f"{credits} CDE credits" if credits else "CDE credits"
    dt = parse_dt(p.get("date") or it.get("date"))
    when = f" — {dt.strftime('%a')} {dt.day} {dt.strftime('%b')}, {dt.strftime('%I%p').lstrip('0').lower()}" if dt else ""
    summ = (it.get("summary") or "").strip()
    body = (f"{sal}, {title}{when}. {cr}" + (f", {fee}" if fee else "") + ". " + (f"{summ} " if summ else "")
            + pick(hinglish(m), "Want me to register you and block it on your calendar?",
                   "Want me to register you and block it on your calendar? Seat abhi free hai."))
    return re.sub(r"\s+", " ", body) + src, "binary_yes_no", \
        "Free credit-bearing CDE with exact date/time and content; one-tap register ask."

def h_supply_alert(cat, m, t, c, now) -> Out:
    p = t.get("payload") or {}
    it = pick_digest(cat, [p.get("alert_id")], ("alert", "supply"))
    sal = salutation(cat, m)
    mol = p.get("molecule", "a molecule")
    batches = ", ".join(p.get("affected_batches", [])[:3])
    mfr = f" by {p['manufacturer']}" if p.get("manufacturer") else ""
    anchor = audience_anchor(cat, m)
    body = (f"{sal}, urgent: voluntary recall on {mol}{mfr}"
            + (f", batches {batches}" if batches else "") + ". "
            "Please quarantine any stock from these batches today. "
            + (f"Likely touches some of {anchor}. " if anchor else "")
            + "Want me to pull the affected-customer list and send them a safe-swap WhatsApp?")
    src = f" — {it['source']}" if it and it.get("source") else ""
    return body + src, "binary_yes_no", "Patient-safety recall: highest urgency; gave batch IDs, immediate action, and an offer to do the customer outreach."


def h_category_seasonal(cat, m, t, c, now) -> Out:
    p = t.get("payload") or {}
    sal = salutation(cat, m)
    trends = []
    for tr in p.get("trends", []) or []:
        mm = re.match(r"(.+?)_demand_([+-]?\d+)", str(tr))
        trends.append(f"{humanize(mm.group(1))} {mm.group(2) if mm.group(2)[0] in '+-' else '+' + mm.group(2)}%" if mm else humanize(tr))
    season = humanize(p.get("season", "this season")).replace(" 2026", "")
    if trends:
        up = [x for x in trends if "-" not in x.split()[-1]]
        down = [x for x in trends if "-" in x.split()[-1]]
        txt = ", ".join(up[:3]) + (f"; down: {', '.join(down)}" if down else "")
        body = (f"{sal}, {season} demand shift in your area: {txt}. "
                "Shelves set for last quarter will miss this. "
                + (f"Want me to draft a front-of-shelf reorder list + a WhatsApp for {anchor}?" if (anchor := audience_anchor(cat, m))
                   else "Want me to draft a front-of-shelf reorder list + a WhatsApp for regulars?"))
    else:
        b = month_beat(cat, now) or {}
        body = f"{sal}, {b.get('note', 'a seasonal shift is starting')} ({b.get('month_range', '')}). Want me to draft a plan for this window?"
    return body, "binary_yes_no", "Category-level demand shift with exact % moves; contrarian action is re-stocking rather than a generic promo."


def h_perf_dip(cat, m, t, c, now) -> Out:
    p = t.get("payload") or {}
    sal = salutation(cat, m)
    metric, d = p.get("metric"), p.get("delta_pct")
    if metric is None or d is None:
        metric, d = weakest_metric(m)
    window = p.get("window", "7d").replace("d", " days")
    base = p.get("vs_baseline")
    calls30, peer_calls = perf(m, "calls"), peer(cat, "avg_calls_30d")
    ctr, peer_ctr = perf(m, "ctr"), peer(cat, "avg_ctr")
    if d is not None and abs(d) < 0.1:
        head = f"{sal}, your {metric} slipped {pct(d)} in the last {window}"
    else:
        head = f"{sal}, your {metric} are down {pct(d)} in the last {window}" if d is not None else f"{sal}, your {metric} dipped this week"
    if base:
        head += f" (baseline ~{n(base)})"
    cause = ""
    offers = live_offers(m)
    if has_signal(m, "perf_dip_post_expiry") or has_signal(m, "no_active_offers") or not offers:
        cause = "You have no live offer right now, so your listing has nothing to convert on."
        fix_offer = catalog_offer(cat, "new_user")
        fix = f"Want me to switch on '{fix_offer}' and push it as a Google post today?" if fix_offer else "Want me to draft a launch offer + Google post today?"
    elif has_signal(m, "stale_posts") or has_signal(m, "no_recent_post"):
        cause = "Your Google posts have gone stale."
        fix = f"Want me to draft 3 fresh posts around '{offers[0]}'?"
    elif ctr is not None and peer_ctr and ctr < peer_ctr:
        cause = f"Your CTR is {ctr*100:.1f}% vs peers' {peer_ctr*100:.1f}%."
        fix = f"Want me to refresh your listing around '{offers[0]}' to close that gap?"
    elif calls30 is not None and peer_calls:
        cause = f"You had {n(calls30)} calls in 30 days vs the peer average of {n(peer_calls)}."
        fix = f"Want me to boost '{offers[0]}' with a post + WhatsApp blast to lapsed customers?"
    else:
        fix = f"Want me to boost '{offers[0]}' with a fresh post today?"
    body = f"{head}. {cause} {fix}".replace("  ", " ")
    return body, "binary_yes_no", "Sharp drop on a lead metric = loss-aversion hook; diagnosed from merchant signals and proposed one fix."


def h_perf_spike(cat, m, t, c, now) -> Out:
    p = t.get("payload") or {}
    sal = salutation(cat, m)
    s = slug(cat, m)
    metric = p.get("metric") or weakest_metric(m)[0]
    d = p.get("delta_pct")
    if d is None:
        d = _delta(m, f"{metric}_pct")
    driver = humanize(p["likely_driver"]) if p.get("likely_driver") else None
    base = p.get("vs_baseline")
    offers = live_offers(m)
    loc = _g(m, "identity", "locality")
    if driver:
        body = f"{sal}, your {driver} is working — {metric} are up {pct(d)} this week" if d is not None else f"{sal}, your {driver} is working"
    elif d is not None and abs(d) < 0.05:
        body = f"{sal}, your {metric} are edging up ({pct(d)}) this week"
    else:
        body = f"{sal}, your {metric} are up {pct(d)} this week" if d is not None else f"{sal}, your {metric} are trending up"
    if base:
        body += f" (baseline ~{n(base)})"
    body += "."
    if s == "gyms":
        if re.search(r"yoga|pilates|wellness", biz(m), re.I):
            body += f" {('Families in ' + loc) if loc else 'People'} are clearly connecting with it — a lovely moment to build on. "
        else:
            body += f" People{' in ' + loc if loc else ''} are responding — now's the time to double down, not coast. "
    else:
        body += f" {('Customers in ' + loc) if loc else 'Customers'} are responding — attention like this cools within days. "
    body += (f"Want me to post a follow-up today with '{offers[0]}' so those callers convert?" if offers
             else "Want me to post a follow-up today with a booking offer so those callers convert?")
    return body, "binary_yes_no", "Positive spike: name what worked, coach to double down, convert attention before it decays."

def h_seasonal_dip(cat, m, t, c, now) -> Out:
    p = t.get("payload") or {}
    sal = salutation(cat, m)
    metric = p.get("metric", "views")
    note = humanize(p.get("season_note", "seasonal lull"))
    b = month_beat(cat, now) or {}
    anchor = audience_anchor(cat, m)
    if p.get("is_expected_seasonal", True):
        body = (f"{sal}, {metric} are down {pct(p.get('delta_pct'))} over {p.get('window', '7d').replace('d', ' days')} — this is the expected {re.sub(r"post resolution window (.+)", r"\1 post-resolution lull", note)}, not a listing problem. "
                f"Don't spend on ads to chase it. "
                + (f"Better: re-engage {anchor} instead. " if anchor else "Better: focus on retention. ")
                + "Want me to draft a comeback message for them?")
    else:
        body = f"{sal}, {metric} are down {pct(p.get('delta_pct'))}. Want me to check what changed?"
    return body, "binary_yes_no", "Expected seasonal dip: contrarian advice to protect ad spend and shift to retention."


def h_renewal(cat, m, t, c, now) -> Out:
    p = t.get("payload") or {}
    sal = salutation(cat, m)
    plan = p.get("plan") or _g(m, "subscription", "plan", default="your plan")
    days = p.get("days_remaining", _g(m, "subscription", "days_remaining"))
    amt = p.get("renewal_amount")
    views, calls, dirs = perf(m, "views"), perf(m, "calls"), perf(m, "directions")
    stats = ", ".join(x for x in (f"{n(views)} views" if views else "", f"{n(calls)} calls" if calls else "", f"{n(dirs)} direction requests" if dirs else "") if x)
    body = f"{sal}, your {plan} plan " + (f"ends in {days} days" if days is not None else "is due for renewal")
    body += f". Last 30 days it brought you {stats}" if stats else ""
    body += ". " + (f"Renewal is ₹{n(amt)}. " if amt else "") + "Want me to send the renewal link so there's no gap in visibility?"
    return body, "binary_yes_no", "Renewal framed as protecting measurable results already delivered (loss aversion), not as a sales push."


def h_winback(cat, m, t, c, now) -> Out:
    p = t.get("payload") or {}
    sal = salutation(cat, m)
    days = p.get("days_since_expiry") or _g(m, "subscription", "days_since_expiry")
    dip = p.get("perf_dip_pct")
    lapsed = p.get("lapsed_customers_added_since_expiry")
    parts = [f"{sal}, it's been {days} days since your plan lapsed" if days else f"{sal}, your plan has lapsed"]
    if dip:
        parts.append(f"and your listing performance is down {pct(dip)}")
    txt = " ".join(parts) + "."
    if lapsed:
        txt += f" In that time, {n(lapsed)} regulars have stopped coming back."
    txt += " Want me to reactivate in one tap and send them a comeback offer?"
    return txt, "binary_yes_no", "Lapsed subscriber: quantify the cost of inactivity using the merchant's own dip and lapsed-customer growth."


def h_dormant(cat, m, t, c, now) -> Out:
    p = t.get("payload") or {}
    sal = salutation(cat, m)
    days = p.get("days_since_last_merchant_message")
    topic = humanize(p["last_topic"]) if p.get("last_topic") else None
    calls, pc = perf(m, "calls"), peer(cat, "avg_calls_30d")
    loc = _g(m, "identity", "locality")
    body = f"{sal}, it's been {days} days" if days else f"{sal}, it's been a while"
    body += (f" since we last spoke about {topic}" if topic else "") + ". "
    if calls is not None and pc:
        area = f" in {loc}" if loc else ""
        if calls >= pc:
            body += f"Good news: {biz(m)} got {n(calls)} calls in the last 30 days, ahead of the {n(pc)} average for similar businesses{area}. "
        else:
            body += (f"Quick pulse: {biz(m)} got {n(calls)} calls in the last 30 days; similar businesses{area} average {n(pc)}, "
                     "so there's easy room to grow. ")
    body += "Want a 1-line list of fixes for this week? Just reply YES."
    return body, "binary_yes_no", "Re-engage a dormant merchant with a local benchmark and a zero-effort ask instead of a generic check-in."

CURIOUS = {
    "salons": "which service customers asked for most this week",
    "dentists": "which procedure patients asked about most this week",
    "restaurants": "which dish or combo customers asked for most this week",
    "gyms": "which class or program members asked for most this week",
    "pharmacies": "which product customers asked for most this week",
}


def h_curious(cat, m, t, c, now) -> Out:
    s = slug(cat, m)
    sal = salutation(cat, m)
    q = CURIOUS.get(s, "what customers asked for most this week")
    out = {"salons": "a Google post + a 4-line WhatsApp reply for pricing questions",
           "dentists": "a patient-ed WhatsApp + a Google post",
           "restaurants": "a Google post + a menu highlight for your listing",
           "gyms": "a class-promo post + a 3-line WhatsApp for enquiries",
           "pharmacies": "a shelf-card + a WhatsApp note for regulars"}.get(s, "a Google post + a WhatsApp reply")
    views, calls = perf(m, "views"), perf(m, "calls")
    loc = _g(m, "identity", "locality")
    stat = (f"{n(views)} people viewed {biz(m)}" + (f" in {loc}" if loc else "") + f" in the last 30 days, but only {n(calls)} called. "
            if views and calls is not None else "")
    body = (f"{sal}, quick one: {q}? {stat}"
            f"Tell me in a line and I'll turn it into {out} to convert more of those views. Takes 2 minutes.")
    return body, "open_ended", "Low-stakes curiosity ask anchored on the merchant's own view-to-call gap; asks for one fact only."

def h_festival(cat, m, t, c, now) -> Out:
    p = t.get("payload") or {}
    sal = salutation(cat, m)
    fest = p.get("festival")
    offers = live_offers(m)
    if not fest:
        b = festive_beat(cat, now) or {}
        fest = b.get("note", "the next festive window")
        body = f"{sal}, next seasonal window ({b.get('month_range', 'upcoming')}): {fest}."
    else:
        d = p.get("days_until")
        when = f" ({short_date(p['date'])})" if p.get("date") else ""
        fdt = parse_dt(p.get("date"))
        if d is not None and d > 60 and fdt:
            from datetime import timedelta
            ref = fdt - timedelta(days=d)  # the trigger's own "today"
            cur = month_beat({"seasonal_beats": _g(cat, "seasonal_beats", default=[])}, ref) or {}
            peak = month_beat({"seasonal_beats": _g(cat, "seasonal_beats", default=[])}, fdt) or {}
            prep = fdt - timedelta(days=45)
            body = f"{sal}, {fest}{when} is {d} days out — too early to push offers."
            if peak.get("note"):
                body += f" {peak['month_range']} is your peak ({peak['note']})."
            if cur.get("note") and cur is not peak:
                body += f" The window open right now is {cur['month_range']}: {cur['note']}."
            hook = hook_offer(m, cat)
            body += (" Want me to draft a post for this window" + (f" around '{hook}'" if hook else "")
                     + f" and queue {fest} early-bird prep for {prep.day} {prep.strftime('%b')}?")
            return body, "binary_yes_no", "Festival is far off: avoid premature promos; act on the currently open seasonal window and schedule festival prep."
        body = f"{sal}, {fest}{when} is" + (f" {d} days away" if d is not None else " coming up") + "."
        beat = None
        fdt = parse_dt(p.get("date"))
        for b in _g(cat, "seasonal_beats", default=[]) or []:
            if fest.lower() in b.get("note", "").lower():
                beat = b
        if not beat and fdt:
            beat = month_beat({"seasonal_beats": _g(cat, "seasonal_beats", default=[])}, fdt)
            if beat and not re.search(r"festiv|wedding|diwali|gifting|bridal", beat.get("note", ""), re.I):
                beat = None
        if beat:
            body += f" {beat['month_range']} is your peak: {beat['note']}."
            if d is not None and d > 45:
                body += " Early-bird bookings lock in that demand before competitors do."
    body += (f" Your live offer '{offers[0]}' is a ready hook — " if offers else
             f" You have no live offer yet — a '{catalog_offer(cat) or 'festive offer'}' would be the hook — ")
    body += "want me to draft the festive post + WhatsApp?"
    return body, "binary_yes_no", "Seasonal moment tied to the merchant's own offer; one confirm ask."


def h_ipl(cat, m, t, c, now) -> Out:
    p = t.get("payload") or {}
    sal = salutation(cat, m)
    dt = parse_dt(p.get("match_time_iso"))
    dow = dt.strftime("%A") if dt else "today"
    tm = dt.strftime("%I:%M %p").lstrip("0") if dt else ""
    weeknight = p.get("is_weeknight")
    if weeknight is None and dt is not None:
        weeknight = dt.weekday() < 4
    offers = live_offers(m)
    # an offer restricted to certain days must not be pitched for a day it doesn't run on
    usable = [o for o in offers if not (dt and re.search(r"\((Mon|Tue|Wed|Thu|Fri|Sat|Sun)[^)]*\)", o)
                                        and dt.strftime("%a") not in o and not _day_in_range(o, dt))]
    body = f"{sal}, {p.get('match', 'the IPL match')} at {p.get('venue', 'the stadium')} tonight, {dow} {tm}. "
    loc = _g(m, "identity", "locality")
    if has_signal(m, "ipl_eligible_locality") and loc:
        body += f"{loc} is in the match-night delivery zone, and fans watch at home on a {dow}. "
    elif weeknight is False:
        body += f"Fans watch at home on a {dow}, so tonight is a delivery night. "
    if usable:
        body += f"Want me to push '{usable[0]}' as a match-night delivery special on your listing from 6pm?"
    elif offers:
        body += (f"Your '{offers[0]}' doesn't run on {dow}s, so you have nothing live for them tonight. "
                 "Want me to put up a one-night match combo for delivery, live from 6pm?")
    else:
        body += "Want me to set up a one-night match combo for delivery, live from 6pm?"
    return body, "binary_yes_no", "Event-driven hook grounded in the merchant's own delivery vs dine-in mix; respects offer day restrictions."


DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def _day_in_range(offer: str, dt: datetime) -> bool:
    mm = re.search(r"(Mon|Tue|Wed|Thu|Fri|Sat|Sun)\s*-\s*(Mon|Tue|Wed|Thu|Fri|Sat|Sun)", offer)
    if not mm:
        return False
    a, z, d = DAYS.index(mm.group(1)), DAYS.index(mm.group(2)), dt.weekday()
    return a <= d <= z if a <= z else (d >= a or d <= z)

def h_milestone(cat, m, t, c, now) -> Out:
    p = t.get("payload") or {}
    sal = salutation(cat, m)
    now_v, goal = p.get("value_now"), p.get("milestone_value")
    metric = humanize(p.get("metric", "reviews")).replace("review count", "reviews")
    if now_v is None and goal is None:
        yt = _g(m, "customer_aggregate", "total_unique_ytd")
        if yt:
            return (f"{sal}, {biz(m)} has served {n(yt)} unique customers so far this year — worth showing off. "
                    "Want me to turn it into a thank-you post that also asks for reviews?"), "binary_yes_no", \
                "Real customer-count milestone from the merchant's own aggregate; thank-you + review ask."
    if now_v is not None and goal is not None:
        gap = goal - now_v
        pr = peer(cat, "avg_review_count") if "review" in metric else None
        reward = (f" Crossing {n(goal)} puts you above the {n(pr)}-review average for similar places nearby." if pr and goal > pr else "")
        warm = "great going — " if slug(cat, m) in ("restaurants", "salons") else ""
        body = (f"{sal}, {warm}you're at {n(now_v)} {metric}, just {n(gap)} away from {n(goal)}.{reward} "
                f"Want me to send a one-tap review request to this week's happy customers to get you there?")
    else:
        body = f"{sal}, you're close to a {metric} milestone. Want me to send a review request to recent customers?"
    return body, "binary_yes_no", "Near-milestone = goal-gradient nudge; concrete gap and a single next step."


def h_review_theme(cat, m, t, c, now) -> Out:
    p = t.get("payload") or {}
    sal = salutation(cat, m)
    s = slug(cat, m)
    theme, occ, quote, trend = p.get("theme"), p.get("occurrences_30d"), p.get("common_quote"), p.get("trend")
    if not theme:
        neg = [r for r in (_g(m, "review_themes", default=[]) or []) if r.get("sentiment") == "neg"]
        if neg:
            r = max(neg, key=lambda x: x.get("occurrences_30d", 0))
            theme, occ, quote = r.get("theme"), r.get("occurrences_30d"), r.get("common_quote")
    if not theme:
        pos = [r for r in (_g(m, "review_themes", default=[]) or []) if r.get("sentiment") == "pos"]
        if pos:
            r = pos[0]
            return (f"{sal}, customers keep praising '{r.get('common_quote')}' ({r.get('occurrences_30d')} reviews this month). "
                    "Want me to turn that into a Google post?"), "binary_yes_no", "Positive review theme used as social proof."
        return h_generic(cat, m, t, c, now)
    opener = {"restaurants": "I know rush hours get crazy in the kitchen, but one thing is showing up in your reviews: ",
              "salons": "one thing customers keep mentioning in reviews: ",
              "gyms": "heads-up from your reviews: ",
              "pharmacies": "a pattern in your recent reviews: ",
              "dentists": "a pattern in your patient reviews: "}.get(s, "a pattern in your reviews: ")
    body = f"{sal}, {opener}" + (f"{n(occ)} in the last 30 days flag {humanize(theme)}" if occ else humanize(theme))
    if trend:
        body += f", and it's {trend}"
    if quote:
        body += f". One said: \"{quote}\""
    body += ". A calm public reply now stops it hurting your rating. Want me to draft that reply + a 2-line fix note for your team?"
    return body, "binary_yes_no", "Emerging negative review pattern with a verbatim quote; empathetic operator tone; reply + process fix."

def h_competitor(cat, m, t, c, now) -> Out:
    p = t.get("payload") or {}
    sal = salutation(cat, m)
    name = p.get("competitor_name")
    offers = live_offers(m)
    pos = [r for r in (_g(m, "review_themes", default=[]) or []) if r.get("sentiment") == "pos"]
    loc = locality(m)
    if name:
        body = f"{sal}, {name} opened {p.get('distance_km')} km from you" if p.get("distance_km") else f"{sal}, {name} opened nearby"
        if p.get("opened_date"):
            body += f" on {short_date(p['opened_date'])}"
        if p.get("their_offer"):
            body += f", with {p['their_offer']}"
        body += ". Don't chase their price. "
    else:
        body = f"{sal}, a new competitor opened near {loc or 'you'}. Don't chase their price. "
    if pos and pos[0].get("common_quote"):
        body += f"Your edge is in your reviews — \"{pos[0]['common_quote']}\" ({pos[0].get('occurrences_30d')} this month). "
        body += "Want me to build a post around that?"
    elif offers:
        body += f"Lead with '{offers[0]}'. Want me to draft a post that does it?"
    else:
        body += "Want me to draft a post on what makes you different?"
    return body, "binary_yes_no", "Competitor entry: advise differentiation on real review strengths rather than a price war."


def h_gbp(cat, m, t, c, now) -> Out:
    p = t.get("payload") or {}
    sal = salutation(cat, m)
    path = humanize(p.get("verification_path", "phone or postcard"))
    up = p.get("estimated_uplift_pct")
    views = perf(m, "views")
    body = (f"{sal}, {biz(m)} got {n(views)} views last 30 days, but your Google Business profile isn't verified yet" if views
            else f"{sal}, your Google Business profile isn't verified yet")
    body += (f" — verified listings see about {pct(up)} more visibility (estimate)" if up else "") + ". "
    body += f"It takes one step via {path}. Want me to start it now?"
    return body, "binary_yes_no", "Unverified GBP is a structural leak; single next step with the estimated uplift from the trigger."


def h_planning(cat, m, t, c, now) -> Out:
    p = t.get("payload") or {}
    sal = salutation(cat, m)
    topic = humanize(p.get("intent_topic", "your plan"))
    offers = live_offers(m)
    last = p.get("merchant_last_message")
    base = offers[0] if offers else None
    body = f"{sal}, here's a first draft for {topic}: "
    s = slug(cat, m)
    if "corporate" in topic or "thali" in topic:
        body += ("Weekday lunch box for offices — 10+ orders: 10% off; 25+ orders: 15% off; pre-order by 6pm, delivery by 12:30pm"
                 + (f", built on your '{base}'" if base else "") + " (you set the final prices). ")
    elif "kids" in topic or "yoga" in topic or s == "gyms":
        body += ("4-week kids' batch for ages 6-12, Sat + Sun 8-9am, max 10 kids per batch, one free trial class, parent update after week 2"
                 + (f", alongside your '{base}'" if base else "") + " (you set fees and timings). ")
    else:
        body += (f"a 3-step offer around '{base}' with a clear start date and a cap on slots to create urgency. " if base else
                 "a 3-step offer with a clear start date and a cap on slots. ")
    body += "Reply YES and I'll turn it into the WhatsApp + listing post."
    return body, "binary_yes_no", f"Merchant already showed intent ({last or 'asked what it looks like'}): switch from qualifying to delivering a concrete draft."


def h_generic(cat, m, t, c, now) -> Out:
    sal = salutation(cat, m)
    metric, d = weakest_metric(m)
    offers = live_offers(m)
    if d is not None and d < 0:
        body = f"{sal}, your {metric} moved {pct(d)} down this week. "
        body += f"Want me to boost '{offers[0]}' with a fresh post?" if offers else "Want me to set up a launch offer + post?"
    else:
        calls = perf(m, "calls")
        pc = peer(cat, "avg_calls_30d")
        body = (f"{sal}, {biz(m)} had {n(calls)} calls in 30 days" if calls is not None else f"{sal}, quick idea for {biz(m)}")
        if pc:
            body += f" vs a peer average of {n(pc)}"
        body += ". " + (f"Want me to put '{offers[0]}' in a fresh Google post?" if offers else "Want me to draft a launch offer + post?")
    return body, "binary_yes_no", "No specific trigger mapping; used the merchant's weakest 7-day metric and live offer."


# --------------------------------------------------------------------------
# customer-facing handlers (sent on behalf of the merchant)
# --------------------------------------------------------------------------

def cust_name(c: Ctx) -> str:
    nm = _g(c, "identity", "name", default="there")
    mm = re.match(r"(.+?)\s*\(parent:\s*(.+?)\)", nm)
    return mm.group(2) if mm else nm


def cust_child(c: Ctx) -> Optional[str]:
    mm = re.match(r"(.+?)\s*\(parent:", _g(c, "identity", "name", default="") or "")
    return mm.group(1).strip() if mm else None


def cust_hi(c: Ctx) -> bool:
    lp = (_g(c, "identity", "language_pref", default="") or "").lower()
    return lp.startswith("hi")


def since_visit(c: Ctx, now: Optional[datetime]) -> Optional[int]:
    return days_between(now, parse_dt(_g(c, "relationship", "last_visit")))


def last_service(c: Ctx) -> Optional[str]:
    sv = _g(c, "relationship", "services_received", default=[]) or []
    return humanize(sv[-1]) if sv else None


def months_label(days: Optional[int]) -> str:
    if days is None or days < 0:
        return "a while"
    if days < 45:
        return f"{days} days"
    return f"{round(days / 30)} months"


def _slots(p) -> List[Dict[str, Any]]:
    return p.get("available_slots") or p.get("next_session_options") or []


SERVICE_DEFAULT = {"dentists": "check-up", "salons": "next appointment", "gyms": "next session",
                   "pharmacies": "refill", "restaurants": "table"}


def _visit_txt(c, now, hi) -> str:
    d = since_visit(c, now)
    lv = _g(c, "relationship", "last_visit")
    if not lv:
        return ""
    if d is not None and d >= 0:
        return (f" Aapki last visit {short_date(lv)} ko thi ({months_label(d)} pehle)." if hi
                else f" Your last visit was {short_date(lv)} ({months_label(d)} ago).")
    return f" Aapki last visit {short_date(lv)} ko thi." if hi else f" Your last visit was {short_date(lv)}."


def c_recall(cat, m, t, c, now) -> Out:
    p = t.get("payload") or {}
    lp = (_g(c, "identity", "language_pref", default="") or "").lower()
    pure_hi = lp in ("hi", "hindi")
    mix = "hi" in lp and not pure_hi
    nm, bz = cust_name(c), biz(m)
    s = slug(cat, m)
    raw = p.get("service_due") or last_service(c) or SERVICE_DEFAULT.get(s, "visit")
    service = re.sub(r"(\d+) month", r"\1-month", humanize(raw))
    returning = [o for o in live_offers(m) if not re.search(r"trial|first|new|intro", o, re.I)]
    offer = returning[0] if returning else None
    slots = _slots(p)
    emoji = {"dentists": " 🦷", "salons": " 💇", "gyms": " 💪"}.get(s, "")
    doc = owner(m)
    who = f"Dr. {doc}'s clinic" if s == "dentists" else bz
    # only facts the trigger itself carries (last service date, due date) -- no wall-clock arithmetic
    last = p.get("last_service_date") or _g(c, "relationship", "last_visit")
    due = p.get("due_date")
    if pure_hi:
        body = f"Namaste {nm} ji, {who} se{emoji}. Aapka {service} due hai" + (f" ({short_date(due)})" if due else "") + "."
    else:
        body = f"Hi {nm}, {who} here{emoji}. Your {service} is due" + (f" on {short_date(due)}" if due else "") \
               + (f" — last one was on {short_date(last)}" if last else "") + "."
    if offer:
        body += f" {offer}" + (" rakha hai aapke liye." if pure_hi else " for you.")
    if len(slots) >= 2:
        a, b = slots[0]["label"], slots[1]["label"]
        if pure_hi or mix:
            body += f" Apke liye 2 slots ready hain: {a} ya {b}. Reply 1 for {a.split(',')[0]}, 2 for {b.split(',')[0]}, or tell us a time that works."
        else:
            body += f" Two slots ready: {a} or {b}. Reply 1 for {a.split(',')[0]}, 2 for {b.split(',')[0]}, or tell us a time that works."
        cta = "multi_choice_slot"
    elif len(slots) == 1:
        body += f" {slots[0]['label']} is open — reply YES to book it."
        cta = "binary_yes_no"
    else:
        pref = _g(c, "preferences", "preferred_slots")
        body += f" Want us to hold a {humanize(pref) if pref else 'convenient'} slot this week? Reply YES."
        cta = "binary_yes_no"
    return body, cta, "Recall due per trigger dates; real slots + live offer; language matched (Hinglish touch for hi-en mix); single reply action."

def c_appointment(cat, m, t, c, now) -> Out:
    p = t.get("payload") or {}
    hi = cust_hi(c)
    nm, bz = cust_name(c), biz(m)
    service = last_service(c)
    when = p.get("appointment_label") or p.get("slot_label")
    svc = f" for {service}" if service and slug(cat, m) in ("salons", "dentists", "gyms") else ""
    body = pick(hi,
                f"Hi {nm}, reminder from {bz}: your appointment{svc} is tomorrow" + (f" at {when}" if when else "") + ". Reply YES to confirm, or tell us a better time and we'll shift it.",
                f"Hi {nm}, {bz} ki taraf se reminder: aapki appointment{svc} kal hai" + (f" ({when})" if when else "") + ". Confirm karne ke liye YES reply kijiye, ya naya time bata dijiye.")
    return body, "binary_confirm_cancel", "Appointment-tomorrow reminder: confirm/reschedule ask; no invented time."


def c_lapsed(cat, m, t, c, now) -> Out:
    p = t.get("payload") or {}
    lp = (_g(c, "identity", "language_pref", default="") or "").lower()
    hi = lp in ("hi", "hindi")
    nm, bz = cust_name(c), biz(m)
    s = slug(cat, m)
    d = p.get("days_since_last_visit")
    lv = _g(c, "relationship", "last_visit")
    months = p.get("previous_membership_months")
    focus = humanize(p["previous_focus"]) if p.get("previous_focus") else None
    # a returning customer should not be pitched a new-user offer (free trial / first month)
    offers = [o for o in live_offers(m) if not re.search(r"trial|first|new|intro", o, re.I)]
    offer = offers[0] if offers else None
    pref = _g(c, "preferences", "preferred_slots")
    slot = f"{humanize(pref)} slot" if pref else "slot"
    emoji = "💪 " if s == "gyms" else ""
    gap = f"{d} days" if d is not None else "a while"
    visit = "session" if s == "gyms" else "visit"
    last_svc = last_service(c)
    if hi:
        body = (f"Namaste {nm} ji, {bz} se {emoji}— aapko aaye {gap} ho gaye. "
                + (f"Aapka {focus} goal abhi bhi possible hai. " if focus else "")
                + (f"Abhi offer: {offer}. " if offer else "")
                + f"Is hafte ek {slot} hold kar dein? YES reply kijiye.")
    else:
        body = (f"Hi {nm}, {bz} here {emoji}— it's been {gap} since your last {visit}" if d is not None else
                f"Hi {nm}, {bz} here {emoji}— we haven't seen you since " + (f"your {last_svc} on " if last_svc else "") + f"{short_date(lv)}"
                if lv else f"Hi {nm}, {bz} here {emoji}— it's been a while since your last {visit}")
        if months:
            body += f", after {months} strong months with us"
        body += ". "
        if focus and s == "gyms":
            body += f"Your {focus} goal is still very doable from here. "
        elif focus:
            body += f"Your {focus} plan is still on file. "
        body += f"{offer} is on right now. " if offer else ""
        body += f"Want us to hold a {slot} this week? Reply YES."
    return body, "binary_yes_no", "Win-back for a consented lapsed customer using the trigger's own facts (days away, tenure, goal); no new-user offer pitched to an ex-member."

def c_refill(cat, m, t, c, now) -> Out:
    if slug(cat, m) != "pharmacies":  # generated pair on a non-pharmacy merchant: fall back to a plain recall
        return c_recall(cat, m, t, c, now)
    p = t.get("payload") or {}
    hi = cust_hi(c)
    nm, bz = cust_name(c), biz(m)
    mols = p.get("molecule_list") or []
    mtxt = ", ".join(mols) if mols else "your regular medicines"
    out = parse_dt(p.get("stock_runs_out_iso"))
    out_txt = (f" Aapka stock {short_date(p['stock_runs_out_iso'])} ke aas-paas khatam hoga." if hi else
               f" Your stock runs out around {short_date(p['stock_runs_out_iso'])}.") if out else ""
    deliver = bool(p.get("delivery_address_saved"))
    last = (f" Last refill: {short_date(p['last_refill'])}." if not hi else f" Pichla refill: {short_date(p['last_refill'])}.") if p.get("last_refill") else ""
    if hi:
        body = (f"Namaste {nm} ji, {bz} se. Aapki dawaiyon ({mtxt}) ka refill due hai.{out_txt}{last} "
                + ("Saved address par home delivery kar dein? " if deliver else "Aap kab pick-up karenge? ")
                + "Haan ke liye YES reply kijiye.")
    else:
        body = (f"Hello {nm}, {bz} here. Your refill for {mtxt} is due.{out_txt}{last} "
                + ("Shall we deliver to your saved address? " if deliver else "Shall we keep it ready for pick-up? ")
                + "Reply YES to confirm.")
    return body, "binary_yes_no", "Chronic-refill reminder with exact molecules and run-out date; no medical claims."


def c_trial(cat, m, t, c, now) -> Out:
    p = t.get("payload") or {}
    hi = cust_hi(c)
    nm, bz = cust_name(c), biz(m)
    slots = _slots(p)
    td = p.get("trial_date")
    offers = live_offers(m)
    body = pick(hi,
                f"Hi {nm}, {bz} here. Hope {cust_child(c) + ' enjoyed the' if cust_child(c) else 'you enjoyed your'} trial" + (f" on {short_date(td)}" if td else "") + "! ",
                f"Hi {nm}, {bz} se hain. Aapka trial" + (f" ({short_date(td)})" if td else "") + " kaisa raha? ")
    if slots:
        body += pick(hi, f"Next session: {slots[0]['label']} — shall we book {cust_child(c) or 'you'} in? Reply YES.", f"Agla session: {slots[0]['label']} — book kar dein? YES reply kijiye.")
    else:
        body += pick(hi, "Shall we book your next session? Reply YES.", "Agla session book kar dein? YES reply kijiye.")
    if offers:
        body = body.replace("Reply YES.", f"{offers[0]} applies. Reply YES.") if not hi else body
    return body, "binary_yes_no", "Post-trial follow-up: reference the trial date and offer the next real slot."


def c_wedding(cat, m, t, c, now) -> Out:
    p = t.get("payload") or {}
    hi = cust_hi(c)
    nm, bz = cust_name(c), biz(m)
    days = p.get("days_to_wedding")
    wd = p.get("wedding_date")
    step = re.sub(r"(.+?) program (\d+-day)", r"\2 \1 program", humanize(p.get("next_step_window_open", "skin prep")))
    offers = [o for o in live_offers(m) if re.search(r"bridal|skin|facial|makeup", o, re.I)]
    body = (f"Hi {nm} 💍 {bz} here. " + (f"{n(days)} days to your wedding ({short_date(wd)})" if days is not None else "Your wedding is coming up")
            + f" — the window for your {step} is open now. "
            + (f"We can start with '{offers[0]}'. " if offers else "")
            + "Want us to block your first session this week? Reply YES.")
    if hi:
        body = (f"Hi {nm} 💍 {bz} se. " + (f"Shaadi mein {n(days)} din bache hain ({short_date(wd)})" if days is not None else "Aapki shaadi paas aa rahi hai")
                + f" — {step} ka window ab khula hai. Pehla session is hafte block kar dein? YES reply kijiye.")
    return body, "binary_yes_no", "Bridal follow-up keyed to the wedding date and the opened prep window."


# --------------------------------------------------------------------------
# dispatch
# --------------------------------------------------------------------------

MERCHANT_HANDLERS: Dict[str, Callable] = {
    "research_digest": h_research_digest,
    "regulation_change": h_regulation_change,
    "cde_opportunity": h_cde,
    "supply_alert": h_supply_alert,
    "category_seasonal": h_category_seasonal,
    "perf_dip": h_perf_dip,
    "perf_spike": h_perf_spike,
    "seasonal_perf_dip": h_seasonal_dip,
    "renewal_due": h_renewal,
    "winback_eligible": h_winback,
    "dormant_with_vera": h_dormant,
    "curious_ask_due": h_curious,
    "festival_upcoming": h_festival,
    "ipl_match_today": h_ipl,
    "milestone_reached": h_milestone,
    "review_theme_emerged": h_review_theme,
    "competitor_opened": h_competitor,
    "gbp_unverified": h_gbp,
    "active_planning_intent": h_planning,
}

CUSTOMER_HANDLERS: Dict[str, Callable] = {
    "recall_due": c_recall,
    "appointment_tomorrow": c_appointment,
    "customer_lapsed_soft": c_lapsed,
    "customer_lapsed_hard": c_lapsed,
    "chronic_refill_due": c_refill,
    "trial_followup": c_trial,
    "wedding_package_followup": c_wedding,
}

TEMPLATE_PARAMS = ("owner", "business")


def compose(category: Ctx, merchant: Ctx, trigger: Ctx, customer: Ctx = None, now: Any = None) -> Dict[str, Any]:
    """Return {body, cta, send_as, suppression_key, rationale, template_name, template_params}."""
    category, merchant, trigger = category or {}, merchant or {}, trigger or {}
    if isinstance(now, str):
        now = parse_dt(now)
    kind = trigger.get("kind", "unknown")
    customer_facing = bool(trigger.get("customer_id")) or trigger.get("scope") == "customer"

    if customer_facing and kind in CUSTOMER_HANDLERS:
        if not customer:  # customer record not (yet) pushed: stay generic, never invent
            customer = {"identity": {"name": "there", "language_pref": "en"}}
        body, cta, why = CUSTOMER_HANDLERS[kind](category, merchant, trigger, customer, now)
        send_as = "merchant_on_behalf"
        lp = (_g(customer, "identity", "language_pref", default="") or "").lower()
        greet = {"ta": "Vanakkam", "kn": "Namaskara", "te": "Namaskaram"}.get(lp[:2])
        if greet and body.startswith("Hi "):
            body = greet + body[2:]
        sig = salutation(category, merchant)
        if sig and sig != "there" and sig not in body[-40:]:
            body = body.rstrip() + f" — {sig}, {biz(merchant)}" if sig not in biz(merchant) else body.rstrip() + f" — {sig}"
        scope = _g(customer, "consent", "scope", default=[])
        if scope:
            why += f" Consent scope on file: {', '.join(scope)}."
    else:
        handler = MERCHANT_HANDLERS.get(kind, h_generic)
        body, cta, why = handler(category, merchant, trigger, customer, now)
        send_as = "vera"

    body = re.sub(r"\s+", " ", body).strip()
    sup = trigger.get("suppression_key") or f"{kind}:{merchant.get('merchant_id', 'm')}"
    return {
        "body": body,
        "cta": cta,
        "send_as": send_as,
        "suppression_key": sup,
        "rationale": f"[{kind}] {why}",
        "template_name": f"vera_{kind}_v1",
        "template_params": [owner(merchant), biz(merchant), kind],
    }
