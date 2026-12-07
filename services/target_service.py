"""Nutrition target proposals that require the user's explicit approval."""

from database.connection import get_db
from services.nutrition_service import (
    get_adaptive_target,
    get_nutrition_history,
    get_nutrition_target,
)


def calculate_target_proposal(base, history: list[dict]) -> dict | None:
    """Calculate a conservative proposal from at least two meaningfully logged days."""
    meaningful = [day for day in history if day.get("logged_entries", 0) >= 2][:3]
    if len(meaningful) < 2:
        return None

    base_calories = float(base["calories"])
    average = sum(float(day["calories"]) for day in meaningful) / len(meaningful)
    average_delta = average - base_calories
    adjustment = max(-200.0, min(200.0, -average_delta * 0.5))
    calories = round(max(1200.0, base_calories + adjustment))
    trend = (
        "kelebihan kalori"
        if average_delta > 50
        else "kekurangan kalori"
        if average_delta < -50
        else "asupan cukup seimbang"
    )
    return {
        "calories": calories,
        "protein_g": round(calories * 0.30 / 4),
        "carbs_g": round(calories * 0.40 / 4),
        "fat_g": round(calories * 0.30 / 9),
        "adjustment_kcal": round(calories - base_calories),
        "reason": f"Pola asupan dari {len(meaningful)} hari tercatat menunjukkan {trend}.",
    }


async def create_target_proposal(user_id: int) -> dict | None:
    target = await get_nutrition_target(user_id)
    if not target:
        return None
    history = await get_nutrition_history(user_id, days=7)
    proposal = calculate_target_proposal(
        base={
            "calories": target.calories,
            "protein_g": target.protein_g,
            "carbs_g": target.carbs_g,
            "fat_g": target.fat_g,
        },
        history=history,
    )
    if not proposal:
        return None

    db = await get_db()
    result = await db.execute(
        """
        INSERT INTO nutrition_target_proposals
            (user_id, calories, protein_g, carbs_g, fat_g, reason)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT (user_id) WHERE status = 'pending' DO NOTHING
        RETURNING id, user_id, calories, protein_g, carbs_g, fat_g, reason
        """,
        (
            user_id,
            proposal["calories"],
            proposal["protein_g"],
            proposal["carbs_g"],
            proposal["fat_g"],
            proposal["reason"],
        ),
    )
    row = await result.fetchone()
    if row:
        return dict(row)
    pending = await db.execute(
        """
        SELECT id, user_id, calories, protein_g, carbs_g, fat_g, reason
        FROM nutrition_target_proposals
        WHERE user_id = ? AND status = 'pending'
        """,
        (user_id,),
    )
    existing = await pending.fetchone()
    return dict(existing) if existing else None


async def approve_target_proposal(user_id: int, proposal_id: int) -> dict | None:
    db = await get_db()
    async with db.transaction() as tx:
        result = await tx.execute(
            """
            UPDATE nutrition_target_proposals
            SET status = 'approved', resolved_at = now()
            WHERE id = ? AND user_id = ? AND status = 'pending'
            RETURNING id, user_id, calories, protein_g, carbs_g, fat_g
            """,
            (proposal_id, user_id),
        )
        row = await result.fetchone()
        if not row:
            return None
        target = dict(row)
        await tx.execute(
            """
            INSERT INTO confirmed_nutrition_targets
                (user_id, calories, protein_g, carbs_g, fat_g, proposed_from, confirmed_at)
            VALUES (?, ?, ?, ?, ?, 'eating_pattern', now())
            ON CONFLICT (user_id) DO UPDATE SET
                calories = excluded.calories,
                protein_g = excluded.protein_g,
                carbs_g = excluded.carbs_g,
                fat_g = excluded.fat_g,
                proposed_from = excluded.proposed_from,
                confirmed_at = excluded.confirmed_at
            """,
            (
                user_id,
                target["calories"],
                target["protein_g"],
                target["carbs_g"],
                target["fat_g"],
            ),
        )
    return target


async def decline_target_proposal(user_id: int, proposal_id: int) -> bool:
    db = await get_db()
    result = await db.execute(
        """
        UPDATE nutrition_target_proposals
        SET status = 'declined', resolved_at = now()
        WHERE id = ? AND user_id = ? AND status = 'pending'
        RETURNING id
        """,
        (proposal_id, user_id),
    )
    return await result.fetchone() is not None


async def get_active_target(user_id: int) -> dict | None:
    """Return user-approved target or current calculated target."""
    db = await get_db()
    result = await db.execute(
        """
        SELECT calories, protein_g, carbs_g, fat_g
        FROM confirmed_nutrition_targets
        WHERE user_id = ?
        """,
        (user_id,),
    )
    row = await result.fetchone()
    if row:
        return {**dict(row), "source": "confirmed"}

    adaptive = await get_adaptive_target(user_id)
    if adaptive and adaptive.get("days_analysed", 0) >= 2:
        return {**adaptive, "source": "adaptive"}

    target = await get_nutrition_target(user_id)
    if not target:
        return None
    return {
        "calories": target.calories,
        "protein_g": target.protein_g,
        "carbs_g": target.carbs_g,
        "fat_g": target.fat_g,
        "source": "profile",
    }
