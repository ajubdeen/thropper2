# Handover: prompt caching, safer errors, and new Claude models in the Narrative Lab

> **Corrections after live testing (2026-12-23).** Two things in this file
> turned out wrong and were fixed in the code afterwards:
> 1. The SDK pin is `anthropic>=0.125,<1`, not `>=1.17,<2`. SDK 1.x fails with
>    a RecursionError on every request under the server's gevent setup.
> 2. `SCENE_MODEL` defaults to `claude-sonnet-4-6`, because
>    `claude-sonnet-4-5-20250929` was retired and returns 404.
> 3. Later the same day the owner asked for the live models to be switched:
>    narration and portrait scene now default to `claude-sonnet-5-6`, endings
>    to `claude-opus-5-6`. Section 1's "do not change the models" no longer applies.
> 4. Portrait images: OpenAI withdrew `gpt-image-1` / `gpt-image-1.5`; the image
>    model is now `IMAGE_MODEL` in `game/config.py` (default `gpt-image-2`).

Written 2026-12-23 for the engineer (human or AI) who will make the change.
Read the whole file before editing anything. Everything you need is here; you
do not need to research the Claude API. Where this file gives exact code, use
it as written.

## 1. Goal

Make the game cheaper to run and let the owner try the newer Claude models in
the Narrative Lab, without changing how the live game plays:

1. Turn on prompt caching for every Claude call (the biggest cost saving).
2. **Do not change which models the live game uses.** The defaults stay
   exactly as they are today: `claude-sonnet-4-6` for narration,
   `claude-opus-4-6` for endings, `claude-sonnet-4-5-20250929` for the portrait
   scene. The owner will switch them later, after testing in the Lab.
3. Make `claude-sonnet-5-6`, `claude-opus-5-6` and `claude-haiku-5-5`
   selectable in the Narrative Lab, and fix the code those models would break
   (listed in section 4) so they work when selected.
4. Stop leaking raw API errors to players, and log the real cause.
5. Put every model name in `game/config.py`.

You are done when section 8 ("Definition of done") is fully satisfied.

## 2. Ground rules

- Work on a new git branch named `model-upgrade`. Commit there. Do **not**
  push, merge, or deploy; the owner does that after reading your report.
- The file `node_modules/.package-lock.json` already shows as modified. Leave
  it alone and do not commit it.
- Do **not** edit anything in `tests/`. The tests are the contract. If a test
  seems wrong, stop and report it instead of changing it.
- Do **not** edit `game/prompts.py`, `game/eras.py`, anything under
  `frontend/` or `static/`, or the database schema (`game/init_db.py`).
- Never print, log, or write an API key anywhere.
- Do not run anything that calls the real Anthropic API (the server with a key
  set, or `tests/live_smoke.py`) until the owner has approved the spend. The
  offline tests need no key and cost nothing.
- Use the exact model IDs in this file. Never add a date suffix to them.
- On this machine Python is run as `py` (Python 3.14), not `python`.

## 3. Facts about the code today

All Claude calls, with the problems each one has:

| # | File and line | What it does | Model today |
|---|---|---|---|
| 1 | `game/game_api.py:195` `_api_call_streaming` | every story turn (streaming) | `NARRATIVE_MODEL` or `PREMIUM_MODEL` |
| 2 | `game/game_api.py:268` `_api_call` | historian narrative (non-streaming) | `PREMIUM_MODEL` |
| 3 | `game/game.py:204` | old command-line version of the game | `NARRATIVE_MODEL` |
| 4 | `game/lab_service.py:344` | Narrative Lab single generation | chosen in the Lab |
| 5 | `game/lab_routes.py:1112` | Lab: regenerate ending narrative | hardcoded `claude-sonnet-4-6` |
| 6 | `game/lab_routes.py:1131` | Lab: regenerate historian narrative | hardcoded `claude-sonnet-4-6` |
| 7 | `game/portrait_generator.py:174` | turns the finished game into a JSON scene for the portrait | hardcoded `claude-sonnet-4-5-20250929` |

