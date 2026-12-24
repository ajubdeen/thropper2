"""UPGRADE tests: the contract for the caching / error-handling / Lab-models work.

The live game's default models must NOT change in this work. The new models
only have to work when chosen (in the Narrative Lab or by environment variable).

These FAIL before the work in HANDOVER_MODEL_UPGRADE.md is done and must all
PASS when it is finished. They run offline with a fake client: no API key,
no network, no cost. Do not edit these tests to make them pass.
"""
import glob
import os
import unittest

from tests.fakes import (
    FakeAPIError,
    FakeClient,
    chunk_text,
    drain,
    make_engine,
    make_response,
    text_block,
    thinking_block,
)

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GAME = os.path.join(REPO, "game")
FALLBACK_BETA = "server-side-fallback-2026-07-01"


def read(path):
    with open(path, encoding="utf-8") as handle:
        return handle.read()


# ---------------------------------------------------------------------------
# game/llm.py : build_request
# ---------------------------------------------------------------------------
class BuildRequest(unittest.TestCase):
    def setUp(self):
        import llm

        self.llm = llm
        self.msgs = [{"role": "user", "content": "hi"}]
        self._saved = llm.REFUSAL_FALLBACK_ENABLED
        llm.REFUSAL_FALLBACK_ENABLED = True

    def tearDown(self):
        self.llm.REFUSAL_FALLBACK_ENABLED = self._saved

    def test_basic_shape(self):
        req = self.llm.build_request(
            "claude-sonnet-5-6", self.msgs, system="SYS", max_tokens=8000, effort="low"
        )
        self.assertEqual(req["model"], "claude-sonnet-5-6")
        self.assertEqual(req["messages"], self.msgs)
        self.assertEqual(req["system"], "SYS")
        self.assertEqual(req["max_tokens"], 8000)

    def test_prompt_caching_is_always_on(self):
        for model in ("claude-sonnet-5-6", "claude-opus-5-6", "claude-haiku-5-5", "claude-sonnet-4-6"):
            with self.subTest(model=model):
                req = self.llm.build_request(model, self.msgs, system="SYS")
                self.assertEqual(req["cache_control"], {"type": "ephemeral"})

    def test_effort_goes_in_output_config(self):
        req = self.llm.build_request("claude-sonnet-5-6", self.msgs, effort="low")
        self.assertEqual(req["output_config"], {"effort": "low"})
        self.assertNotIn("effort", req)

    def test_no_effort_means_no_output_config(self):
        req = self.llm.build_request("claude-sonnet-5-6", self.msgs)
        self.assertNotIn("output_config", req)

    def test_effort_is_never_sent_to_the_old_models(self):
        # Sending effort to a 4.x model would change how today's game writes.
        for model in (
            "claude-sonnet-4-6", "claude-opus-4-6",
            "claude-sonnet-4-5-20250929", "claude-haiku-4-5-20251001", "claude-haiku-4-5",
        ):
            with self.subTest(model=model):
                req = self.llm.build_request(model, self.msgs, effort="low")
                self.assertNotIn("output_config", req)

    def test_system_omitted_when_none(self):
        req = self.llm.build_request("claude-sonnet-5-6", self.msgs)
        self.assertNotIn("system", req)

    def test_temperature_is_never_a_top_level_argument(self):
        for model in ("claude-sonnet-5-6", "claude-opus-5-6", "claude-haiku-5-5", "claude-sonnet-4-6"):
            with self.subTest(model=model):
                req = self.llm.build_request(model, self.msgs, temperature=0.7)
                self.assertNotIn("temperature", req)

    def test_temperature_dropped_on_new_models(self):
        for model in ("claude-sonnet-5-6", "claude-opus-5-6", "claude-haiku-5-5"):
            with self.subTest(model=model):
                req = self.llm.build_request(model, self.msgs, temperature=0.7)
                self.assertNotIn("extra_body", req)

    def test_temperature_kept_via_extra_body_on_legacy_models(self):
        for model in ("claude-sonnet-4-6", "claude-opus-4-6", "claude-sonnet-4-5-20250929"):
            with self.subTest(model=model):
                req = self.llm.build_request(model, self.msgs, temperature=0.7)
                self.assertEqual(req["extra_body"], {"temperature": 0.7})

    def test_no_extra_body_without_temperature(self):
        req = self.llm.build_request("claude-sonnet-4-6", self.msgs)
        self.assertNotIn("extra_body", req)

    def test_refusal_fallback_on_for_sonnet_and_opus_5_6(self):
        for model in ("claude-sonnet-5-6", "claude-opus-5-6"):
            with self.subTest(model=model):
                req = self.llm.build_request(model, self.msgs)
                self.assertEqual(req["fallbacks"], "default")
                self.assertEqual(req["betas"], [FALLBACK_BETA])

    def test_refusal_fallback_off_for_other_models(self):
        for model in ("claude-haiku-5-5", "claude-sonnet-4-6", "claude-opus-4-6"):
            with self.subTest(model=model):
                req = self.llm.build_request(model, self.msgs)
                self.assertNotIn("fallbacks", req)
                self.assertNotIn("betas", req)

    def test_refusal_fallback_can_be_switched_off(self):
        self.llm.REFUSAL_FALLBACK_ENABLED = False
        req = self.llm.build_request("claude-sonnet-5-6", self.msgs)
        self.assertNotIn("fallbacks", req)
        self.assertNotIn("betas", req)

    def test_messages_api_picks_beta_only_when_betas_present(self):
        client = FakeClient()
        client.beta.messages = object()  # make the two namespaces distinguishable
        with_beta = self.llm.build_request("claude-sonnet-5-6", self.msgs)
        without_beta = self.llm.build_request("claude-haiku-5-5", self.msgs)
        self.assertIs(self.llm.messages_api(client, with_beta), client.beta.messages)
        self.assertIs(self.llm.messages_api(client, without_beta), client.messages)


