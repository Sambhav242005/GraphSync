"""Expose the GraphSync ASGI app and start it on Embarko's assigned port."""

import os
from pathlib import Path

from app.main import app


if data_dir := os.environ.get("DATA_DIR"):
    os.environ["GRAPHSYNC_HOSTED"] = "1"
    os.environ["GRAPHSYNC_DB_PATH"] = str(Path(data_dir) / "graphsync" / "factory.sqlite3")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.environ["PORT"]))
