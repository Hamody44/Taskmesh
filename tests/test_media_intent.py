"""Media intent classification: generation/editing route to the Media
Provider layer, conversion/processing may use the sandbox, explanations stay
AI-only, and Blender/Godot rendering keeps the existing sandbox path. Tool
names and quoted prompts alone never trigger media work."""
from app.intent import classify_intent, validate_decision


def test_image_generation_routes_to_media_provider():
    decision = classify_intent("Create an image of a futuristic city.")
    assert decision["intent"] == "image_generation"
    assert decision["mode"] == "media_provider"
    assert decision["media_type"] == "image"
    assert decision["operation"] == "generate"
    assert decision["needs_sandbox"] is False
    assert decision["requires_media_job"] is True
    assert decision["requires_upload"] is False
    assert decision["requires_artifact"] is True
    assert decision["sandbox_mode"] is None


def test_video_generation_routes_to_media_provider():
    decision = classify_intent("Generate a short video of a robot walking.")
    assert decision["intent"] == "video_generation"
    assert decision["mode"] == "media_provider"
    assert decision["media_type"] == "video"
    assert decision["operation"] == "generate"
    assert decision["needs_sandbox"] is False
    assert decision["requires_media_job"] is True
    assert decision["requires_artifact"] is True


def test_image_editing_routes_to_media_provider():
    decision = classify_intent("Edit this image and remove the background.")
    assert decision["intent"] == "image_editing"
    assert decision["mode"] == "media_provider"
    assert decision["media_type"] == "image"
    assert decision["operation"] == "edit"
    assert decision["requires_upload"] is True
    assert decision["needs_sandbox"] is False


def test_video_conversion_routes_to_sandbox_processing():
    decision = classify_intent("Convert this video to MP4.")
    assert decision["intent"] == "media_conversion"
    assert decision["mode"] == "sandbox_media_processing"
    assert decision["media_type"] == "video"
    assert decision["operation"] == "convert"
    assert decision["needs_sandbox"] is True
    assert decision["requires_media_job"] is True


def test_subtitles_route_to_sandbox_processing():
    decision = classify_intent("Add subtitles to this video.")
    assert decision["intent"] == "media_processing"
    assert decision["mode"] == "sandbox_media_processing"
    assert decision["operation"] == "convert_and_edit"
    assert decision["needs_sandbox"] is True


def test_media_explanation_stays_ai_only():
    decision = classify_intent("Explain how image generation works.")
    assert decision["intent"] in ("explanation", "conceptual_question")
    assert decision["mode"] == "ai_only"
    assert decision["needs_sandbox"] is False
    assert decision["requires_media_job"] is False


def test_media_prompt_authoring_stays_ai_only():
    decision = classify_intent("Write a prompt for a Blender render.")
    assert decision["intent"] == "code_generation"
    assert decision["mode"] == "ai_only"
    assert decision["needs_sandbox"] is False


def test_blender_render_keeps_existing_sandbox_path():
    decision = classify_intent("Render this Blender scene.")
    assert decision["intent"] == "execution"
    assert decision["mode"] == "sandbox"
    assert decision["needs_sandbox"] is True
    assert decision["requires_media_job"] is False
    assert decision["media_type"] is None


def test_arabic_media_generation():
    image = classify_intent("أنشئ صورة لمدينة مستقبلية")
    assert image["intent"] == "image_generation"
    assert image["mode"] == "media_provider"
    assert image["needs_sandbox"] is False

    video = classify_intent("أنشئ فيديو قصيرًا لروبوت يمشي")
    assert video["intent"] == "video_generation"
    assert video["mode"] == "media_provider"

    convert = classify_intent("حوّل هذا الفيديو إلى MP4")
    assert convert["intent"] == "media_conversion"
    assert convert["needs_sandbox"] is True

    explain = classify_intent("اشرح كيف يعمل توليد الصور")
    assert explain["mode"] == "ai_only"
    assert explain["requires_media_job"] is False


def test_tool_names_alone_never_trigger_media():
    for text in (
        "What is ffmpeg?",
        "ffmpeg is a tool for video conversion",
        "مكتبة Pillow مفيدة لمعالجة الصور",
    ):
        decision = classify_intent(text)
        assert decision["intent"] not in (
            "image_generation", "image_editing", "video_generation",
            "video_editing",
        ), text
        assert decision["requires_media_job"] is False, text


def test_quoted_prompts_never_trigger_media():
    decision = classify_intent("Generate a prompt for this: `a cat on the moon`")
    assert decision["intent"] != "video_generation"
    assert decision["mode"] != "media_provider"

    decision = classify_intent("```text\nCreate an image of a cat\n```")
    assert decision["intent"] != "image_generation"


def test_code_for_media_stays_ai_only():
    decision = classify_intent("Write code to convert an image to grayscale.")
    assert decision["intent"] == "code_generation"
    assert decision["mode"] == "ai_only"
    assert decision["requires_media_job"] is False


def test_each_message_classified_independently():
    first = classify_intent("Create an image of a futuristic city.")
    second = classify_intent("Now explain how you would do that.")
    assert first["intent"] == "image_generation"
    assert second["intent"] in ("explanation", "conceptual_question")
    assert second["requires_media_job"] is False


def test_validate_decision_coerces_media_fields():
    forced = validate_decision({
        "intent": "image_generation", "mode": "sandbox",
        "media_type": "hologram", "operation": "delete_everything",
        "requires_media_job": "yes",
    })
    assert forced["intent"] == "image_generation"
    assert forced["mode"] == "media_provider"
    assert forced["media_type"] == "image"
    assert forced["operation"] == "generate"
    assert forced["requires_media_job"] is True
    assert forced["needs_sandbox"] is False

    unknown = validate_decision({"intent": "image_generation", "needs_sandbox": True})
    assert unknown["mode"] == "media_provider"
    assert unknown["sandbox_mode"] is None

    non_media = validate_decision({"intent": "explanation"})
    assert non_media["media_type"] is None
    assert non_media["operation"] is None
    assert non_media["requires_media_job"] is False


def test_media_processing_image_target():
    decision = classify_intent("Resize this image to 512x512.")
    assert decision["intent"] == "media_conversion"
    assert decision["media_type"] == "image"
    assert decision["needs_sandbox"] is True


def test_add_message_routing_for_media_intents(session_factory):
    from app.conversations import add_message

    with session_factory() as session:
        conversation = None
        from app.conversations import create_conversation

        conversation = create_conversation(session, "وسائط")
        _, image_task = add_message(
            session, conversation.id, "Create an image of a futuristic city."
        )[:2]
        assert image_task.sandbox is False
        assert image_task.status == "queued"
        assert image_task.plan_id is None

        _, convert_task = add_message(
            session, conversation.id, "Convert this video to MP4."
        )[:2]
        assert convert_task.sandbox is True
        assert convert_task.status == "queued"

        _, explain_task = add_message(
            session, conversation.id, "Explain how image generation works."
        )[:2]
        assert explain_task.sandbox is False
        session.commit()
