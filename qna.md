# Message Notification Router — Project Q&A

Questions and answers about the problem, the approach, the architecture, and the
decisions behind this solution. Useful for interviews, code reviews, and the
submission write-up.

---

## 1. Problem & Approach

**Q: What problem does this system solve?**
A: WhatsApp is noisy. A user receives family chats, society notices, school updates,
work messages, business promotions, image posters, voice notes, and scams in the same
stream. Treating everything the same has two failure modes: important messages get
missed, and unwanted/risky messages interrupt the user. The system must route every
incoming message to one of three actions — `notify` (interrupt now), `digest`
(defer), or `mute` (suppress) — using rich context about the user, the sender, the
group/business, historical interaction, and media content.

**Q: What was your overall approach?**
A: A **hybrid pipeline** with four stages:
1. **Deterministic guardrails** — fast, free, certain rules that short-circuit
   obvious cases (scam URLs, explicitly muted groups, greetings, promotional spam,
   notification-fatigue constraint).
2. **Context engineering** — assemble a single personalized JSON payload (message +
   user profile + conversation partner + relationship + media path + precomputed
   behavioral signals like quiet-hours and engagement rates).
3. **LLM routing** — a strict, modality-aware, multi-provider chain that reads the
   payload and returns a structured `RoutingDecision` (action, type, reason,
   confidence, evidence).
4. **Graceful degradation** — every message gets a valid row even if all providers
   fail (safe `digest` fallback).

**Q: Why a hybrid (rules + LLM) rather than pure LLM?**
A: Pure LLM is expensive, slow, non-deterministic, and can fail. The deterministic
rules are certain, free, and critical for safety (scams must be muted regardless of
LLM behavior). They also short-circuit ~17% of messages (19 of 110) and cut API cost.
The LLM adds the *personalized judgment* the rules can't express — is this particular
message urgent *for this particular user* given their engagement history?

**Q: How does the system personalize decisions?**
A: The prompt is grounded in per-user context: the user's quiet-hours window, their
30-day opened/replied/dismissed rates, daily notification fatigue, the group's
metadata and the user's membership behavior (including whether they muted the group),
the business's verification status and official domain, and historical evidence
message IDs. The LLM is explicitly instructed to use these signals to decide urgency
and value *for this specific user*.

**Q: How do you decide text vs image vs voice routing?**
A: Strictly by the message's `media_type` (`""`, `"image"`, or `"voice"`):
- **Text** → Groq → OpenRouter → Gemini (cheapest/fastest first).
- **Image** → OpenRouter first (its free multimodal models accept `image_url` parts),
  escalating to Gemini on any error.
- **Voice** → Gemini only (native `genai.upload_file` + `input_audio`), since it's
  the only configured provider guaranteed to accept audio.

---

## 2. Architecture & Design

**Q: How is the code organized?**
A: A layered, dependency-injected structure with a single composition root in
`main.py`:
```
main.py (wiring + guarded startup)
  config/   -> settings (env/.env, validation)
  models/   -> pydantic schemas + enums
  core/     -> orchestrator, guardrails, context_builder, prompts
  services/ -> data_service, media_service, llm_service, providers/
  utils/    -> retry decorator, exporter, media_encoder, logger, exceptions
```

**Q: What SOLID principles are followed?**
A:
- **Single Responsibility**: `Orchestrator` owns flow + throttle; `GuardrailService`
  owns deterministic rules; `ContextBuilder` owns payload assembly; `LLMService` owns
  chain selection + fallback; `ProviderRotationRouter` owns rotation; `DataService`/
  `MediaService` own I/O.
- **Open/Closed**: adding a provider = new `ProviderAdapter` subclass; router and
  service code never change.
- **Dependency Inversion**: the router depends on the `ProviderAdapter` ABC, never on
  concrete SDKs.
- **Interface Segregation**: the adapter interface is one method (`generate`) plus
  `candidate_specs()`.
- **Composition Root**: everything is constructor-injected; no service builds its own
  collaborators.

**Q: Why a stateless router?**
A: `ProviderRotationRouter` has no mutable state; the adapter chain is passed in per
request. This makes it trivially testable, thread-safe by construction, and reusable
across modalities (each message supplies its own chain).

