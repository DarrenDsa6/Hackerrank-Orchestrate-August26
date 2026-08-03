# Message Notification Router — Complete Technical Explanation

This document explains the entire solution in detail: what each file does, how the
pieces fit together, and the exact runtime flow from `python code/main.py` to a
finished `dataset/output.csv`.

---

## 1. What the System Does

For every incoming WhatsApp-style message in `dataset/messages.csv`, the system must
decide one of three actions:

| Action | Meaning |
|---|---|
| `notify` | Interrupt the user now (urgent / highly valuable) |
| `digest` | Defer to a later digest (useful but not urgent) |
| `mute` | Suppress (low value, repetitive, unwanted, suspicious, or unsafe) |

The system reasons over **text**, **image posters/screenshots**, and **voice notes**,
using user profile, group/business metadata, historical interaction data, media files,
and daily notification summaries to make a **personalized** decision.

The final deliverable is `dataset/output.csv` with exactly one row per `message_id` in:

```text
message_id,action,message_type,reason,confidence,evidence_message_ids
```

### Architecture at a glance

```
main.py  (composition root — wires everything, guards startup)
   │
   ├── Config                       (config/settings.py)      env + .env parsing
   ├── DataService                  (services/data_service.py) loads CSVs, row lookups
   ├── MediaService                 (services/media_service.py) resolves media file paths
   ├── ContextBuilder               (core/context_builder.py)  builds LLM context payload
   ├── GuardrailService             (core/guardrails.py)       deterministic pre-LLM rules
   ├── LLMService                   (services/llm_service.py)  modality-aware provider chains
   │     └── ProviderRotationRouter (services/llm_service.py)  key/provider rotation
   │           └── ProviderAdapter  (services/providers/*.py)  Groq / OpenRouter / Gemini
   ├── Orchestrator                 (core/orchestrator.py)     per-message pipeline + throttle
   └── export_predictions_to_csv    (utils/exporter.py)        output.csv writer
```

---

## 2. Repository Layout

```text
.
├── AGENTS.md                     # Agent rules + transcript logging (not part of runtime)
├── problem_statement.md          # Full challenge statement
├── explanation.md                # This document
├── README.md                     # Setup + run instructions
├── requirements.txt              # Pinned Python dependencies
├── package_submission.py         # Creates code.zip for submission
├── .env                          # API key pools (gitignored, never committed)
├── .gitignore
├── dataset/                      # All input data + output target
│   ├── messages.csv              # The 110 messages to route (the workload)
│   ├── output.csv                # Submission output (overwritten by the run)
│   ├── sample_messages.csv       # Solved examples (includes labels for reference)
│   ├── users.csv                 # Per-user notification behavior
│   ├── groups.csv                # Group metadata
│   ├── group_members.csv         # User-group relationships
│   ├── business_accounts.csv     # Business sender metadata
│   ├── user_business_history.csv # User-business interaction history
│   ├── message_history.csv       # Historical messages
│   ├── message_events.csv        # User reactions to historical messages
│   ├── images.csv                # Image metadata -> media file paths
│   ├── voice_notes.csv           # Voice-note metadata -> media file paths
│   ├── daily_notification_summary.csv
│   └── media/
│       ├── images/
│       └── audio/
└── code/
    ├── main.py
    ├── config/settings.py
    ├── models/schemas.py
    ├── core/
    │   ├── orchestrator.py
    │   ├── guardrails.py
    │   ├── context_builder.py
    │   └── prompts.py
    ├── services/
    │   ├── data_service.py
    │   ├── media_service.py
    │   ├── llm_service.py
    │   └── providers/
    │       ├── base.py
    │       ├── groq_provider.py
    │       ├── openrouter_provider.py
    │       └── gemini_provider.py
    ├── utils/
    │   ├── decorators.py   (with_retry)
    │   ├── exporter.py     (output CSV writer)
    │   ├── media_encoder.py
    │   ├── logger.py
    │   └── exceptions.py
    └── evaluation/         (empty placeholder)
```

### Dependencies (`requirements.txt`)

| Package | Purpose |
|---|---|
| `pandas` | CSV loading and row-level lookups |
| `pydantic` | Strict data models and validation |
| `pydantic-settings` | Environment / `.env` configuration |
| `python-dotenv` | Read the `.env` file (used by pydantic-settings) |
| `google-generativeai` | Gemini API |
| `groq` | Groq API |
| `openai` | OpenAI-compatible API client (used for OpenRouter) |

