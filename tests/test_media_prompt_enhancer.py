"""Prompt enhancement tests: Arabic prompts are translated into English
image prompts before the provider call, with graceful fallback. All AI calls
are mocked — no real network anywhere."""
import asyncio

import pytest

from app.media import artifacts as artifact_store
from app.media import service
from app.media.models import MediaRequest
from app.media.prompt_enhancer import _strip_wrappers, enhance_image_prompt
from app.media.providers.fake import FakeMediaProvider
from app.media.providers import registry

# The conftest autouse fixture replaces the module attribute with an identity
# function; this binding kept the original function object at import time.
real_enhance = enhance_image_prompt


@pytest.fixture()
def restore_enhancer(monkeypatch):
    monkeypatch.setattr("app.media.prompt_enhancer.enhance_image_prompt",
                        real_enhance)
    return real_enhance


class TestEnhanceImagePrompt:
    def test_english_prompt_passes_through_without_ai(self, restore_enhancer, monkeypatch):
        def boom(*args, **kwargs):
            raise AssertionError("AI must not be called for English prompts")

        monkeypatch.setattr("app.executors.call_gemini", boom)
        assert restore_enhancer("a futuristic city, neon lights") == \
            "a futuristic city, neon lights"

    def test_arabic_prompt_is_translated(self, restore_enhancer, monkeypatch):
        captured = {}

        def fake_gemini(prompt, model=None):
            captured["prompt"] = prompt
            return "```\nA futuristic city at night, neon lights, cinematic, 8k\n```"

        monkeypatch.setattr("app.executors.call_gemini", fake_gemini)
        result = restore_enhancer("أنشئ صورة لمدينة مستقبلية")
        assert result == "A futuristic city at night, neon lights, cinematic, 8k"
        assert "مدينة مستقبلية" in captured["prompt"]

    def test_ai_failure_falls_back_to_original(self, restore_enhancer, monkeypatch):
        def boom(*args, **kwargs):
            raise RuntimeError("no key")

        monkeypatch.setattr("app.executors.call_gemini", boom)
        original = "صورة لقطة قط صغير"
        assert restore_enhancer(original) == original

    def test_empty_prompt_untouched(self, restore_enhancer):
        assert restore_enhancer("") == ""

    def test_strip_wrappers_removes_quotes_and_fences(self):
        assert _strip_wrappers('"a cat"') == "a cat"
        assert _strip_wrappers("```\na cat\n```") == "a cat"


class TestEndToEndEnhancedSubmission:
    def test_provider_receives_enhanced_prompt(self, session_factory, monkeypatch):
        png = (b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\x0dIHDR"
               + (32).to_bytes(4, "big") + (16).to_bytes(4, "big")
               + b"\x08\x06\x00\x00\x00" + b"\x00" * 8)
        provider = FakeMediaProvider(result_bytes=png, result_mime="image/png")
        registry.register_provider(provider)
        monkeypatch.setattr("app.media.prompt_enhancer.enhance_image_prompt",
                            lambda prompt: "ENHANCED-english-prompt")
        with session_factory() as session:
            job, created = asyncio.run(service.create_image_job(
                session, MediaRequest(prompt="مدينة مستقبلية"),
                conversation_id="c-1", idempotency_key="enh-1"))
            session.commit()
            assert created is True
            assert job.status == "completed"
            assert job.prompt == "مدينة مستقبلية"
            assert provider.submit_calls[0].prompt == "ENHANCED-english-prompt"


class TestSubmittedPromptMetadata:
    def test_artifact_records_submitted_prompt(self, session_factory, monkeypatch):
        png = (b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\x0dIHDR"
               + (32).to_bytes(4, "big") + (16).to_bytes(4, "big")
               + b"\x08\x06\x00\x00\x00" + b"\x00" * 8)
        provider = FakeMediaProvider(result_bytes=png, result_mime="image/png")
        registry.register_provider(provider)
        monkeypatch.setattr("app.media.prompt_enhancer.enhance_image_prompt",
                            lambda prompt: "ENHANCED-english-prompt")
        with session_factory() as session:
            job, _ = asyncio.run(service.create_image_job(
                session, MediaRequest(prompt="مدينة مستقبلية"),
                conversation_id="c-1", idempotency_key="meta-1"))
            session.commit()
            artifact = artifact_store.get_media_artifact(session, job.output_artifact_id)
            assert artifact.provider_metadata["submitted_prompt"] == \
                "ENHANCED-english-prompt"
            assert artifact.provider_metadata["provider_job_id"] == \
                job.provider_job_id
