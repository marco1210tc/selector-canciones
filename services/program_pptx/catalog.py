from dataclasses import dataclass
from pathlib import Path

from .bible import search_key


@dataclass(frozen=True)
class Song:
    id: str
    title: str
    category: str


class FolderSongCatalog:
    categories = ("himnos", "canciones")

    def __init__(self, root: Path):
        self.root = root

    def list_songs(self) -> list[Song]:
        songs = []
        for category in self.categories:
            folder = self.root / category
            for path in folder.rglob("*"):
                if path.name.startswith(("~$", ".")) or path.suffix.lower() != ".pptx":
                    continue
                if not path.is_file() or not path.resolve().is_relative_to(folder.resolve()):
                    continue
                relative = path.relative_to(self.root).as_posix()
                songs.append(Song(relative, path.stem.replace("_", " "), category))
        return sorted(songs, key=lambda song: (search_key(song.title), song.id))

    def file_for(self, song_id: str) -> Path:
        # Los IDs aceptados proceden del catálogo, y se comprueba su ruta de nuevo al abrir.
        category, _, name = song_id.partition("/")
        if category not in self.categories or not name:
            raise FileNotFoundError(song_id)
        candidate = self.root / category / name
        resolved = candidate.resolve()
        folder = self.root / category
        if not resolved.is_file() or not resolved.is_relative_to(folder.resolve()):
            raise FileNotFoundError(candidate.name)
        return resolved
