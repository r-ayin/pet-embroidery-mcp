"""Default prompt behaviour for the painterly thread-block preset."""

from app.prompts.presets import compose_prompt


def test_painterly_default_prompt_is_applied_only_when_custom_prompt_empty():
    prompt = compose_prompt("painterly_thread_blocks")
    assert "IDENTITY LOCK" in prompt
    assert "SOUL AND ACTION" in prompt

    custom = compose_prompt("painterly_thread_blocks", custom_prompt="只用三种线色，去掉动作")
    assert "只用三种线色" in custom
    assert "IDENTITY LOCK" not in custom

    other = compose_prompt("flat_patch")
    assert "IDENTITY LOCK" not in other
