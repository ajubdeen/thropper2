"""One-time maintenance jobs that have to run on the production server.

Each job is safe to run at every startup: it skips work that is already done.
"""
import logging
import os
import threading

logger = logging.getLogger(__name__)

# Annals entries whose portraits were painted by the withdrawn gpt-image-1.x
# models. Repainted once with config.IMAGE_MODEL at the owner's request
# (2026-12-23). The old image files are left in place.
REPAINT_ENTRIES = [
    "aoa_20260208_051434_162317",
    "aoa_20260316_040149_055312",
    "aoa_20260225_051133_054751",
    "aoa_20260222_215338_000000",
    "aoa_20260208_151750_000000",
]
REPAINT_SUFFIX = "_v2"


def repaint_old_portraits(entry_ids=None) -> int:
    """Repaint the listed entries; returns how many new portraits were made."""
    import portrait_generator
    from db import get_db, storage

    made = 0
    for entry_id in entry_ids or REPAINT_ENTRIES:
        image_id = entry_id + REPAINT_SUFFIX
        if os.path.isfile(os.path.join(portrait_generator.PORTRAITS_DIR, image_id + ".png")):
            continue  # already repainted
        try:
            aoa_data = storage.get_aoa_entry(entry_id)
            if not aoa_data:
                logger.warning(f"Repaint: entry not found: {entry_id}")
                continue
            old_path = aoa_data.get("portrait_image_path")
            path = portrait_generator.generate_portrait_from_data(aoa_data, image_id)
            if not path:
                logger.error(f"Repaint: no image produced for {entry_id}; keeping {old_path}")
                continue
            with get_db() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE aoa_entries SET portrait_image_path = %s WHERE entry_id = %s",
                        (path, entry_id),
                    )
            made += 1
            logger.info(f"Repaint: {entry_id} now uses {path} (was {old_path})")
        except Exception as e:
            logger.error(f"Repaint: failed for {entry_id}: {e}")
    return made


def start_background_jobs():
    """Run the one-time jobs without holding up server startup."""
    threading.Thread(target=repaint_old_portraits, daemon=True).start()
