"""Approved advisory -> speech via Nexus text-to-speech, cached per advisory version."""
from __future__ import annotations

from app.core.config import Settings
from app.nexus.client import NexusClient, NexusError
from app.schemas.enums import AudioStatus
from app.schemas.v1 import ApprovedAdvisory, AudioGenerationResponse
from app.services.media_store import MediaStore

MAX_TTS_CHARS = 2900  # Polly limit is 3000 characters per request


async def generate_advisory_audio(case_id: str, approved: ApprovedAdvisory, nexus: NexusClient,
                                  media: MediaStore, settings: Settings) -> AudioGenerationResponse:
    adv = approved.advisory
    kind = f"advisory_audio_v{adv.version}"
    base = dict(case_id=case_id, language=adv.language, advisory_version=adv.version)
    ref = f"/api/v1/public/cases/{case_id}/advisory-audio/file?v={adv.version}"

    cached = media.load(case_id, kind)
    if cached:
        return AudioGenerationResponse(status=AudioStatus.GENERATED, media_type=cached[1], audio_ref=ref, **base)
    if not settings.configured()["text_to_speech"]:
        return AudioGenerationResponse(status=AudioStatus.NOT_CONFIGURED, error="Text-to-speech is not configured.", **base)

    spoken = " ".join([adv.text, *adv.safety_instructions]).strip()  # safety text is always spoken too
    if len(spoken) > MAX_TTS_CHARS:
        return AudioGenerationResponse(status=AudioStatus.FAILED, error="The advisory is too long to read aloud.", **base)
    try:
        audio = await nexus.synthesize(spoken, adv.language)
    except NexusError as e:
        if e.code == "NEXUS_UNSUPPORTED_LANGUAGE":
            return AudioGenerationResponse(status=AudioStatus.UNSUPPORTED_LANGUAGE,
                                           error="Audio is not available in this language.", **base)
        return AudioGenerationResponse(status=AudioStatus.FAILED, error="Audio could not be generated right now.", **base)
    media.save(case_id, kind, audio.audio, audio.mime)
    return AudioGenerationResponse(status=AudioStatus.GENERATED, media_type=audio.mime, audio_ref=ref, **base)
