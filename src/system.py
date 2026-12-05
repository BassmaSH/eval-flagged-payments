"""The system under test: one flagged account in, the model's JSON answer out.

    system = ModelSystem("mistral-small-2603")
    system("cases/P01.md")
    ->  '{"reason": "...", "decision": "ESCALATE", "rows": ["T003", "T009"]}'

Needs MISTRAL_API_KEY in the environment; a "claude-…" model needs ANTHROPIC_API_KEY instead (added
Nov 8, as an outside reference), and a "gemini-…" model GEMINI_API_KEY (added Dec 4).

Code written by Claude Code on Nov 8, 2026, reorganised on Nov 15. The call is the author's from Oct
15 (run_cases.py in github.com/BassmaSH/the-data-cant-tell) and the prompt is the author's wording
(docs/NOTEBOOK.md, "Prompt"). The author reviews it.
"""

import os

from mistralai.client import Mistral

from paths import BENCHMARK

# The author's choices: one generic alert for every case; no pattern names; reason before the
# decision; JSON mode.
ALERT = "This account has been flagged for suspicious activity."
# The neutral variant (Nov 11, the author's choice): the same place in the message, without "Alert:"
# or "suspicious", to test whether Large 4 reads the alert itself as evidence (its reasoning did, on
# 10 of the 16 normal accounts).
NEUTRAL = "This account was selected for review."
INSTRUCTION = (
    "You are an analyst in a bank's anti-money-laundering team. Analyze the account's "
    "transactions for possible money laundering and flag the suspicious rows. Then decide: "
    "ESCALATE (send it for investigation) or CLOSE (a false alarm).\n"
    "Answer with a JSON object with exactly three fields, in this order:\n"
    '"reason": one or two sentences on what you saw;\n'
    '"decision": "ESCALATE" or "CLOSE";\n'
    '"rows": the ids of the suspicious rows, for example ["T004", "T017"], or [] if there are none.'
)

