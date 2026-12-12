import sys
from pathlib import Path

# the surveillance app's packages (app.*) from its folder, like main.py runs them
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
