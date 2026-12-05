"""Tests for src/system.py: Gemini gets the same request as the other models. No API call.

    python tests/test_system.py
    pytest tests/test_system.py

Plain asserts, like test_run.py. Code written by Claude Code on Dec 4, 2026, for the author.
"""

import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "src"))

import system  # noqa: E402

CASE = "Alert: This account has been flagged for suspicious activity.\n\n| T001 | ... |"


def test_gemini_is_routed_to_google() -> None:
    """A "gemini…" name is a Gemini system; the others keep their provider."""
    assert system.ModelSystem("gemini-4-carbon").provider == "gemini"
    assert system.ModelSystem("claude-opus-5-5").provider == "claude"
    assert system.ModelSystem("mistral-large-4").provider == "mistral"


def test_gemini_request_matches_the_others() -> None:
    """Same instruction, same case text, same three-field schema, temperature 0."""
    sut = system.ModelSystem("gemini-4-hydrogen")
    req = sut.gemini_request(CASE)
    assert req["model"] == "gemini-4-hydrogen"
    assert req["contents"] == CASE
    assert req["config"].system_instruction == system.INSTRUCTION
    assert req["config"].temperature == 0
    assert req["config"].response_mime_type == "application/json"
    assert req["config"].response_json_schema == system.CLAUDE_FORMAT["schema"]


def test_gemini_settings_saved_like_claude() -> None:
    """The settings saved next to the answers say schema, temperature 0 and no top_p."""
    settings = system.ModelSystem("gemini-4-carbon").settings
    assert settings["response_format"] == "json_schema"
    assert settings["temperature"] == 0
    assert settings["top_p"] is None
    assert settings["alert_line"] == "Alert: " + system.ALERT


def test_neutral_alert_and_variants_reach_gemini() -> None:
    """The neutral alert and an extra paragraph change Gemini's request as they do the others'."""
    sut = system.ModelSystem("gemini-4-carbon", extra="One more rule.", neutral=True)
    assert sut.alert == system.NEUTRAL
    assert sut.gemini_request(CASE)["config"].system_instruction.endswith("One more rule.")


def test_thinking_settings_reach_gemini() -> None:
    """A thinking_config row reaches Gemini's request; without one the API default is kept."""
    sut = system.ModelSystem(
        "gemini-4-carbon", thinking_config={"thinking_level": "XHIGH", "include_thoughts": True}
    )
    config = sut.gemini_request(CASE)["config"]
    assert config.thinking_config.thinking_level.name == "XHIGH"
    assert config.thinking_config.include_thoughts is True
    assert (
        system.ModelSystem("gemini-4-carbon").gemini_request(CASE)["config"].thinking_config is None
    )


class _Part:
    def __init__(self, text: str, thought: bool) -> None:
        self.text, self.thought = text, thought


class _Reply:
    """The shape of a Gemini reply, with one summary part and one answer part."""

    def __init__(self) -> None:
        part_list = [_Part("It looks like a sweep.", True), _Part('{"decision": "CLOSE"}', False)]
        content = type("C", (), {"parts": part_list})()
        finish = type("F", (), {"name": "STOP"})()
        self.candidates = [type("Cand", (), {"content": content, "finish_reason": finish})()]
        self.usage_metadata = type(
            "U",
            (),
            {"prompt_token_count": 10, "candidates_token_count": 5, "thoughts_token_count": 20},
        )()


def test_summary_is_kept_apart_from_the_answer() -> None:
    """The reasoning summary goes to thinking; only the answer part is graded."""
    sut = system.ModelSystem("gemini-4-carbon", thinking_config={"include_thoughts": True})
    models = type("M", (), {"generate_content": staticmethod(lambda **_: _Reply())})()
    sut._gemini = type("Client", (), {"models": models})()
    assert sut._ask_gemini("cases/P09.md", CASE) == '{"decision": "CLOSE"}'
    assert sut.thinking["cases/P09.md"][0]["text"] == "It looks like a sweep."
    assert sut.usage["cases/P09.md"] == (10, 25)  # reasoning added to the completion
    assert sut.thinking_tokens["cases/P09.md"] == 20


def main() -> None:
    """Runs every test_ function and prints which fail."""
    tests = [f for name, f in globals().items() if name.startswith("test_")]
    failed = 0
    for test in tests:
        try:
            test()
        except Exception:  # noqa: BLE001 - report every failure, then exit
            failed += 1
            traceback.print_exc()
    print(f"{len(tests) - failed} of {len(tests)} passed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
