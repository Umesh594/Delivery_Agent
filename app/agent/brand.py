"""G2: minimal per-brand configuration - tone, allowed outcome actions, and
enabled languages, loaded from the `brand_config` table and interpolated
into the agent's system prompt and tool list. Seeded from
data/brand_configs.json on startup if the table is empty (see
app/main.py's startup hook) - a thin per-tenant layer, not a full admin UI,
per the PRD's G2 scope call.
"""
import json
from pathlib import Path

from sqlalchemy import select

from app.db.models import BrandConfig

DEFAULT_BRAND_ID = "dellivery"

_SEED_PATH = Path(__file__).resolve().parents[2] / "data" / "brand_configs.json"

_FALLBACK_CONFIG = {
    "brand_id": DEFAULT_BRAND_ID,
    "tone": "warm and concise, like a helpful courier support agent",
    "allowed_actions": ["reschedule", "correct_address", "landmark", "switch_prepaid"],
    "languages": ["en", "hi", "hinglish", "ta"],
}


async def seed_brand_configs(session) -> None:
    """Upsert the example brands from data/brand_configs.json. Safe to call on
    every startup: it only inserts brand_ids that don't already exist, so a
    brand edited later via the DB isn't clobbered on restart."""
    if not _SEED_PATH.exists():
        return
    brands = json.loads(_SEED_PATH.read_text(encoding="utf-8"))
    existing_ids = set((await session.execute(select(BrandConfig.brand_id))).scalars().all())
    for brand in brands:
        if brand["brand_id"] in existing_ids:
            continue
        session.add(BrandConfig(
            brand_id=brand["brand_id"],
            tone=brand.get("tone", _FALLBACK_CONFIG["tone"]),
            allowed_actions=brand.get("allowed_actions", _FALLBACK_CONFIG["allowed_actions"]),
            languages=brand.get("languages", _FALLBACK_CONFIG["languages"]),
        ))
    await session.commit()


async def get_brand_config(session, brand_id: str | None) -> dict:
    brand_id = (brand_id or DEFAULT_BRAND_ID).strip().lower()
    row = await session.get(BrandConfig, brand_id)
    if row is None:
        return dict(_FALLBACK_CONFIG, brand_id=brand_id)
    return {
        "brand_id": row.brand_id,
        "tone": row.tone,
        "allowed_actions": row.allowed_actions or _FALLBACK_CONFIG["allowed_actions"],
        "languages": row.languages or _FALLBACK_CONFIG["languages"],
    }


def build_brand_prompt_suffix(brand_cfg: dict) -> str:
    return (
        f"\nBrand-specific instructions for '{brand_cfg['brand_id']}':\n"
        f"- Tone: {brand_cfg['tone']}.\n"
        f"- For this brand you may only resolve the conversation using these outcomes: "
        f"{', '.join(brand_cfg['allowed_actions'])}. Do not call any tool outside this list "
        f"even if it exists in your schema - steer the customer toward one of these instead.\n"
        f"- Supported customer languages for this brand: {', '.join(brand_cfg['languages'])}.\n"
    )


def filter_tools(all_tools: list[dict], brand_cfg: dict) -> list[dict]:
    allowed = set(brand_cfg.get("allowed_actions") or [])
    if not allowed:
        return all_tools
    filtered = [t for t in all_tools if t["name"] in allowed]
    return filtered or all_tools
