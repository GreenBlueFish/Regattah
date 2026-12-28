import logging
import os

import uvicorn

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
uvicorn.run("hub.main:web", host=os.environ.get("HUB_HOST", "0.0.0.0"), port=int(os.environ.get("HUB_PORT", "8090")))
