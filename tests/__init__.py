"""Test suite for Anachron V2. Run from the repo root:

    py -m unittest discover -s tests -t . -v
"""
import os
import sys

# Game modules import each other flat ("from config import ..."), exactly as
# they do when the server runs from inside game/. Mirror that here.
GAME_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "game")
if GAME_DIR not in sys.path:
    sys.path.insert(0, GAME_DIR)
