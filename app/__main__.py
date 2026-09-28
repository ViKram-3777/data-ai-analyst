import argparse

import uvicorn

from .main import create_app, load_key

parser = argparse.ArgumentParser(prog="python -m app", description="Spill the Tea, an AI data analyst")
parser.add_argument("--port", type=int, default=8321)
args = parser.parse_args()

load_key()
print(f"Open http://127.0.0.1:{args.port} in your browser. Press Ctrl+C to stop.", flush=True)
uvicorn.run(create_app(), host="127.0.0.1", port=args.port, log_level="warning")