---

## 3. The Data Model

### `code/models/schemas.py`

The schema layer defines the domain vocabulary as Pydantic models and enums.

**Enums:**

- `ActionEnum` — `notify | digest | mute` (the final decision).
- `MessageTypeEnum` — `personal, urgent, event, payment, business_update, promotion,
  greeting, forward, spam, scam, unknown`.

**Type aliases:**

- `ConversationType = Literal["personal", "group", "business"]`
- `MediaType = Literal["", "image", "voice"]`

**`IncomingMessage`** — one row of `messages.csv`:

| Field | Type | Notes |
|---|---|---|
| `message_id` | `str` | Primary key |
| `user_id` | `str` | The receiving user |
| `conversation_type` | `ConversationType` | personal / group / business |
| `group_id` | `Optional[str]` | Set when `conversation_type == "group"` |
| `business_id` | `Optional[str]` | Set when `conversation_type == "business"` |
| `sender_user_id` | `Optional[str]` | Who sent the message |
| `created_at` | `str` | ISO-8601 timestamp |
| `message_text` | `str` | Defaults to `""` for media-only messages |
| `media_type` | `MediaType` | Defaults to `""` (text-only) |
| `media_id` | `Optional[str]` | Image or voice-note ID |
| `forwarded_count` | `int` | `>= 0` |

**`RoutingDecision`** — one output row:

| Field | Type | Validation |
|---|---|---|
| `message_id` | `str` | |
| `action` | `ActionEnum` | |
| `message_type` | `MessageTypeEnum` | |
| `reason` | `str` | |
| `confidence` | `float` | Must be in `[0.0, 1.0]` (validator) |
| `evidence_message_ids` | `str` | `"none"` when no evidence |

> The `confidence` range validator is a backstop. The parser (`base.py`) already
> clamps values into range before validation, so out-of-range LLM output can never
> trigger a chain failure (see §7.3).

### Dataset relationships used at runtime

- `messages.csv` → `users.csv` via `user_id`
- `messages.csv` → `groups.csv` / `group_members.csv` via `group_id`
- `messages.csv` → `business_accounts.csv` via `business_id`
- `messages.csv` → `images.csv` / `voice_notes.csv` via `media_id` + `media_type`
- `messages.csv` → `message_events.csv` via `user_id` (aggregate engagement)
- `messages.csv` → `daily_notification_summary.csv` via `user_id` + date

---

## 4. Configuration (`code/config/settings.py`)

`Config` is a `pydantic_settings.BaseSettings`. It reads from **environment
variables first, then the `.env` file at the repo root** (resolved absolutely via
`Path(__file__).resolve().parents[2]`), so it works regardless of the current
working directory.

### Fields

| Field | Source env var | Default | Notes |
|---|---|---|---|
| `groq_keys` | `GROQ_API_KEYS` | `[]` | Comma-separated pool |
| `openrouter_keys` | `OPENROUTER_API_KEYS` | `[]` | Comma-separated pool |
| `gemini_keys` | `GEMINI_API_KEYS` | `[]` | Comma-separated pool |
| `groq_key` | `GROQ_API_KEY` | `""` | Legacy singular, merged into pool |
| `openrouter_key` | `OPENROUTER_API_KEY` | `""` | Legacy singular, merged into pool |
| `gemini_key` | `GEMINI_API_KEY` | `""` | Legacy singular, merged into pool |
| `gemini_model_chain` | `GEMINI_MODEL_CHAIN` | `["gemini-2.5-flash-lite"]` | Comma-separated model priority chain |
| `dataset_dir` | — | `<repo>/dataset` | Override with `DATASET_DIR` env if desired |

### Key mechanisms

1. **`NoDecode` annotations.** pydantic-settings 2.7.1 tries to JSON-decode complex
   fields (lists/dicts). A raw `"key1,key2"` string would raise `SettingsError`.
   `Annotated[list[str], NoDecode]` tells the settings source to hand the raw string
   to the field's `mode="before"` validator instead.

