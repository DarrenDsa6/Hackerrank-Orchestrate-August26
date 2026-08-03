# HackerRank Orchestrate

Starter repository for the **HackerRank Orchestrate** 24-hour hackathon.

## Message Notification Router

Build an AI-powered system for WhatsApp that 
 decides which messages deserve immediate attention, which should wait, and which should be muted.

The system must reason over multimodal messages, including text messages, image posters/screenshots, and voice notes.

WhatsApp is noisy. A user can receive family chats, society notices, school updates, co-worker messages, business account promotions, image posters, voice notes, and scams in the same message stream. Treating every message the same creates two bad outcomes: important messages get missed, and unwanted or risky messages interrupt the user.

Read [`problem_statement.md`](./problem_statement.md) for the full task spec, input/output schema, allowed values, and submission format.

---

## Repository Layout

```text
.
├── AGENTS.md                         # Rules for AI coding tools + transcript logging
├── problem_statement.md              # Full challenge statement
├── README.md                         # You are here
└── dataset/
    ├── messages.csv                  # Messages to route
    ├── output.csv                    # Blank submission template
    ├── sample_messages.csv           # Solved examples
    ├── users.csv                     # User notification behavior
    ├── groups.csv                    # Group metadata
    ├── group_members.csv             # User-group relationships
    ├── business_accounts.csv         # Business sender metadata
    ├── user_business_history.csv     # User-business history
    ├── message_history.csv           # Historical messages
    ├── message_events.csv            # User reactions to historical messages
    ├── images.csv                    # Image IDs and media file paths
    ├── voice_notes.csv               # Voice note IDs and media file paths
    ├── daily_notification_summary.csv
    └── media/
        ├── images/
        └── audio/
```

---

## What You Need to Build

For every row in `dataset/messages.csv`, produce one row in `output.csv` with:

| Column | Meaning |
|---|---|
| `message_id` | Incoming message ID |
| `action` | One of `notify`, `digest`, or `mute` |
| `message_type` | Best-fit message category |
| `reason` | Short human-readable explanation |
| `confidence` | Number from `0` to `1` |
| `evidence_message_ids` | Historical message IDs used as evidence; write `none` if there is no useful evidence |

Your system should make personalized decisions using the provided message, user, group, business, media, and historical interaction data.
For image and voice-note messages, `images.csv` and `voice_notes.csv` only provide file paths; your system should inspect the media files themselves.

---

## Suggested Workflow

1. Inspect `dataset/sample_messages.csv` to understand the expected output format.
2. Load `dataset/messages.csv` and all relevant context files.
3. Build your routing system using any approach: LLMs, retrieval, rules, classifiers, agents, or hybrids.
4. Write predictions to `output.csv`.
5. Evaluate your approach on the solved sample rows before submitting.

You may use any language or runtime. Python, JavaScript, and TypeScript are all reasonable choices.

---

## Requirements

Your solution must:

- be runnable from the terminal
- read the provided files from `dataset/`
- produce a valid `output.csv`
- include one prediction for every `message_id` in `dataset/messages.csv`
- not use organizer-only files or hardcoded labels

If you use API keys or secrets, read them from environment variables. Never hardcode secrets in the repo.

---

## Evaluation

Your `output.csv` will be compared against hidden ground-truth labels.

The scoring will consider:

- correctness of `action`
- correctness of `message_type`
- usefulness and consistency of `reason`
- whether `evidence_message_ids` point to relevant historical messages
- reasonable confidence calibration

Strong systems will combine retrieval, structured metadata, behavioral history, safety checks, OCR/ASR handling, and contextual reasoning.

---

## Chat Transcript Logging

This repo includes an [`AGENTS.md`](./AGENTS.md) file for AI coding tools. It asks compatible tools to append conversation summaries to:

| Platform | Path |
|---|---|
| macOS / Linux | `$HOME/hackerrank_orchestrate_august26/log.txt` |
| Windows | `%USERPROFILE%\hackerrank_orchestrate_august26\log.txt` |

Upload this log as your chat transcript at submission time. Do not paste secrets into the chat.

---