# ---------------------------------------------------------------------------
# game/llm.py : extract_text, create_text, describe_error
# ---------------------------------------------------------------------------
class ReadingResponses(unittest.TestCase):
    def setUp(self):
        import llm

        self.llm = llm

    def test_text_found_after_thinking_block(self):
        response = make_response([thinking_block(), text_block("The story.")])
        self.assertEqual(self.llm.extract_text(response), "The story.")

    def test_multiple_text_blocks_are_joined(self):
        response = make_response([text_block("One. "), thinking_block(), text_block("Two.")])
        self.assertEqual(self.llm.extract_text(response), "One. Two.")

    def test_empty_content_gives_empty_string(self):
        self.assertEqual(self.llm.extract_text(make_response([])), "")

    def test_refusal_raises(self):
        response = make_response([text_block("partial")], stop_reason="refusal")
        with self.assertRaises(self.llm.NarrationRefused):
            self.llm.extract_text(response)

    def test_create_text_sends_built_request_and_returns_text(self):
        client = FakeClient()
        client.messages.response = make_response([thinking_block(), text_block("Result.")])
        text = self.llm.create_text(
            client, "claude-haiku-5-5", [{"role": "user", "content": "x"}], max_tokens=4000, effort="low"
        )
        self.assertEqual(text, "Result.")
        method, kwargs = client.messages.calls[-1]
        self.assertEqual(method, "create")
        self.assertEqual(kwargs["model"], "claude-haiku-5-5")
        self.assertEqual(kwargs["cache_control"], {"type": "ephemeral"})

    def test_describe_error_kinds(self):
        cases = [
            (FakeAPIError(400, "Your credit balance is too low to access the Anthropic API"), "billing"),
            (FakeAPIError(401, "invalid x-api-key"), "auth"),
            (FakeAPIError(403, "permission denied"), "auth"),
            (FakeAPIError(429, "rate limited"), "rate_limit"),
            (FakeAPIError(529, "overloaded"), "overloaded"),
            (FakeAPIError(500, "internal"), "overloaded"),
            (FakeAPIError(400, "max_tokens: invalid"), "bad_request"),
            (self.llm.NarrationRefused("declined"), "refusal"),
            (ValueError("something else"), "unknown"),
        ]
        for exc, expected in cases:
            with self.subTest(expected=expected, exc=str(exc)):
                info = self.llm.describe_error(exc)
                self.assertEqual(info["kind"], expected)
                self.assertTrue(info["message"])

    def test_player_message_never_leaks_api_details(self):
        exc = FakeAPIError(400, "Error code: 400 - Your credit balance is too low")
        message = self.llm.describe_error(exc)["message"].lower()
        for leaked in ("credit", "error code", "api", "anthropic", "400"):
            self.assertNotIn(leaked, message)


