#!/usr/bin/env python3
"""
Anachron V2 Game Server

Unified Python server that handles:
- Static file serving (React frontend)
- REST API endpoints (game saves, leaderboard, history)
- Socket.IO for real-time game communication

This replaces the Node.js/Express layer from V1.
"""

# Gevent monkey patching must happen first
from gevent import monkey
monkey.patch_all()

import os
import sys
import re
import logging
from datetime import timedelta
from flask import Flask, request, send_from_directory
from flask_socketio import SocketIO, emit as raw_emit

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


def emit(event: str, data: dict):
    """Wrapper for raw_emit."""
    raw_emit(event, data)


# Determine static files directory
STATIC_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'static')
PORTRAITS_DIR = os.environ.get(
    'RAILWAY_VOLUME_MOUNT_PATH',
    os.path.join(os.path.dirname(os.path.dirname(__file__)), 'data', 'portraits')
)

app = Flask(__name__, static_folder=None)
app.config['SECRET_KEY'] = os.environ.get('SESSION_SECRET') or os.urandom(24).hex()

# Session configuration - use Flask's secure signed cookie sessions
# Sessions are cryptographically signed with SECRET_KEY
app.config['SESSION_COOKIE_SECURE'] = os.environ.get('RAILWAY_ENVIRONMENT') is not None  # HTTPS in production
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(days=7)

# Register REST API routes
from routes import api
app.register_blueprint(api)

# Register auth routes and initialize OAuth
from auth import auth, init_oauth
app.register_blueprint(auth)
init_oauth(app)

# Register Narrative Lab routes (admin-only)
from lab_routes import lab
app.register_blueprint(lab)

# Run DB schema creation and migrations on startup (all statements are idempotent)
from init_db import init_db
init_db()

# Load active prompt overrides from DB into memory cache
from prompt_overrides import load_overrides_from_db
load_overrides_from_db()

# Attach any finished portraits that never got linked to their Annals entry.
try:
    from portrait_generator import link_orphan_portraits
    link_orphan_portraits()
except Exception as e:
    logger.error(f"Orphan portrait linking skipped: {e}")

# One-time jobs (each skips work already done).
try:
    from one_time_jobs import start_background_jobs
    start_background_jobs()
except Exception as e:
    logger.error(f"One-time jobs skipped: {e}")

socketio = SocketIO(
    app,
    cors_allowed_origins="*",
    async_mode='gevent',
    ping_timeout=60,
    ping_interval=25
)


# ==================== Static File Serving ====================

@app.route('/')
def serve_index():
    """Serve the React app's index.html."""
    response = send_from_directory(STATIC_DIR, 'index.html')
    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    return response


@app.route('/portraits/<path:filename>')
def serve_portrait(filename):
    """Serve portrait images from data/portraits/ (outside build output)."""
    return send_from_directory(PORTRAITS_DIR, filename)


@app.route('/<path:path>')
def serve_static(path):
    """Serve static files, falling back to index.html for SPA routing."""
    file_path = os.path.join(STATIC_DIR, path)
    if os.path.isfile(file_path):
        return send_from_directory(STATIC_DIR, path)
    # Fall back to index.html — no-cache so browser always fetches the latest bundle
    response = send_from_directory(STATIC_DIR, 'index.html')
    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    return response

from game_api import GameSession

sessions = {}

# The newest session of each signed-in player, kept after their socket drops so
# that a reconnect continues the same game instead of starting from the menu.
# (A dropped socket used to lose the ending text and the portrait link.)
user_sessions = {}


def send(session_data, messages):
    """Send game messages to wherever this session's player is connected now."""
    for msg in messages:
        socketio.emit('message', msg, to=session_data['sid'])


