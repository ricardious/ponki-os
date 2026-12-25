"""Explicit, private inputs for one assignment. Never send the originals to Moodle."""

import asyncio
import re
from pathlib import Path
from typing import Any

from ponki_worker.academic import brief
from ponki_worker.academic.autosubmit import AutoDraftStore
from ponki_worker.academic.sync import Snapshot
from ponki_worker.agents.base import clean_text, session_lock
from ponki_worker.errors import ConfigurationError
from ponki_worker.hidden_text import notice
from ponki_worker.telegram import TelegramError, TelegramSender

COMMANDS = {"/consigna", "/adjuntar", "/materiales", "/limpiar_materiales"}
HELP = (
    "Escribe /consigna ID texto o envía un documento o imagen con /adjuntar ID en el pie. "
    "Admito Word (.docx), imágenes (PNG, JPG, WEBP, GIF), PDF con texto, TXT, Markdown, CSV y "
    "código fuente. Máximo 4 MiB por archivo."
)


async def manage(
    store: AutoDraftStore,
    snapshot: Snapshot | None,
    sender: TelegramSender,
    text: str,
    document: dict[str, Any] | None = None,
) -> str:
    parts = text.split(maxsplit=2)
    if len(parts) < 2 or not re.fullmatch(r"[1-9][0-9]{0,17}", parts[1]):
        return HELP
    command = parts[0].split("@")[0].lower()
    aid = int(parts[1])
    if not snapshot or sum(a.id == aid for c in snapshot.courses for a in c.assignments) != 1:
        return "No encuentro esa tarea activa. Revisa /tareas y el ID."
    path = store.materials_path(aid)
    try:
        image_data: bytes | None = None
        docx_data: bytes | None = None
        body = ""
        name = ""
        hidden = ""
        if document is not None:
            if command != "/adjuntar" or len(parts) != 2:
                return HELP
            name = clean_text(str(document.get("file_name") or "")).strip()
            suffix = Path(name).suffix.lower()
            size = document.get("file_size")
            if (
                not name
                or len(name) > 120
                or Path(name).name != name
                or "\n" in name
                or suffix not in brief.TEXT_TYPES | {".pdf", ".docx"} | brief.IMAGE_TYPES
                or not document.get("file_id")
                or (
                    size is not None
                    and (not isinstance(size, int) or not 0 < size <= brief.MAX_BYTES)
                )
            ):
                return HELP
            data = await sender.download_document(document["file_id"], brief.MAX_BYTES)
            if isinstance(size, int) and len(data) != size:
                return "La descarga quedó incompleta. Reenvía el documento."
            if not 0 < len(data) <= brief.MAX_BYTES:
                return HELP
            if suffix in brief.IMAGE_TYPES:
                image_data = data
            elif suffix == ".docx":
                docx_data = data
            else:
                body = await asyncio.to_thread(brief.extract, data, suffix)
            hidden = await asyncio.to_thread(notice, name, data)
        elif command == "/adjuntar":
            return HELP
        store.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        async with session_lock(store.state_path):
            if command == "/limpiar_materiales":
                path.unlink(missing_ok=True)
                brief.Materials.clear_images(path)
                return f"Materiales locales de {aid} eliminados. Los borradores se conservan."
            saved = brief.Materials.load(path)
            if command == "/materiales":
                listed = [*saved.files, *(f"Imagen · {img}" for img in saved.images)]
                return (
                    f"Tarea {aid} · {saved.instructions[:800] or 'Sin consigna adicional.'}\n"
                    + ("\n".join(listed) or "Sin archivos adicionales.")
                )
            current = store.load().drafts.get(str(aid))
            if current and current.status == "draft_ready" and not current.chat_version:
                return f"Respaldo activo. Revisa /ver {current.code} antes de cancelarlo."
            if document is not None:
                if image_data is not None:
                    saved.save_image(path, name, image_data)
                elif docx_data is not None:
                    saved.save_docx_template(path, name, docx_data)
                else:
                    saved.files[name] = body
                    saved.save(path)
            elif command == "/consigna" and len(parts) == 3 and len(parts[2]) <= 3000:
                saved.instructions = clean_text(parts[2])
                saved.save(path)
            else:
                return HELP
            next_step = (
                f"/corregir {current.code} Usa los materiales nuevos"
                if current and current.status == "draft_ready"
                else f"/hacer {aid}"
            )
            return (
                f"Tarea {aid} · Material guardado en la PC. Revisa /materiales {aid}. "
                f"Para compartirlo con el agente y preparar el trabajo usa {next_step}."
                + (f"\n⚠️ Texto que no se ve a simple vista · {hidden}" if hidden else "")
            )
    except brief.IncompleteError as exc:
        return str(exc)
    except (OSError, TelegramError, ConfigurationError, ValueError):
        return "No pude guardar el documento. Comprueba el formato e inténtalo otra vez."