**Q: How do you keep provider-specific SDKs out of the core logic?**
A: Each provider is an `ProviderAdapter` subclass that translates SDK calls and
exceptions into the uniform contract: return a `RoutingDecision` or raise. The
core only knows `candidate_specs()` and `generate()`. Shared cross-SDK concerns
(`is_rate_limit_error`, `parse_routing_decision`) live in `base.py`.

---

## 3. Multi-Provider & Rotation

**Q: Why three providers?**
A: Redundancy and cost. A single provider risks total failure (outage, quota
exhaustion, model deprecation) and rate-limit stalls. Groq is fast/cheap for text;
OpenRouter aggregates many free models (including multimodal ones); Gemini provides a
native media pipeline and a JSON-schema-driven structured output. The chain is
ordered cheapest/reliability-first with escalation.

**Q: How does key rotation work?**
A: `ProviderAdapter.candidate_specs()` returns `(model, key)` pairs in
models-then-keys order, e.g. for 3 keys and 2 models:
`(m1,k1),(m1,k2),(m1,k3),(m2,k1),(m2,k2),(m2,k3)`. The router tries them in order,
moving to the next key instantly on 429s. With current pools a text message has up to
11 attempts (2 Groq models × 3 keys, + 1 OR model × 3 keys, + 1 Gemini model × 2 keys).

**Q: How do you handle a 429 from any SDK?**
A: `is_rate_limit_error` detects it three ways — exception class
(`google.api_core.exceptions.ResourceExhausted`), `status_code == 429`, or message
text containing `429`/`rate limit`/`quota`/`resource exhausted`/`too many requests`.
This makes detection robust across Groq, OpenAI/OpenRouter, and Google exceptions.
On 429 the router logs and rotates to the next key without crashing the batch.

**Q: Why does image-mode OpenRouter escalate on *any* error?**
A: Image reasoning on a free model is the least reliable link. If the OpenRouter image
model rejects the request (unsupported content, image too large, model error), the
failure tells us nothing about Gemini. Escalating on any error maximizes the chance
the message still gets multimodal reasoning, at the cost of not trying the remaining
OpenRouter keys on hard errors. Text chains keep fast-fail behavior so deterministic
bugs surface rather than silently escalating.

**Q: What happens when everything fails?**
A: `_route_with_llm` is wrapped in `@with_retry(max_retries=3, delay_seconds=2)`; if
the whole chain exhausts across all retries, `route_message` catches the final
exception and returns a **conservative digest fallback** (confidence 0.3, `UNKNOWN`
type, reason "Fallback due to LLM processing failure"). The submission contract — one
valid row per message — is always satisfied.

**Q: How do you validate LLM output?**
A: `parse_routing_decision` strips markdown fences, `json.loads` the payload, fills
defaults (`message_id`, `evidence_message_ids="none"`, default reason), clamps
confidence to `[0,1]`, normalizes invalid `message_type` → `unknown` and invalid
`action` → `digest`, then runs `RoutingDecision.model_validate`. Structural failures
(not valid JSON) bubble up to rotation/retry/fallback.

---

## 4. Error Handling & Robustness

**Q: How do you prevent one bad LLM field from burning the whole chain?**
A: The confidence clamp. Before validation, `_clamp_confidence` converts missing,
bool, non-numeric, NaN, or out-of-range values into a valid `[0,1]` number (default
0.5). Without this, a single `"confidence": 1.3` would fail pydantic validation, force
rotation across every key/model/provider, and exhaust quota for nothing. Invalid
enums are similarly normalized instead of rejected.

**Q: What exceptions are safe at startup?**
A: All data loading is guarded in `main.py`:
- `Config()` validation errors → logged, `SystemExit(1)`.
- `DataService.load_datasets()` → `DataLoadError` → logged, exit.
- `MediaService.load_metadata()` → `DataLoadError` → logged, exit.
- Eager `get_all_incoming_messages()` → `DataLoadError` → logged, exit.
`DataLoadError` messages include the expected file path so failures are actionable.

**Q: What about missing media files mid-run?**
A: `MediaService.get_media_path` returns `None` (with a warning) for unknown media
type, missing metadata row, empty path, or a file not present on disk. It also
sanitizes the stored path with `os.path.basename` to prevent path traversal. The LLM
layer then degrades to a text-only prompt instead of crashing the batch.

