"""Live check (real API, a few cents, needs the local database): simulates an
outage in a real game session and checks nothing fake is shown or scored.
Run from the repo root:  py tests/live_outage_check.py
"""
import os, sys, re, io, contextlib, logging
m = open(os.path.expanduser(r"~\.claude\projects\C--code-github-anachron-v2\memory\MEMORY.md"), encoding="utf-8").read()
os.environ["ANTHROPIC_API_KEY"] = re.search(r'ANTHROPIC_API_KEY="([^"]+)"', m).group(1)
os.environ["DATABASE_URL"] = "postgresql://postgres:postgres@localhost:5432/anachron_dev"
os.environ["NARRATIVE_MODEL"] = "claude-haiku-5-5"; os.environ["PREMIUM_MODEL"] = "claude-haiku-5-5"
sys.path.insert(0, "game"); logging.disable(logging.CRITICAL)
import game_api
quiet = contextlib.redirect_stdout(io.StringIO())
def run(fn, *a):
    with quiet: return fn(*a)
def kinds(msgs): return [x["type"] for x in msgs]
def text(msgs): return "".join(x["data"].get("text", "") for x in msgs if x["type"] in ("narrative", "narrative_chunk"))
s = game_api.GameSession(user_id="outage-test")
run(s.start); run(s.set_name, "Tester"); run(s.set_region, "european")
api = s.api; real = api.narrator.client
class Broken:
    class messages:
        @staticmethod
        def stream(**kw): raise RuntimeError("Error code: 400 - Your credit balance is too low")
        @staticmethod
        def create(**kw): raise RuntimeError("Error code: 400 - Your credit balance is too low")
    beta = None
Broken.beta = Broken
ok = True
def check(name, cond):
    global ok; ok &= bool(cond); print(("PASS " if cond else "FAIL ") + name)
# 1. arrival fails
api.narrator.client = Broken
msgs = run(s.enter_first_era)
err = [x for x in msgs if x["type"] == "error"]
check("failed arrival: error with retry action", err and err[-1]["data"].get("retry_action") == "enter_first_era")
check("failed arrival: no era entered, no eras visited", api.current_era is None and not api.state.time_machine.eras_visited)
check("failed arrival: no placeholder text", "Your choice sets events" not in text(msgs) and "choices" not in kinds(msgs))
# 2. arrival works
api.narrator.client = real
msgs = run(s.enter_first_era)
check("arrival ok", "choices" in kinds(msgs) and len(text(msgs)) > 200)
scene = api.state.last_narrative; choices = list(api.state.last_choices)
snap = (api.state.total_turns, api.state.fulfillment.belonging.value, api.state.fulfillment.legacy.value, api.state.fulfillment.freedom.value, len(api.narrator.messages), api.state.time_machine.window_active)
# 3. three failed turns
api.narrator.client = Broken
for i in range(3): msgs = run(s.choose, "A")
now = (api.state.total_turns, api.state.fulfillment.belonging.value, api.state.fulfillment.legacy.value, api.state.fulfillment.freedom.value, len(api.narrator.messages), api.state.time_machine.window_active)
check(f"failed turns: turn count, scores, conversation unchanged {snap} -> {now}", snap == now)
check("failed turn: error shown, no retry button", [x for x in msgs if x["type"] == "error"] and "retry_action" not in [x for x in msgs if x["type"] == "error"][0]["data"])
check("failed turn: previous scene and choices re-sent", "choices" in kinds(msgs) and text(msgs).strip()[:60] == game_api.strip_event_tags(game_api.strip_anchor_tags(scene)).strip()[:60])
check("failed turn: same choices", api.state.last_choices == choices)
check("failed turn: no placeholder text, no tags", "Your choice sets events" not in text(msgs) and "<" not in text(msgs))
# 4. turn works again
api.narrator.client = real
msgs = run(s.choose, "A")
check("turn ok after outage", "choices" in kinds(msgs) and api.state.total_turns == snap[0] + 1 and len(text(msgs)) > 200)
check("sync re-sends scene", "choices" in kinds(run(s.sync)))
# 5. quit during outage
api.narrator.client = Broken
msgs = run(s.choose, "Q")
fs = [x for x in msgs if x["type"] == "final_score"]
check("quit during outage still ends game", bool(fs))
check("quit during outage: no placeholder ending", fs and not fs[0]["data"].get("ending_narrative"))
import db
with db.get_db() as conn:
    with conn.cursor() as cur:
        cur.execute("SELECT ending_narrative FROM leaderboard_entries WHERE user_id = %s ORDER BY id DESC LIMIT 1", ("outage-test",)); row = cur.fetchone()
        check("leaderboard row has empty ending, not placeholder", row is not None and not row[0])
        cur.execute("DELETE FROM leaderboard_entries WHERE user_id = %s", ("outage-test",)); cur.execute("DELETE FROM game_saves WHERE user_id = %s", ("outage-test",))
print("ALL PASS" if ok else "SOME FAILED")
