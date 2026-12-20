"""Normalize LLM output into the agent decision contract.

Both native Gemini function calls and JSON fallback produce the same shape:
{understanding, response, actions, clarification, kind, needs_confirmation,
 confidence, sources}.
"""

import re
from typing import Any

from services.agent.tools import TOOL_REGISTRY, validate_tool_call

EXPLICIT_REQUEST_RE = re.compile(
    r"\b(buatin|buatkan|buat|bikin|ingetin|ingatkan|ingat|tambahin|tambahkan|tambah|"
    r"atur|jadwalkan|catatin|catat|tolong|mohon)\b", re.I)
CONVERSATIONAL_MARKERS = (
    "eh", "ampun", "iya ya", "tadi", "kelupaan", "lupa", "sempet",
    "beneran", "wih", "hmm", "ya ampun", "sih", "nih", "kok",
)
NARRATIVE_RE = re.compile(
    r"\b(aku|gue|saya)\b.*\b(tadi|baru|kemarin|sempet|lagi|udah|nah|jadi|pengen|pingin|ingin)\b", re.I)
_TIME_FRAGMENT_RE = re.compile(
    r"\b(?:jam|pukul)\s*\d{1,2}(?:[.:]\d{2})?\s*(?:pagi|siang|sore|malam)?\b"
    r"|\b\d{1,2}\s*(?:pagi|siang|sore|malam)\b", re.I)
_INERT_INTENTS = {"chit_chat", "agenda_question", "food_intake", "correction", "other"}


def _time_evidence_ok(prompt: str, title: str, time_value: str) -> bool:
    """Accept a time only if it is the closest time to some occurrence of the title."""
    from services.agent.time_parser import parse_indonesian_time

    needle = str(title or "").strip().casefold()
    times = []
    for match in _TIME_FRAGMENT_RE.finditer(prompt):
        parsed = parse_indonesian_time(match.group(0))
        if parsed.status == "ok" and parsed.value:
            times.append((match.start(), parsed.value))
    if not times:
        # No time expression in the message: nothing to contradict.
        return True
    for found in re.finditer(re.escape(needle), prompt, re.I):
        nearest = min(times, key=lambda item: abs(item[0] - found.start()))
        if nearest[1] == time_value:
            return True
    try:
        hour = int(time_value.split(":")[0])
    except (TypeError, ValueError):
        return False
    # A bare "jam 9" has no pagi/siang marker but still names an hour.
    for match in re.finditer(r"\b(?:jam|pukul)\s*(\d{1,2})\b", prompt, re.I):
        if int(match.group(1)) == hour:
            return True
    # A meal word in the title disambiguates a bare hour: makan/siang -> lunch
    # window, sarapan -> morning, malam -> evening.
    if any(word in needle for word in ("makan", "siang", "lunch")) and 11 <= hour <= 15:
        return True
    if "sarapan" in needle and 5 <= hour <= 10:
        return True
    if "malam" in needle and 17 <= hour <= 23:
        return True
    return False


def _is_echo(title: str, snapshot: dict | None) -> bool:
    """Reject titles copied from the assistant's own previous messages."""
    if not snapshot:
        return False
    needle = str(title or "").strip().casefold()
    if len(needle) < 8:
        return False
    for turn in snapshot.get("context.conversation") or []:
        if not isinstance(turn, dict):
            continue
        role = str(turn.get("role") or "").casefold()
        if role not in {"model", "assistant", "bot"}:
            continue
        content = str(turn.get("content") or "").casefold()
        if needle in content or content in needle:
            return True
        tokens = set(needle.split())
        content_tokens = set(content.split())
        if tokens and len(tokens & content_tokens) / len(tokens) > 0.82:
            return True
    return False


def _clean_action(raw: Any) -> dict | None:
    if not isinstance(raw, dict):
        return None
    name = str(raw.get("tool") or raw.get("name") or "").strip()
    if name not in TOOL_REGISTRY:
        return None
    args = raw.get("args")
    if not isinstance(args, dict):
        args = raw.get("arguments") if isinstance(raw.get("arguments"), dict) else {}
    ok, error, cleaned = validate_tool_call(name, args)
    if not ok:
        return None
    return {
        "tool": name,
        "args": cleaned,
        "source": str(raw.get("source") or "user_request"),
        "reason": str(raw.get("reason") or ""),
    }