# ---------------------------------------------------------------------------
# game/config.py
# ---------------------------------------------------------------------------
class ConfigDefaults(unittest.TestCase):
    def setUp(self):
        import config

        self.config = config

    def default(self, name, expected):
        if os.environ.get(name):
            self.skipTest(f"{name} is overridden in the environment")
        self.assertEqual(getattr(self.config, name), expected)

    # Models chosen at the owner's request on 2026-12-23: best story quality
    # without a large cost increase. Changing these changes what players get.
    def test_narrative_model(self):
        self.default("NARRATIVE_MODEL", "claude-sonnet-5-6")

    def test_premium_model(self):
        self.default("PREMIUM_MODEL", "claude-opus-5-6")

    def test_scene_model(self):
        self.default("SCENE_MODEL", "claude-sonnet-5-6")

    def test_effort_defaults(self):
        self.default("NARRATIVE_EFFORT", "low")
        self.default("PREMIUM_EFFORT", "medium")

    def test_token_limits_leave_room_for_thinking(self):
        self.assertGreaterEqual(self.config.NARRATIVE_MAX_TOKENS, 4000)
        self.assertGreaterEqual(self.config.PREMIUM_MAX_TOKENS, 8000)
        # Non-streaming calls must stay under SDK HTTP timeouts.
        self.assertLessEqual(self.config.PREMIUM_MAX_TOKENS, 16000)


