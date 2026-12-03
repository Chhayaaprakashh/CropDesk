# Evidence index

Only real artefacts are listed as present. Anything marked MISSING still has to be produced by a person with the running app, real inputs or a Nexus key.
Files marked OFFLINE came from `eval/run_offline_eval.py`: real application code with a scripted stand-in for the AI models. They are not live results and not screenshots.

| Folder | Present | MISSING (needs a person) |
|---|---|---|
| `security/` | `offline_injection_run.txt` (OFFLINE, INJ-01..10) | Screenshots of INJ-01..10 against the running app; DevTools check (Network/Sources) that the API key is not in the browser; the fix + re-test record for any failure |
| `human_review/` | `offline_review_flow.txt` (OFFLINE, API-level: edit, stale approve, approve, reject, blocked approve, audit log) | Screenshots of the officer UI: case card, approve, edit, reject, escalate |
| `modalities/` | `english_Joanna.mp3`, `hindi_kajal.mp3` (real Nexus text-to-speech samples already in the repo) | Photo input, voice-note input and transcript screenshots from the running app; a recording of a Kannada STT result |
| `model_comparison/` | `Screenshot 2026-12-01 193123.png`, `Screenshot 2026-12-01 193302.png` (trivial model-availability probes) | The vision and context model comparison on the SAME test images/transcripts (quality, tokens, latency) and the final choice; `usage_summary.md` from `scripts/usage_summary.py` |
| `ai_conversations/` | `2026-12-03_personC_claude_session_summary.md` (summary, not a raw export) | Raw exports/screenshots of each team member's real AI chats referenced in `AI_USAGE.md` |
| `token_comparison.md` | Prompt-size proxy only (measured) | Live baseline vs optimized Nexus token and latency numbers |
