"""Start the GraphSync API on Embarko's assigned port and persistent disk."""

import os
from pathlib import Path

import uvicorn


if __name__ == "__main__":
    os.environ["GRAPHSYNC_HOSTED"] = "1"
    os.environ["GRAPHSYNC_DB_PATH"] = str(Path(os.environ["DATA_DIR"]) / "graphsync" / "factory.sqlite3")
    uvicorn.run("app.main:app", host="0.0.0.0", port=int(os.environ["PORT"]))
