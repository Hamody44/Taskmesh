"""Intent classification gates sandbox usage.

The classifier decides from the requested action, never from tool names,
quoted commands, code blocks, or file extensions. Each message is classified
independently of earlier sandbox decisions in the same conversation.
"""
from app.intent import classify_intent, validate_decision
from app.models import Conversation, SandboxJob, Task
from app.tasks import SANDBOX_PROMPT_SUFFIX, create_task, needs_sandbox
from app import conversations as chat


EN_CASES = [
    ("Explain blender -b --python-console", "explanation", False),
    ("What does git clone do?", "conceptual_question", False),
    ("Write a Python script for Blender.", "code_generation", False),
    ("Run blender -b scene.blend --render-frame 1.", "execution", True),
    ("Test whether this Python script works.", "runtime_validation", True),
    ("Create a real .blend file and let me download it.", "artifact_generation", True),
    ("Inspect the files in the selected GitHub repository.", "repository_inspection", True),
    ("Fix the project and create a draft Pull Request.", "repository_modification", True),
    ("The command is `blender -b --python-console`. Explain it.", "explanation", False),
    ("Handle this Blender command.", "ambiguous", False),
]

AR_CASES = [
    ("اشرح لي أمر blender -b --python-console", "explanation", False),
    ("ما معنى git clone؟", "conceptual_question", False),
    ("اكتب لي سكربت Blender", "code_generation", False),
    ("شغّل أمر Blender", "execution", True),
    ("اختبر السكربت", "runtime_validation", True),
    ("أنشئ ملف Blender حقيقي يمكنني تنزيله", "artifact_generation", True),
    ("اشرح الخطأ الذي ظهر في تنفيذ Blender السابق", "troubleshooting_explanation", False),
    ("شغّل النسخة المصححة مرة أخرى", "execution", True),
    ("تعامل مع هذا الأمر", "ambiguous", False),
]


def test_english_intent_cases():
    for text, intent, needs_sandbox in EN_CASES:
        decision = classify_intent(text)
        assert decision["intent"] == intent, text
        assert decision["needs_sandbox"] is needs_sandbox, text


def test_arabic_intent_cases():
    for text, intent, needs_sandbox in AR_CASES:
        decision = classify_intent(text)
        assert decision["intent"] == intent, text
        assert decision["needs_sandbox"] is needs_sandbox, text


def test_decision_schema_is_validated():
    decision = classify_intent("Run blender -b scene.blend")
    assert set(decision) == {
        "intent", "mode", "needs_sandbox", "sandbox_mode", "needs_repository",
        "needs_file_output", "needs_runtime_validation", "reason",
        "media_type", "operation", "requires_media_job", "requires_upload",
        "requires_artifact",
    }
    assert decision["sandbox_mode"] == "execute"
    assert decision["mode"] == "sandbox"
    assert decision["needs_runtime_validation"] is True


def test_validate_decision_rejects_unknown_values():
    forced = validate_decision({
        "intent": "total_destruction", "needs_sandbox": True,
        "sandbox_mode": "rm -rf", "reason": "x",
    })
    assert forced["intent"] == "ambiguous"
    assert forced["sandbox_mode"] is None
    assert forced["mode"] == "ai_only"


def test_tool_names_and_quoted_commands_do_not_trigger_sandbox():
    for text in [
        "Explain `blender -b --python-console`.",
        "What does this Blender command mean?",
        "How does Godot headless mode work?",
        "Compare Blender and Godot.",
        "Write the correct Blender command for background rendering.",
        "Explain this Python code:\n```python\nprint('hi')\n```",
    ]:
        assert not classify_intent(text)["needs_sandbox"], text


def test_sandbox_prompt_suffix_only_for_sandbox_tasks(session_factory):
    with session_factory() as session:
        explanation = create_task(session, "Explain blender -b --python-console")
        assert explanation.sandbox is False
        assert SANDBOX_PROMPT_SUFFIX not in explanation.prompt
        execution = create_task(session, "Run blender -b scene.blend --render-frame 1")
        assert execution.sandbox is True
        assert SANDBOX_PROMPT_SUFFIX in execution.prompt


def test_no_sandbox_job_for_explanation(session_factory):
    with session_factory() as session:
        task = create_task(session, "Explain why the previous Blender render failed")
        assert task.sandbox is False
        assert session.query(SandboxJob).count() == 0


def test_explicit_execution_still_uses_sandbox(session_factory):
    with session_factory() as session:
        task = create_task(session, "Execute the Python file")
        assert task.sandbox is True


def test_explicit_user_flag_is_preserved(session_factory):
    with session_factory() as session:
        task = create_task(session, "Explain blender commands", sandbox=True)
        assert task.sandbox is True


def test_follow_ups_classified_independently(session_factory):
    with session_factory() as session:
        conversation = Conversation(id="c-1", title="", created_at=1.0, updated_at=1.0)
        session.add(conversation)
        session.commit()
    with session_factory() as session:
        _, first, _dup = chat.add_message(session, "c-1", "Run this Python script.")
        assert first.sandbox is True
    with session_factory() as session:
        _, second, _dup = chat.add_message(session, "c-1", "Why did it fail?")
        assert second.sandbox is False
    with session_factory() as session:
        _, third, _dup = chat.add_message(session, "c-1", "Run the corrected command again.")
        assert third.sandbox is True


def test_previous_sandbox_task_does_not_inherit(session_factory):
    with session_factory() as session:
        conversation = Conversation(id="c-2", title="", created_at=1.0, updated_at=1.0)
        session.add(conversation)
        session.commit()
    with session_factory() as session:
        _, first, _dup = chat.add_message(session, "c-2", "Run blender -b scene.blend")
        assert first.sandbox is True
    with session_factory() as session:
        _, second, _dup = chat.add_message(session, "c-2", "اشرح لي ما فعلته")
        assert second.sandbox is False


def test_context_only_mentions_do_not_trigger(session_factory):
    with session_factory() as session:
        conversation = Conversation(id="c-3", title="", created_at=1.0, updated_at=1.0)
        session.add(conversation)
        session.commit()
    with session_factory() as session:
        chat.add_message(session, "c-3", "Run blender -b scene.blend")
    with session_factory() as session:
        _, follow, _dup = chat.add_message(session, "c-3", "ما الفرق بين GUI و background mode؟")
        assert follow.sandbox is False


def test_needs_sandbox_shim_matches_classifier():
    assert needs_sandbox("make a godot project") is True
    assert needs_sandbox("run this python script") is True
    assert needs_sandbox("نفذ الكود التالي") is True
    assert needs_sandbox("Explain `blender -b --python-console`") is False
    assert needs_sandbox("write a poem about the sea") is False
