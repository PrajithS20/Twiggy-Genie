"""Generate optional audio for short Genie replies."""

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


class Speech(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_LENGTH, pattern=r"\S")


@router.post("/speech", response_class=Response)
async def speech(body: Speech, user: UserID):
    key = os.getenv("GEMINI_API_KEY")
    if not key:
        raise HTTPException(503, UNAVAILABLE)
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(40, connect=5)) as client:
            result = await client.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent",
                headers={"x-goog-api-key": key},
                json={
                    "contents": [
                        {
                            "parts": [
                                {
                                    "text": (
                                        "Read the following as a friendly Indian English food ordering assistant. "
                                        "Sound relaxed and conversational, with natural pauses. Say only the quoted line.\n"
                                        + repr(body.text)
                                    )
                                }
                            ]
                        }
                    ],
                    "generationConfig": {
                        "responseModalities": ["AUDIO"],
                        "speechConfig": {
                            "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": VOICE}}
                        },
                    },
                },
            )
            result.raise_for_status()
        data = result.json()["candidates"][0]["content"]["parts"][0]["inlineData"]
        pcm = base64.b64decode(data["data"], validate=True)
        rate = re.search(r"\brate=(\d+)", data["mimeType"])
        if not data["mimeType"].lower().startswith("audio/l16") or not pcm or len(pcm) % 2:
            raise ValueError("Expected signed 16-bit PCM")
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as audio:
            audio.setparams((1, 2, int(rate[1]) if rate else 24000, 0, "NONE", ""))
            audio.writeframes(pcm)
    except (
        httpx.HTTPError,
        KeyError,
        IndexError,
        TypeError,
        ValueError,
        binascii.Error,
        wave.Error,
    ) as error:
        if isinstance(error, httpx.HTTPStatusError):
            logger.warning("Genie speech provider returned HTTP %s", error.response.status_code)
        else:
            logger.warning("Genie speech generation failed: %s", type(error).__name__)
        raise HTTPException(503, UNAVAILABLE) from None
    return Response(
        buffer.getvalue(), media_type="audio/wav", headers={"Cache-Control": "no-store"}
    )
