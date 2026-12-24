"""Live end-to-end check (real API on the configured models, roughly a dollar,
needs the local database). Plays two complete games and checks every step:

  game 1: arrival -> turns -> window opens -> wait -> save/load -> leave ->
          second era -> window -> stay forever -> ending -> score -> Annals
  game 2: a few turns -> quit -> debrief

Run from the repo root:  py tests/live_full_playthrough.py
No portrait is painted (OPENAI_API_KEY is removed for the run).
"""
import contextlib
import io
import logging
import os
import re
import sys
import time

os.environ.pop("OPENAI_API_KEY", None)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "game"))
logging.disable(logging.CRITICAL)

import game_api  # noqa: E402
import db  # noqa: E402
from prompt_overrides import load_overrides_from_db  # noqa: E402

USER = "playthrough-test"
TAG = re.compile(r"</?(anchors|key_npc|wisdom|character_name)\b", re.IGNORECASE)
problems, notes = [], []
stats = {"turns": 0, "fallback_choice_sets": 0, "classifier_calls": 0, "anchor_tag_missing": 0,
         "anchor_tag_unreadable": 0, "window_turns": 0, "secs": []}


def run(fn, *args):
    start = time.time()
    with contextlib.redirect_stdout(io.StringIO()):
        out = fn(*args)
    stats["secs"].append(time.time() - start)
    return out


def kinds(msgs):
    return [m["type"] for m in msgs]


def shown(msgs):
    return "".join(m["data"].get("text", "") for m in msgs if m["type"] in ("narrative", "narrative_chunk"))


def problem(where, what):
    problems.append(f"{where}: {what}")
    print("  PROBLEM", where, "-", what, flush=True)


def check_scene(where, api, msgs, expect_choices=3):
    text = shown(msgs)
    if len(text.strip()) < 150:
        problem(where, f"story text too short ({len(text)} chars)")
    if TAG.search(text):
        problem(where, "hidden tag visible to the player")
    errors = [m for m in msgs if m["type"] == "error"]
    if errors:
        problem(where, f"error shown: {errors[0]['data']}")
    sets = [m for m in msgs if m["type"] == "choices"]
    if not sets:
        problem(where, "no choices sent")
        return
    choices = sets[-1]["data"]["choices"]
    if len(choices) != expect_choices:
        problem(where, f"{len(choices)} choices instead of {expect_choices}: {[c['text'][:40] for c in choices]}")
    if any(c["text"] in [f["text"] for f in game_api.fallback_choices(True) + game_api.fallback_choices(False)] for c in choices):
        stats["fallback_choice_sets"] += 1
        problem(where, "fallback choices were needed (reply had none)")
    raw = api.narrator.messages[-1]["content"] if api.narrator.messages else ""
    if "<anchors" not in raw.lower():
        stats["anchor_tag_missing"] += 1
        notes.append(f"{where}: reply had no <anchors> tag")
    elif not re.search(r"(belonging|legacy|freedom)\s*[\[\(:=]?\s*[+\-]?\d+", raw, re.IGNORECASE):
        stats["anchor_tag_unreadable"] += 1
        problem(where, "anchors tag could not be read")


def window_labels(api):
    return [c.get("intent") for c in api.state.last_choices]


def pick(api, intent):
    for c in api.state.last_choices:
        if c.get("intent", "continue") == intent:
            return c["id"]
    return None


def play_until_window(session, where, max_turns=14):
    api = session.api
    for n in range(max_turns):
        if api.state.time_machine.window_active:
            return True
        choice = api.state.last_choices[n % len(api.state.last_choices)]["id"]
        msgs = run(session.choose, choice)
        stats["turns"] += 1
        check_scene(f"{where} turn {n + 1}", api, msgs)
        print(f"  {where} turn {n + 1}: ok ({stats['secs'][-1]:.0f}s)", flush=True)
    return api.state.time_machine.window_active


def check_window(where, api, expect_stay):
    stats["window_turns"] += 1
    labels = window_labels(api)
    if labels.count("leave_era") != 1:
        problem(where, f"expected exactly one leave choice, labels={labels}, texts={[c['text'][:50] for c in api.state.last_choices]}")
    stay = labels.count("stay_forever")
    if expect_stay and stay != 1:
        problem(where, f"player may stay but stay choices={stay}: {[c['text'][:50] for c in api.state.last_choices]}")
    if not expect_stay and stay:
        problem(where, "stay-forever offered although the player has not built enough")
    print(f"  {where}: window open, labels={labels}", flush=True)


def cleanup():
    with db.get_db() as conn:
        with conn.cursor() as cur:
            for table in ("leaderboard_entries", "aoa_entries", "game_saves", "game_histories"):
                cur.execute(f"DELETE FROM {table} WHERE user_id = %s", (USER,))