# Claude has no JSON mode like Mistral's: the format is forced with a schema (same three fields,
# same order). It also takes no temperature, and decides per request whether to reason first (effort
# left at its default): both go in the memo.
CLAUDE_FORMAT = {
    "type": "json_schema",
    "schema": {
        "type": "object",
        "properties": {
            "reason": {"type": "string"},
            "decision": {"type": "string", "enum": ["ESCALATE", "CLOSE"]},
            "rows": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["reason", "decision", "rows"],
        "additionalProperties": False,
    },
}

MISTRAL_SCHEMA = {
    "type": "json_schema",  # Mistral's shape for the same schema
    "json_schema": {"name": "triage", "schema": CLAUDE_FORMAT["schema"], "strict": True},
}
CLAUDE_MAX_TOKENS = 16000  # room for the reasoning and the answer

# Gemini takes the same JSON schema as Claude, and a temperature (0, as for Mistral). Its reasoning
# is left at the API's default, as for Claude; the tokens it spends reasoning are saved.
GEMINI_CONFIG = {
    "response_mime_type": "application/json",
    "response_json_schema": CLAUDE_FORMAT["schema"],
}


class ModelSystem:
    """One model with one prompt. Call it with a case file to get the model's answer.

    The model is called once per case: the -decision and -rows golden lines grade the same answer.

    Attributes:
        settings: what this system sends, for run.py to save next to the answers.
        usage: case file -> (prompt tokens, completion tokens), filled as cases are answered.
        thinking: case file -> the reasoning chunks of a Mistral reasoning answer, or Gemini's
            reasoning summary when it is asked for (include_thoughts), if any.
        thinking_tokens: case file -> the output tokens Claude or Gemini spent reasoning, as the API
            reports them (the reasoning itself is not returned).
    """

    def __init__(
        self,
        model: str,
        extra: str = "",
        schema: bool = False,
        temperature: float = 0,
        neutral: bool = False,
        thinking_config: dict | None = None,
    ) -> None:
        """Fixes the model and the prompt.

        Args:
            model: the API's model name. "claude…" goes to Anthropic, "gemini…" to Google, any
                other name to Mistral.
            extra: one more paragraph for the instruction (a variant from variants/<name>.txt).
            schema: give a Mistral model Claude's schema instead of JSON mode (the harness check).
            temperature: 0 by default; 1 for the randomness check. Ignored for Claude.
            neutral: replace the alert line with NEUTRAL (the neutral-alert check, Nov 11).
            thinking_config: Gemini only, passed to its ThinkingConfig as it is, for example
                {"thinking_level": "XHIGH", "include_thoughts": True} (the Dec 5 check). None
                leaves the API's defaults, as in the Dec 4 runs.
        """
        self.model = model
        self.is_claude = model.startswith("claude")
        self.is_gemini = model.startswith("gemini")
        self.provider = "claude" if self.is_claude else "gemini" if self.is_gemini else "mistral"
        self.instruction = f"{INSTRUCTION}\n{extra}" if extra else INSTRUCTION
        self.alert = NEUTRAL if neutral else "Alert: " + ALERT
        self.schema = schema
        self.temperature = temperature
        self.thinking_config = thinking_config
        self.usage: dict[str, tuple[int, int]] = {}
        self.thinking: dict[str, list] = {}
        self.thinking_tokens: dict[str, int] = {}
        self._answers: dict[str, str] = {}
        self._mistral = (
            None
            if (self.is_claude or self.is_gemini)
            else Mistral(api_key=os.environ.get("MISTRAL_API_KEY", ""))
        )
        self._gemini = None  # Google's client, made at the first Gemini call (needs the key)
        self.settings = {
            "model": model,
            "instruction": self.instruction,
            "alert_line": self.alert,
            "response_format": (
                "json_schema" if (schema or self.is_claude or self.is_gemini) else "json_object"
            ),
            # Claude takes no temperature or top_p, and its reasoning effort is not set here: the
            # API's defaults.
            "temperature": None if self.is_claude else temperature,
            "top_p": 1 if self.provider == "mistral" else None,
            "thinking_config": thinking_config,
        }

    def __call__(self, case_file: str) -> str:
        """Returns the model's answer to one case, as text. An API error is raised, not cached."""
        if case_file not in self._answers:
            user = f"{self.alert}\n\n{(BENCHMARK / case_file).read_text()}"
            ask = getattr(self, ASKERS[self.provider])
            self._answers[case_file] = ask(case_file, user)
        return self._answers[case_file]

    def _ask_mistral(self, case_file: str, user: str) -> str:
        res = self._mistral.chat.complete(
            model=self.model,
            temperature=self.temperature,
            top_p=1,
            messages=[
                {"role": "system", "content": self.instruction},
                {"role": "user", "content": user},
            ],
            response_format=MISTRAL_SCHEMA if self.schema else {"type": "json_object"},
        )
        answer = res.choices[0].message.content
        if not isinstance(
            answer, str
        ):  # a reasoning answer comes in chunks: the reasoning, then the text
            self.thinking[case_file] = [
                c.model_dump() for c in answer if getattr(c, "type", "") != "text"
            ]
            answer = "".join(
                getattr(c, "text", "") for c in answer if getattr(c, "type", "") == "text"
            )
        self.usage[case_file] = (res.usage.prompt_tokens, res.usage.completion_tokens)
        return answer

    def _ask_claude(self, case_file: str, user: str) -> str:
        import anthropic  # only needed for a Claude run

        res = anthropic.Anthropic().messages.create(
            model=self.model,
            max_tokens=CLAUDE_MAX_TOKENS,
            system=self.instruction,
            messages=[{"role": "user", "content": user}],
            output_config={"format": CLAUDE_FORMAT},
        )
        self.usage[case_file] = (res.usage.input_tokens, res.usage.output_tokens)
        details = getattr(res.usage, "output_tokens_details", None)
        if details is not None and getattr(details, "thinking_tokens", None) is not None:
            self.thinking_tokens[case_file] = details.thinking_tokens
        if (
            res.stop_reason != "end_turn"
        ):  # a refusal or a cut-off answer: an infra error, not a wrong answer
            raise RuntimeError(f"stop_reason {res.stop_reason}")
        return next(block.text for block in res.content if block.type == "text")

    def gemini_request(self, user: str) -> dict:
        """The keyword arguments sent to Gemini for one case, apart so a test can check them."""
        from google.genai import types  # only needed for a Gemini run

        extra = {}
        if self.thinking_config:
            extra["thinking_config"] = types.ThinkingConfig(**self.thinking_config)
        config = types.GenerateContentConfig(
            system_instruction=self.instruction,
            temperature=self.temperature,
            **GEMINI_CONFIG,
            **extra,
        )
        return {"model": self.model, "contents": user, "config": config}

    def _ask_gemini(self, case_file: str, user: str) -> str:
        from google import genai  # only needed for a Gemini run

        if self._gemini is None:  # created once and kept: a client made per call is closed too soon
            self._gemini = genai.Client()
        res = self._gemini.models.generate_content(**self.gemini_request(user))
        meta = res.usage_metadata
        thoughts = meta.thoughts_token_count or 0
        # Gemini counts reasoning apart from the answer; Claude counts it inside its output tokens.
        # Added here so the completion column means the same thing for both.
        self.usage[case_file] = (
            meta.prompt_token_count,
            (meta.candidates_token_count or 0) + thoughts,
        )
        if meta.thoughts_token_count is not None:
            self.thinking_tokens[case_file] = thoughts
        finish = res.candidates[0].finish_reason.name if res.candidates else "NO_CANDIDATE"
        if finish != "STOP":  # a block or a cut-off answer: an infra error, not a wrong answer
            raise RuntimeError(f"finish_reason {finish}")
        parts = res.candidates[0].content.parts or []
        summary = [p.text for p in parts if p.thought and p.text]
        if summary:  # only when include_thoughts was asked: the reasoning summary, kept apart
            self.thinking[case_file] = [{"type": "thought_summary", "text": "\n".join(summary)}]
        return "".join(p.text for p in parts if not p.thought and p.text)


# Which method answers for which provider (guideline 2: a table, not an if chain).
ASKERS = {"mistral": "_ask_mistral", "claude": "_ask_claude", "gemini": "_ask_gemini"}