# ---------------------------------------------------------------------------
# game/game_api.py : NarrativeEngine uses the new request shape
# ---------------------------------------------------------------------------
class EngineAfterUpgrade(unittest.TestCase):
    def setUp(self):
        import config

        self.config = config
        self.client = FakeClient()
        self.engine = make_engine(self.client)

    def test_streaming_request_shape(self):
        self.client.messages.stream_chunks = ["Story."]
        drain(self.engine.generate_streaming("go"))
        method, kwargs = self.client.messages.calls[-1]
        self.assertEqual(method, "stream")
        self.assertEqual(kwargs["model"], self.config.NARRATIVE_MODEL)
        self.assertEqual(kwargs["max_tokens"], self.config.NARRATIVE_MAX_TOKENS)
        self.assertEqual(kwargs["cache_control"], {"type": "ephemeral"})
        self.assertEqual(kwargs["system"], "SYSTEM PROMPT FOR TESTS")

    def test_old_model_request_is_otherwise_unchanged(self):
        self.client.messages.stream_chunks = ["Story."]
        drain(self.engine.generate_streaming("go", model="claude-sonnet-4-6"))
        kwargs = self.client.messages.last_kwargs
        for key in ("output_config", "fallbacks", "betas", "temperature", "extra_body", "thinking"):
            self.assertNotIn(key, kwargs)

    def test_new_model_chosen_in_lab_gets_effort_and_fallback(self):
        self.client.messages.stream_chunks = ["Story."]
        drain(self.engine.generate_streaming("go", model="claude-sonnet-5-6"))
        kwargs = self.client.messages.last_kwargs
        self.assertEqual(kwargs["model"], "claude-sonnet-5-6")
        self.assertEqual(kwargs["max_tokens"], self.config.NARRATIVE_MAX_TOKENS)
        self.assertEqual(kwargs["output_config"], {"effort": self.config.NARRATIVE_EFFORT})
        self.assertEqual(kwargs["fallbacks"], "default")

    def test_streaming_with_premium_model_uses_premium_settings(self):
        import game_api

        self.client.messages.stream_chunks = ["Ending."]
        drain(self.engine.generate_streaming("end", model=game_api.PREMIUM_MODEL))
        kwargs = self.client.messages.last_kwargs
        self.assertEqual(kwargs["model"], game_api.PREMIUM_MODEL)
        self.assertEqual(kwargs["max_tokens"], self.config.PREMIUM_MAX_TOKENS)

    def test_premium_effort_applies_once_premium_is_a_new_model(self):
        import game_api

        saved = game_api.PREMIUM_MODEL
        game_api.PREMIUM_MODEL = "claude-opus-5-6"
        try:
            self.client.messages.stream_chunks = ["Ending."]
            drain(self.engine.generate_streaming("end", model="claude-opus-5-6"))
        finally:
            game_api.PREMIUM_MODEL = saved
        kwargs = self.client.messages.last_kwargs
        self.assertEqual(kwargs["max_tokens"], self.config.PREMIUM_MAX_TOKENS)
        self.assertEqual(kwargs["output_config"], {"effort": self.config.PREMIUM_EFFORT})

    def test_temperature_override_still_reaches_old_models(self):
        self.client.messages.stream_chunks = ["Story."]
        drain(self.engine.generate_streaming("go", model="claude-sonnet-4-6", temperature=0.9))
        kwargs = self.client.messages.last_kwargs
        self.assertNotIn("temperature", kwargs)
        self.assertEqual(kwargs["extra_body"], {"temperature": 0.9})

    def test_temperature_override_does_not_reach_new_models(self):
        self.client.messages.stream_chunks = ["Story."]
        drain(self.engine.generate_streaming("go", model="claude-sonnet-5-6", temperature=0.9))
        kwargs = self.client.messages.last_kwargs
        self.assertNotIn("temperature", kwargs)
        self.assertNotIn("extra_body", kwargs)

    def test_non_streaming_generate_reads_text_after_thinking(self):
        self.client.messages.response = make_response(
            [thinking_block(), text_block("The chronicle.")]
        )
        result = self.engine.generate("write the chronicle")
        self.assertEqual(result, "The chronicle.")
        method, kwargs = self.client.messages.calls[-1]
        self.assertEqual(method, "create")
        self.assertEqual(kwargs["model"], self.config.PREMIUM_MODEL)
        self.assertEqual(kwargs["max_tokens"], self.config.PREMIUM_MAX_TOKENS)
        self.assertEqual(kwargs["cache_control"], {"type": "ephemeral"})

    def test_refused_stream_reports_refusal_and_discards_partial_text(self):
        self.client.messages.stream_chunks = ["PARTIAL-REFUSED-TEXT"]
        self.client.messages.stream_stop_reason = "refusal"
        messages, result = drain(self.engine.generate_streaming("go"))
        errors = [m for m in messages if m["type"] == "error"]
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0]["data"]["kind"], "refusal")
        self.assertNotIn("PARTIAL-REFUSED-TEXT", result)
        self.assertNotIn("PARTIAL-REFUSED-TEXT", self.engine.messages[-1]["content"])

    def test_billing_failure_is_labelled_and_hides_details(self):
        self.client.messages.raise_exc = FakeAPIError(
            400, "Error code: 400 - Your credit balance is too low to access the Anthropic API"
        )
        with self.assertLogs(level="ERROR") as logs:
            messages, result = drain(self.engine.generate_streaming("go"))
        errors = [m for m in messages if m["type"] == "error"]
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0]["data"]["kind"], "billing")
        self.assertNotIn("credit", errors[0]["data"]["message"].lower())
        # The real reason must be in the server log so an outage is visible.
        self.assertTrue(any("billing" in line for line in logs.output))
        self.assertTrue(result)  # unchanged: game still falls back to demo text

    def test_non_streaming_failure_is_logged_not_swallowed(self):
        self.client.messages.raise_exc = FakeAPIError(401, "invalid x-api-key")
        with self.assertLogs(level="ERROR") as logs:
            result = self.engine.generate("write the chronicle")
        self.assertTrue(any("auth" in line for line in logs.output))
        self.assertTrue(result)


