import io
import wave
from xml.etree import ElementTree

import httpx
import pytest
from conftest import token

from twiggy import voice


@pytest.fixture
def resources(monkeypatch):
    for suffix, region in (("", "eastasia"), ("_BACKUP", "southindia")):
        monkeypatch.setenv(f"AZURE_SPEECH{suffix}_KEY", "test" + suffix)
        monkeypatch.setenv(f"AZURE_SPEECH{suffix}_REGION", region)
    monkeypatch.setattr(voice, "greeting_audio", {})
    monkeypatch.setattr(voice, "cooldowns", {})
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as audio:
        audio.setparams((1, 2, 24000, 0, "NONE", ""))
        audio.writeframes(b"\x01\x00" * 12)
    return buffer.getvalue()


@pytest.mark.parametrize("language", ["en", "hi", "hinglish"])
def test_greeting_is_cached_per_language(client, profile, monkeypatch, resources, language):
    calls = []

    async def generate(self, url, **kwargs):
        calls.append(url)
        assert kwargs["headers"]["Ocp-Apim-Subscription-Key"] == "test"
        xml = ElementTree.fromstring(kwargs["content"])
        assert xml[0].attrib["name"] == "en-IN-NeerjaIndicNeural"
        assert "".join(xml.itertext()) == voice.GREETINGS[language]
        return httpx.Response(200, request=httpx.Request("POST", url), content=resources)

    monkeypatch.setattr(httpx.AsyncClient, "post", generate)
    body = {"text": voice.GREETINGS[language], "language": language}
    for _ in range(2):
        response = client.post("/api/speech", headers=token(client, profile), json=body)
        assert response.status_code == 200
        assert response.content == resources
    assert len(calls) == 1


@pytest.mark.parametrize("failure", [429, 503, "timeout"])
def test_standby_and_return_to_primary(client, profile, monkeypatch, resources, failure):
    calls = []
    clock = [10.0]
    monkeypatch.setattr(voice, "time", type("Clock", (), {"monotonic": lambda: clock[0]}))

    async def generate(self, url, **kwargs):
        calls.append(kwargs["headers"]["Ocp-Apim-Subscription-Key"])
        request = httpx.Request("POST", url)
        if len(calls) == 1:
            if failure == "timeout":
                raise httpx.ReadTimeout("test")
            return httpx.Response(failure, request=request, headers={"Retry-After": "90"})
        return httpx.Response(200, request=request, content=resources)

    monkeypatch.setattr(httpx.AsyncClient, "post", generate)
    headers = token(client, profile)
    for moment in (10, 20, 110):
        clock[0] = moment
        response = client.post(
            "/api/speech", headers=headers, json={"text": "Your order is ready."}
        )
        assert response.status_code == 200
    assert calls == ["test", "test_BACKUP", "test_BACKUP", "test"]


def test_both_unavailable_and_markup_escaped(client, profile, monkeypatch, resources):
    calls = []

    async def generate(self, url, **kwargs):
        calls.append(url)
        xml = ElementTree.fromstring(kwargs["content"])
        assert "".join(xml.itertext()) == "Dosa & <break/>"
        assert len(xml[0]) == 0
        return httpx.Response(503, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx.AsyncClient, "post", generate)
    headers = token(client, profile)
    body = {"text": "Dosa & <break/>"}
    assert client.post("/api/speech", headers=headers, json=body).status_code == 503
    assert len(calls) == 2
    assert client.get("/api/cart", headers=headers).status_code == 200


def test_speech_requires_token_and_reports_unavailability(client, profile, monkeypatch):
    for suffix in ("", "_BACKUP"):
        monkeypatch.delenv(f"AZURE_SPEECH{suffix}_KEY", raising=False)
    body = {"text": "What are you in the mood for?"}
    assert client.post("/api/speech", json=body).status_code == 401
    assert client.post("/api/speech", headers=token(client, profile), json=body).status_code == 503
