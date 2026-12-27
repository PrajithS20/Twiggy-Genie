"""Generate optional audio for short Genie replies."""

import asyncio
import base64
import binascii
import io
import logging
import os
import re
import wave

import httpx
from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field

from .auth import UserID

router = APIRouter(prefix="/api")
logger = logging.getLogger(__name__)
MODEL = "gemini-3.1-flash-tts-preview"
VOICE = "Kore"
MAX_LENGTH = 1200
UNAVAILABLE = "Genie’s voice is temporarily unavailable."
GREETING = "Hi, it’s Genie! What are you in the mood for today?"
greeting_audio: bytes | None = None
greeting_lock = asyncio.Lock()


class Speech(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_LENGTH, pattern=r"\S")


@router.post("/speech", response_class=Response)
async def speech(body: Speech, user: UserID):
    global greeting_audio
    key = os.getenv("GEMINI_API_KEY")
    if not key:
        raise HTTPException(503, UNAVAILABLE)
    try:
        if body.text == GREETING:
            async with greeting_lock:
                if greeting_audio is None:
                    greeting_audio = await generate(body.text, key)
                clip = greeting_audio
        else:
            clip = await generate(body.text, key)
    except (
        httpx.HTTPError,
        KeyError,
        IndexError,
        TypeError,
        ValueError,
        binascii.Error,
        wave.Error,
    ) as error:
        detail = (
            error.response.status_code
            if isinstance(error, httpx.HTTPStatusError)
            else type(error).__name__
        )
        logger.warning("Genie speech generation failed: %s", detail)
        raise HTTPException(503, UNAVAILABLE) from None
    return Response(clip, media_type="audio/wav", headers={"Cache-Control": "no-store"})


async def generate(line: str, key: str):
    async with httpx.AsyncClient(timeout=httpx.Timeout(18, connect=5)) as client:
        for attempt in range(2):
            try:
                data = await request_audio(client, line, key)
                pcm = base64.b64decode(data["data"], validate=True)
                rate = re.search(r"\brate=(\d+)", data["mimeType"])
                if not data["mimeType"].lower().startswith("audio/l16") or not pcm or len(pcm) % 2:
                    raise ValueError("Expected signed 16-bit PCM")
                buffer = io.BytesIO()
                with wave.open(buffer, "wb") as audio:
                    audio.setparams((1, 2, int(rate[1]) if rate else 24000, 0, "NONE", ""))
                    audio.writeframes(pcm)
                return buffer.getvalue()
            except httpx.HTTPStatusError as error:
                if attempt or error.response.status_code not in {429, 500, 502, 503, 504}:
                    raise
                retry_after = error.response.headers.get("Retry-After", "")
                if retry_after.isdigit() and int(retry_after) > 8:
                    raise
                await asyncio.sleep(max(3, int(retry_after)) if retry_after.isdigit() else 3)
                continue
            except (httpx.TransportError, KeyError, IndexError, TypeError, ValueError, wave.Error):
                if attempt:
                    raise
            await asyncio.sleep(1)


async def request_audio(client, line: str, key: str):
    result = await client.post(
        f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent",
        headers={"x-goog-api-key": key},
        json={
            "contents": [
                {
                    "parts": [
                        {
                            "text": (
                                "Use the same warm, relaxed Indian English speaking style for greetings "
                                "and order updates. Keep a steady, conversational pace and even energy. "
                                "Use short pauses and no dramatic changes in pitch. Say only the quoted line.\n"
                                + repr(line)
                            )
                        }
                    ]
                }
            ],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": VOICE}}},
            },
        },
    )
    result.raise_for_status()
    return result.json()["candidates"][0]["content"]["parts"][0]["inlineData"]
