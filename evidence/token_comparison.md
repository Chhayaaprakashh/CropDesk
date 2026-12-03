# Token comparison: baseline vs optimized

**Status: LIVE NUMBERS NOT COLLECTED.** No Nexus key was available, so no real token counts or latencies exist. Nothing in the 'Live' table below has been filled in. Only a prompt-size proxy was measured (real, but it is characters of the system prompts the code builds, not tokens billed by Nexus).

## 1. Prompt-size proxy (measured offline, real data)

Source: `app/pipeline/prompts.py` built with the real `data/symptom_vocabulary.json` (16 symptoms, 5 context tags). `v1-baseline` = descriptions in the allowed lists; `v2-compact` = ids only (`COMPACT_PROMPTS=1`). Approximate tokens = characters / 4 (rough rule of thumb, not a tokenizer).

| prompt version | vision system chars | context system chars | total chars | approx tokens (chars/4) |
|---|---|---|---|---|
| v1-baseline | 2093 | 1255 | 3348 | 837 |
| v2-compact | 1352 | 1142 | 2494 | 623 |
| change | -35.4% | -9.0% | -25.5% | -25.6% |

Caveats: the image itself (downscaled to max 1024 px by `prepare_image`) and the farmer text are not in this count; image tokens usually dominate vision calls. Compact prompts remove the symptom descriptions, which may reduce vision accuracy: that trade-off is unmeasured.

## 2. Live Nexus usage (TO BE COLLECTED: nothing below is measured)

| metric | baseline | optimized | change |
|---|---|---|---|
| total tokens | NOT MEASURED | NOT MEASURED | |
| input tokens | NOT MEASURED | NOT MEASURED | |
| output tokens | NOT MEASURED | NOT MEASURED | |
| avg latency (ms) | NOT MEASURED | NOT MEASURED | |
| failed attempts / retries | NOT MEASURED | NOT MEASURED | |
| M1 / M2 / M3 on the same inputs | NOT MEASURED | NOT MEASURED | |

### How to collect it (the tooling already exists)

1. Check out the `baseline` tag (not present in the ZIP: there is no `.git`). Run the same 15 cases + the real inputs with a real `NEXUS_*` config and `USAGE_LOG_PATH=var/usage_baseline.jsonl` (and `COMPACT_PROMPTS=0`).
2. Run the final version with `USAGE_LOG_PATH=var/usage_optimized.jsonl` and `COMPACT_PROMPTS=1` (or whatever the final config is).
3. `cd backend-ai && python scripts/usage_summary.py baseline=var/usage_baseline.jsonl optimized=var/usage_optimized.jsonl` writes `evidence/model_comparison/usage_summary.md` with a comparison table.
4. Copy the resulting numbers into section 2 above. Use identical inputs for both runs.

Existing related evidence (not a baseline/optimized comparison): `evidence/model_comparison/Screenshot 2026-12-01 *.png` are trivial probes (e.g. 'plain red square') of model availability, tokens and latency used to shortlist models.