2. **`split_key_pool` / `split_model_chain`** (`mode="before"` validators) turn a
   comma-separated string into a cleaned list:
   ```python
   GROQ_API_KEYS=gk1,gk2,gk3  ->  ["gk1", "gk2", "gk3"]
   GEMINI_MODEL_CHAIN=a,b,c   ->  ["a", "b", "c"]
   ```
   `None` → `[]`, already-a-list → passed through.

3. **`merge_legacy_singular_keys`** (`mode="after"` model validator) folds the old
   singular `GROQ_API_KEY` etc. into the corresponding pool, deduplicated. Pools take
   precedence: an empty pool never shadows a populated singular variable.

4. **Fail-fast validators:**
   - `gemini_model_chain_must_not_be_empty` — at least one active Gemini model.
   - `at_least_one_key_pool_must_be_configured` — you cannot run with zero keys.
   - `validate_dataset_paths` — `dataset/` must exist and `messages.csv` must be a file.

5. **Computed path properties** — `messages_csv_path`, `output_csv_path`, `media_dir`.

> In the current `.env` the pools are `GROQ_API_KEYS` (3 keys), `OPENROUTER_API_KEYS`
> (3 keys), `GEMINI_API_KEYS` (2 keys). `GEMINI_MODEL_CHAIN` is unset, so the Gemini
> chain is the single default model `gemini-2.5-flash-lite`. Secrets never appear in
> code or logs.

---

## 5. Data & Media Services

### `code/services/data_service.py`

`DataService` loads the static CSV datasets into memory once and exposes typed,
row-level context lookups used by the rest of the pipeline.

- `load_datasets()` — reads `users`, `groups`, `group_members`, `business_accounts`,
  `message_events`, `daily_notification_summary` into pandas DataFrames. Any failure
  is converted to a `DataLoadError` with a meaningful message.
- `_read_csv_safe()` — a thin `pd.read_csv` wrapper decorated with
  `@with_retry(max_retries=3, delay_seconds=2)` so transient IO errors are retried.
- `get_all_incoming_messages()` — lazy loader for `messages.csv`. Converts every raw
  row into a validated `IncomingMessage` via `_row_to_incoming_message`:
  - NaN → `None` for nullable fields;
  - `media_type` NaN → `""` (text-only);
  - `message_text` NaN → `""`;
  - `forwarded_count` NaN → `0`.
  The result is cached, so the orchestrator and the exporter share one list. Read
  failures are wrapped in `DataLoadError`.
- Row lookups — each returns `dict | None` (or a summary dict):
  - `get_user_context(user_id)` — one `users.csv` row.
  - `get_group_context(group_id)` — one `groups.csv` row.
  - `get_user_group_relationship(user_id, group_id)` — one `group_members.csv` row.
  - `get_business_context(business_id)` — one `business_accounts.csv` row.
  - `get_user_engagement_summary(user_id)` — **aggregates** `message_events.csv`:
    opened/replied/dismissed rates and reported count (0-filled when no events).
  - `get_daily_summary_context(user_id, date)` — the `daily_notification_summary.csv`
    row for the message's date, falling back to the most recent row for that user.
- `_require_loaded()` — raises `DataLoadError` if a lookup happens before
  `load_datasets()`.

### `code/services/media_service.py`

`MediaService` resolves a media ID to an **absolute on-disk path**.

- `load_metadata()` — explicit, guarded loader (mirrors `DataService`). Reads
  `images.csv` and `voice_notes.csv`; missing/unreadable files raise `DataLoadError`
  that includes the expected path.
- `get_media_path(media_type, media_id)`:
  - `image` → looks up `images.csv` by `image_id`, resolves under
    `<dataset>/media/images/`.
  - `voice` → looks up `voice_notes.csv` by `voice_note_id`, resolves under
    `<dataset>/media/audio/`.
  - Sanitizes the stored `file_path` with `os.path.basename` (defends against path
    traversal), builds an absolute path, and returns it **only if the file exists**.
  - Unknown media type / missing metadata row / empty path / missing file → returns
    `None` with a warning, so the LLM layer degrades to text-only reasoning instead
    of crashing.
- `_require_loaded()` — raises `DataLoadError` if `get_media_path` is called before
  `load_metadata()`.

---

## 6. Deterministic Guardrails (`code/core/guardrails.py`)