def run_action(session_data, action):
    """Run a slow game action, sending each message as soon as it is produced.

    `action` returns a generator of game messages. The story text arrives in
    small chunks, so the player reads it while it is being written instead of
    watching a spinner. Messages follow the player across a reconnect, and the
    text sent so far is kept so a reconnecting page can catch up.
    """
    if session_data.get('busy'):
        return  # one action at a time (e.g. a double click)
    session_data['busy'] = True
    session_data['streamed'] = ''
    try:
        for msg in action():
            if msg.get('type') == 'narrative_chunk':
                session_data['streamed'] += msg['data'].get('text', '')
            elif msg.get('type') == 'narrative':
                session_data['streamed'] = msg['data'].get('text', '')
            socketio.emit('message', msg, to=session_data['sid'])
            socketio.sleep(0)  # let the message go out before more is generated
    except Exception:
        logger.exception("Game action failed")
        socketio.emit('message', {'type': 'error', 'data': {
            'message': 'Something went wrong on our side. Please try again.', 'kind': 'unknown'
        }}, to=session_data['sid'])
    finally:
        session_data['busy'] = False


def get_session(sid):
    """Get session or emit error"""
    if sid not in sessions:
        emit('message', {'type': 'error', 'data': {'message': 'Session not found'}})
        return None
    return sessions[sid]


@socketio.on('connect')
def handle_connect():
    """Handle new client connection - wait for init event"""
    sid = request.sid
    logger.info(f"Client connected: {sid}")
    # Don't create session yet - wait for init event with user_id


@socketio.on('init')
def handle_init(data):
    """Initialize game session with user_id"""
    sid = request.sid
    user_id = data.get('user_id', 'anonymous')
    logger.info(f"Initializing session for {sid} with user_id: {user_id}")
    
    # A player whose socket dropped mid-game gets their session back.
    previous = user_sessions.get(user_id) if user_id != 'anonymous' else None
    if previous and not previous['connected'] and previous['session'].api.current_era:
        previous['sid'] = sid
        previous['connected'] = True
        sessions[sid] = previous
        logger.info(f"Reattached existing session for {sid}")
        emit('message', {'type': 'ready', 'data': {'user_id': user_id, 'reattached': True}})
        return

    # Create session with user_id
    session = GameSession(user_id=user_id)
    sessions[sid] = {
        'session': session,
        'user_id': user_id,
        'sid': sid,
        'connected': True,
        'busy': False,
    }
    if user_id != 'anonymous':
        user_sessions[user_id] = sessions[sid]

    # Emit ready event - let frontend decide what to do
    emit('message', {'type': 'ready', 'data': {'user_id': user_id}})


@socketio.on('sync')
def handle_sync():
    """After a reconnect: put the current scene back on the player's screen."""
    session_data = get_session(request.sid)
    if not session_data:
        return
    if session_data['busy']:
        # A turn is still being written; the rest will arrive on this socket.
        # Send what was written while the player was disconnected.
        if session_data.get('streamed'):
            emit('message', {'type': 'narrative', 'data': {'text': session_data['streamed'], 'streaming': True}})
        else:
            emit('message', {'type': 'loading', 'data': {'message': 'The story unfolds...'}})
        return
    send(session_data, session_data['session'].sync())


@socketio.on('new_game')
def handle_new_game():
    """Start a new game"""
    sid = request.sid
    session_data = get_session(sid)
    if not session_data:
        return
    
    session = session_data['session']
    messages = session.start()
    for msg in messages:
        emit('message', msg)


@socketio.on('disconnect')
def handle_disconnect():
    """Handle client disconnection"""
    sid = request.sid
    logger.info(f"Client disconnected: {sid}")
    
    if sid in sessions:
        sessions[sid]['connected'] = False
        del sessions[sid]


@socketio.on('set_name')
def handle_set_name(data):
    """Set player name and auto-select European region"""
    sid = request.sid
    session_data = get_session(sid)
    if not session_data:
        return
    
    session = session_data['session']
    name = data.get('name', 'Traveler')
    
    # Set name
    messages = session.set_name(name)
    for msg in messages:
        emit('message', msg)
    
    # Auto-select European region (skip region selection)
    messages = session.set_region('european')
    for msg in messages:
        emit('message', msg)


@socketio.on('set_region')
def handle_set_region(data):
    """Set region preference (fallback if frontend sends it)"""
    sid = request.sid
    session_data = get_session(sid)
    if not session_data:
        return
    
    session = session_data['session']
    region = data.get('region', 'european')
    messages = session.set_region(region)
    for msg in messages:
        emit('message', msg)