**Q: Does the retry decorator retry everything?**
A: `with_retry` is generic and retries on any exception. It is used for CSV reads
(transient IO) and the whole-chain LLM attempt. A known trade-off: deterministic
failures (e.g., invalid JSON) also retry, adding latency before the fallback — the
retry is a safety net, not the primary resilience mechanism (key rotation is).

**Q: How do you ensure output completeness?**
A: `export_predictions_to_csv` receives the expected `message_id` list and logs
warnings for any **missing** or **duplicated** IDs before writing. The pipe is
guaranteed to emit exactly one decision per message because every code path either
returns a guardrail decision, an LLM decision, or the fallback.

---

## 5. Guardrails & Safety

**Q: What deterministic safety rules exist?**
A: Four:
1. **Business scam**: an unverified business whose message contains a URL with a
   domain different from its official domain → `mute`/`scam`/1.0.
2. **Explicit group mute**: user muted the group and the message has no `@` mention →
   `mute`/1.0.
3. **Greeting filter**: very short all-greeting messages (`hi`, `hello`, `thanks`,
   `hey`, ...) → `mute`/`greeting`/0.95.
4. **Promotion filter**: text contains promotional phrases (`discount`, `limited
   time`, `act now`, `buy now`, ...) → `mute`/`promotion`/0.90.
Plus a **notification fatigue** constraint: >10 dismissals in a day forces the LLM
prompt to cap the action at `digest`.

**Q: Why are these safe to run before the LLM?**
A: They're deterministic and conservative — they only fire on high-certainty cases.
They're also critical for safety: scam detection must not depend on model mood. And
they save money: 19 of 110 messages never touch an API.

**Q: Could the greeting filter misfire?**
A: It's intentionally strict: message must be under 15 chars and *every* token must be
a greeting word. That reduces false positives, though an edge like a lone "you" would
be muted — an acceptable, documented trade-off for a hackathon rule.

---

## 6. Context & Personalization

**Q: What exactly goes into the LLM prompt?**
A: A JSON payload with:
- the full message (`IncomingMessage` fields);
- the user row (quiet-hours window, 30-day open/reply/dismiss/report counts);
- the conversation partner (group or business metadata);
- the relationship row (membership role, activity, muted flag);
- the absolute `media_path` for image/voice files;
- precomputed signals: `is_during_quiet_hours` and historical engagement rates.

**Q: How is quiet hours computed?**
A: Parse `do_not_disturb_window` (`"HH:MM-HH:MM"`) into start/end minutes-of-day,
convert the message timestamp to minutes, and test membership. Windows that cross
midnight (e.g., 22:00–06:00) are handled with a wrapped comparison. Unparseable
values → `false`.

**Q: Why precompute signals instead of letting the LLM compute them?**
A: Determinism and cost. Aggregation (engagement rates, quiet-hours) is cheap in
pandas and exact; asking the LLM to derive it invites arithmetic errors and burns
tokens. Precomputed signals also make the reasoning reproducible.

**Q: What is `evidence_message_ids`?**
A: The LLM is asked to cite relevant historical message IDs that support its decision,
semicolon-separated, or `"none"` when there's no useful evidence. This directly
addresses the evaluation criterion about evidence pointing to relevant history.

---

## 7. Performance & Throttling

**Q: Why sleep 20 seconds before every LLM call?**
A: Free-tier and shared-provider APIs enforce per-minute rate limits. A 20s pre-request
throttle keeps the batch (110 messages, 91 LLM calls) comfortably under the ceiling,
guaranteeing the run completes without mid-run 429 stalls. Deterministic pacing
beats reactive backoff for a batch that must finish.

**Q: Is the throttle applied to guardrail short-circuits?**
A: No. `_throttle_before_llm_call` runs only immediately before the LLM call, so the
19 deterministic messages add zero latency. Verified: exactly 91 sleeps in a full dry
run.

**Q: Why not use concurrency to speed up the batch?**
A: Parallelism would spike request rates and risk exactly the rate-limit penalties the
system is designed to avoid. The batch is single-threaded and sequential by design —
~30 minutes baseline at 20s pacing is acceptable for a 24-hour challenge. If the
dataset grew to thousands of rows, the upgrade path is a bounded worker pool plus a
token-bucket rate limiter, which would need per-provider ceilings to stay safe.