`GuardrailService` is a set of **pure, deterministic rules** that can decide a message
without any API call. These run first in the pipeline because they are fast, free,
and certain.

### Rules (in order)

1. **Business scam check** — `check_business_scam(message, business_context)`
   - Only applies to `conversation_type == "business"` with an **unverified** account
     that has an `official_domain`.
   - Extracts all URLs from the text (`https?://...` or `www....`) via regex and
     compares each URL's host to the official domain.
   - Any mismatching domain → `mute` with `message_type=scam`, `confidence=1.0`.

2. **Explicit group mute** — `check_explicit_group_mute(message, group_member_context)`
   - Only applies to group messages where `group_muted_by_user` is true **and** the
     message contains no `@` (i.e., no direct mention).
   - → `mute` with reason "User has explicitly muted this group", `confidence=1.0`.

3. **Deterministic intent classifier** — `check_deterministic_intent(message)`
   - **Greeting filter**: a short message (under 15 chars) whose tokens are all from
     `{hi, hello, thanks, thank, gm, hey, yo, you}` → `mute` / `greeting` / `0.95`.
   - **Promotion filter**: text contains any of `{discount, offer expires, click here
     to claim, limited time, act now, buy now}` → `mute` / `promotion` / `0.90`.

4. **Notification fatigue** — `check_notification_fatigue(daily_summary_context)`
   - If the user dismissed more than **10** notifications that day, returns the
     `MAX_ACTION_DIGEST` constraint string. The orchestrator passes this to the LLM
     service, which appends a hard rule to the prompt: *"You MUST NOT choose notify;
     the maximum allowed action is digest."*

### Why guardrails matter

In the current dataset, 19 of 110 messages short-circuit (7 promotion + 12 group
mute), leaving **91 messages** that reach the LLM. This saves ~17% of API cost and,
critically, guarantees safety-critical cases (scams) are muted even if the LLM misbehaves.

---

## 7. The LLM Routing Layer

### 7.1 Prompt templates (`code/core/prompts.py`)

`get_routing_system_prompt(constraint)` returns the master system prompt. It explains
the task, the three actions, personalization rules, confidence guidance, and evidence
requirements. When the `MAX_ACTION_DIGEST` fatigue constraint is active, it appends an
unconditional instruction forbidding `notify`.

`LLMService._build_prompt_text` then serializes the full context payload to JSON and
appends it as the user-facing prompt, ending with:

> Return a single JSON object matching the routing decision schema.

### 7.2 Context engineering (`code/core/context_builder.py`)

`ContextBuilder.build_message_context(message)` assembles one self-contained JSON
payload for the LLM:

```json
{
  "message": { ... full IncomingMessage ... },
  "user": { ... users.csv row ... },
  "conversation_partner": { ... group or business row ... },
  "relationship": { ... group membership row ... },
  "media_path": "/abs/path/to/file.jpg",
  "precomputed_signals": {
    "is_during_quiet_hours": true/false,
    "historical_engagement": { "events_count": N, "opened_rate": 0.0, ... }
  }
}
```

Quiet-hours detection parses the user's `do_not_disturb_window` (format
`"HH:MM-HH:MM"`), converting the message timestamp to minutes-of-day and supporting
windows that **cross midnight** (e.g., 22:00–06:00). Unparseable values degrade to
`false`.

### 7.3 Provider abstraction (`code/services/providers/base.py`)

`ProviderAdapter` is the single abstraction the rotation router depends on:

- `name` — stable identifier (`"groq"`, `"openrouter"`, `"gemini"`).
- `candidate_specs()` — the ordered `(model_id, api_key)` attempts. **Models × keys**
  ordering means every key is tried for the first model before the second model:
  ```python
  [(m1, k1), (m1, k2), (m1, k3), (m2, k1), (m2, k2), (m2, k3)]
  ```
- `generate(model_id, api_key, prompt_text, media_path, message_id)` — one provider
  call. Returns a validated `RoutingDecision` or raises so the router can rotate.
- `_escalate_on_any_error` — when `True` (image-mode OpenRouter), **any** exception
  moves to the next provider instead of failing fast.

**Shared helpers:**

