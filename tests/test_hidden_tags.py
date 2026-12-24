"""Hidden tags (<anchors>, <character_name>, <key_npc>, <wisdom>) must never
reach the player, whatever order they come in and however the stream is cut.

Regression tests for the 2026-12-23 bug where a resumed game showed the story
twice with <key_npc> / <wisdom> tags at the bottom.
"""
import itertools
import unittest

from tests.fakes import FakeClient, chunk_text, drain, make_engine

TAGS = {
    "anchors": "<anchors>belonging[+5] legacy[+2]</anchors>",
    "character_name": "<character_name>Tomas</character_name>",
    "key_npc": "<key_npc>Silas Greer</key_npc>",
    "wisdom": "<wisdom>local_customs</wisdom>",
}
SECRETS = ("Silas Greer", "local_customs", "belonging[", "Tomas", "key_npc", "wisdom", "anchors", "character_name")


def filtered(chunks):
    import game_api

    tag_filter = game_api.HiddenTagFilter()
    return "".join(tag_filter.feed(chunk) for chunk in chunks) + tag_filter.flush()


class HiddenTagFilterTests(unittest.TestCase):
    def assert_clean(self, shown):
        for secret in SECRETS:
            self.assertNotIn(secret, shown)

    def test_every_tag_order_in_one_chunk(self):
        # The old filter leaked a tag when a later-listed tag came before an
        # earlier-listed one in the same chunk (e.g. <wisdom> before <key_npc>).
        for order in itertools.permutations(TAGS):
            with self.subTest(order=order):
                text = "The story.\n[A] One\n[B] Two\n" + "\n".join(TAGS[name] for name in order)
                shown = filtered([text])
                self.assert_clean(shown)
                self.assertIn("The story.", shown)
                self.assertIn("[B] Two", shown)

    def test_every_split_point(self):
        text = "Start. " + TAGS["wisdom"] + " middle " + TAGS["key_npc"] + TAGS["anchors"] + " end."
        for cut in range(1, len(text)):
            with self.subTest(cut=cut):
                shown = filtered([text[:cut], text[cut:]])
                self.assert_clean(shown)
                self.assertEqual(shown, "Start.  middle  end.")

    def test_one_character_at_a_time(self):
        text = "Start. " + TAGS["key_npc"] + "\n" + TAGS["key_npc"].replace("Silas Greer", "Silas Greer II") + " end."
        shown = filtered(list(text))
        self.assert_clean(shown)
        self.assertEqual(shown, "Start. \n end.")

    def test_two_tags_of_the_same_kind(self):
        shown = filtered(["A <key_npc>Silas Greer</key_npc> B <key_npc>Silas Greer</key_npc> C"])
        self.assertEqual(shown, "A  B  C")

    def test_ordinary_angle_brackets_are_kept(self):
        text = "He scratched 3 < 5 on the slate, then <i>smiled</i> and wrote a <- b."
        self.assertEqual(filtered([text]), text)
        self.assertEqual(filtered(list(text)), text)

    def test_unfinished_hidden_tag_at_end_is_dropped(self):
        self.assertEqual(filtered(["The end. ", "<wisdom>local_cus"]), "The end. ")

    def test_tags_are_matched_whatever_the_letter_case(self):
        self.assertEqual(filtered(["A <Key_NPC>Silas Greer</KEY_npc> B"]), "A  B")

    def test_engine_hides_tags_in_any_order(self):
        client = FakeClient()
        engine = make_engine(client)
        client.messages.stream_chunks = [
            "You meet a trader.\n[A] Talk\n",
            TAGS["wisdom"] + "\n" + TAGS["key_npc"] + "\n" + TAGS["anchors"],
        ]
        messages, result = drain(engine.generate_streaming("go"))
        shown = chunk_text(messages)
        self.assert_clean(shown)
        self.assertIn("You meet a trader.", shown)
        self.assertIn(TAGS["key_npc"], result)  # raw response still has tags for the engine


class ResumeNarrativeTests(unittest.TestCase):
    def test_resume_strips_every_hidden_tag(self):
        import re

        source = open(__import__("game_api").__file__, encoding="utf-8").read()
        match = re.search(r"clean_narrative = (.+)", source)
        self.assertIsNotNone(match)
        self.assertIn("strip_event_tags", match.group(1))
        self.assertIn("strip_anchor_tags", match.group(1))

    def test_strip_functions_remove_all_four_tags(self):
        from event_parsing import strip_event_tags
        from fulfillment import strip_anchor_tags

        raw = "The story.\n" + "\n".join(TAGS.values())
        clean = strip_event_tags(strip_anchor_tags(raw)).strip()
        self.assertEqual(clean, "The story.")


if __name__ == "__main__":
    unittest.main()


class LeaderboardJoinTests(unittest.TestCase):
    """A game id can have several leaderboard rows (a finished game that was
    later resumed and abandoned). Only the row for the same ending may show
    the Annals story and portrait."""

    def test_join_matches_era_and_ending(self):
        import os

        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "game", "db.py")
        with open(path, encoding="utf-8") as handle:
            source = handle.read()
        self.assertEqual(source.count("LEFT JOIN aoa_entries a ON l.game_id = a.game_id"), 3)
        self.assertEqual(source.count("AND a.final_era = l.final_era AND a.ending_type = l.ending_type"), 3)
        self.assertEqual(source.count("self.HAS_STORY"), 3)
