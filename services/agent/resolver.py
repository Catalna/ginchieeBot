"""Resolve activity tool targets from names, date hints, or conversational references.

The LLM decides that the user means an existing activity; this module decides
*which owned row* that is. It never writes to the database.
"""

import asyncio
from datetime import date, datetime, time
import re

_VAGUE_RE = re.compile(
    r"^(yang\s+)?(tadi|itu|barusan|kemarin|jadwalnya|agendaku|yang\s+tadi|yang\s+kemarin)$",
    re.I,
)
_EDIT_TOOLS = {"activity.update", "activity.delete", "activity.ask_done"}


def _norm(value: object) -> str:
    return str(value or "").strip().lower()


def _date_of(activity: dict) -> str:
    raw = activity.get("activity_dt")
    return str(raw)[:10] if raw is not None else ""


def _candidates(activities: list[dict], needle: str, date_hint: str | None) -> list[dict]:
    """Generic exact → token-overlap matching over ALL owned activities."""
    needle = _norm(needle)
    if not needle:
        return []
    pool = activities
    if date_hint:
        hint = str(date_hint)[:10]
        pool = [row for row in pool if _date_of(row) == hint]
        if not pool:
            return []

    exact = [row for row in pool if _norm(row.get("title")) == needle]
    if exact:
        # Keep similarly-named rows so an ambiguous reference is surfaced
        # instead of silently picking one.
        broader = [
            row for row in pool
            if row not in exact and needle in _norm(row.get("title"))
        ]
        return (exact + broader)[:5]

    substr = [
        row for row in pool
        if needle in _norm(row.get("title")) or _norm(row.get("title")) in needle
    ]
    if substr:
        return substr[:5]

    tokens = {token for token in needle.replace("-", " ").split() if len(token) > 2}
    if not tokens:
        return []
    scored = []
    for row in pool:
        row_tokens = {
            token for token in _norm(row.get("title")).replace("-", " ").split()
            if len(token) > 2
        }
        score = len(tokens & row_tokens)
        if score:
            scored.append((score, row))
    scored.sort(key=lambda pair: -pair[0])
    return [row for _, row in scored[:5]]


def _from_conversation(snapshot: dict, activities: list[dict]) -> list[dict]:
    """Find activities referenced by the most recent conversation turns."""
    matches: list[dict] = []
    conversation = snapshot.get("context.conversation") or []
    for turn in reversed(conversation):
        content = _norm(turn.get("content") if isinstance(turn, dict) else turn)
        if not content:
            continue
        for row in activities:
            title = _norm(row.get("title"))
            if title and title in content and row not in matches:
                matches.append(row)
        if matches:
            break
    return matches[:5]


def _resolve_hint(value: object, snapshot: dict) -> str | None:
    """Resolve a date hint against the USER's calendar day, never the server's."""
    hint = str(value or "").strip()
    if not hint:
        return None
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", hint):
        return hint
    try:
        today = date.fromisoformat(str(snapshot.get("context.today") or "")[:10])
    except ValueError:
        return None
    from services.agent.date_parser import resolve_date_expression

    # A hint only needs a day, so noon stands in for "now": a same-day hint
    # then never rolls a week forward because of the current clock time.
    parsed = resolve_date_expression(
        hint, today, datetime.combine(today, time(12, 0)))
    return parsed.value if parsed.status == "ok" else None


def _option_lines(rows: list[dict]) -> list[str]:
    lines = []
    for index, row in enumerate(rows[:4], 1):
        stamp = str(row.get("activity_dt") or "")[:16].replace("T", " ")
        lines.append(f"{index}. {row.get('title') or 'Kegiatan'} — {stamp}")
    return lines


async def resolve_activity_targets(
    user_id: int,
    actions: list[dict],
    deps: dict,
    snapshot: dict,
) -> tuple[list[dict], dict | None]:
    """Return validated actions plus one clarification when a target is unclear."""
    all_rows_fn = deps.get("activities_all")
    activities: list[dict] = []
    if all_rows_fn:
        try:
            result = all_rows_fn(user_id)
            if asyncio.iscoroutine(result) or isinstance(result, asyncio.Future):
                result = await result
            activities = list(result or [])
        except Exception:
            activities = list(snapshot.get("context.activities") or [])

    owned = {str(row.get("id")) for row in snapshot.get("context.activities") or []}
    resolved: list[dict] = []
    clarifications: list[str] = []
    options: list[str] = []

    for action in actions:
        if action.get("tool") not in _EDIT_TOOLS:
            resolved.append(action)
            continue
        args = action.get("args") or {}
        raw = str(args.get("target") or "").strip()
        numeric = re.fullmatch(r"(?:id\s*:?\s*)?(\d+)", raw, re.I)
        if numeric:
            if numeric.group(1) not in owned:
                clarifications.append("Kegiatan yang mau kamu ubah belum jelas di ingatanku.")
                continue
            args["target"] = numeric.group(1)
            args["display_target"] = next(
                (str(row.get("title")) for row in activities
                 if str(row.get("id")) == numeric.group(1)), raw)
            args["resolved_by"] = "id"
            resolved.append(action)
            continue

        date_hint = _resolve_hint(args.get("date_hint"), snapshot)
        if _VAGUE_RE.match(raw):
            matches = _from_conversation(snapshot, activities)
            resolved_by = "context"
        else:
            matches = _candidates(activities, raw, date_hint)
            resolved_by = "name"

        if len(matches) == 1:
            row = matches[0]
            args["target"] = str(row.get("id"))
            args["display_target"] = str(row.get("title") or raw)
            args["resolved_by"] = resolved_by
            resolved.append(action)
        elif len(matches) > 1:
            clarifications.append(
                f"Ada beberapa agenda '{raw}'. Mana yang mau kamu ubah?")
            options.extend(_option_lines(matches))
        else:
            clarifications.append(
                f"Aku belum nemu agenda '{raw}' di catatanmu. "
                "Mau aku buat jadwal baru? Sebutkan hari/tanggal dan jamnya ya.")

    if clarifications:
        question = " ".join(dict.fromkeys(clarifications))[:400]
        if options:
            question += "\n" + "\n".join(options[:4])
        return [], {"question": question, "options": options[:4]}
    return resolved, None
