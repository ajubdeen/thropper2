"""BASELINE tests: behaviour that must NOT change.

These pass on the code as it was before the model upgrade and must still pass
after it. If one of these fails after your change, you broke existing
behaviour: fix the code, do not edit the test.
"""
import unittest

from tests.fakes import FakeAPIError, FakeClient, chunk_text, drain, make_engine


class StreamingBaseline(unittest.TestCase):
    def setUp(self):
        self.client = FakeClient()
        self.engine = make_engine(self.client)

    def run_stream(self, chunks):
        self.client.messages.stream_chunks = chunks
        return drain(self.engine.generate_streaming("the player prompt"))

    def test_plain_text_is_streamed_and_returned(self):
        messages, result = self.run_stream(["You arrive ", "in Athens. ", "[A] Walk on"])
        self.assertEqual(chunk_text(messages), "You arrive in Athens. [A] Walk on")
        self.assertEqual(result, "You arrive in Athens. [A] Walk on")

    def test_history_gets_user_then_assistant(self):
        _, result = self.run_stream(["Story text."])
        self.assertEqual(
            self.engine.messages,
            [
                {"role": "user", "content": "the player prompt"},
                {"role": "assistant", "content": result},
            ],
        )

    def test_history_content_is_plain_strings(self):
        # Saves are JSON and old saves must keep loading: history stays text only.
        self.run_stream(["Story text."])
        for message in self.engine.messages:
            self.assertIsInstance(message["content"], str)

    def test_anchor_tag_split_across_chunks_is_hidden(self):
        messages, result = self.run_stream(
            ["You walk in. ", "<anch", "ors>belonging:+1</anc", "hors>", " The end."]
        )
        shown = chunk_text(messages)
        self.assertIn("You walk in.", shown)
        self.assertIn("The end.", shown)
        self.assertNotIn("anchors", shown)
        self.assertNotIn("belonging", shown)
        # The full raw response (with tags) is still returned for parsing.
        self.assertIn("<anchors>belonging:+1</anchors>", result)

    def test_all_hidden_tags_are_hidden(self):
        for tag in ("anchors", "character_name", "key_npc", "wisdom"):
            with self.subTest(tag=tag):
                self.setUp()
                messages, result = self.run_stream(
                    ["Before. ", f"<{tag}>SECRET</{tag}>", " After."]
                )
                shown = chunk_text(messages)
                self.assertNotIn("SECRET", shown)
                self.assertNotIn(tag, shown)
                self.assertIn("Before.", shown)
                self.assertIn("After.", shown)
                self.assertIn(f"<{tag}>SECRET</{tag}>", result)

    def test_request_carries_system_prompt_and_history(self):
        self.run_stream(["Story."])
        method, kwargs = self.client.messages.calls[-1]
        self.assertEqual(method, "stream")
        self.assertEqual(kwargs["system"], "SYSTEM PROMPT FOR TESTS")
        self.assertEqual(kwargs["messages"][0], {"role": "user", "content": "the player prompt"})

    def test_api_failure_raises_and_leaves_conversation_untouched(self):
        # A failed call must never be replaced by placeholder text: during past
        # outages that let players score points on fake turns.
        import game_api

        self.client.messages.raise_exc = FakeAPIError(500, "boom")
        before = list(self.engine.messages)
        with self.assertRaises(game_api.NarrationFailed) as caught:
            drain(self.engine.generate_streaming("the player prompt"))
        self.assertEqual(caught.exception.info["kind"], "overloaded")
        self.assertEqual(self.engine.messages, before)

    def test_demo_mode_without_client_still_streams(self):
        engine = make_engine(None)
        messages, result = drain(engine.generate_streaming("arrival"))
        self.assertTrue(chunk_text(messages).strip())
        self.assertTrue(result)


if __name__ == "__main__":
    unittest.main()
