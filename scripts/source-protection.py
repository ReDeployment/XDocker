"""Fixed systemd entry point. No command from the HTTP request is executed."""
from pathlib import Path
import sys

checkout = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(checkout/'services/admin'))
from source_protection import run

if __name__ == '__main__':
    run(checkout/'data/native-admin/source-protection','tick')