@socketio.on('enter_first_era')
def handle_enter_first_era():
    """Enter the first era"""
    sid = request.sid
    session_data = get_session(sid)
    if not session_data:
        return
    
    session = session_data['session']
    run_action(session_data, session.api.enter_first_era)


@socketio.on('choose')
def handle_choose(data):
    """Make a choice"""
    sid = request.sid
    session_data = get_session(sid)
    if not session_data:
        return
    
    session = session_data['session']
    choice = data.get('choice', 'A')
    run_action(session_data, lambda: session.api.make_choice(choice))


@socketio.on('continue_to_next_era')
def handle_continue_to_next_era():
    """Continue to next era after departure"""
    sid = request.sid
    session_data = get_session(sid)
    if not session_data:
        return
    
    session = session_data['session']
    run_action(session_data, session.api.continue_to_next_era)


@socketio.on('continue_to_score')
def handle_continue_to_score():
    """Continue to show final score after ending narrative"""
    sid = request.sid
    session_data = get_session(sid)
    if not session_data:
        return
    
    session = session_data['session']
    run_action(session_data, session.api.continue_to_score)


@socketio.on('get_state')
def handle_get_state():
    """Get current game state"""
    sid = request.sid
    session_data = get_session(sid)
    if not session_data:
        return
    
    session = session_data['session']
    state = session.get_state()
    emit('message', {'type': 'state', 'data': state})


@socketio.on('save')
def handle_save():
    """Save current game"""
    sid = request.sid
    session_data = get_session(sid)
    if not session_data:
        return
    
    session = session_data['session']
    messages = session.save()
    for msg in messages:
        emit('message', msg)


@socketio.on('load')
def handle_load(data):
    """Load a saved game"""
    sid = request.sid
    session_data = get_session(sid)
    if not session_data:
        return
    
    session = session_data['session']
    game_id = data.get('game_id')
    if not game_id:
        emit('message', {'type': 'error', 'data': {'message': 'No game_id provided'}})
        return
    
    messages = session.load(game_id)
    for msg in messages:
        emit('message', msg)


@socketio.on('resume')
def handle_resume():
    """Resume a loaded game"""
    sid = request.sid
    session_data = get_session(sid)
    if not session_data:
        return
    
    session = session_data['session']
    messages = session.resume()
    for msg in messages:
        emit('message', msg)


@socketio.on('list_saves')
def handle_list_saves():
    """List saved games for current user"""
    sid = request.sid
    session_data = get_session(sid)
    if not session_data:
        return
    
    session = session_data['session']
    messages = session.list_saves()
    for msg in messages:
        emit('message', msg)


@socketio.on('leaderboard')
def handle_leaderboard(data):
    """Get leaderboard"""
    sid = request.sid
    session_data = get_session(sid)
    if not session_data:
        return
    
    session = session_data['session']
    global_board = data.get('global', True) if data else True
    messages = session.leaderboard(global_board)
    for msg in messages:
        emit('message', msg)


@socketio.on('restart')
def handle_restart():
    """Restart the game"""
    sid = request.sid
    session_data = get_session(sid)
    if not session_data:
        emit('message', {'type': 'error', 'data': {'message': 'Session not found'}})
        return
    
    user_id = session_data['user_id']
    logger.info(f"Restart requested for {sid}")
    
    # Create new session with same user_id
    session = GameSession(user_id=user_id)
    sessions[sid] = {
        'session': session,
        'user_id': user_id,
        'sid': sid,
        'connected': True,
        'busy': False,
    }
    if user_id != 'anonymous':
        user_sessions[user_id] = sessions[sid]

    messages = session.start()
    for msg in messages:
        emit('message', msg)


if __name__ == '__main__':
    # Use PORT env var (Railway sets this), default to 5000
    port = int(os.environ.get('PORT', 5000))
    logger.info(f"Starting Anachron V2 server on port {port}")
    logger.info(f"Static files directory: {STATIC_DIR}")

    socketio.run(app, host='0.0.0.0', port=port, debug=False, allow_unsafe_werkzeug=True)
