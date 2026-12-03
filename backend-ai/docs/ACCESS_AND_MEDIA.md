# Staff sign-in, case list, media and farmer routes

## Env (see .env.example; real values only in your local .env)
AUTH_SECRET (16+ random chars), OFFICER_USERNAME / OFFICER_PASSWORD, EXPERT_USERNAME / EXPERT_PASSWORD (optional),
MEDIA_STORAGE_DIR (default ./var/media, add `var/` to .gitignore), PUBLIC_SUBMIT_LIMIT_PER_HOUR, PUBLIC_AUDIO_LIMIT_PER_HOUR.
Sign-in is off (503) until AUTH_SECRET and at least one user are set.

## Endpoints
| Route | Who | Notes |
|---|---|---|
| POST /api/v1/auth/login | anyone | {username, password} -> {access_token, token_type, expires_in, role}; 5 failures per IP lock out for 5 min |
| GET /api/v1/cases?status=&limit= | staff | list of CaseAnalysisResponse, newest first |
| GET /api/v1/cases/{id}/image, /audio | staff | stored upload bytes, no-store |
| POST /api/v1/public/cases | farmer | multipart payload+image(+audio), same body as /cases/analyze; idempotent by client_request_id; rate limited |
| GET /api/v1/public/cases/{id}/status | farmer | status, needs_from_farmer, and the advisory ONLY when APPROVED (no reviewer id, notes or citations) |
| POST /api/v1/public/cases/{id}/advisory-audio | farmer | 409 unless APPROVED; Polly voice by language; cached per advisory version; Kannada -> UNSUPPORTED_LANGUAGE |
| GET /api/v1/public/cases/{id}/advisory-audio/file?v=N | farmer | the audio bytes for the current approved version |

## Plugging in the analysis pipeline (Gagandeep)
Implement `app.services.analysis_port.Analyzer.analyze(req, image, image_mime, audio, audio_mime, correlation_id) -> CaseRecord`
and pass it: `create_app(..., analyzer=MyAnalyzer(...))` (or set `app.state.analyzer`). Do not save inside it: the route saves the
record and the media. `POST /public/cases` then works end to end. Use the same analyzer in `/cases/analyze` in v1.py.
Set `record.analysis.farm.farmer_language`, escalation reasons with `needs_from_farmer`, and `proposed_advisory` as usual.

## Known limits
- InMemoryCaseRepository and FileMediaStore lose data on restart / redeploy. For deployment implement CaseRepository.list_all and a persistent store (SQLite or Postgres) and use a volume for media.
- Rate limits are per process and per client IP (behind a proxy the IP is the proxy's).
- A case id is a 48-bit random capability for the farmer status page; there is no farmer login.
