# AI_USAGE.md

Record of AI use in the CropDesk project, based only on the repository contents and statements provided by Person C. This document does not attribute work to teammates without their own confirmation.

## 1. AI inside the product (runtime)

The project design documents list the following intended model options. These are design references, not proof that every provider/model was used in a live run.

| Purpose | Model/provider noted in project | Notes |
|---|---|---|
| Vision (symptoms from photo) | `claude-haiku-5-5` / `gpt-6-luna` | Final selection is not established by the supplied evidence. |
| Speech-to-text | `whisper-1` | Kannada transcription quality requires validation. |
| Context extraction | `nova-micro` / `llama3-8b-instruct` | Final selection is not established by the supplied evidence. |
| Text-to-speech | `polly-standard` | Hindi Kajal and English Joanna samples are present; no Kannada voice is documented. |

Deterministic code also handles blur checks, scoring, escalation, reference-based product/dose/safety text and the approval gate, as described in `DESIGN.md`.

## 2. AI tools used to build the project

| Person / role | Tool information supported by supplied materials | Work described | Evidence / limitation |
|---|---|---|---|
| Person C (Ayushi) | ChatGPT (OpenAI) and Claude (Anthropic) | ChatGPT assistance for Person C documentation, evaluation wording, reference templates and workflow guidance. Claude assistance for repository review, offline evaluation documentation/tooling and the later backend error-message/logging changes. | Session summaries are in `evidence/ai_conversations/`. They are summaries, not raw exports. |
| Gagandeep | AI assistance is explicitly mentioned in `data/symptom_vocabulary.json`. | Symptom vocabulary drafting. | Specific tool, date and raw conversation are not identified in the supplied materials. |
| Chhaya Prakash | Not identified in the supplied materials. | No task/tool attribution is made here. | Not documented. |
| Other backend/frontend contributors | Not identified in the supplied materials. | No task/tool attribution is made here. | Not documented. |

## 3. Person C evaluation work and reported results

- The offline evaluation harness runs TC-01..15 and INJ-01..10 through application code with scripted model replies. It does not make live Nexus calls.
- The earlier Claude report stated that the existing backend suite passed: **223 passed**.
- The earlier offline evaluation results are explicitly offline/scripted and are not live model results.
- The later Claude report stated that the 223 existing backend tests passed again after the backend error-handling/logging changes.
- The later report stated that TC-01..TC-15 and INJ-01..INJ-10 were not run after those changes.

## 4. Backend error-handling changes reported by Claude (2026-12-03)

Claude reported changes under `backend-ai/app/` for neutral farmer-facing messages on model-call failures and diagnostic logging of HTTP status/provider error details with secret redaction. The detailed file list and verification caveats are in `evidence/ai_conversations/2026-12-03_personC_backend_fixes_summary.md`.

These changes are recorded from Claude's report; the 223-test result has not been independently rerun during this documentation pass.

## 5. Reference-data integrity

- `data/advisory_reference.json` contains template entries. They are not represented as verified agronomic recommendations.
- Products, doses, waiting periods and safety instructions must not be treated as verified until checked against the official source by a qualified human reviewer.
- No AI-generated agronomic detail is being presented as verified advice in this documentation.

## 6. Evidence and privacy

- The repository contains offline evaluation evidence, sample text-to-speech audio and model-availability screenshots. The evidence index describes what each item does and does not prove.
- The supplied materials do not establish whether every teammate shared personal/farmer data with an AI tool. No claim is made on their behalf.
- The API key is expected to remain in the local backend `.env` file, which must not be committed or included in shared ZIPs.