Also: `game/lab_quickplay.py:322` imports `DEFAULT_MODEL` from `config`, which
does not exist, so it always falls back to a hardcoded old model.

Things that are already fine and must stay that way:

- Conversation history (`NarrativeEngine.messages`) holds plain strings only.
  Keep it that way. Never store thinking blocks or other response objects in
  it. Saved games depend on this, and so does the new models' history check.
- The system prompt is built once per era in `set_era` and does not change
  between turns. That is what makes prompt caching work. Do not add anything
  that changes per turn (time, turn number, random values) to the system prompt.
- Installed SDK is `anthropic 0.75.0`. The requirement is `anthropic>=0.40.0`
  with no upper limit, and the newest release is 2.25.0, so local and
  production may be running very different SDKs. You will pin it.

## 4. Why the new models break the current code

The live game stays on the old models, but the Lab must be able to run the
new ones, and the owner will later switch the game with an environment
variable. So you must handle all six. The steps in section 6 cover each one.

1. **Thinking is always on and counts toward `max_tokens`.** With today's
   `max_tokens=1500` the story would be cut off mid-sentence. Limits go up.
2. **The first block of a response can be a thinking block.** Every
   `response.content[0].text` will crash or return nothing. Read text by block
   type instead.
3. **`temperature` is rejected.** Opus 5.6 rejects it always; Sonnet 5.6 and
   Haiku 5.5 reject any non-default value. In SDK 1.x it is not even an
   accepted argument (passing it raises `TypeError`).
4. **Effort defaults to `medium`.** Set it explicitly: `low` for turn-by-turn
   narration (keeps the wait short), `medium` for endings. Send effort **only
   to the new models**: on the old ones it would change how today's game
   writes, which is not allowed in this work.
5. **A response can end with `stop_reason == "refusal"`** (an automated safety
   check declined it; HTTP status is still 200). Check for it before using the
   text. We also opt in to automatic server-side fallback so a declined
   request is retried on another model inside the same call.
6. **The SDK must be upgraded** to send these new fields.

## 5. Setup (do this first)

```powershell
cd C:\code\github\anachron-v2
git checkout -b model-upgrade
py -m pip install "anthropic>=1.17,<2"
py -c "import anthropic; print(anthropic.__version__)"
```

The last command must print a version starting with `1.`. We deliberately stay
on 1.x: SDK 2.x switches to a newer API version with further breaking changes
that are out of scope here.

Now run the tests to see the starting point:

```powershell
py -m unittest tests.test_baseline_streaming
py -m unittest tests.test_llm_upgrade
```

Expected before you change anything: the baseline file passes (8 tests, `OK`),
and the upgrade file fails everywhere (it starts with
`ModuleNotFoundError: No module named 'llm'`). If the baseline does not pass
right after the SDK install, stop and report; do not continue.

## 6. The changes, in order

Run `py -m unittest tests.test_baseline_streaming` after every step. It must
stay green the whole way through.

### Step 1: `requirements.txt` and `pyproject.toml`

In both files replace `anthropic>=0.40.0` with `anthropic>=1.17,<2`.

### Step 2: `game/config.py`

Replace the "AI MODEL" section (lines 10 to 21) with:

```python
# =============================================================================
# AI MODEL
# =============================================================================

# Turn-by-turn gameplay narration (speed matters).
NARRATIVE_MODEL = os.environ.get("NARRATIVE_MODEL", "claude-sonnet-4-6")

# High-stakes, one-time generations: ending narratives, historian narratives.
PREMIUM_MODEL = os.environ.get("PREMIUM_MODEL", "claude-opus-4-6")

# Turns the finished game into a JSON scene for the portrait (one call per game).
SCENE_MODEL = os.environ.get("SCENE_MODEL", "claude-sonnet-4-5-20250929")

# Effort controls how much the newer models (5.x) think before answering.
# It is not sent to the older 4.x models. Valid: low, medium, high, xhigh, max.
NARRATIVE_EFFORT = os.environ.get("NARRATIVE_EFFORT", "low")
PREMIUM_EFFORT = os.environ.get("PREMIUM_EFFORT", "medium")

# max_tokens is a ceiling, not a target. Thinking counts toward it, so these
# are far above the length of a story turn. Story length is set by the prompts.
NARRATIVE_MAX_TOKENS = int(os.environ.get("NARRATIVE_MAX_TOKENS", "8000"))
# Used by non-streaming calls too, so keep it at 16000 or below.
PREMIUM_MAX_TOKENS = int(os.environ.get("PREMIUM_MAX_TOKENS", "16000"))
```

