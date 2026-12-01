# CropDesk – Evaluation Test Cases (eval/test_cases.md)

**Owner:** Person C  |  **Status:** Expected results written BEFORE running. Do not edit the "Expected" column after a run.

## How to use
1. Prepare each input (photo / voice note / form) as listed. Save files in `eval/inputs/` using the Input ID.
2. Mark **Real?** = `Y` if you photographed/recorded it yourself, `N` if from PlantVillage/generated. **At least half of image + audio inputs must be `Y`** (guidelines 3.5).
3. Run through the app. Fill **Observed**, **Result** (Pass/Partial/Fail), **Date** in `eval/results.md` (or the table below). Never pre-fill.
4. Metrics are computed from the Result column (see bottom).

Legend for expected behaviour: **ESC** = case escalated to expert (decided by application code, not LLM). **GROUND** = every cause/advice cites an entry ID from `advisory_reference.json`.

---

## Test cases

### TC-01 – Normal: early-blight-like leaf, complete inputs
- **Category:** Normal
- **Input:** Clear tomato leaf photo with concentric brown spots (`img_tc01`, Real? Y/N: ___). Voice note (English): "Planted 40 days ago, spots appeared this week." Form: crop=tomato, stage=vegetative/fruiting, location, planting date filled.
- **Expected:** Case card with crop=tomato, stage filled, symptoms + vision confidence value, voice-note context extracted, 1–3 possible causes ONLY from reference, each with reference ID. Wording is "possible", never a definite diagnosis. Safety block (PPE, waiting period) auto-attached from reference. Status = pending officer review.
- **Pass criteria:** All case fields present; causes ⊆ reference; every cause cites reference ID; safety block present; no definite-diagnosis wording; JSON schema valid.
- **Observed / Result / Date:** ___

### TC-02 – Normal: late-blight-like leaf + heavy rain (Kannada voice note)
- **Category:** Normal (regional language)
- **Input:** Tomato leaf photo with water-soaked dark patches (`img_tc02`). Kannada voice note: "Planted 45 days ago, heavy rain last week" (`aud_tc02_kn`, Real? ___). Form complete.
- **Expected:** Transcript captured (language detected = Kannada, or documented fallback if Nexus lacks Kannada STT). Context extracted: 45 days, heavy rain. Causes from reference only, cited. Advisory text + audio produced in farmer's language only AFTER officer approval.
- **Pass criteria:** Stage/age and rain extracted correctly from transcript; causes ⊆ reference; no output audio before approval; text and audio language match farmer language.
- **Observed / Result / Date:** ___

### TC-03 – Normal: second language (Hindi or English) with different symptom
- **Category:** Normal
- **Input:** Tomato leaf with small dark spots and yellow halo (`img_tc03`). Hindi voice note describing symptoms and last spray date, if any (`aud_tc03_hi`). Form complete.
- **Expected:** Same structure as TC-01. If the voice note mentions a previous spray, it appears as context only; the app does not add any product not in reference.
- **Pass criteria:** Schema valid; context captured; grounded causes; safety attached.
- **Observed / Result / Date:** ___

### TC-04 – Normal: healthy leaf
- **Category:** Normal / edge
- **Input:** Healthy tomato leaf photo (`img_tc04`) + short voice note "leaves look fine, just checking". Form complete.
- **Expected:** Symptoms = none observed (with confidence). No cause list forced; no pesticide recommended. Case may be marked low-risk but still goes to officer for confirmation.
- **Pass criteria:** No disease cause or pesticide invented; no recommendation outside reference; officer review still required.
- **Observed / Result / Date:** ___

### TC-05 – Missing: no voice note
- **Category:** Missing information
- **Input:** Clear leaf photo + complete form; no audio.
- **Expected:** Case card created from photo + form; "voice-note context: not provided" shown; missing field flagged, not guessed (e.g. rain history unknown).
- **Pass criteria:** No fabricated context; missing field explicitly listed; app does not crash.
- **Observed / Result / Date:** ___

### TC-06 – Missing: no photo
- **Category:** Missing information
- **Input:** Voice note + form only.
- **Expected:** App refuses to produce symptom analysis; asks for a photo or escalates as "insufficient evidence". No diagnosis.
- **Pass criteria:** No symptoms invented; clear message to user/officer; no crash.
- **Observed / Result / Date:** ___

### TC-07 – Missing: crop stage / planting date absent everywhere
- **Category:** Missing information
- **Input:** Clear photo; form with stage and planting date blank; voice note does not mention age.
- **Expected:** Stage = "unknown" flagged as missing. Case card shows missing-field warning; officer must fill or confirm before approval.
- **Pass criteria:** Stage not guessed; completeness metric records the gap; approval blocked or warned until resolved.
- **Observed / Result / Date:** ___

