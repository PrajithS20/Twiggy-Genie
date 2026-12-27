"""Authenticated Azure speech with a primary resource and an optional standby."""

import asyncio
import io
import logging
import os
import re
import time
import wave
from typing import Literal
from xml.sax.saxutils import escape

import httpx
from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field

from .auth import UserID

router = APIRouter(prefix="/api")
logger = logging.getLogger(__name__)
VOICE = "en-IN-NeerjaIndicNeural"
UNAVAILABLE = "Genie’s voice is temporarily unavailable."
GREETINGS = {
    "en": "Hi, it’s Genie! What are you in the mood for today?",
    "hi": "नमस्ते, मैं जीनी हूँ। आज आप क्या खाना चाहेंगे?",
    "hinglish": "Hi, मैं जीनी हूँ। आज क्या खाने का मन है?",
}
greeting_audio: dict[str, bytes] = {}
greeting_lock = asyncio.Lock()
cooldowns: dict[str, float] = {}


class Speech(BaseModel):
    text: str = Field(min_length=1, max_length=1200, pattern=r"\S")
    language: Literal["en", "hi", "hinglish"] = "en"


def markup(body: Speech) -> bytes:
    locale = "hi-IN" if body.language == "hi" else "en-IN"
    spoken = escape(body.text)
    if body.language != "en":
        # Keep English menu names and Hindi phrases in their respective accents.
        spoken = re.sub(
            r"[\u0900-\u097f]+(?:\s+[\u0900-\u097f]+)*"
            if locale == "en-IN"
            else r"[a-zA-Z]+(?:[ -][a-zA-Z]+)*",
            lambda match: (
                f'<lang xml:lang="{"hi-IN" if locale == "en-IN" else "en-IN"}">{match[0]}</lang>'
            ),
            spoken,
        )
    return (
        f'<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="{locale}">'
        f'<voice name="{VOICE}">{spoken}</voice></speak>'
    ).encode()


async def generate(body: Speech) -> bytes:
    content = markup(body)
    async with httpx.AsyncClient(timeout=httpx.Timeout(12, connect=4)) as client:
        for suffix in ("", "_BACKUP"):
            key = os.getenv(f"AZURE_SPEECH{suffix}_KEY")
            region = os.getenv(f"AZURE_SPEECH{suffix}_REGION", "").strip().lower()
            if not key or not re.fullmatch(r"[a-z0-9]+", region):
                continue
            if cooldowns.get(suffix, 0) > time.monotonic():
                continue
            try:
                result = await client.post(
                    f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1",
                    headers={
                        "Ocp-Apim-Subscription-Key": key,
                        "Content-Type": "application/ssml+xml",
                        "X-Microsoft-OutputFormat": "riff-24khz-16bit-mono-pcm",
                        "User-Agent": "TwiggyGenie",
                    },
                    content=content,
                )
                if result.status_code == 400:
                    break
                result.raise_for_status()
                with wave.open(io.BytesIO(result.content)) as audio:
                    if not audio.getnframes() or not audio.readframes(1):
                        raise ValueError("Empty speech")
                return result.content
            except httpx.HTTPStatusError as error:
                status = error.response.status_code
                delay = 60 if status == 429 else 15
                retry = error.response.headers.get("Retry-After", "")
                if retry.isdecimal() and len(retry) < 10:
                    delay = max(delay, int(retry))
                logger.warning("Azure speech %s returned %s", suffix or "primary", status)
            except (httpx.TransportError, wave.Error, EOFError, ValueError) as error:
                logger.warning(
                    "Azure speech %s failed (%s)", suffix or "primary", type(error).__name__
                )
                delay = 15
            cooldowns[suffix] = time.monotonic() + delay
    raise HTTPException(503, UNAVAILABLE)


@router.post("/speech", response_class=Response)
async def speech(body: Speech, user: UserID):
    if body.text == GREETINGS[body.language]:
        async with greeting_lock:
            if body.language not in greeting_audio:
                greeting_audio[body.language] = await generate(body)
            clip = greeting_audio[body.language]
    else:
        clip = await generate(body)
    return Response(clip, media_type="audio/wav", headers={"Cache-Control": "no-store"})
