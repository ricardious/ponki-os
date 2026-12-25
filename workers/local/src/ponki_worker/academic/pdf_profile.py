"""Private PDF metadata, applied only after the model has finished."""

from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from ponki_worker.academic.session import write_private

ProfileField = Literal["nombre", "carne", "universidad", "facultad", "escuela", "carrera"]
CourseField = Literal["docente", "seccion"]
Value = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=100, pattern=r"^[^\x00-\x1f\x7f]+$"
    ),
]
LABELS = {
    "universidad": "Universidad",
    "facultad": "Facultad",
    "escuela": "Escuela",
    "carrera": "Carrera",
    "nombre": "Nombre",
    "carne": "Carné",
    "docente": "Docente",
    "seccion": "Sección",
}
HELP = (
    "Datos para PDF manuales y automáticos. Usa /perfil nombre Tu nombre.\n"
    "Los PDF grupales omiten nombre y carné.\n"
    "Campos: nombre, carne, universidad, facultad, escuela y carrera.\n"
    "Por curso: /perfil ID_CURSO docente Nombre o /perfil ID_CURSO seccion A.\n"
    "Consulta con /perfil ID_CURSO. Usa - como valor para quitar un campo. "
    "/perfil borrar elimina todo el perfil local. Los mensajes y PDF anteriores se conservan."
)


class PdfProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    student: dict[ProfileField, Value] = Field(default_factory=dict)
    courses: dict[int, dict[CourseField, Value]] = Field(default_factory=dict)

    @classmethod
    def load(cls, path: Path) -> "PdfProfile":
        try:
            return cls.model_validate_json(path.read_bytes())
        except FileNotFoundError:
            return cls()

    def lines(self, course_id: int | None = None, *, group: bool = False) -> list[str]:
        fields = dict(self.student)
        if group:
            fields.pop("nombre", None)
            fields.pop("carne", None)
        if course_id is not None:
            fields.update(self.courses.get(course_id, {}))
        return [f"{label}: {fields[key]}" for key, label in LABELS.items() if key in fields]


def edit_profile(path: Path, course_id: int | None, field: str, value: str) -> str:
    if field == "borrar" and not value and course_id is None:
        write_private(path, PdfProfile().model_dump_json())
        return "Perfil local borrado. Los mensajes y PDF anteriores se conservan."
    profile = PdfProfile.load(path)
    if not field:
        lines = profile.lines(course_id)
        if course_id is None and profile.courses:
            lines.append(
                "Cursos configurados: " + ", ".join(map(str, sorted(profile.courses)[:40]))
            )
        return "\n".join([*lines, HELP])
    data = profile.model_dump()
    fields = data["student"] if course_id is None else data["courses"].setdefault(course_id, {})
    if field == "carnet":
        field = "carne"
    if not value or (value == "-" and field not in fields):
        return HELP
    if value == "-":
        del fields[field]
        if course_id is not None and not fields:
            del data["courses"][course_id]
    else:
        fields[field] = value
    try:
        updated = PdfProfile.model_validate(data)
    except ValidationError:
        return "Campo o valor inválido. Usa una línea de hasta 100 caracteres.\n" + HELP
    write_private(path, updated.model_dump_json(indent=2))
    return "Perfil guardado en la PC. Para actualizar un PDF usa /corregir CÓDIGO --datos."
