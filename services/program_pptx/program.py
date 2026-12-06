import json
import os
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Protocol

from .bible import CitationError, Passage
from .catalog import Song


SECTIONS = (
    ("adoracion", "Adoración"),
    ("consagracion", "Consagración"),
    ("comunion", "Comunión"),
    ("glorificacion", "Glorificación"),
    ("intercesion", "Intercesión"),
    ("predicacion", "Predicación"),
    ("ofrendas", "Ofrendas"),
    ("comision", "Comisión"),
    ("expectacion", "Expectación"),
)
DEFAULT_TITLE = "La iglesia en el día del Señor"
DEFAULT_FAREWELL = "Bendiciones"


@dataclass(frozen=True)
class ProgramSection:
    key: str
    title: str
    passage: Passage
    song: Song
    prayers: tuple[str, ...]


@dataclass(frozen=True)
class WorshipProgram:
    title: str
    date: date
    sections: tuple[ProgramSection, ...]
    announcements: tuple[str, ...]
    farewell: str

    @property
    def filename(self) -> str:
        return f"culto-{self.date.isoformat()}.pptx"


class Bible(Protocol):
    version: str

    def lookup(self, reference: str) -> Passage: ...


class SongCatalog(Protocol):
    def list_songs(self) -> list[Song]: ...


class Renderer(Protocol):
    def render(self, program: WorshipProgram) -> bytes: ...


class ProgramError(ValueError):
    def __init__(self, errors: dict[str, str]):
        super().__init__("Revisa los datos del programa.")
        self.errors = errors


def clean_text(value, limit: int, label: str) -> str:
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError(f"{label} admite hasta {limit} caracteres.")
    if any(ord(char) < 32 and char not in "\t\r\n" or 0xD800 <= ord(char) <= 0xDFFF
           or ord(char) in (0xFFFE, 0xFFFF) for char in value):
        raise ValueError(f"{label} contiene caracteres que PowerPoint no admite.")
    return value.strip()


def as_lines(value, label: str) -> tuple[str, ...]:
    text = clean_text(value, 4000, label)
    return tuple(line.strip() for line in text.splitlines() if line.strip())


def atomic_write(path: Path, data: bytes) -> None:
    with NamedTemporaryFile(dir=path.parent, delete=False, suffix=".tmp") as temp:
        temp_path = Path(temp.name)
        try:
            temp.write(data)
            temp.close()
            os.replace(temp_path, path)
        finally:
            temp_path.unlink(missing_ok=True)


class ProgramService:
    def __init__(
        self, bible: Bible, catalog: SongCatalog, renderer: Renderer,
        recurring_file: Path, example: dict | None = None,
    ):
        self.bible = bible
        self.catalog = catalog
        self.renderer = renderer
        self.recurring_file = recurring_file
        self.example = example

    def bootstrap(self) -> dict:
        warning = ""
        try:
            recurring = json.loads(self.recurring_file.read_text(encoding="utf-8"))
            if not isinstance(recurring, dict) or not all(isinstance(v, str) for v in recurring.values()):
                raise ValueError
        except FileNotFoundError:
            recurring = {}
        except (OSError, ValueError):
            recurring = {}
            warning = "No se pudo leer el contenido recurrente. Puedes volver a guardarlo desde el formulario."
        return {
            "sections": [{"key": key, "title": title} for key, title in SECTIONS],
            "defaults": {
                "title": DEFAULT_TITLE,
                "date": date.today().isoformat(),
                "prayers": recurring.get("prayers", ""),
                "announcements": recurring.get("announcements", ""),
                "farewell": recurring.get("farewell", DEFAULT_FAREWELL),
            },
            "example": self.example,
            "warning": warning,
        }

    def get_songs(self) -> list[dict]:
        return [asdict(song) for song in self.catalog.list_songs()]

    def find_passage(self, reference: str) -> dict:
        passage = self.bible.lookup(clean_text(reference, 100, "La cita bíblica"))
        return {"reference": passage.reference, "text": passage.text, "version": passage.version}

    def save_recurring(self, data: dict) -> None:
        prayers, announcements, farewell = self._recurring(data)
        self.recurring_file.parent.mkdir(parents=True, exist_ok=True)
        stored = {"prayers": "\n".join(prayers), "announcements": "\n".join(announcements),
                  "farewell": farewell}
        content = json.dumps(stored, ensure_ascii=False, indent=2) + "\n"
        atomic_write(self.recurring_file, content.encode("utf-8"))

    @staticmethod
    def _recurring(data: dict) -> tuple[tuple[str, ...], tuple[str, ...], str]:
        if not isinstance(data, dict):
            raise ValueError("Los datos recurrentes deben enviarse como un formulario.")
        return (
            as_lines(data.get("prayers", ""), "La lista de pedidos"),
            as_lines(data.get("announcements", ""), "La lista de anuncios"),
            clean_text(data.get("farewell", ""), 200, "La despedida") or DEFAULT_FAREWELL,
        )

    def resolve(self, draft: dict) -> WorshipProgram:
        if not isinstance(draft, dict):
            raise ProgramError({"form": "El programa debe enviarse como un formulario."})
        errors = {}
        title = ""
        try:
            title = clean_text(draft.get("title", ""), 100, "El título")
            if not title:
                errors["title"] = "Escribe el título del culto."
        except ValueError as exc:
            errors["title"] = str(exc)
        program_date = date.today()
        try:
            iso_date = draft.get("date")
            program_date = date.fromisoformat(iso_date)
            if iso_date != program_date.isoformat():
                raise ValueError
        except (ValueError, TypeError):
            errors["date"] = "Selecciona una fecha válida."
        prayers, announcements, farewell = (), (), DEFAULT_FAREWELL
        try:
            prayers, announcements, farewell = self._recurring(draft)
        except ValueError as exc:
            errors["form"] = str(exc)
        entries = draft.get("sections")
        if not isinstance(entries, dict):
            raise ProgramError({**errors, "form": "Completa las nueve secciones."})
        catalog = {song.id: song for song in self.catalog.list_songs()}
        sections = []
        for key, heading in SECTIONS:
            entry = entries.get(key)
            entry = entry if isinstance(entry, dict) else {}
            reference_error = f"sections.{key}.reference"
            song_error = f"sections.{key}.song_id"
            passage = None
            try:
                reference = clean_text(entry.get("reference", ""), 100, "La cita bíblica")
                if not reference:
                    raise CitationError("Escribe una cita bíblica.")
                passage = self.bible.lookup(reference)
            except ValueError as exc:
                errors[reference_error] = str(exc)
            song_id = entry.get("song_id")
            song = catalog.get(song_id) if isinstance(song_id, str) else None
            if not song:
                errors[song_error] = "Elige un canto disponible en el banco."
            if passage and song:
                section_prayers = prayers if key == "intercesion" else ()
                sections.append(ProgramSection(key, heading, passage, song, section_prayers))
        if errors:
            raise ProgramError(errors)
        return WorshipProgram(title, program_date, tuple(sections), announcements, farewell)

    def build(self, draft: dict) -> tuple[str, bytes]:
        program = self.resolve(draft)
        return program.filename, self.renderer.render(program)
