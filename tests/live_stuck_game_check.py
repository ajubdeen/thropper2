"""Live check (real API, a few cents, needs the local database): recreates a
game stuck with an open window and no choices, and checks it can move on.
Run from the repo root:  py tests/live_stuck_game_check.py
"""
import os, sys, re, io, contextlib, logging
m = open(os.path.expanduser(r"~\.claude\projects\C--code-github-anachron-v2\memory\MEMORY.md"), encoding="utf-8").read()
os.environ["ANTHROPIC_API_KEY"] = re.search(r'ANTHROPIC_API_KEY="([^"]+)"', m).group(1)
os.environ["DATABASE_URL"] = "postgresql://postgres:postgres@localhost:5432/anachron_dev"
os.environ["NARRATIVE_MODEL"] = "claude-haiku-5-5"; os.environ["PREMIUM_MODEL"] = "claude-haiku-5-5"
sys.path.insert(0, "game"); logging.disable(logging.CRITICAL)
import game_api
def run(fn, *a):
    with contextlib.redirect_stdout(io.StringIO()): return fn(*a)
kinds = lambda ms: [x["type"] for x in ms]
ok = True
def check(n, c):
    global ok; ok &= bool(c); print(("PASS " if c else "FAIL ") + n)
s = game_api.GameSession(user_id="stuck-test"); run(s.start); run(s.set_name, "T"); run(s.set_region, "european")
run(s.enter_first_era); api = s.api
# Recreate the production stuck state: window open, last reply had no choices, then save and reload.
tm = api.state.time_machine
tm.window_active = True; tm.window_turns_remaining = 2
api.state.phase = game_api.GamePhase.WINDOW_OPEN
api.state.last_choices = []
run(s.save); gid = api.game_id
s2 = game_api.GameSession(user_id="stuck-test"); run(s2.load, gid); ms = run(s2.resume)
ch = [x for x in ms if x["type"] == "choices"]
check("stuck save now shows choices on resume", ch and len(ch[0]["data"]["choices"]) == 2)
ms = run(s2.choose, "A")
check("choosing A leaves the era", "departure" in kinds(ms) and any(x["type"] == "waiting_input" and x["data"]["action"] == "continue_to_next_era" for x in ms))
ms = run(s2.continue_to_next_era)
check("next era arrives with choices", "era_arrival" in kinds(ms) and "choices" in kinds(ms))
# A window turn whose choices use free wording is labelled, and the label is used on submission.
api2 = s2.api
api2.state.last_choices = game_api.label_choices([{"id": "A", "text": "Answer the pulsing light at last and be gone before dawn."}, {"id": "B", "text": "Go to market."}], True, classify=api2._classify_window_choices)
api2.state.time_machine.window_active = True; api2.state.time_machine.window_turns_remaining = 2
check("free wording labelled as leave", api2.state.last_choices[0].get("intent") == "leave_era")
ms = run(s2.choose, "A")
check("free-worded leave choice departs", "departure" in kinds(ms))
import db
with db.get_db() as conn:
    with conn.cursor() as cur: cur.execute("DELETE FROM game_saves WHERE user_id = 'stuck-test'")
print("ALL PASS" if ok else "SOME FAILED")
