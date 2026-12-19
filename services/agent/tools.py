"""Tool registry for the bounded Ginchiee agent.

The LLM may only emit tool names present here. Every tool has an explicit
argument schema, a deterministic validator, and a confirmation policy.
Executors live in confirmation.py to keep this module pure and testable.
"""

from google.generativeai import types


def _schema(properties: dict, required: list[str] | None = None) -> dict:
    schema = {"type": "OBJECT", "properties": properties}
    if required:
        schema["required"] = required
    return schema


def _str() -> dict:
    return {"type": "STRING"}


def _number() -> dict:
    return {"type": "NUMBER"}


def _bool() -> dict:
    return {"type": "BOOLEAN"}


def _obj(properties: dict, required: list[str] | None = None) -> dict:
    return _schema(properties, required)


def _arr(items: dict) -> dict:
    return {"type": "ARRAY", "items": items}


TOOL_REGISTRY: dict[str, dict] = {
    "time.local": {
        "description": "Waktu dan tanggal lokal pengguna menurut timezone-nya.",
        "args": _schema({}),
        "required": [],
        "requires_confirmation": False,
        "preview": "waktu lokal",
    },
    "context.who": {
        "description": "Profil, preferensi, dan timezone pengguna.",
        "args": _schema({}),
        "required": [],
        "requires_confirmation": False,
        "preview": "profil pengguna",
    },
    "context.nutrition": {
        "description": "Ringkasan nutrisi hari ini dan riwayat terakhir.",
        "args": _schema({}),
        "required": [],
        "requires_confirmation": False,
        "preview": "ringkasan nutrisi",
    },
    "context.activities": {
        "description": "Agenda hari ini dan beberapa hari ke depan.",
        "args": _schema({}),
        "required": [],
        "requires_confirmation": False,
        "preview": "agenda",
    },
    "context.conversation": {
        "description": "Beberapa pesan terakhir dalam percakapan.",
        "args": _schema({}),
        "required": [],
        "requires_confirmation": False,
        "preview": "riwayat percakapan",
    },
    "food.log": {
        "description": "Catat makanan yang baru saja dimakan. Aksi ini langsung dijalankan.",
        "args": _schema({
            "items": _arr(_obj({
                "food": _str(),
                "grams": _number(),
                "unit": _str(),
                "calories": _number(),
                "protein_g": _number(),
                "carbs_g": _number(),
                "fat_g": _number(),
            }, ["food"])),
            "meal_type": _str(),
        }, ["items"]),
        "required": ["items"],
        "requires_confirmation": False,
        "executes_immediate": True,
        "preview": "catat makanan",
    },
    "food.correct": {
        "description": "Koreksi catatan makanan yang sudah ada.",
        "args": _schema({
            "target": _str(),
            "items": _arr(_obj({
                "food": _str(),
                "grams": _number(),
                "unit": _str(),
                "calories": _number(),
                "protein_g": _number(),
                "carbs_g": _number(),
                "fat_g": _number(),
            }, ["food"])),
        }, ["target", "items"]),
        "required": ["target", "items"],
        "requires_confirmation": True,
        "preview": "koreksi makanan",
    },
    "food.delete": {
        "description": "Hapus catatan makanan.",
        "args": _schema({"target": _str()}, ["target"]),
        "required": ["target"],
        "requires_confirmation": True,
        "preview": "hapus catatan makanan",
    },
    "activity.create": {
        "description": "Buat jadwal/kegiatan baru.",
        "args": _schema({
            "title": _str(), "date": _str(), "time": _str(), "notes": _str(),
            "ref": _str(),
            "field_sources": _obj({
                "title": _str(), "date": _str(), "time": _str(),
            }),
            "assumption_note": _str(),
        }, ["title", "date", "time"]),
        "required": ["title", "date", "time"],
        "requires_confirmation": True,
        "preview": "buat jadwal",
    },
    "activity.update": {
        "description": "Ubah jadwal/kegiatan yang sudah ada.",
        "args": _schema({
            "target": _str(), "date_hint": _str(), "title": _str(),
            "date": _str(), "time": _str(), "notes": _str(),
        }, ["target"]),
        "required": ["target"],
        "requires_confirmation": True,
        "preview": "ubah jadwal",
    },
    "activity.delete": {
        "description": "Hapus jadwal/kegiatan.",
        "args": _schema({"target": _str(), "date_hint": _str()}, ["target"]),
        "required": ["target"],
        "requires_confirmation": True,
        "preview": "hapus jadwal",
    },
    "activity.ask_done": {
        "description": "Tandai kegiatan sebagai selesai.",
        "args": _schema({"target": _str(), "date_hint": _str()}, ["target"]),
        "required": ["target"],
        "requires_confirmation": True,
        "preview": "tandai selesai",
    },
    "meal_schedule.set": {
        "description": "Atur jadwal makan rutin.",
        "args": _schema({"meal_type": _str(), "time": _str(), "enabled": _bool()}, ["meal_type", "time"]),
        "required": ["meal_type", "time"],
        "requires_confirmation": True,
        "preview": "atur jadwal makan",
    },
    "preference.set": {
        "description": "Simpan preferensi pengguna untuk lintas chat.",
        "args": _schema({"key": _str(), "value": _str()}, ["key", "value"]),
        "required": ["key", "value"],
        "requires_confirmation": True,
        "preview": "simpan preferensi",
    },
    "preference.delete": {
        "description": "Hapus preferensi pengguna.",
        "args": _schema({"key": _str()}, ["key"]),
        "required": ["key"],
        "requires_confirmation": True,
        "preview": "hapus preferensi",
    },
    "target.propose": {
        "description": "Ajukan target nutrisi baru.",
        "args": _schema({"calories": _number(), "reason": _str()}),
        "required": [],
        "requires_confirmation": True,
        "preview": "usulkan target",
    },
    "target.approve": {
        "description": "Setujui target yang sedang menunggu.",
        "args": _schema({}),
        "required": [],
        "requires_confirmation": True,
        "preview": "setujui target",
    },
    "target.decline": {
        "description": "Tolak target yang sedang menunggu.",
        "args": _schema({}),
        "required": [],
        "requires_confirmation": True,
        "preview": "tolak target",
    },
    "plan.create": {
        "description": "Susun draf rencana tertulis atau jadwal beberapa hari.",
        "args": _schema({
            "plan_text": _str(),
            "days": _number(),
            "start_date": _str(),
            "items": _arr(_obj({
                "title": _str(), "kind": _str(), "date": _str(),
                "time": _str(), "notes": _str(),
            })),
            "save_schedule": _bool(),
        }),
        "required": [],
        "requires_confirmation": True,
        "preview": "susun rencana",
    },
    "plan.revise": {
        "description": "Revisi draf rencana yang sedang aktif.",
        "args": _schema({
            "change": _str(),
            "days": _number(),
            "plan_text": _str(),
            "items": _arr(_obj({
                "title": _str(), "kind": _str(), "date": _str(),
                "time": _str(), "notes": _str(),
            })),
        }),
        "required": [],
        "requires_confirmation": True,
        "preview": "revisi rencana",
    },
}


def validate_tool_call(name: str, args: dict) -> tuple[bool, str, dict]:
    """Public wrapper kept here so registry users need one import."""
    from services.agent.validators import validate_tool_call as _validate

    return _validate(name, args)


def build_function_declarations() -> list:
    """Build native Gemini function declarations from the registry."""
    declarations = []
    for name, spec in TOOL_REGISTRY.items():
        declarations.append(types.FunctionDeclaration(
            name=name,
            description=spec["description"],
            parameters=spec["args"],
        ))
    return declarations
