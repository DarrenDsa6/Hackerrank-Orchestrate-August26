# Message Notification Router — Execution Flow

This document shows the complete runtime flow of the system as flow diagrams: startup,
per-message processing, LLM routing, throttling, and the failure/fallback paths.

---

## 1. Startup Flow

```
$ python code/main.py
        │
        ▼
 setup_logging()                              # console + rotating file handler
        │
        ▼
 ┌─ Config() ─────────────────────────────────────────────┐
 │  reads environment variables + .env (repo root)        │
 │  comma-split key pools via NoDecode (GROQ/OR/GEMINI)   │
 │  merge legacy singular keys into pools                 │
 │  fail-fast validators:                                 │
 │    • gemini_model_chain non-empty                      │
 │    • at least one key pool configured                  │
 │    • dataset/ exists, messages.csv exists              │
 └────────────────────────────────────────────────────────┘
        │  ValidationError? ──────────────✗──> log error → SystemExit(1)
        ▼
 DataService(config).load_datasets()         # users, groups, group_members,
        │                                    # business_accounts, message_events,
        │                                    # daily_notification_summary
        │  DataLoadError? ──────────────────✗──> log error → SystemExit(1)
        ▼
 MediaService(config).load_metadata()        # images.csv, voice_notes.csv
        │  DataLoadError? ──────────────────✗──> log error → SystemExit(1)
        ▼
 get_all_incoming_messages()                 # eager-load + validate 110 messages
        │  DataLoadError? ──────────────────✗──> log error → SystemExit(1)
        ▼
 Wire dependencies (composition root in main.py):
   context_builder = ContextBuilder(data_service, media_service)
   guardrail_service = GuardrailService()
   llm_service = LLMService(config)
   orchestrator = Orchestrator(data_service, guardrail_service,
                               context_builder, llm_service)
        │
        ▼
 orchestrator.process_all_messages()  ──────►  (per-message flow below)
        │
        ▼
 expected_message_ids = cached incoming message ids
        │
        ▼
 export_predictions_to_csv(decisions, dataset/output.csv)
   • writes exact columns: message_id,action,message_type,reason,
     confidence,evidence_message_ids
   • warns on any missing or duplicate message_id
        │
        ▼
 done  ✔  110 rows written
```

---

## 2. Per-Message Flow

For each of the 110 messages (loop in `Orchestrator.process_all_messages`):

```
┌─ IncomingMessage ─────────────────────────────┐
│ message_id, user_id, conversation_type,       │
│ group_id, business_id, sender, created_at,    │
│ message_text, media_type, media_id, forwarded │
└───────────────────────────────────────────────┘
        │
        ▼
 STEP 1 ── _apply_guardrails (deterministic)
   ├─ check_business_scam(message, business_context)
   │     unverified business + URL domain ≠ official domain
   │     ──✓──> mute / scam / confidence 1.0 ──────────────> DONE
   └─ check_explicit_group_mute(message, group_membership)
         group muted by user AND no "@" mention
         ──✓──> mute / confidence 1.0 ─────────────────────> DONE
        │
        ▼
 STEP 2 ── check_deterministic_intent(message)
   ├─ greeting filter (short all-greeting text, <15 chars)
   │     ──✓──> mute / greeting / 0.95 ────────────────────> DONE
   └─ promotion filter (text has discount/limited time/...)
         ──✓──> mute / promotion / 0.90 ───────────────────> DONE
        │
        ▼
   (19 of 110 messages short-circuit here — no API cost)
        │
        ▼
 STEP 3 ── ContextBuilder.build_message_context(message)
   │       ┌────────────────────────────────────────────┐
   │       │ message             (full IncomingMessage)  │
   │       │ user                (users.csv row)         │
   │       │ conversation_partner(group or business row) │
   │       │ relationship        (group membership row)  │
   │       │ media_path          (absolute file path)    │
   │       │ precomputed_signals (quiet_hours +          │
   │       │                      engagement rates)      │
   │       └────────────────────────────────────────────┘
   │
   ▼
 STEP 4 ── check_notification_fatigue(daily_summary)
            dismissals > 10 ? ──yes──> constraint = "MAX_ACTION_DIGEST"
        │
        ▼
 STEP 5 ── _throttle_before_llm_call()
            # time.sleep(20.0) — ONLY reached when LLM is needed
            # (verified: exactly 91 sleeps in a full run, never for short-circuits)
        │
        ▼
 STEP 6 ── LLMService.route_message(payload, constraint)
            └──> modality chain ──►  (LLM routing flow below)
        │
        ▼
   RoutingDecision (notify / digest / mute) ──► collected
```