**Q: How is cost controlled?**
A: Guardrails skip the LLM for obvious cases; Groq is tried first for text (cheap and
fast); OpenRouter free models are used; Gemini is the fallback; temperature is fixed
low (0.1) and `max_tokens` capped (512 on OpenRouter) so responses are short; and the
digest fallback guarantees no row is ever re-processed.

---

## 8. Dataset & Evaluation

**Q: How does the system use the historical data?**
A: `users.csv`, `groups.csv`, `group_members.csv`, `business_accounts.csv`,
`user_business_history.csv`, `message_history.csv`, and `message_events.csv` are all
loaded and surfaced as context. `message_events.csv` is aggregated into per-user
engagement rates; `daily_notification_summary.csv` drives the fatigue constraint.

**Q: Which datasets are actually read?**
A: All rows are loaded from the static tables. Notably, `user_business_history.csv`
and `message_history.csv` are loaded into the in-memory context via pandas lookups —
business context and historical signals inform the prompt even if not every file is
individually joined per message.

**Q: How do you guarantee one row per message in output?**
A: The orchestrator emits exactly one `RoutingDecision` per `IncomingMessage` (110
messages → 110 rows, verified), and the exporter cross-checks against the expected ID
list, warning on missing/duplicate IDs. The output uses the exact required columns in
the exact required order.

**Q: How was the solution verified?**
A: Through deterministic dry-run tests that mock the LLM (fixed valid decision) and
time (zero sleep): a 110/110 dry run asserting unique IDs, valid enums, in-range
confidence, and exactly 91 throttle sleeps; plus targeted unit-style checks for chain
selection per modality, 3/3/2 key round-robin, 429 rotation, image escalation,
non-429 fast-fail, parse normalization, and the exhaustion→digest fallback.

---

## 9. Configuration & Secrets

**Q: How are API keys handled?**
A: Keys live only in `.env` / environment variables. `Config` parses comma-separated
pools (`GROQ_API_KEYS`, `OPENROUTER_API_KEYS`, `GEMINI_API_KEYS`) and also accepts the
legacy singular variables. `.env` is gitignored, never committed, and never included
in `code.zip`. No key value is ever logged.

**Q: Why `NoDecode` on list fields?**
A: pydantic-settings 2.7.1 attempts to JSON-decode complex fields; a raw comma string
would raise `SettingsError`. `NoDecode` hands the raw string to a `mode="before"`
validator that splits on commas — a clean, tested pattern for key pools and the
`GEMINI_MODEL_CHAIN` model chain.

**Q: What configuration can be changed without code edits?**
A: Key pools, the Gemini model priority chain (`GEMINI_MODEL_CHAIN`), and the dataset
directory. Everything else is tuned constants in code (throttle seconds, retry
counts, guardrail thresholds).

---

## 10. Trade-offs & Limitations

**Q: What are the known trade-offs?**
A:
- **Sequential + 20s throttle** trades wall-clock time for rate-limit safety.
- **Whole-chain `with_retry(3)`** adds latency on deterministic failures before the
  fallback (safe, but not optimal).
- **Textual rate-limit detection** can, in rare cases, classify an error as 429 by
  message text alone — a deliberate, documented heuristic.
- **Per-instance Gemini media cache** — a fresh adapter is built per message, so the
  cache only helps within one message's retries, not across messages.
- **Greeting filter** may mute a lone "you"/"hey" — accepted false-positive.
- **No committed test suite** — verification exists as ad-hoc scripts; a `tests/`
  suite would improve maintainability.
- **`.env` must be filled with real keys** before a live run; without any pool,
  `Config()` fails fast by design.

**Q: How would you scale this to thousands of messages?**
A: (1) Add a bounded thread pool with per-provider token buckets; (2) make the
throttle adaptive (track recent request timestamps per provider); (3) move the Gemini
media cache to a process-wide cache keyed by path; (4) add an embedding/retrieval step
to select only the most relevant historical evidence instead of sending raw context;
(5) introduce a committed test suite with CI.

**Q: What would you improve next?**
A: Restrict `with_retry` to transient errors only; clamp/handle non-dict JSON payloads
with a clearer log; expose the modality-chain policy as configuration; implement the
empty `evaluation/main.py`; and add unit tests for the router and parser so the
guarantees in this document are executable.
