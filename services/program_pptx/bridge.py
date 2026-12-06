import json
import os
from pathlib import Path

from .bible import LocalBible
from .catalog import FolderSongCatalog
from .powerpoint import TemplatePptxRenderer
from .program import ProgramError, ProgramService, atomic_write


PROJECT_ROOT = Path(__file__).resolve().parents[2]
VIEW = PROJECT_ROOT / "views" / "program_pptx"
VIEW_FILES = {
    "index.html": "text/html; charset=utf-8",
    "programa.css": "text/css; charset=utf-8",
    "programa.js": "text/javascript; charset=utf-8",
}
RESOURCES = PROJECT_ROOT / "resources" / "program_pptx"
PPTX_MIME = "application/vnd.openxmlformats-officedocument.presentationml.presentation"


def recurring_path(*, demo: bool = False) -> Path:
    if os.name == "nt":
        appdata = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    else:
        appdata = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    name = "programa-pptx-demo.json" if demo else "programa-pptx.json"
    return appdata / "GenerarProgramas" / name


def create_service(
    resources: Path = RESOURCES, *,
    demo: bool = False,
    recurring_file: Path | None = None,
) -> ProgramService:
    bank = FolderSongCatalog(resources / ("demo" if demo else "bancos"))
    example = None
    if demo:
        example = json.loads((resources / "demo" / "programa.json").read_text(encoding="utf-8"))
    return ProgramService(
        LocalBible(resources / "RVR1960.vpl.gz"),
        bank,
        TemplatePptxRenderer(resources, bank),
        recurring_file or recurring_path(demo=demo),
        example,
    )


def reply(action) -> dict:
    try:
        return {"ok": True, "data": action()}
    except ProgramError as exc:
        return {"ok": False, "message": str(exc), "errors": exc.errors}
    except ValueError as exc:
        return {"ok": False, "message": str(exc)}
    except OSError:
        return {"ok": False, "message": "No se pudo leer o guardar el archivo. Revisa la ubicación y los permisos."}


def _native_view(environ, start_response):
    filename = environ.get("PATH_INFO", "").lstrip("/") or "index.html"
    mime = VIEW_FILES.get(filename)
    if not mime:
        start_response("404 Not Found", [("Content-Type", "text/plain; charset=utf-8")])
        return [b"Archivo inexistente"]
    data = (VIEW / filename).read_bytes()
    start_response("200 OK", [("Content-Type", mime), ("Content-Length", str(len(data)))])
    return [data]


class ProgramAPI:
    def __init__(self, service: ProgramService):
        self._service = service
        self._window = None

    def bootstrap(self):
        return reply(self._service.bootstrap)

    def list_songs(self):
        return reply(self._service.get_songs)

    def find_passage(self, reference):
        return reply(lambda: self._service.find_passage(reference))

    def save_recurring(self, entries):
        return reply(lambda: self._service.save_recurring(entries))

    def generate(self, draft):
        return reply(lambda: self._save_deck(*self._service.build(draft)))

    def _save_deck(self, filename: str, data: bytes):
        import webview

        selected = self._window.create_file_dialog(
            webview.FileDialog.SAVE, save_filename=filename,
            file_types=("Presentación de PowerPoint (*.pptx)",),
        )
        if not selected:
            return {"cancelled": True}
        path = Path(selected if isinstance(selected, (str, Path)) else selected[0])
        if not path.suffix:
            path = path.with_suffix(".pptx")
            if path.exists():
                raise ValueError("Ese archivo ya existe. Selecciónalo con su extensión .pptx para reemplazarlo.")
        if path.suffix.lower() != ".pptx":
            raise ValueError("Guarda el programa con la extensión .pptx.")
        atomic_write(path, data)
        return {"filename": path.name}


def open_program_window(service: ProgramService | None = None):
    import webview

    api = ProgramAPI(service or create_service())
    window = webview.create_window(
        "Programa del culto", _native_view, js_api=api,
        width=1180, height=870, min_size=(580, 600),
    )
    api._window = window
    return window