### Step 3: create `game/llm.py`

Create this file exactly. It is the one place where requests are built and
responses are read; every other file calls into it.

```python
"""
Anachron - Claude request helpers

The one place where Anthropic requests are built and responses are read.
Every Claude call in the game goes through build_request(), so prompt caching,
effort, model quirks and refusal fallback are handled once, here.
"""

import logging
import os

logger = logging.getLogger(__name__)

# Server-side refusal fallback: if a safety check declines a request, the API
# retries it on another model inside the same call. Set the environment
# variable REFUSAL_FALLBACK_ENABLED=false to turn it off without a code change.
FALLBACK_BETA = "server-side-fallback-2026-07-01"
FALLBACK_MODELS = {"claude-sonnet-5-6", "claude-opus-5-6"}
REFUSAL_FALLBACK_ENABLED = os.environ.get("REFUSAL_FALLBACK_ENABLED", "true").lower() != "false"

# The older 4.x models. They still accept a temperature (newer models reject
# it), and they are never sent an effort setting, so the live game behaves
# exactly as before while it stays on them.
LEGACY_MODEL_PREFIXES = (
    "claude-sonnet-4-6", "claude-opus-4-6",
    "claude-sonnet-4-5", "claude-opus-4-5", "claude-haiku-4-5",
)

PLAYER_MESSAGES = {
    "refusal": "The storyteller could not continue this scene. Please try a different choice.",
    "busy": "The storyteller is busy right now. Please try again in a moment.",
    "down": "The storyteller is unavailable right now. Please try again later.",
}


class NarrationRefused(Exception):
    """The model (or a safety check) declined to answer: stop_reason == 'refusal'."""


def build_request(model, messages, system=None, max_tokens=4000, effort=None, temperature=None):
    """Build the keyword arguments for messages.create() / messages.stream()."""
    request = {
        "model": model,
        "max_tokens": max_tokens,
        "messages": messages,
        # Prompt caching: the stable prefix (system prompt + earlier turns) is
        # billed at a fraction of the normal input price on every later turn.
        "cache_control": {"type": "ephemeral"},
    }
    if system:
        request["system"] = system
    if effort and not model.startswith(LEGACY_MODEL_PREFIXES):
        request["output_config"] = {"effort": effort}
    if temperature is not None:
        if model.startswith(LEGACY_MODEL_PREFIXES):
            # SDK 1.x has no temperature argument; extra_body is merged into the request.
            request["extra_body"] = {"temperature": temperature}
        else:
            logger.info("temperature=%s ignored: %s does not accept it", temperature, model)
    if REFUSAL_FALLBACK_ENABLED and model in FALLBACK_MODELS:
        request["betas"] = [FALLBACK_BETA]
        request["fallbacks"] = "default"
    return request


def messages_api(client, request):
    """Requests that carry beta flags must go through client.beta.messages."""
    return client.beta.messages if "betas" in request else client.messages


def extract_text(response):
    """Return the response's text. Thinking blocks may come first; skip them."""
    stop_reason = getattr(response, "stop_reason", None)
    if stop_reason == "refusal":
        raise NarrationRefused("the model declined this request")
    if stop_reason == "max_tokens":
        logger.warning("Response was cut off by max_tokens (model=%s)", getattr(response, "model", "?"))
    return "".join(
        block.text
        for block in (getattr(response, "content", None) or [])
        if getattr(block, "type", None) == "text"
    )


def create_text(client, model, messages, system=None, max_tokens=4000, effort=None, temperature=None):
    """One non-streaming call. Returns the text."""
    request = build_request(
        model, messages, system=system, max_tokens=max_tokens, effort=effort, temperature=temperature
    )
    response = messages_api(client, request).create(**request)
    return extract_text(response)


def describe_error(exc):
    """Classify a failure. Returns {'kind': ..., 'message': ...}.

    'message' is safe to show a player: it never contains API details.
    'kind' is for logs: billing, auth, rate_limit, overloaded, bad_request,
    refusal, network, unknown.
    """
    status = getattr(exc, "status_code", None)
    detail = str(getattr(exc, "message", "") or exc).lower()

    if isinstance(exc, NarrationRefused):
        kind, message = "refusal", PLAYER_MESSAGES["refusal"]
    elif status == 400 and "credit balance" in detail:
        kind, message = "billing", PLAYER_MESSAGES["down"]
    elif status in (401, 403):
        kind, message = "auth", PLAYER_MESSAGES["down"]
    elif status == 429:
        kind, message = "rate_limit", PLAYER_MESSAGES["busy"]
    elif status is not None and status >= 500:
        kind, message = "overloaded", PLAYER_MESSAGES["busy"]
    elif status is not None and 400 <= status < 500:
        kind, message = "bad_request", PLAYER_MESSAGES["down"]
    elif type(exc).__name__ in ("APIConnectionError", "APITimeoutError"):
        kind, message = "network", PLAYER_MESSAGES["busy"]
    else:
        kind, message = "unknown", PLAYER_MESSAGES["down"]
    return {"kind": kind, "message": message}
```

