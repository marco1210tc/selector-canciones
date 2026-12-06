import gzip
import re
import unicodedata
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path


def search_key(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", text.casefold())
    return "".join(char for char in normalized if not unicodedata.combining(char))


# Códigos VPL de eBible.org, nombre en español y abreviaturas.
BOOKS = """
GEN|Génesis|gn ge gen
EXO|Éxodo|ex exo
LEV|Levítico|lv lev
NUM|Números|nm num
DEU|Deuteronomio|dt deu deut
JOS|Josué|jos
JDG|Jueces|jue jcs
RUT|Rut|rt ruth
1SA|1 Samuel|1s 1sa 1sam
2SA|2 Samuel|2s 2sa 2sam
1KI|1 Reyes|1r 1re 1rey
2KI|2 Reyes|2r 2re 2rey
1CH|1 Crónicas|1cr 1cro 1cron
2CH|2 Crónicas|2cr 2cro 2cron
EZR|Esdras|esd
NEH|Nehemías|neh ne
EST|Ester|est
JOB|Job|jb
PSA|Salmos|sal sl salmo ps
PRO|Proverbios|pr prov proverbio
ECC|Eclesiastés|ec ecl qo
SOL|Cantares|cnt cant cantar
ISA|Isaías|is isa
JER|Jeremías|jr jer
LAM|Lamentaciones|lm lam
EZE|Ezequiel|ez eze
DAN|Daniel|dn dan
HOS|Oseas|os ose hos
JOE|Joel|jl
AMO|Amós|am amos
OBA|Abdías|abd ab
JON|Jonás|jon
MIC|Miqueas|mi miq
NAH|Nahúm|na nah
HAB|Habacuc|hab hb
ZEP|Sofonías|sof so
HAG|Hageo|hag ag
ZEC|Zacarías|zac za
MAL|Malaquías|mal ml
MAT|Mateo|mt mat
MAR|Marcos|mc mr mar
LUK|Lucas|lc lk luc
JOH|Juan|jn ju jua
ACT|Hechos|hch hc hech
ROM|Romanos|ro rm rom
1CO|1 Corintios|1co 1cor
2CO|2 Corintios|2co 2cor
GAL|Gálatas|ga gal
EPH|Efesios|ef efe
PHI|Filipenses|flp fil
COL|Colosenses|col
1TH|1 Tesalonicenses|1ts 1tes
2TH|2 Tesalonicenses|2ts 2tes
1TI|1 Timoteo|1ti 1tim
2TI|2 Timoteo|2ti 2tim
TIT|Tito|tt tit
PHM|Filemón|flm film
HEB|Hebreos|he heb
JAM|Santiago|st stg sant
1PE|1 Pedro|1p 1pe 1ped
2PE|2 Pedro|2p 2pe 2ped
1JO|1 Juan|1jn 1ju 1jua
2JO|2 Juan|2jn 2ju 2jua
3JO|3 Juan|3jn 3ju 3jua
JUD|Judas|jud
REV|Apocalipsis|ap apoc apo
"""

# Jn 3:16, Juan 3,16, 1 Co. 13:4-7, Jn 3:36–4:2 o Salmos 23.
REFERENCE = re.compile(
    r"(?P<book>.+?[a-z])\s*\.?\s*(?P<chapter>[0-9]+)"
    r"(?:\s*[:,]\s*(?P<verse>[0-9]+)"
    r"(?:\s*-\s*(?:(?P<end_chapter>[0-9]+)\s*[:,]\s*)?(?P<end>[0-9]+))?)?"
)
RANGE_DASHES = str.maketrans("–—−", "---")


class CitationError(ValueError):
    pass


@dataclass(frozen=True)
class Verse:
    chapter: int
    number: int
    text: str


@dataclass(frozen=True)
class Passage:
    reference: str
    version: str
    verses: tuple[Verse, ...]

    @property
    def text(self) -> str:
        if len(self.verses) == 1:
            return self.verses[0].text
        same_chapter = self.verses[0].chapter == self.verses[-1].chapter
        lines = []
        for verse in self.verses:
            number = str(verse.number) if same_chapter else f"{verse.chapter}:{verse.number}"
            lines.append(f"{number}  {verse.text}")
        return "\n".join(lines)


class LocalBible:
    version = "Reina Valera 1909"

    def __init__(self, path: Path):
        self.path = path
        self.names = {}
        self.codes = {}
        for line in BOOKS.strip().splitlines():
            code, name, aliases = line.split("|")
            self.names[code] = name
            for alias in [name, *aliases.split()]:
                self.codes[self._book_key(search_key(alias))] = code

    @staticmethod
    def _book_key(book: str) -> str:
        return re.sub(r"[.\s]+", "", book)

    @cached_property
    def _index(self) -> dict[str, dict[int, dict[int, str]]]:
        index: dict[str, dict[int, dict[int, str]]] = {}
        try:
            with gzip.open(self.path, "rt", encoding="utf-8-sig") as bible:
                for line in bible:
                    if not line.strip():
                        continue
                    fields = line.strip().split(maxsplit=2)
                    if len(fields) == 2:
                        # Algunas numeraciones de la exportación VPL tienen una entrada vacía.
                        continue
                    code, address, verse_text = fields
                    chapter, verse = map(int, address.split(":"))
                    index.setdefault(code, {}).setdefault(chapter, {})[verse] = verse_text
        except (OSError, EOFError, ValueError) as exc:
            raise CitationError("El archivo de la Biblia local no se pudo leer.") from exc
        return index

    def lookup(self, reference: str) -> Passage:
        match = REFERENCE.fullmatch(search_key(reference.strip()).translate(RANGE_DASHES))
        if not match:
            raise CitationError("Escribe una cita como Juan 3:16 o Salmos 23:1-3.")
        code = self.codes.get(self._book_key(match["book"]))
        if not code:
            raise CitationError("No se reconoce el libro de la cita.")
        book = self._index.get(code, {})
        start_chapter = int(match["chapter"])
        end_chapter = int(match["end_chapter"] or start_chapter)
        if start_chapter not in book or end_chapter not in book:
            raise CitationError("El capítulo no existe en esta edición de la Biblia.")
        start_verse = int(match["verse"]) if match["verse"] is not None else min(book[start_chapter])
        end_verse = int(match["end"] or match["verse"] or max(book[end_chapter]))
        if start_verse not in book[start_chapter] or end_verse not in book[end_chapter]:
            raise CitationError("El versículo no existe en esta edición de la Biblia.")
        if (end_chapter, end_verse) < (start_chapter, start_verse):
            raise CitationError("El final del rango debe ser posterior al inicio.")
        verses = tuple(
            Verse(chapter, number, text)
            for chapter in range(start_chapter, end_chapter + 1)
            for number, text in sorted(book[chapter].items())
            if (start_chapter, start_verse) <= (chapter, number) <= (end_chapter, end_verse)
        )
        label = f"{self.names[code]} {start_chapter}"
        if match["verse"] is not None:
            label += f":{start_verse}"
            if end_chapter != start_chapter:
                label += f"–{end_chapter}:{end_verse}"
            elif start_verse != end_verse:
                label += f"–{end_verse}"
        return Passage(label, self.version, verses)