- `is_rate_limit_error(exc)` — `True` when the exception is a `ResourceExhausted`, has
  `status_code == 429`, or its text contains `"429"`, `"rate limit"`, `"quota"`,
  `"resource exhausted"`, or `"too many requests"`. This lets the router recognize
  429-shaped errors from *any* SDK (verified against Groq, OpenAI/OpenRouter, and
  Google) while never misclassifying 400/401/403 errors.

- `parse_routing_decision(response_text, message_id, logger)` — turns raw LLM output
  into a valid `RoutingDecision`:
  1. Strips markdown code fences (` ```json `...` ``` `) if present.
  2. `json.loads` the payload.
  3. Fills defaults: `message_id`, `evidence_message_ids="none"`,
     `reason="No reason provided by LLM"`.
  4. **Clamps confidence** via `_clamp_confidence`:
     - missing / `None` / bool / non-numeric / NaN → `0.5`;
     - out-of-range → clamped to `[0.0, 1.0]`;
     - numeric strings coerced to `float`.
     This is the key fault-tolerance guard: one malformed `confidence` can no longer
     burn an entire provider chain and exhaust API quota. Adjustments are logged at
     `debug`.
  5. Normalizes invalid `message_type` → `unknown` and invalid `action` → `digest`.
  6. `RoutingDecision.model_validate(payload)` — raises (logged) only if the payload
     is still structurally invalid.

### 7.4 Provider adapters

#### Groq (`groq_provider.py`)
- `name = "groq"`; default models `("llama-3.3-70b-versatile", "gpt-oss-20b")`.
- Uses the Groq SDK with `response_format={"type": "json_object"}` and
  `temperature=0.1`.
- Text-only (fast models; cannot reason over media). Empty content raises
  `ValueError` to rotate forward.

#### OpenRouter (`openrouter_provider.py`)
- `name = "openrouter"`; base URL `https://openrouter.ai/api/v1`.
- **Text models**: `("nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",)`.
- **Image models**: `("nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
  "google/gemma-4-31b-it:free")`.
- Uses the OpenAI SDK pointed at OpenRouter. When a `media_path` is present, attaches
  multimodal content parts built by `utils/media_encoder.build_media_content_parts`
  (data-URL `image_url` for images, `input_audio` for audio) so the model can see/hear
  the media.

#### Gemini (`gemini_provider.py`)
- `name = "gemini"`; model ids come from `config.gemini_model_chain`.
- Uses the native `google-generativeai` SDK. Media is uploaded with
  `genai.upload_file` and cached in a per-instance `_media_cache` (keyed by path) so a
  retry of the same message reuses the upload.
- Requests `response_mime_type="application/json"` with `response_schema=RoutingDecision`
  (structured output enforced by the API).

### 7.5 The rotation router and service (`code/services/llm_service.py`)

**`ProviderRotationRouter`** — stateless, provider-agnostic. `route(adapters,
prompt_text, media_path, message_id)`:

1. Iterates each adapter in the chain.
2. For each adapter, iterates `candidate_specs()` (models × keys).
3. On success → returns the `RoutingDecision` immediately.
4. On **rate-limit/quota** (`is_rate_limit_error`) → logs a warning and *continues to
   the next key* (instant rotation, no sleep).
5. On **other errors**:
   - adapter has `_escalate_on_any_error` → logs and *breaks to the next provider*
     (used for image-mode OpenRouter);
   - otherwise → **re-raises immediately** (fast-fail so the error surfaces).
6. If every attempt in the chain fails, re-raises the **last** error; if the chain was
   empty, raises a descriptive `GoogleAPIError`.

**`LLMService`** — facade with three responsibilities:
- **Modality-aware chain selection** — `_adapters_for(context_payload)` (see §7.6).
- **Prompt assembly + single-message routing** — `route_message(context_payload,
  constraint)`.
- **Safe fallback** — `_build_fallback_decision(message_id)`.

`route_message` wraps `_route_with_llm` (decorated with
`@with_retry(max_retries=3, delay_seconds=2)`) in a catch-all `except Exception`:
when the entire chain exhausts across all retries, it returns a **conservative digest
fallback** so every message still gets a valid row:

```python
RoutingDecision(message_id, action=DIGEST, message_type=UNKNOWN,
                reason="Fallback due to LLM processing failure",
                confidence=0.3, evidence_message_ids="none")
```