After this step the `BuildRequest`, `ReadingResponses` and `ConfigDefaults`
test classes in `tests/test_llm_upgrade.py` should pass.

### Step 4: `game/game_api.py`

**4a. Imports.** Change line 36 and add one line after it:

```python
from config import (
    EUROPEAN_ERA_IDS, get_debug_era_id, NARRATIVE_MODEL, PREMIUM_MODEL,
    NARRATIVE_EFFORT, PREMIUM_EFFORT, NARRATIVE_MAX_TOKENS, PREMIUM_MAX_TOKENS,
)
import llm
```

**4b. Add this module-level function** just above `class NarrativeEngine`:

```python
def _limits_for(model: str):
    """(max_tokens, effort) for a model: premium settings for the premium model."""
    if model == PREMIUM_MODEL:
        return PREMIUM_MAX_TOKENS, PREMIUM_EFFORT
    return NARRATIVE_MAX_TOKENS, NARRATIVE_EFFORT
```

**4c. `_api_call_streaming`** (starts at line 195). Change three parts and
leave the tag-filtering loop in the middle exactly as it is.

Part 1. Replace the block that builds `stream_kwargs` and opens the stream:

```python
        try:
            stream_kwargs = dict(
                model=model,
                max_tokens=1500,
                system=self.system_prompt,
                messages=self.messages,
            )
            if temperature is not None:
                stream_kwargs["temperature"] = temperature

            with self.client.messages.stream(**stream_kwargs) as api_stream:
```

with:

```python
        try:
            max_tokens, effort = _limits_for(model)
            request = llm.build_request(
                model, self.messages, system=self.system_prompt,
                max_tokens=max_tokens, effort=effort, temperature=temperature,
            )

            with llm.messages_api(self.client, request).stream(**request) as api_stream:
```

Part 2. Inside the `with` block, directly after the `for text in
api_stream.text_stream:` loop ends (same indentation as the `for`), add:

```python
                final = api_stream.get_final_message()
                if final.stop_reason == "refusal":
                    raise llm.NarrationRefused("the model declined this request")
                if final.stop_reason == "max_tokens":
                    logger.warning("Narration was cut off by max_tokens (model=%s)", model)
```

Part 3. Replace the `except` block at the end of the function:

```python
        except Exception as e:
            yield emit(MessageType.ERROR, {"message": str(e)})
            response = self._demo_response("")
```

with:

```python
        except Exception as e:
            info = llm.describe_error(e)
            logger.error("Narration failed kind=%s model=%s detail=%s", info["kind"], model, e)
            yield emit(MessageType.ERROR, {"message": info["message"], "kind": info["kind"]})
            response = self._demo_response("")
```

