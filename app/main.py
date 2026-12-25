import logging

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.config import get_settings

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("dellivery")

settings = get_settings()

app = FastAPI(title="Dellivery NDR Rescue Agent", version="0.1.0")


@app.get("/health")
async def health() -> dict:
    return {"status": "ok"}


from app.api.eval import router as eval_router  # noqa: E402
from app.api.ops import router as ops_router  # noqa: E402
from app.api.chat import router as chat_router  # noqa: E402

app.include_router(eval_router)
app.include_router(ops_router)
app.include_router(chat_router)

import os  # noqa: E402

_console_dir = os.path.join(os.path.dirname(__file__), "..", "console", "out")
if os.path.isdir(_console_dir):
    app.mount("/", StaticFiles(directory=_console_dir, html=True), name="console")


@app.on_event("startup")
async def on_startup() -> None:
    from app.db.session import init_models, session_scope
    from app.agent.reminder import start_reminder_loop
    from app.agent.brand import seed_brand_configs

    await init_models()
    async with session_scope() as session:
        await seed_brand_configs(session)
    start_reminder_loop()
    logger.info("Dellivery agent started. eval_hooks_enabled=%s", settings.EVAL_HOOKS_ENABLED)