---

## 3. LLM Routing Flow — Modality Chains

```
LLMService.route_message(context_payload, constraint)
        │
        ├─ read media_type from payload["message"]["media_type"]
        │
        ├─ "voice"  ──►  chain = [ GeminiProvider ]                 (2 key attempts)
        │
        ├─ "image"  ──►  chain = [ OpenRouterProvider(image models,
        │                          escalate_on_any_error=True),
        │                          GeminiProvider ]                 (6 + 2 attempts)
        │
        └─ ""       ──►  chain = [ GroqProvider, OpenRouterProvider,
        │                          GeminiProvider ]                 (6 + 3 + 2 attempts)
        │
        ▼
 _route_with_llm   (@with_retry max_retries=3, delay_seconds=2)
   │
   ├─ get_routing_system_prompt(constraint)
   │     constraint == "MAX_ACTION_DIGEST"
   │     ──> appends: "You MUST NOT choose notify; max is digest"
   │
   ├─ _build_prompt_text(payload, system_prompt)
   │     system prompt + JSON context payload + schema instruction
   │
   ├─ media_path = payload["media_path"]
   │
   └─ ProviderRotationRouter.route(adapters, prompt, media_path, message_id)
        │
        │  for each adapter in chain:
        │    for (model_id, api_key) in adapter.candidate_specs():
        │
        │      try:
        │        adapter.generate(model, key, prompt, media_path, msg_id)
        │        │   Groq      → Groq SDK, json_object format
        │        │   OpenRouter→ OpenAI SDK + image_url/input_audio parts
        │        │   Gemini    → genai.upload_file + response_schema
        │        │
        │        └── success ──► parse_routing_decision(text)
        │                              • strip fences, json.loads
        │                              • defaults (evidence="none", reason)
        │                              • clamp confidence to [0,1]
        │                              • normalize invalid enums
        │                              • RoutingDecision.model_validate
        │                          ──► RETURN decision ✔
        │
        │      except 429 / quota error (is_rate_limit_error):
        │            warn  "Rotating to the next key."
        │            continue  (next key — instant, no sleep)
        │
        │      except other error:
        │            escalate_on_any_error?  (image-mode OpenRouter)
        │                warn  "Escalating to the next provider."
        │                break  (next provider in chain)
        │            else:
        │                raise  (fast-fail — surface the bug)
        │
        │  if chain fully exhausted: raise last_error
```

---

## 4. Failure / Fallback Flow

```
every candidate (model × key) failed in the chain
        │
        ▼
 _route_with_llm raises last_error
        │
        ▼
 @with_retry(3, 2s)  ──►  whole chain retried up to 3 times
        │
        ▼
 still failing after retries
        │
        ▼
 route_message catches the exception
        │
        ▼
 _build_fallback_decision(message_id)
   RoutingDecision(
     message_id   = message_id,
     action       = DIGEST,
     message_type = UNKNOWN,
     reason       = "Fallback due to LLM processing failure",
     confidence   = 0.3,
     evidence     = "none",
   )
        │
        ▼
 RETURN fallback  ✔  (every message still gets a valid row)
```

---

## 5. Data Flow Across Layers

```
 dataset/*.csv ──► DataService.load_datasets()      (6 tables, pandas)
 messages.csv  ──► get_all_incoming_messages()      (110 validated models)
 images/voice  ──► MediaService.load_metadata()     (path resolution)
        │
        ▼
 Orchestrator ──► GuardrailService  (mute short-circuits)
        │
        ├─ short-circuit ──► RoutingDecision (no LLM)
        │
        └─ needs LLM ──► ContextBuilder ──► JSON payload
                             │
                             ▼
                     LLMService.route_message
                             │
                     modality chain (Groq/OR/Gemini)
                             │
                             ▼
                     RoutingDecision (or digest fallback)
        │
        ▼
 export_predictions_to_csv ──► dataset/output.csv (110 rows, exact columns)
```

---

## 6. Number Summary (current dataset)

| Stage | Count |
|---|---|
| Total incoming messages | 110 |
| Guardrail short-circuits (no LLM) | 19 (7 promotions + 12 group mutes) |
| Messages reaching the LLM | 91 |
| 20.0s throttle sleeps per run | 91 |
| Estimated baseline run time | ~30 minutes + API latency + retries |
| Text chain attempts (worst case) | 2×3 Groq + 1×3 OR + 1×2 Gemini = 11 |
| Image chain attempts (worst case) | 2×3 OR + 1×2 Gemini = 8 |
| Voice chain attempts (worst case) | 1×2 Gemini = 2 |
