import sys
from pathlib import Path

# Make `import joii` work when running pytest from brain/ without installing.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
