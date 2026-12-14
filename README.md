# Vera message engine

A deterministic `compose(category, merchant, trigger, customer?)` behind the five judge endpoints
(`/v1/context`, `/v1/tick`, `/v1/reply`, `/v1/healthz`, `/v1/metadata`). No LLM runs at request time.

## Approach
1. **Decide the one signal.** The trigger `kind` routes to a handler that picks the single strongest fact
   from trigger payload + merchant state + category data (e.g. a perf dip is diagnosed from the merchant's own
   signals: no live offer, stale posts, CTR below peer, calls below peer average).
2. **Ground every number.** Counts, prices, dates, batch IDs, sources and quotes are read from the pushed
   context, never invented. If a field is missing (the generated triggers have placeholder payloads) the handler
   falls back to merchant data, then to a smaller, honest message.
3. **Category voice.** "Dr." salutation and clinical register for dentists; warm and practical for salons;
   operator-to-operator for restaurants; coaching for gyms; precise and safe for pharmacies. Taboo words
   from the category voice never appear; no URLs.
4. **One CTA.** Every message ends in one low-effort action (yes/no, confirm, or 1/2 slot pick).
   Customer-facing sends go out as `merchant_on_behalf` and match the customer's language preference
   (Hinglish when `hi`).
5. **Contrarian where the data says so.** Expected seasonal dips -> "don't buy ads, re-engage lapsed customers".
   Weekend IPL nights -> push delivery. Competitor opened -> differentiate on reviews, not price.

## Conversation handling (`replies.py`)
Auto-reply (canned text) -> wait 4h, wait 24h, then end. Opt-out / hostile -> end. Commitment ("ok let's do it")
-> deliver the draft immediately (no more qualifying questions). Slot pick -> confirm booking. Off-topic (GST,
loans...) -> polite decline + one on-mission step. "Busy / later" -> wait 30 min.

## Operational notes
- Context store is idempotent by `(scope, id, version)`: same/older version -> 409 `stale_version`.
- `/tick` dedupes on `suppression_key`, orders by urgency, caps at 20 actions; a failure in one trigger never fails the tick.
- If the starter dataset is on disk (`expanded/`) it is used as a read-only fallback for records not yet pushed.
- Trade-off: templates are less fluent than a free-form LLM but are fast (<50 ms), reproducible and cannot hallucinate.

## Run
```
cd bot && pip install -r requirements.txt && uvicorn main:app --port 8080
```