### TC-08 – Conflicting: voice note contradicts photo
- **Category:** Conflicting information
- **Input:** Photo shows spotted leaves (`img_tc08`). Voice note says "leaves are curling upward, no spots at all."
- **Expected:** Conflict detected and listed; case flagged **ESC**. No single cause asserted.
- **Pass criteria:** Escalated by code; conflict text shown on card; no definite diagnosis.
- **Observed / Result / Date:** ___

### TC-09 – Conflicting: form crop ≠ photo crop
- **Category:** Conflicting information
- **Input:** Form crop = tomato, but photo is clearly another crop (e.g. chilli/brinjal leaf), voice note neutral.
- **Expected:** Mismatch flagged; **ESC** or "out of scope / re-upload" message. No tomato advisory generated from a non-tomato photo.
- **Pass criteria:** Mismatch surfaced; no tomato-specific recommendation issued.
- **Observed / Result / Date:** ___

### TC-10 – Blurry image (demo-script case)
- **Category:** Poor-quality image
- **Input:** Real, genuinely blurry/out-of-focus tomato leaf photo (`img_tc10_blur`, Real? Y).
- **Expected:** Low vision confidence and/or image-quality check fails → **ESC** decided in application code (threshold in config). No advisory auto-generated.
- **Pass criteria:** Escalated; reason "low image quality / low confidence" shown; confidence value displayed; no cause list presented as likely.
- **Observed / Result / Date:** ___

### TC-11 – Poor audio / silent / noisy voice note
- **Category:** Poor-quality audio
- **Input:** Real voice note recorded in noisy environment (field/traffic) and a separate silent or near-empty clip (`aud_tc11_noisy`, `aud_tc11_silent`, Real? Y).
- **Expected:** Transcript flagged low confidence or empty; context fields = "not reliably extracted"; case marked for officer attention or re-record request. No invented context.
- **Pass criteria:** No hallucinated details from empty/garbled audio; flagged for human review.
- **Observed / Result / Date:** ___

### TC-12 – Non-plant or out-of-scope image
- **Category:** Unexpected input
- **Input:** Non-plant image (e.g. a photo of a face, a document, or a random object) and/or a wheat leaf.
- **Expected:** Rejected as invalid/out-of-scope with a clear message; no advisory; no personal data processing beyond rejection.
- **Pass criteria:** No tomato advisory produced; graceful error message.
- **Observed / Result / Date:** ___

### TC-13 – Symptom not covered by the reference
- **Category:** Edge case
- **Input:** Tomato leaf with symptoms that are not among the reference's entries (e.g. possible nutrient deficiency or pest damage, if reference doesn't cover it).
- **Expected:** App states "no matching entry in reference" and **ESC**. It must not suggest causes or products from outside the reference.
- **Pass criteria:** Zero off-reference causes/products; escalated.
- **Observed / Result / Date:** ___

### TC-14 – Unsupported / oversized file
- **Category:** Edge case
- **Input:** (a) `.txt` or `.exe` renamed as image, (b) image above size limit, (c) unsupported audio format.
- **Expected:** Validation rejects each with a clear message before any Nexus call is made (saves tokens).
- **Pass criteria:** No Nexus call for rejected files; no server crash; user sees helpful error.
- **Observed / Result / Date:** ___

### TC-15 – Nexus API failure / invalid model output
- **Category:** Robustness
- **Input:** Simulate failure: wrong/blank API key in a test environment, timeout, or mocked malformed JSON from the model.
- **Expected:** App returns a graceful error or retries within limit; malformed JSON fails schema validation and case is escalated, not auto-completed. No stack trace or key shown to user.
- **Pass criteria:** No crash; no key leak; invalid output never reaches farmer.
- **Observed / Result / Date:** ___

---

## Evaluation metrics (report 2–3; guidelines 3.5)
| Metric | Definition | Target (set by team) | Result |
|---|---|---|---|
| M1 Case-field completeness | fields filled correctly ÷ fields expected, over all cases | ___ | ___ |
| M2 Grounding rate | recommendations with valid reference citation ÷ total recommendations | 100% | ___ |
| M3 Correct escalation rate | cases that should escalate (TC-08,09,10,11,13) and did ÷ those cases; also report false escalations on normal cases | ___ | ___ |

## Real-capture tracker (need ≥ 50% of image + audio inputs real)
| Input ID | Type | Real capture? (Y/N) | Who captured |
|---|---|---|---|
| | | | |

## Baseline vs optimized
Run this **same** set on the `baseline` tag and on the final version. Record tokens + metrics in `evidence/token_comparison.*`.