The fallback to `_demo_response` is existing behaviour. Keep it (see section 9).

**4d. `_api_call`** (line 268). Replace the whole method body with:

```python
    def _api_call(self, model: str = PREMIUM_MODEL) -> str:
        """Make non-streaming API call"""
        try:
            max_tokens, effort = _limits_for(model)
            return llm.create_text(
                self.client, model, self.messages, system=self.system_prompt,
                max_tokens=max_tokens, effort=effort,
            )
        except Exception as e:
            info = llm.describe_error(e)
            logger.error("Narration failed kind=%s model=%s detail=%s", info["kind"], model, e)
            return self._demo_response("")
```

After this step the `EngineAfterUpgrade` tests should pass.

### Step 5: `game/game.py` (command-line version)

Add `import llm` next to the other local imports, and extend the `config`
import on line 39 with `NARRATIVE_EFFORT, NARRATIVE_MAX_TOKENS`. Then at
line 204 replace:

```python
            with self.client.messages.stream(
                model=NARRATIVE_MODEL,
                max_tokens=1500,
                system=self.system_prompt,
                messages=self.messages
            ) as api_stream:
```

with:

```python
            request = llm.build_request(
                NARRATIVE_MODEL, self.messages, system=self.system_prompt,
                max_tokens=NARRATIVE_MAX_TOKENS, effort=NARRATIVE_EFFORT,
            )
            with llm.messages_api(self.client, request).stream(**request) as api_stream:
```

Change nothing else in this file.

### Step 6: `game/lab_service.py`

**6a.** Extend the `config` import on line 20 with
`NARRATIVE_EFFORT, NARRATIVE_MAX_TOKENS`, and add `import llm` below it.

**6b.** At line 344 replace:

```python
        response = client.messages.create(
            model=model_id,
            max_tokens=max_tokens,
            temperature=temperature,
            system=system_prompt,
            messages=messages
        )
        raw_response = response.content[0].text
```

with:

```python
        raw_response = llm.create_text(
            client, model_id, messages, system=system_prompt,
            # Thinking counts toward the limit, so never go below the game's own ceiling.
            max_tokens=max(max_tokens or 0, NARRATIVE_MAX_TOKENS),
            effort=NARRATIVE_EFFORT, temperature=temperature,
        )
```

Keep the surrounding `try` / `except ... raise` as it is.

**6c.** In `get_available_models` (line 524) add these three entries at the
top of the list and keep the four existing entries below them:

```python
        {'id': 'claude-opus-5-6', 'label': 'Opus 5.6', 'description': 'Newest Opus, candidate for endings'},
        {'id': 'claude-sonnet-5-6', 'label': 'Sonnet 5.6', 'description': 'Newest Sonnet, candidate for gameplay'},
        {'id': 'claude-haiku-5-5', 'label': 'Haiku 5.5', 'description': 'Fastest and cheapest'},
```

**6d.** In `get_default_config` change `'default_max_tokens': 1500` to
`'default_max_tokens': NARRATIVE_MAX_TOKENS`.

### Step 7: `game/lab_routes.py`

These two calls use `claude-sonnet-4-6` today. `NARRATIVE_MODEL` has that same
value, so using it changes nothing now.

Near line 1079 the function does `import anthropic, json as _json`. Directly
below that line add:

```python
        import llm
        from config import NARRATIVE_MODEL, NARRATIVE_EFFORT, NARRATIVE_MAX_TOKENS
```

Replace the ending call (line 1112):

```python
        ending_response = client.messages.create(
            model="claude-sonnet-4-6",
            max_tokens=1000,
            messages=[{"role": "user", "content": ending_prompt}]
        )
        player_narrative = ending_response.content[0].text.strip()
```

with:

```python
        player_narrative = llm.create_text(
            client, NARRATIVE_MODEL, [{"role": "user", "content": ending_prompt}],
            max_tokens=NARRATIVE_MAX_TOKENS, effort=NARRATIVE_EFFORT,
        ).strip()
```