def normalize_decision(
    payload: Any = None,
    *,
    text: str = "",
    function_calls: list[dict] | None = None,
    message: str = "",
    today: str = "",
    snapshot: dict | None = None,
) -> dict:
    """Build a bounded decision from either JSON or native function calls."""
    payload = payload if isinstance(payload, dict) else {}
    actions_raw = payload.get("actions")
    if not actions_raw and function_calls:
        actions_raw = [
            {
                "tool": call.get("name"),
                "args": call.get("args") or {},
                "source": "user_request",
            }
            for call in function_calls if isinstance(call, dict)
        ]
    actions = []
    dropped_food_tools: set[str] = set()
    for raw in actions_raw or []:
        cleaned = _clean_action(raw)
        if cleaned:
            actions.append(cleaned)
        elif isinstance(raw, dict):
            dropped = str(raw.get("tool") or raw.get("name") or "")
            if dropped in {"food.log", "food.correct"}:
                dropped_food_tools.add(dropped)

    clarification = payload.get("clarification")
    if not isinstance(clarification, dict):
        clarification = {}
    question = str(clarification.get("question") or "").strip()
    if question:
        clarification = {
            "question": question,
            "options": [str(o) for o in clarification.get("options", []) if isinstance(o, str)][:4],
        }
    else:
        clarification = {}

    response = str(payload.get("response") or text or "").strip()
    understanding = str(payload.get("understanding") or "").strip()
    prompt_text = str(message or payload.get("message") or text or "")
    user_text = prompt_text.casefold()
    # Meaning first: the model's own intent label wins, regex is only a fallback.
    intent_kind = str(payload.get("intent_kind") or "").strip().casefold()
    if intent_kind == "schedule_request":
        has_request = True
    elif intent_kind in _INERT_INTENTS:
        has_request = False
    else:
        has_request = bool(EXPLICIT_REQUEST_RE.search(prompt_text))

    verified_actions = []
    invented_activity_title = False
    unrequested_activity = False
    time_mismatch = False
    ambiguous_target = False
    mismatch_title = ""
    for action in actions:
        if (
            action["tool"] in {"activity.create", "activity.update"}
            and action["args"].get("title")
        ):
            title = str(action["args"]["title"]).strip()
            folded = title.casefold()
            sentence_like = (
                bool(NARRATIVE_RE.search(title))
                or len(title.split()) > 9
                or len(re.findall(r"[.!?]", title)) > 1
            )
            marker_hit = any(marker in folded for marker in CONVERSATIONAL_MARKERS)
            conversational = bool(
                "?" in prompt_text
                or NARRATIVE_RE.search(prompt_text)
                or any(marker in user_text for marker in CONVERSATIONAL_MARKERS)
            )
            title_in_message = bool(prompt_text and folded in user_text)
            dated_or_timed = bool(re.search(
                r"\b(besok|hari ini|lusa|tanggal|jam|pukul|senin|selasa|rabu|"
                r"kamis|jumat|sabtu|minggu)\b|\d{4}-\d{2}-\d{2}",
                prompt_text, re.I,
            ))
            if prompt_text and (
                intent_kind in _INERT_INTENTS
                or (
                    not has_request
                    and conversational
                    and not (
                        title_in_message
                        and dated_or_timed
                        and action["args"].get("date")
                        and action["args"].get("time")
                    )
                )
            ):
                unrequested_activity = True
                continue
            if (
                sentence_like
                or marker_hit
                or _is_echo(title, snapshot)
                or (prompt_text and folded not in user_text)
            ):
                invented_activity_title = True
                continue
            if (
                prompt_text
                and action["args"].get("time")
                and not _time_evidence_ok(prompt_text, folded, str(action["args"]["time"]))
            ):
                time_mismatch = True
                mismatch_title = title
                continue
        if snapshot:
            target_domains = {
                "activity.update": "context.activities",
                "activity.delete": "context.activities",
                "activity.ask_done": "context.activities",
                "food.correct": "context.food",
                "food.delete": "context.food",
            }
            domain = target_domains.get(action["tool"])
            if domain:
                target = str(action["args"].get("target") or "")
                match = re.fullmatch(r"(?:id:\s*)?(\d+)", target, re.I)
                rows = snapshot.get(domain) or []
                owned_ids = {str(row.get("id")) for row in rows if row.get("id") is not None}
                if not match:
                    # A name/vague reference is resolved later by resolver.py
                    # against ALL owned activities. Keep the action alive.
                    if domain != "context.activities":
                        ambiguous_target = True
                        continue
                elif match.group(1) not in owned_ids:
                    ambiguous_target = True
                    continue
                else:
                    row = next(row for row in rows if str(row.get("id")) == match.group(1))
                    action["args"]["display_target"] = str(
                        row.get("title") or row.get("food_name") or row.get("id")
                    )
            if action["tool"] == "preference.delete":
                prefs = (
                    ((snapshot.get("context.who") or {}).get("preferences") or {})
                )
                if action["args"].get("key") not in prefs:
                    ambiguous_target = True
                    continue
        verified_actions.append(action)
    actions = verified_actions
    if not actions:
        # A title rejected by the schema validator (e.g. a full sentence with
        # "!") must still produce a focused clarification, never silence.
        for raw in actions_raw or []:
            if not isinstance(raw, dict):
                continue
            name = str(raw.get("tool") or raw.get("name") or "")
            if name not in {"activity.create", "activity.update"}:
                continue
            raw_args = raw.get("args")
            if not isinstance(raw_args, dict):
                raw_args = raw.get("arguments") if isinstance(raw.get("arguments"), dict) else {}
            raw_title = str(raw_args.get("title") or "").strip()
            if (
                raw_title
                and (
                    any(marker in raw_title.casefold() for marker in CONVERSATIONAL_MARKERS)
                    or bool(NARRATIVE_RE.search(raw_title))
                    or len(raw_title.split()) > 9
                    or len(re.findall(r"[.!?]", raw_title)) > 1
                )
            ):
                invented_activity_title = True
                break
    if (
        invented_activity_title or ambiguous_target or unrequested_activity
        or time_mismatch
    ) and not clarification:
        if invented_activity_title:
            question = "Kegiatannya mau aku sebut apa? Tulis judul singkatnya ya."
        elif unrequested_activity:
            question = (
                "Mau aku bikin jadwal untuk itu? Sebut nama singkat, "
                "hari/tanggal, dan jamnya ya."
            )
        elif time_mismatch:
            question = f"Aku mau pastikan jamnya: {mismatch_title or 'kegiatan itu'} jam berapa ya?"
        else:
            question = (
                "Catatan atau jadwal yang mana yang mau kamu ubah? "
                "Sebutkan judulnya atau detail yang membedakannya ya."
            )
        clarification = {"question": question, "options": []}
    try:
        confidence = float(payload.get("confidence", 0.0))
    except (TypeError, ValueError):
        confidence = 0.0

    if (
        not actions
        and not clarification
        and has_request
        and (
            _TIME_FRAGMENT_RE.search(prompt_text)
            or re.search(r"\b(ingatkan|buatin|buatkan|jadwalkan)\b", prompt_text, re.I)
        )
    ):
        clarification = {
            "question": (
                "Aku siap bantu buat agenda. Sebut kegiatannya, tanggal, "
                "dan jamnya ya~"
            ),
            "options": [],
        }

    if not actions and not clarification and dropped_food_tools:
        if "food.correct" in dropped_food_tools:
            question = (
                "Catatan makanan mana yang mau dikoreksi, dan isinya jadi apa? "
                "Sebut nama serta porsinya ya (contoh: nasi 150g)."
            )
        else:
            question = (
                "Detail makanannya belum jelas buat aku catat. Sebut nama dan "
                "porsinya ya (contoh: nasi 150g atau 1 porsi mie ayam)."
            )
        clarification = {"question": question, "options": []}

    needs_confirmation = any(
        TOOL_REGISTRY.get(a["tool"], {}).get("requires_confirmation", False)
        for a in actions
    ) and not clarification
    if clarification:
        kind = "clarification"
    elif needs_confirmation:
        kind = "proposal"
    else:
        kind = "answer"

    return {
        "understanding": understanding,
        "response": response,
        "actions": actions,
        "clarification": clarification,
        "kind": kind,
        "needs_confirmation": needs_confirmation,
        "confidence": confidence,
        "claims_saved": bool(payload.get("claims_saved", False)),
        "draft": (
            payload.get("draft") if isinstance(payload.get("draft"), dict) else None
        ),
        "immediate_results": [],
        "food_action_keyboard": None,
    }