### 7.6 The three modality chains

`LLMService._media_type` reads `context_payload["message"]["media_type"]`
(`""`, `"image"`, or `"voice"`). The chain is chosen **strictly** by modality:

| Modality | Provider chain | Media handling |
|---|---|---|
| **Text** | Groq → OpenRouter → Gemini | text-only prompt |
| **Image** | OpenRouter (image models, `escalate_on_any_error=True`) → Gemini | OR: data-URL `image_url` part; Gemini: native upload |
| **Voice** | Gemini only | native upload + `input_audio` part |

Current key pools give these attempt counts:
- Text: 2 Groq models × 3 keys = 6, + 1 OR model × 3 keys = 3, + 1 Gemini model × 2
  keys = 2 → up to 11 attempts per message.
- Image: 2 OR models × 3 keys = 6, + 2 Gemini attempts → up to 8 attempts.
- Voice: 2 Gemini attempts.

---

## 8. Orchestration & Throttling (`code/core/orchestrator.py`)

`Orchestrator` coordinates one message through the whole pipeline and owns the rate
limit.

### `_process_single_message` — the per-message flow

```
1. _apply_guardrails(message)
       ├─ check_business_scam        -> mute? done
       └─ check_explicit_group_mute  -> mute? done
2. check_deterministic_intent        -> greeting/promotion mute? done
3. context_payload = ContextBuilder.build_message_context(message)
4. constraint = check_notification_fatigue(daily_summary_context)
5. _throttle_before_llm_call()       # sleeps 20.0s BEFORE every LLM request
6. decision = LLMService.route_message(context_payload, constraint)
```

### Throttling

`_LLM_THROTTLE_SECONDS = 20.0`. `_throttle_before_llm_call` sleeps **before every
message that reaches the LLM** and is **never called for guardrail short-circuits**.
In the current dataset this means exactly 91 sleeps of 20.0s (~30 minutes baseline)
plus API latency and retry backoffs. This keeps the batch comfortably below per-minute
rate ceilings across all providers.