# ---------------------------------------------------------------------------
# Whole-codebase checks
# ---------------------------------------------------------------------------
class SourceChecks(unittest.TestCase):
    def game_files(self):
        return sorted(glob.glob(os.path.join(GAME, "*.py")))

    def test_no_first_block_text_access(self):
        offenders = [
            os.path.basename(p) for p in self.game_files() if ".content[0].text" in read(p)
        ]
        self.assertEqual(offenders, [], "use llm.extract_text(response) instead of .content[0].text")

    def test_model_ids_live_only_in_config_and_llm(self):
        allowed = {"config.py", "llm.py", "lab_service.py"}  # lab_service holds the Lab's model picker
        offenders = []
        for path in self.game_files():
            name = os.path.basename(path)
            if name in allowed:
                continue
            source = read(path)
            for marker in ('"claude-', "'claude-"):
                if marker in source:
                    offenders.append(name)
                    break
        self.assertEqual(offenders, [], "import model names from config.py instead of hardcoding them")

    def test_no_sdk_call_passes_temperature_directly(self):
        offenders = []
        for path in self.game_files():
            if os.path.basename(path) == "llm.py":
                continue
            source = read(path)
            for call in ("messages.create(", "messages.stream("):
                start = 0
                while True:
                    index = source.find(call, start)
                    if index == -1:
                        break
                    window = source[index:index + 400]
                    if "temperature" in window:
                        offenders.append(os.path.basename(path))
                    start = index + 1
        self.assertEqual(sorted(set(offenders)), [])

    def test_lab_model_picker_offers_new_models(self):
        import lab_service

        ids = {m["id"] for m in lab_service.get_available_models()}
        for model in ("claude-opus-5-6", "claude-sonnet-5-6", "claude-haiku-5-5"):
            self.assertIn(model, ids)

    def test_sdk_requirement_is_pinned_below_1(self):
        # SDK 1.x (httpx2 + truststore) raises RecursionError on every request
        # under the server's gevent monkey patching. Found by live testing on
        # 2026-12-23. Do not raise this pin without re-testing a real turn
        # through the running server.
        for filename in ("requirements.txt", "pyproject.toml"):
            with self.subTest(file=filename):
                source = read(os.path.join(REPO, filename))
                self.assertNotIn("anthropic>=0.40.0", source)
                self.assertIn("anthropic>=0.125,<1", source)


if __name__ == "__main__":
    unittest.main()


class ImageModelTests(unittest.TestCase):
    """OpenAI withdrew gpt-image-1 and gpt-image-1.5 (found 2026-12-23)."""

    def test_image_model_default(self):
        import importlib
        import config

        saved = os.environ.pop("IMAGE_MODEL", None)
        try:
            importlib.reload(config)
            self.assertEqual(config.IMAGE_MODEL, "gpt-image-2")
        finally:
            if saved is not None:
                os.environ["IMAGE_MODEL"] = saved
            importlib.reload(config)

    def test_no_withdrawn_image_models_in_code(self):
        root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        paths = [os.path.join(root, "game", name) for name in os.listdir(os.path.join(root, "game")) if name.endswith(".py")]
        paths.append(os.path.join(root, "frontend", "src", "components", "lab", "image-lab.tsx"))
        for path in paths:
            with open(path, encoding="utf-8") as handle:
                source = handle.read()
            for dead in ('"gpt-image-1"', '"gpt-image-1.5"', "'gpt-image-1.5'", '"dall-e-3"'):
                self.assertNotIn(dead, source, "%s still uses %s" % (os.path.basename(path), dead))
