"""LIVE smoke test. Calls the real Anthropic API and COSTS MONEY (a few cents).

Not part of the normal test run (unittest discovery only picks up test_*.py).
Run it ONLY after the owner has approved the spend:

    $env:ANTHROPIC_API_KEY = "<key>"      # PowerShell; never paste the key into chat or a file
    py tests/live_smoke.py

It proves the things fakes cannot:
  1. the live game's current narration model still streams, and its second
     turn is served from the prompt cache
  2. the same holds for claude-sonnet-5-6 (the model the Lab will try)
  3. claude-opus-5-6 and claude-haiku-5-5 accept the request and return text
     even though thinking comes first
  4. the current premium and scene models still return text
Exit code 0 means every check passed.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "game"))

import anthropic  # noqa: E402

import config  # noqa: E402
import llm  # noqa: E402

# Long, stable system prompt so the prefix is comfortably above the cache minimum.
SYSTEM = "You are the narrator of a time-travel text adventure set in Classical Athens.\n" + (
    "Rule: write vivid, historically grounded second-person prose and end with three choices.\n" * 150
)

failures = []


def check(label, condition, detail=""):
    print(("PASS  " if condition else "FAIL  ") + label + (f"  [{detail}]" if detail else ""))
    if not condition:
        failures.append(label)


def two_turns(client, model):
    """Two streamed turns on one model; the second must read from the cache."""
    history = [{"role": "user", "content": "I arrive in the agora at dawn. Describe it in 3 sentences."}]
    texts, finals = [], []
    for follow_up in ("I greet a potter. Continue in 3 sentences.", None):
        request = llm.build_request(
            model, history, system=SYSTEM,
            max_tokens=config.NARRATIVE_MAX_TOKENS, effort=config.NARRATIVE_EFFORT,
        )
        text = ""
        with llm.messages_api(client, request).stream(**request) as stream:
            for piece in stream.text_stream:
                text += piece
            finals.append(stream.get_final_message())
        texts.append(text)
        if follow_up:
            history.append({"role": "assistant", "content": text})
            history.append({"role": "user", "content": follow_up})

    first, second = finals
    check(f"{model}: turn 1 streamed text", bool(texts[0].strip()), f"{len(texts[0])} chars")
    check(f"{model}: turn 1 finished normally", first.stop_reason == "end_turn", str(first.stop_reason))
    check(f"{model}: turn 2 streamed text", bool(texts[1].strip()))
    read_2 = getattr(second.usage, "cache_read_input_tokens", 0) or 0
    check(f"{model}: turn 2 read from the prompt cache", read_2 > 0, f"cache_read_input_tokens={read_2}")


def one_call(client, model, label):
    text = llm.create_text(
        client, model,
        [{"role": "user", "content": "Write a two-sentence historian's note about a traveller who settled in Athens."}],
        max_tokens=config.PREMIUM_MAX_TOKENS, effort=config.PREMIUM_EFFORT,
    )
    check(f"{model}: {label} returned text", bool(text.strip()), f"{len(text)} chars")


def main():
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("ANTHROPIC_API_KEY is not set. Nothing was run.")
        return 2

    client = anthropic.Anthropic()
    print(f"SDK {anthropic.__version__}  narrative={config.NARRATIVE_MODEL}  premium={config.PREMIUM_MODEL}")

    # What the live game uses today.
    two_turns(client, config.NARRATIVE_MODEL)
    one_call(client, config.PREMIUM_MODEL, "current premium model")
    one_call(client, config.SCENE_MODEL, "current scene model")

    # What the Narrative Lab will offer.
    if config.NARRATIVE_MODEL != "claude-sonnet-5-6":
        two_turns(client, "claude-sonnet-5-6")
    one_call(client, "claude-opus-5-6", "Lab model")
    one_call(client, "claude-haiku-5-5", "Lab model")

    print()
    print("ALL LIVE CHECKS PASSED" if not failures else f"{len(failures)} LIVE CHECK(S) FAILED: {failures}")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