> Design note: the throttle is per-message, not per-attempt. Within one message the
> router rotates through keys *instantly* on 429s (as the spec requires "instant
> catch/rotate/escalate"), while `with_retry` adds 2s sleeps between whole-chain
> retries. This maximizes throughput while guaranteeing a settled pacing.

### `process_all_messages`

Loops all 110 messages, logs progress every 10 and on the last, and returns the
decision list.

---

## 9. Utilities

### `code/utils/decorators.py` — `with_retry`

A generic, typed retry decorator (`P = ParamSpec`, `R = TypeVar`). It calls the
wrapped function up to `max_retries` times, sleeping `delay_seconds` between attempts,
logging each retry, and re-raising after the final attempt. Used by:
- `DataService._read_csv_safe` / `MediaService._read_csv_safe` (transient IO errors);
- `LLMService._route_with_llm` (whole-chain retry before the digest fallback).

### `code/utils/media_encoder.py` — `build_media_content_parts`

Converts a local media file into OpenAI-compatible content parts:
- Images → `[{"type": "image_url", "image_url": {"url": "data:<mime>;base64,..."}}]`
  (MIME from extension: jpg/jpeg/png/webp/gif/bmp).
- Audio → `[{"type": "input_audio", "input_audio": {"data": "<base64>", "format": ...}}]`
  (wav/mp3/aac/opus/ogg/webm).
- Missing/unsupported/unreadable files → `[]`, so callers degrade to a text-only
  prompt instead of failing the request.

### `code/utils/exporter.py` — `export_predictions_to_csv`

Writes `output.csv` with the **exact required columns in the exact required order**:

```python
_OUTPUT_COLUMNS = ["message_id", "action", "message_type", "reason",
                   "confidence", "evidence_message_ids"]
```

- Enums are rendered as raw strings (`.value`).
- Before writing, it cross-checks the decisions against the expected `message_id`
  list and logs warnings for any **missing** or **duplicated** predictions.
- Creates parent directories as needed.

### `code/utils/logger.py` & `code/utils/exceptions.py`

- `setup_logging` configures the root logger once with a console handler and an
  optional 5 MB rotating file handler; `get_logger` returns named module loggers.
- `DataLoadError` is the single custom exception type for dataset/media failures.
- No secrets are ever logged; keys appear in code only via config pools.

---

## 10. The Complete Runtime Flow (end to end)

Invoke with `python code/main.py` (from the repo root).

### Phase A — Startup & validation

1. `setup_logging()` configures logging; `get_logger("message_router.main")` grabs the
   module logger.
2. `Config()` loads environment + `.env`:
   - key pools parsed via `NoDecode` + comma-split validators;
   - legacy singular keys merged into pools;
   - fail-fast validators run (non-empty chain, at least one key pool, dataset paths
     exist).
   On failure → log + `SystemExit(1)`.

### Phase B — Guarded data loading

3. `DataService(config).load_datasets()` reads the six context CSVs; wrapped in
   `DataLoadError` → clean exit.
4. `MediaService(config).load_metadata()` reads `images.csv` and `voice_notes.csv`;
   wrapped → clean exit.
5. `data_service.get_all_incoming_messages()` eagerly loads and validates all 110
   messages (cached); wrapped → clean exit.

### Phase C — Composition root

6. Services are wired with explicit constructor injection:
   ```
   context_builder = ContextBuilder(data_service, media_service)
   guardrail_service = GuardrailService()
   llm_service = LLMService(config)
   orchestrator = Orchestrator(data_service, guardrail_service,
                               context_builder, llm_service)
   ```

### Phase D — Routing loop

7. `orchestrator.process_all_messages()` iterates the 110 messages. For each:
   a. Guardrails short-circuit obvious cases (scams, muted groups, greetings,
      promotions) — 19 messages here need no API call.
   b. `ContextBuilder` assembles the personalized JSON payload.
   c. Fatigue constraint is computed from the daily summary.
   d. `_throttle_before_llm_call()` sleeps 20.0s.
   e. `LLMService.route_message` selects the modality chain, builds the prompt,
      rotates through providers/keys/models until success, retrying the whole chain
      up to 3× before falling back to the conservative digest.

### Phase E — Export

8. `expected_message_ids` are re-read from the cache.
9. `export_predictions_to_csv` writes one row per message to `dataset/output.csv` in
   the exact required column order, logging any coverage gaps.
10. `logger.info` confirms the row count.

---

## 11. Error Handling & Fault Tolerance Summary

| Failure | Where handled | Result |
|---|---|---|
| 429 / quota (any provider) | `ProviderRotationRouter` + `is_rate_limit_error` | rotate to next key instantly |
| OpenRouter image error (any type) | `_escalate_on_any_error` break | escalate to Gemini |
| Non-429 on text chain (e.g. 400/401/403) | router fast-fail | re-raise, then `with_retry` |
| Whole chain exhausted | `@with_retry(3)` on `_route_with_llm` | retry ×3, then fallback |
| Fallback | `route_message` catch-all | **digest**, confidence 0.3 |
| LLM returns malformed JSON / invalid enums | `parse_routing_decision` | normalize enums; raise → rotation → fallback |
| LLM returns bad confidence | `_clamp_confidence` | clamp/default to 0.5, keep decision |
| Missing media file | `MediaService.get_media_path` | return `None`, text-only degradation |
| Missing/unreadable CSV at startup | `main.py` guarded loads | log + `SystemExit(1)` |

---

## 12. Key Design Decisions (SOLID Mapping)

| Principle | Where |
|---|---|
| **Single Responsibility** | `Orchestrator` (flow + throttle), `GuardrailService` (rules), `ContextBuilder` (payloads), `LLMService` (chains + fallback), `ProviderRotationRouter` (rotation), `DataService`/`MediaService` (I/O) |
| **Open/Closed** | New provider = new `ProviderAdapter` subclass; router/service unchanged |
| **Dependency Inversion** | Router depends on the `ProviderAdapter` ABC, never on concrete SDKs |
| **Interface Segregation** | `ProviderAdapter` exposes exactly one method plus `candidate_specs` |
| **Composition Root** | `main.py` owns all wiring; classes receive dependencies via constructors |

Performance posture: **strict pacing over parallelism**. The batch is synchronous and
single-threaded with a deterministic 20.0s pre-request throttle — deliberately trading
wall-clock time for guaranteed safety against per-minute rate limits, which is the
correct trade-off for a hackathon submission that must not fail mid-run.
