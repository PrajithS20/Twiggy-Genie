import base64
import io
import wave

import httpx
from conftest import token


def test_speech_returns_playable_wav(client, profile, monkeypatch):
    headers = token(client, profile)
    monkeypatch.setenv("GEMINI_API_KEY", "test-only")
    pcm = b"\x01\x00" * 12

    async def generate(self, url, **kwargs):
        assert "gemini-3.1-flash-tts-preview:generateContent" in url
        assert kwargs["headers"]["x-goog-api-key"] == "test-only"
        assert kwargs["json"]["generationConfig"]["responseModalities"] == ["AUDIO"]
        voice = kwargs["json"]["generationConfig"]["speechConfig"]["voiceConfig"]
        assert voice["prebuiltVoiceConfig"]["voiceName"] == "Kore"
        data = {
            "data": base64.b64encode(pcm).decode(),
            "mimeType": "audio/l16; rate=24000; channels=1",
        }
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "candidates": [{"content": {"parts": [{"inlineData": data}]}}],
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", generate)
    response = client.post("/api/speech", headers=headers, json={"text": "How about a dosa?"})
    assert response.status_code == 200
    with wave.open(io.BytesIO(response.content), "rb") as audio:
        assert audio.getframerate() == 24000
        assert audio.readframes(12) == pcm


def test_speech_requires_token_and_reports_unavailability(client, profile, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    body = {"text": "What are you in the mood for?"}
    assert client.post("/api/speech", json=body).status_code == 401
    assert client.post("/api/speech", headers=token(client, profile), json=body).status_code == 503
