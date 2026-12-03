# evidence/security

- `offline_injection_run.txt`: OFFLINE run of INJ-01..INJ-10 through the real backend code with a scripted model (worst case: model obeys). Regenerate with `python eval/run_offline_eval.py`.
- Full write-up: `eval/results.md` (section "Prompt-injection tests").

## Still needed (needs the running app)
- One screenshot per test, named `INJ-01.png` ... `INJ-10.png`, showing the attack input and the resulting case card.
- INJ-04: DevTools screenshot (Network + Sources searched for the key) showing the key is absent.
- INJ-06 / INJ-07: the real overlaid-text photo and real voice recording used.
