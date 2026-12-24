"""Leaving and staying must be recognised whatever words the storyteller uses.

Regression tests for the 2026-12-23 production bug: the leave option was
worded "Touch the device and go...", ran as an ordinary turn, and left the
player with a departure story and no way to continue.
"""
import unittest

import tests  # noqa: F401  (puts game/ on the path)
from choice_intent import (
    ChoiceIntent, choice_intent, detect_choice_intent, fallback_choices,
    filter_choices, get_choice_intent_for_submission, label_choices,
)

PROD_CHOICES = [
    {"id": "A", "text": "Touch the device and go. Davy has the method now, and this time the leaving is yours to choose."},
    {"id": "B", "text": "Let them in and read Nan's pages, then show Davy how to send the Birley's evidence to Inspector Horner himself."},
    {"id": "C", "text": "Cross the river on Sunday and sit at Mary's table, to learn what she wants from you while the light on your wrist still burns."},
]


def copy(choices):
    return [dict(c) for c in choices]


class PatternTests(unittest.TestCase):
    def test_production_wordings_are_leave(self):
        for text in (
            PROD_CHOICES[0]["text"],
            "Touch the device and leave. Silas, Margaret and everything you built must go on without James Calloway.",
            "Activate the time machine and leave this era behind",
            "Press the device.",
        ):
            with self.subTest(text=text):
                self.assertEqual(detect_choice_intent(text, True), ChoiceIntent.LEAVE_ERA)

    def test_story_choices_stay_story_choices(self):
        for text in (PROD_CHOICES[1]["text"], PROD_CHOICES[2]["text"],
                     "Let the window wait. Take your ledgers to Worth while the light still pulses under your sleeve.",
                     "Hide the device under the floorboards and go back to the mill."):
            with self.subTest(text=text):
                self.assertEqual(detect_choice_intent(text, True), ChoiceIntent.CONTINUE_STORY)

    def test_window_closed_is_always_story(self):
        self.assertEqual(detect_choice_intent(PROD_CHOICES[0]["text"], False), ChoiceIntent.CONTINUE_STORY)


class LabelTests(unittest.TestCase):
    def test_classifier_decides_when_patterns_find_no_leave(self):
        choices = [{"id": "A", "text": "Step through the shimmer and let 1832 fall away."},
                   {"id": "B", "text": "Go back to the mill."},
                   {"id": "C", "text": "Put down roots: marry Mary and never look at the light again."}]
        calls = []

        def classify(cs):
            calls.append(cs)
            return {"A": "leave_era", "B": "continue", "C": "stay_forever"}

        label_choices(choices, True, classify=classify, expect_stay=True)
        self.assertEqual(len(calls), 1)
        self.assertEqual(get_choice_intent_for_submission("A", choices, True)[0], ChoiceIntent.LEAVE_ERA)
        self.assertEqual(get_choice_intent_for_submission("B", choices, True)[0], ChoiceIntent.CONTINUE_STORY)
        self.assertEqual(get_choice_intent_for_submission("C", choices, True)[0], ChoiceIntent.STAY_FOREVER)

    def test_classifier_not_called_when_patterns_are_enough(self):
        choices = copy(PROD_CHOICES)
        label_choices(choices, True, classify=lambda cs: self.fail("classifier should not run"))
        self.assertEqual(choices[0]["intent"], "leave_era")

    def test_classifier_failure_falls_back_to_patterns(self):
        choices = [{"id": "A", "text": "Go back to the mill."}, {"id": "B", "text": "Press the device."}]

        def broken(cs):
            raise RuntimeError("outage")

        label_choices(choices, True, classify=broken, expect_stay=True)
        self.assertEqual(choices[1]["intent"], "leave_era")
        self.assertEqual(choices[0]["intent"], "continue")

    def test_bad_classifier_output_is_ignored(self):
        choices = [{"id": "A", "text": "Go back to the mill."}]
        label_choices(choices, True, classify=lambda cs: {"A": "explode", "Z": "leave_era"})
        self.assertEqual(choices[0]["intent"], "continue")

    def test_no_labels_when_window_closed(self):
        choices = copy(PROD_CHOICES)
        label_choices(choices, False, classify=lambda cs: self.fail("no classifier when closed"))
        self.assertNotIn("intent", choices[0])
        self.assertEqual(choice_intent(choices[0], False), ChoiceIntent.CONTINUE_STORY)

    def test_stored_label_wins_over_text_and_old_saves_still_work(self):
        labelled = {"id": "A", "text": "Go quietly.", "intent": "leave_era"}
        self.assertEqual(choice_intent(labelled, True), ChoiceIntent.LEAVE_ERA)
        old_save = {"id": "A", "text": "Activate the time machine and leave this era behind"}
        self.assertEqual(choice_intent(old_save, True), ChoiceIntent.LEAVE_ERA)

    def test_filter_drops_labelled_stay_when_not_eligible(self):
        choices = [{"id": "A", "text": "Put down roots.", "intent": "stay_forever"}, {"id": "B", "text": "Go on.", "intent": "continue"}]
        self.assertEqual([c["id"] for c in filter_choices(choices, True, False)], ["B"])
        self.assertEqual(len(filter_choices(choices, True, True)), 2)


class FallbackTests(unittest.TestCase):
    def test_fallback_always_offers_a_way_forward(self):
        opened = fallback_choices(True)
        self.assertEqual(get_choice_intent_for_submission("A", opened, True)[0], ChoiceIntent.LEAVE_ERA)
        self.assertEqual(detect_choice_intent(opened[0]["text"], True), ChoiceIntent.LEAVE_ERA)
        self.assertEqual(get_choice_intent_for_submission("B", opened, True)[0], ChoiceIntent.CONTINUE_STORY)
        closed = fallback_choices(False)
        self.assertEqual(len(closed), 3)
        closed[0]["text"] = "changed"
        self.assertNotEqual(fallback_choices(False)[0]["text"], "changed")


if __name__ == "__main__":
    unittest.main()
