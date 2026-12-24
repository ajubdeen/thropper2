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