## Submission

Submit the following files as instructed by HackerRank:

1. **Code zip**: full runnable solution, prompts/configs, README, and any evaluation files.
2. **Predictions CSV**: final `output.csv` for all rows in `dataset/messages.csv`.
3. **Chat transcript**: the `log.txt` described above.

Before submitting, confirm:

- `output.csv` has one row per row in `dataset/messages.csv`.
- `output.csv` has the exact required columns in the exact required order.
- Your runnable code and setup instructions are included in `code.zip`.

---

## Solution Setup & Run

This repository ships a complete Python solution in `code/`.

### Requirements

- Python 3.10+
- At least one of the following API key pools (comma-separated for multiple keys):
  - Groq: `GROQ_API_KEYS`
  - OpenRouter: `OPENROUTER_API_KEYS`
  - Google Gemini: `GEMINI_API_KEYS`

### Setup

```bash
python -m venv .venv
.venv/Scripts/activate        # Windows
source .venv/bin/activate     # macOS / Linux
pip install -r requirements.txt
```

Add your key pools to `.env` at the repo root (the app resolves `.env` from the repository root). Keys within a pool are comma-separated; the legacy singular variables (`GROQ_API_KEY`, `OPENROUTER_API_KEY`, `GEMINI_API_KEY`) are also accepted:

```text
GROQ_API_KEYS=your_key_1,your_key_2
OPENROUTER_API_KEYS=your_key_1
GEMINI_API_KEYS=your_key_1,your_key_2
GEMINI_MODEL_CHAIN=gemini-2.5-flash,gemini-2.5-flash-lite
```

`GEMINI_MODEL_CHAIN` is optional; it defines the priority-ordered Gemini model chain and is comma-separated. When unset it defaults to `gemini-2.5-flash-lite`.

### Run

```bash
python code/main.py
```

The pipeline:

1. Loads all datasets from `dataset/`.
2. Runs every row of `dataset/messages.csv` through deterministic guardrails (business scam URL checks, explicit group mutes, notification fatigue) plus a deterministic intent pre-classifier (short greetings, promotional spam) that short-circuit without the LLM.
3. Builds a rich, personalized context payload (user behavior, sender relationship, group status, business history, media, daily summary) and asks the router for a `notify` / `digest` / `mute` decision with structured JSON output.
4. Routes each message through an **exact, modality-based, multi-key rotation chain** with structured JSON output. The provider chain depends strictly on the message's modality:
   - **Text messages** → **Groq** first (`llama-3.3-70b-versatile`, `gpt-oss-20b`) across every `GROQ_API_KEYS` key, then **OpenRouter** (`nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free`) across every `OPENROUTER_API_KEYS` key, then **Gemini** (the `GEMINI_MODEL_CHAIN` priority chain, defaulting to `gemini-2.5-flash-lite`) across every `GEMINI_API_KEYS` key.
   - **Image messages** → **OpenRouter** first (`nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free`, `google/gemma-4-31b-it:free`) across every `OPENROUTER_API_KEYS` key, escalating to **Gemini** on *any* OpenRouter error (not just 429), then **Gemini** (native `genai.upload_file` uploads + data-URL `image_url` parts) across every `GEMINI_API_KEYS` key.
   - **Voice messages** → **Gemini only** (native `genai.upload_file` uploads + `input_audio` parts) across every `GEMINI_API_KEYS` key.
   On a rate-limit or quota error (429), the router logs a warning and rotates instantly to the next key. Image-mode OpenRouter escalates to Gemini on any failure; other providers re-raise non-429 errors immediately so they surface and retry.
5. Throttles strictly with a 20-second sleep **before every** LLM request in the orchestrator to stay below the API rate ceiling.
6. Writes one row per message to `dataset/output.csv` with columns
   `message_id,action,message_type,reason,confidence,evidence_message_ids`.

The router degrades gracefully: if every provider, key, and model in the chain fails after retries, a safe `digest` fallback is produced so every message still gets a row.

### Repackaging

```bash
python package_submission.py
```

creates `code.zip` containing `code/`, `requirements.txt`, and `README.md`.