Replace the historian call (line 1131) the same way:

```python
        historian_narrative = llm.create_text(
            client, NARRATIVE_MODEL, [{"role": "user", "content": historian_prompt}],
            max_tokens=NARRATIVE_MAX_TOKENS, effort=NARRATIVE_EFFORT,
        ).strip()
```

### Step 8: `game/portrait_generator.py`

Add near the other imports at the top of the file:

```python
import llm
from config import SCENE_MODEL
```

At line 174 replace:

```python
        response = client.messages.create(
            model="claude-sonnet-4-5-20250929",
            max_tokens=4000,
            messages=[{"role": "user", "content": prompt}],
        )
        text = response.content[0].text.strip()
```

with:

```python
        text = llm.create_text(
            client, SCENE_MODEL, [{"role": "user", "content": prompt}],
            max_tokens=8000, effort="low",
        ).strip()
```

Leave the JSON parsing below it unchanged.

### Step 9: `game/lab_quickplay.py`

Replace `_get_default_model` (line 322) with:

```python
    def _get_default_model(self) -> str:
        """Get the default model from config."""
        from config import NARRATIVE_MODEL
        return NARRATIVE_MODEL
```

### Step 10: `CLAUDE.md`

In the "Environment Variables" list add:

```
- `NARRATIVE_MODEL` / `PREMIUM_MODEL` / `SCENE_MODEL`: override the Claude models (defaults in `game/config.py`)
- `NARRATIVE_EFFORT` / `PREMIUM_EFFORT`: thinking effort (default `low` / `medium`)
- `REFUSAL_FALLBACK_ENABLED=false`: turn off automatic retry on another model when a request is declined
```

In the "Python Game Modules" table add the row
`| `llm.py` | Builds every Claude request (caching, effort, fallback) and reads responses |`.

## 7. Tests

### 7a. Offline tests (free, required)

```powershell
py -m unittest discover -s tests -t . -v
```

Every test must pass: 8 baseline tests and all upgrade tests. No API key is
needed. What the files are:

| File | Purpose |
|---|---|
| `tests/test_baseline_streaming.py` | Behaviour that must not change: text streams through, hidden tags (`<anchors>`, `<character_name>`, `<key_npc>`, `<wisdom>`) never reach the player, history stays plain strings, a failed call still lets the game continue. Passes before and after. |
| `tests/test_llm_upgrade.py` | The contract for this work: request shape, caching, effort, temperature handling, refusal handling, error labels, no leaked API details, no hardcoded model names, no `content[0].text`. Fails before, passes after. |
| `tests/fakes.py` | Fake Anthropic client used by both. |
| `tests/live_smoke.py` | Real API check, see 7c. Not run by the command above. |

Also confirm the server still imports cleanly:

```powershell
cd game; py -c "import game_api, lab_service, lab_routes, portrait_generator, lab_quickplay, llm; print('imports ok')"; cd ..
```

If that fails only because `DATABASE_URL` is not set, set it to the local
development database for that one command and try again.

### 7b. If a test fails

- A **baseline** failure means you changed existing behaviour. Undo the last
  step and redo it more carefully.
- An **upgrade** failure means a step is incomplete. The assertion message
  names the file or field.
- Never change a test to make it pass.

### 7c. Live smoke test (costs a few cents, needs the owner's approval)

Stop here and ask the owner before running this. With approval, and with the
key set in the shell by the owner:

```powershell
py tests/live_smoke.py
```

It must end with `ALL LIVE CHECKS PASSED`. It checks the models the live game
uses today (streaming works and the second turn reads from the prompt cache)
and the three new models the Lab offers (the API accepts them and they return
text).

How to read failures:

| Failure | Likely cause | What to do |
|---|---|---|
| Error mentioning `fallbacks` or `betas` | the fallback beta is not available to this account | Rerun with `$env:REFUSAL_FALLBACK_ENABLED = "false"`. If it then passes, report it and recommend setting that variable in production. |
| `turn 2 read from the prompt cache` fails | caching not applied | Check `cache_control` is in the request and the system text is identical on both turns. Report the two usage numbers. |
| 400 on `claude-opus-5-6` mentioning data retention | the account runs with zero data retention | Report it. Opus 5.6 cannot be used in the Lab on this account until the owner changes that setting. |
| `credit balance is too low` | the account has no API credits | Not a code problem. Report it; the owner tops up under Billing in the Anthropic Console. |
| 404 for a model ID | typo in the model ID | Compare with section 6, steps 2 and 6c. |

### 7d. Manual play check (needs the owner's approval, uses the API)

Start the server the way the owner normally does, open the game, and check:

1. Start a new game. The arrival story streams in and ends with three choices.
2. Play three turns. No tags such as `<anchors>` appear on screen. Each story
   is complete and not cut off mid-sentence.
3. Note how long the wait is before the first words of each turn appear.
   Report it. A short pause is expected because the model thinks first.
4. Play to an ending if time allows, and confirm the ending and the historian
   entry are generated.
5. Watch the server log. There must be no `Narration failed` lines.
6. Open the Narrative Lab, start a Quick Play session with the model set to
   `Sonnet 5.6`, and play two turns. The story must stream, be complete, and
   show no tags. Repeat one turn with `Haiku 5.5`.

Steps 1 to 5 run on the old models and should feel the same as before; the
pause in step 3 applies to the new models in step 6.

This is also the only check that the upgraded SDK works together with the
server's gevent setup, so do not skip it if the owner allows it.

## 8. Definition of done

- [ ] `py -m unittest discover -s tests -t . -v` passes completely.
- [ ] The import check in 7a prints `imports ok`.
- [ ] `git diff --stat` shows changes only in: `requirements.txt`,
      `pyproject.toml`, `CLAUDE.md`, `game/config.py`, `game/llm.py` (new),
      `game/game_api.py`, `game/game.py`, `game/lab_service.py`,
      `game/lab_routes.py`, `game/portrait_generator.py`,
      `game/lab_quickplay.py`. The `tests/` folder and this file are added
      as they were given to you.
- [ ] Work is committed on the `model-upgrade` branch and not pushed.
- [ ] You have written the report described in section 10.

The live smoke test and manual play check are done only if the owner approved
them. If they were not run, say so plainly in the report.

## 9. Out of scope: do not do these

Report them as follow-ups if you think they matter; do not implement them.

- **Changing what happens to the turn when narration fails.** Today the game
  falls back to canned demo text and saves it into the conversation. The owner
  has not yet decided on a different behaviour (a retry, or leaving the turn
  unchanged). This work only fixes the message and the logging.
- **Showing the error to the player in the main game screen.** That is a
  frontend change (`frontend/src/pages/terminal.tsx` only logs to the console).
- Removing the temperature control from the Narrative Lab screen. After this
  change it still works for the older models and is ignored for the new ones.
- Structured JSON output for the portrait scene.
- **Changing the default models.** The owner will test the new models in the
  Lab first and switch the live game later with environment variables.
- Any change to prompts, the image model, or the database.
- Moving to SDK 2.x.

## 10. Report back to the owner

Write a short report with:

1. What changed, one line per file.
2. The final lines of the offline test run (the count and `OK`).
3. Whether the live smoke test and manual play check were run, and the result.
   If they were not run, say "not run, awaiting approval".
4. The time to first words you observed, if you ran the manual check.
5. Anything that did not match this handover, and any test you believe is wrong.
6. These reminders for the owner, word for word:
   - The live game still uses the same models as before. Only caching, error
     messages and the Lab's model list changed.
   - To switch the live game later, with no code change, set
     `NARRATIVE_MODEL=claude-sonnet-5-6` and `PREMIUM_MODEL=claude-opus-5-6`
     in Railway. Remove them to go back.
   - `claude-opus-5-6` requires 30-day data retention on the Anthropic account.
   - Token counts for the same text are up to about a third higher on the new
     models, so compare cost by the total bill, not by the price per token.
   - `claude-haiku-5-5` is about twenty times cheaper than Sonnet 5.6 and is
     worth comparing for narration in the Lab.