def main():
    load_overrides_from_db()
    cleanup()
    original = game_api.GameAPI._classify_window_choices

    def counting(self, choices):
        stats["classifier_calls"] += 1
        return original(self, choices)

    game_api.GameAPI._classify_window_choices = counting

    # ---------------- game 1 ----------------
    print("GAME 1", flush=True)
    s = game_api.GameSession(user_id=USER)
    run(s.start); run(s.set_name, "Tester"); run(s.set_region, "european")
    msgs = run(s.enter_first_era)
    api = s.api
    check_scene("era 1 arrival", api, msgs)
    if "era_arrival" not in kinds(msgs):
        problem("era 1 arrival", "no era_arrival message")
    if not api.state.current_era.character_name:
        problem("era 1 arrival", "character name not captured")
    era1 = api.current_era["name"]

    if not play_until_window(s, "era 1"):
        problem("era 1", "window never opened")
    check_window("era 1 window turn 1", api, expect_stay=api.state.can_stay_meaningfully)

    msgs = run(s.choose, pick(api, "continue")); stats["turns"] += 1
    check_scene("era 1 window turn 2 (waited)", api, msgs)
    if not api.state.time_machine.window_active:
        problem("era 1 window", "window closed after one waiting turn")
    check_window("era 1 window turn 2", api, expect_stay=api.state.can_stay_meaningfully)

    # save, load in a brand-new session, resume
    run(s.save)
    s2 = game_api.GameSession(user_id=USER)
    run(s2.load, api.game_id)
    msgs = run(s2.resume)
    api = s2.api
    if "choices" not in kinds(msgs) or TAG.search(shown(msgs)) or not shown(msgs).strip():
        problem("save/load", "resume did not restore a clean scene with choices")
    if window_labels(api).count("leave_era") != 1:
        problem("save/load", f"leave label lost across save/load: {window_labels(api)}")
    s = s2

    msgs = run(s.choose, pick(api, "leave_era"))
    if "departure" not in kinds(msgs) or not any(m["type"] == "waiting_input" and m["data"]["action"] == "continue_to_next_era" for m in msgs):
        problem("leave", f"leaving did not produce departure + continue: {kinds(msgs)}")
    if len(shown(msgs).strip()) < 100 or TAG.search(shown(msgs)):
        problem("leave", "departure text missing or shows tags")
    if "waiting_input" not in kinds(run(s.sync)):
        problem("leave", "sync after departure does not offer continue")
    msgs = run(s.continue_to_next_era)
    check_scene("era 2 arrival", api, msgs)
    if api.current_era["name"] == era1:
        problem("era 2 arrival", "same era again")
    if api.state.eras_count != 2:
        problem("era 2 arrival", f"eras visited = {api.state.eras_count}")
    print(f"  moved from {era1} to {api.current_era['name']}", flush=True)

    for n in range(3):
        msgs = run(s.choose, "ABC"[n]); stats["turns"] += 1
        check_scene(f"era 2 turn {n + 1}", api, msgs)
    # Give the player enough roots to be allowed to stay (reaching it naturally takes much longer).
    f = api.state.fulfillment
    f.belonging.value, f.legacy.value, f.freedom.value = 75, 60, 30
    if not api.state.can_stay_meaningfully:
        problem("era 2", "could not make the player eligible to stay")
    if not play_until_window(s, "era 2"):
        problem("era 2", "window never opened")
    check_window("era 2 window", api, expect_stay=True)

    stay = pick(api, "stay_forever")
    msgs = run(s.choose, stay) if stay else []
    ending = shown(msgs)
    if "staying_forever" not in kinds(msgs) or not any(m["type"] == "waiting_input" and m["data"]["action"] == "continue_to_score" for m in msgs):
        problem("stay forever", f"did not reach the ending: {kinds(msgs)}")
    if len(ending.strip()) < 600 or TAG.search(ending):
        problem("stay forever", f"ending text short or shows tags ({len(ending)} chars)")
    synced = run(s.sync)
    if shown(synced).strip()[:80] != ending.strip()[:80] or "waiting_input" not in kinds(synced):
        problem("stay forever", "sync after the ending does not re-send it")
    msgs = run(s.continue_to_score)
    final = [m for m in msgs if m["type"] == "final_score"]
    if not final:
        problem("score", "no final score")
    else:
        data = final[0]["data"]
        if not data.get("ending_narrative") or TAG.search(data["ending_narrative"]):
            problem("score", "ending narrative missing or shows tags")
        annals = data.get("annals") or {}
        if not annals.get("qualified"):
            problem("score", f"game did not qualify for the Annals: {annals}")
        elif not (annals.get("historian_narrative") or "").lstrip().startswith("#"):
            problem("score", "historian's account missing or has no title line")
        print(f"  final score {data['total']}, annals qualified={annals.get('qualified')}", flush=True)
    rows = [r for r in db.storage.get_user_scores(USER, 5)]
    if not rows or not rows[0].get("historian_narrative") or not rows[0].get("ending_narrative"):
        problem("leaderboard", "finished game not listed with its story")

    # ---------------- game 2 ----------------
    print("GAME 2", flush=True)
    s = game_api.GameSession(user_id=USER)
    run(s.start); run(s.set_name, "Quitter"); run(s.set_region, "european")
    check_scene("game 2 arrival", s.api, run(s.enter_first_era))
    for n in range(3):
        msgs = run(s.choose, "CBA"[n]); stats["turns"] += 1
        check_scene(f"game 2 turn {n + 1}", s.api, msgs)
    msgs = run(s.choose, "Q")
    final = [m for m in msgs if m["type"] == "final_score"]
    debrief = shown(msgs)
    if not final:
        problem("quit", "no final score")
    if len(debrief.strip()) < 200 or TAG.search(debrief):
        problem("quit", f"debrief missing or shows tags ({len(debrief)} chars)")
    if final and (final[0]["data"].get("annals") or {}).get("qualified"):
        problem("quit", "abandoned game qualified for the Annals")

    cleanup()
    secs = sorted(stats.pop("secs"))
    print("\nSTATS", stats, f"| median step {secs[len(secs) // 2]:.0f}s, slowest {secs[-1]:.0f}s")
    for note in notes:
        print("NOTE", note)
    print(f"\n{len(problems)} PROBLEM(S)")
    for p in problems:
        print(" -", p)
    print("RESULT:", "ALL GOOD" if not problems else "PROBLEMS FOUND")


if __name__ == "__main__":
    main()
