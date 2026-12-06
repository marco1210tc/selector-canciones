import json
import posixpath
import re
import textwrap
from contextlib import ExitStack
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import date
from io import BytesIO
from pathlib import Path, PurePosixPath
from urllib.parse import quote, unquote
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

from lxml import etree

from .catalog import FolderSongCatalog
from .program import WorshipProgram


PRESENTATION = "http://schemas.openxmlformats.org/presentationml/2006/main"
DRAWING = "http://schemas.openxmlformats.org/drawingml/2006/main"
OFFICE_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
CONTENT_TYPES = "http://schemas.openxmlformats.org/package/2006/content-types"
NS = {"p": PRESENTATION, "a": DRAWING, "r": OFFICE_REL}
CONTENT = "[Content_Types].xml"
ROOT_REL = "_rels/.rels"
PRESENTATION_PART = "ppt/presentation.xml"
PRESENTATION_TYPE = "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"
MARKER = re.compile(r"\{\{([a-z_]+)\}\}")
MONTHS = (
    "", "enero", "febrero", "marzo", "abril", "mayo", "junio",
    "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
)
WEEKDAYS = ("Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo")


class PowerPointError(ValueError):
    pass


def xml(data: bytes):
    parser = etree.XMLParser(resolve_entities=False, no_network=True)
    root = etree.fromstring(data, parser)
    if root.getroottree().docinfo.doctype:
        raise PowerPointError("El archivo contiene una definición XML no compatible.")
    return root


def xml_bytes(node) -> bytes:
    return etree.tostring(node, encoding="UTF-8", xml_declaration=True, standalone=True)


def tag(namespace: str, local_name: str) -> str:
    return f"{{{namespace}}}{local_name}"


def rel_path(part: str) -> str:
    directory, name = posixpath.split(part)
    return posixpath.join(directory, "_rels", name + ".rels")


def absolute_part(part: str, target: str) -> str:
    target = unquote(target)
    if target.startswith("/"):
        return target.lstrip("/")
    return posixpath.normpath(posixpath.join(posixpath.dirname(part), target))


def rels_root():
    return etree.Element(tag(PACKAGE_REL, "Relationships"), nsmap={None: PACKAGE_REL})


def add_rel(root, identifier: str, kind: str, target: str) -> None:
    etree.SubElement(root, tag(PACKAGE_REL, "Relationship"),
                     Id=identifier, Type=kind, Target=target)


class PptxSource:
    def __init__(self, archive: ZipFile, name: str):
        self.archive = archive
        self.name = name
        self.parts = set(archive.namelist())
        types = xml(self.read(CONTENT))
        self.type_defaults = {
            part.get("Extension").lower(): part.get("ContentType")
            for part in types.findall(tag(CONTENT_TYPES, "Default"))
        }
        self.type_overrides = {
            unquote(part.get("PartName")).lstrip("/"): part.get("ContentType")
            for part in types.findall(tag(CONTENT_TYPES, "Override"))
        }
        office_document = next(
            (rel for rel in xml(self.read(ROOT_REL)) if rel.get("Type") == OFFICE_REL + "/officeDocument"),
            None,
        )
        if office_document is None:
            raise PowerPointError(f"«{name}» debe estar guardado como Presentación de PowerPoint (.pptx).")
        self.main = absolute_part("", office_document.get("Target"))
        self.presentation = xml(self.read(self.main))
        if self.presentation.tag != tag(PRESENTATION, "presentation") or self.content_type(self.main) != PRESENTATION_TYPE:
            raise PowerPointError(f"«{name}» debe estar guardado como Presentación de PowerPoint (.pptx).")
        size = self.presentation.find("p:sldSz", NS)
        if size is None:
            raise PowerPointError(f"«{name}» no indica el tamaño de las diapositivas.")
        self.size = (int(size.get("cx")), int(size.get("cy")))
        self.presentation_relationships = {rel.get("Id"): rel for rel in self.relationships(self.main)}
        self.slides = []
        for slide in self.presentation.findall("p:sldIdLst/p:sldId", NS):
            rel = self.presentation_relationships[slide.get(tag(OFFICE_REL, "id"))]
            self.slides.append(absolute_part(self.main, rel.get("Target")))
        if not self.slides:
            raise PowerPointError(f"«{name}» no contiene diapositivas.")

    def read(self, part: str) -> bytes:
        try:
            return self.archive.read(part)
        except KeyError as exc:
            raise PowerPointError(f"Falta un recurso interno en «{self.name}» ({part}).") from exc

    def content_type(self, part: str) -> str:
        extension = PurePosixPath(part).suffix.lstrip(".").lower()
        value = self.type_overrides.get(part) or self.type_defaults.get(extension)
        if not value:
            raise PowerPointError(f"No se reconoce un recurso interno de «{self.name}» ({part}).")
        return value

    def relationships(self, part: str):
        name = rel_path(part)
        return list(xml(self.read(name))) if name in self.parts else []


def replace_text(slide, values: dict[str, str], required: set[str], template_name: str) -> None:
    found = set()
    for para in slide.findall(".//a:p", NS):
        nodes = para.findall("a:r/a:t", NS)
        original = "".join(node.text or "" for node in nodes)
        spans = []
        offset = 0
        for node in nodes:
            end = offset + len(node.text or "")
            spans.append((offset, end, node))
            offset = end
        for match in reversed(list(MARKER.finditer(original))):
            key = match[1]
            if key not in values:
                raise PowerPointError(f"El marcador {match[0]} no corresponde a la plantilla «{template_name}».")
            found.add(key)
            affected = [(start, node) for start, end, node in spans
                        if start < match.end() and end > match.start()]
            start, first = affected[0]
            last_start, last = affected[-1]
            prefix = (first.text or "")[:match.start() - start]
            suffix = (last.text or "")[match.end() - last_start:]
            lines = values[key].split("\n")
            first.text = prefix + lines[0]
            if first is not last:
                for _, node in affected[1:-1]:
                    node.text = ""
                last.text = suffix
            run = first.getparent()
            for line in lines[1:]:
                new_run = deepcopy(run)
                new_run.find("a:t", NS).text = line
                line_break = etree.Element(tag(DRAWING, "br"))
                run.addnext(line_break)
                line_break.addnext(new_run)
                run = new_run
            if first is last:
                tail = run.find("a:t", NS)
                tail.text = (tail.text or "") + suffix
    missing = sorted(required - found)
    if missing:
        names = ", ".join("{{" + key + "}}" for key in missing)
        raise PowerPointError(f"Faltan marcadores en la plantilla -- «{template_name}»: {names}. --")


@dataclass
class SlideImport:
    slides: dict[str, str]
    notes: dict[str, str] = field(default_factory=dict)


class Deck:
    def __init__(self, template: PptxSource):
        self.template = template
        self.files: dict[str, bytes] = {}
        self.content_types: dict[str, str] = {}
        self.part_numbers: dict[tuple, int] = {}
        self.shared: dict[tuple[PptxSource, str], str] = {}
        self.slides: list[str] = []
        self.masters: list[str] = []
        self.notes_master: str | None = None
        self.master_id = 2**31

    def allocate(self, part: str) -> str:
        path = PurePosixPath(part)
        stem = re.sub(r"[0-9]+$", "", path.stem)
        key = (path.parent, stem, path.suffix)
        number = self.part_numbers.get(key, 0) + 1
        self.part_numbers[key] = number
        return (path.parent / f"{stem}{number}{path.suffix}").as_posix()

    def append(self, source: PptxSource, slide_parts: list[str], replacement=None) -> None:
        # Tolera el redondeo de la medida al configurar el lienzo en PowerPoint.
        if any(abs(value - expected) > 3600 for value, expected in zip(source.size, self.template.size)):
            width, height = source.size
            base_width, base_height = self.template.size
            measured = f"{width / 360000:.2f} × {height / 360000:.2f}".replace(".", ",")
            expected = f"{base_width / 360000:.2f} × {base_height / 360000:.2f}".replace(".", ",")
            raise PowerPointError(
                f"«{source.name}» mide {measured} cm. Ajusta su tamaño de diapositiva a {expected} cm "
                "para combinarlo con las plantillas."
            )
        occurrence = SlideImport({part: self.allocate(part) for part in slide_parts})
        for part in slide_parts:
            destination = occurrence.slides[part]
            self.copy_part(source, part, destination, occurrence, "slide", replacement)
            self.slides.append(destination)

    def import_dependency(self, source: PptxSource, part: str, occurrence: SlideImport, kind: str) -> str:
        if kind == "notesMaster" and self.notes_master:
            return self.notes_master
        mapping = occurrence.notes if kind == "notesSlide" else self.shared
        key = part if kind == "notesSlide" else (source, part)
        if key in mapping:
            return mapping[key]
        destination = self.allocate(part)
        mapping[key] = destination
        if kind == "slideMaster":
            self.masters.append(destination)
        if kind == "notesMaster":
            self.notes_master = destination
        self.copy_part(source, part, destination, occurrence, kind)
        return destination

    def copy_part(
        self, source: PptxSource, part: str, destination: str, occurrence: SlideImport,
        kind: str, replacement=None,
    ) -> None:
        relationships = rels_root()
        removed = set()
        for rel in source.relationships(part):
            relationship_kind = rel.get("Type", "").rsplit("/", 1)[-1]
            identifier = rel.get("Id")
            if relationship_kind in {"comments", "commentAuthors", "person", "threadedComment", "threadedComments"}:
                removed.add(identifier)
                continue
            updated = deepcopy(rel)
            if rel.get("TargetMode") != "External":
                source_target = absolute_part(part, rel.get("Target"))
                if relationship_kind == "slide":
                    target = occurrence.slides.get(source_target)
                    if target is None:
                        removed.add(identifier)
                        continue
                else:
                    target = self.import_dependency(source, source_target, occurrence, relationship_kind)
                relative = posixpath.relpath(target, posixpath.dirname(destination))
                updated.set("Target", quote(relative, safe="/._-"))
            relationships.append(updated)
        content = source.read(part)
        if replacement or kind == "slideMaster" or (removed and part.endswith(".xml")):
            root = xml(content)
            if removed:
                for element in root.iter():
                    for attribute in ("id", "embed", "link"):
                        if element.get(tag(OFFICE_REL, attribute)) in removed:
                            element.attrib.pop(tag(OFFICE_REL, attribute))
                            if etree.QName(element).localname in {"hlinkClick", "hlinkHover"}:
                                element.getparent().remove(element)
                            break
            if kind == "slideMaster":
                for layout in root.findall("p:sldLayoutIdLst/p:sldLayoutId", NS):
                    layout.set("id", self.next_master_id())
            if replacement:
                replace_text(root, *replacement)
            content = xml_bytes(root)
        self.files[destination] = content
        self.content_types[destination] = source.content_type(part)
        if len(relationships):
            self.files[rel_path(destination)] = xml_bytes(relationships)

    def next_master_id(self) -> str:
        identifier = str(self.master_id)
        self.master_id += 1
        return identifier

    def to_bytes(self) -> bytes:
        template = self.template.presentation
        presentation = etree.Element(tag(PRESENTATION, "presentation"), nsmap={**NS, **template.nsmap})
        presentation.attrib.update(template.attrib)
        slide_masters = etree.SubElement(presentation, tag(PRESENTATION, "sldMasterIdLst"))
        relationships = rels_root()

        def add_presentation_rel(part: str, kind: str) -> str:
            identifier = f"rId{len(relationships) + 1}"
            target = quote(posixpath.relpath(part, "ppt"), safe="/._-")
            add_rel(relationships, identifier, OFFICE_REL + "/" + kind, target)
            return identifier

        for part in self.masters:
            entry = etree.SubElement(slide_masters, tag(PRESENTATION, "sldMasterId"), id=self.next_master_id())
            entry.set(tag(OFFICE_REL, "id"), add_presentation_rel(part, "slideMaster"))
        if self.notes_master:
            notes_masters = etree.SubElement(presentation, tag(PRESENTATION, "notesMasterIdLst"))
            entry = etree.SubElement(notes_masters, tag(PRESENTATION, "notesMasterId"))
            entry.set(tag(OFFICE_REL, "id"), add_presentation_rel(self.notes_master, "notesMaster"))
        slide_list = etree.SubElement(presentation, tag(PRESENTATION, "sldIdLst"))
        for index, part in enumerate(self.slides, 256):
            entry = etree.SubElement(slide_list, tag(PRESENTATION, "sldId"), id=str(index))
            entry.set(tag(OFFICE_REL, "id"), add_presentation_rel(part, "slide"))
        for name in ("sldSz", "notesSz"):
            element = template.find(f"p:{name}", NS)
            if element is not None:
                presentation.append(deepcopy(element))

        embedded_fonts = template.find("p:embeddedFontLst", NS)
        if embedded_fonts is not None:
            fonts = deepcopy(embedded_fonts)
            relationship_id = tag(OFFICE_REL, "id")
            occurrence = SlideImport({})
            for entry in fonts.iter():
                if relationship_id not in entry.attrib:
                    continue
                rel = self.template.presentation_relationships.get(entry.get(relationship_id))
                if rel is None or rel.get("Type") != OFFICE_REL + "/font" or rel.get("TargetMode") == "External":
                    raise PowerPointError(f"«{self.template.name}» contiene una fuente incrustada no válida.")
                part = absolute_part(self.template.main, rel.get("Target"))
                destination = self.import_dependency(self.template, part, occurrence, "font")
                entry.set(relationship_id, add_presentation_rel(destination, "font"))
            presentation.append(fonts)

        default_text_style = template.find("p:defaultTextStyle", NS)
        if default_text_style is not None:
            presentation.append(deepcopy(default_text_style))

        root_relationships = rels_root()
        add_rel(root_relationships, "rId1", OFFICE_REL + "/officeDocument", PRESENTATION_PART)
        types = etree.Element(tag(CONTENT_TYPES, "Types"), nsmap={None: CONTENT_TYPES})
        etree.SubElement(types, tag(CONTENT_TYPES, "Default"), Extension="rels",
                         ContentType="application/vnd.openxmlformats-package.relationships+xml")
        self.content_types[PRESENTATION_PART] = PRESENTATION_TYPE
        for part, kind in sorted(self.content_types.items()):
            uri = "/" + quote(part, safe="/._-")
            etree.SubElement(types, tag(CONTENT_TYPES, "Override"), PartName=uri, ContentType=kind)
        data = BytesIO()
        with ZipFile(data, "w", compression=ZIP_DEFLATED) as archive:
            archive.writestr(CONTENT, xml_bytes(types))
            archive.writestr(ROOT_REL, xml_bytes(root_relationships))
            archive.writestr(PRESENTATION_PART, xml_bytes(presentation))
            archive.writestr(rel_path(PRESENTATION_PART), xml_bytes(relationships))
            for part, content in self.files.items():
                archive.writestr(part, content)
        return data.getvalue()


def display_date(value: date) -> str:
    return f"{WEEKDAYS[value.weekday()]} {value.day} de {MONTHS[value.month]} de {value.year}"


def pages(text: str, width: int, lines: int, bullets: bool = False):
    buffer = []
    for paragraph in text.splitlines():
        wrapped = textwrap.wrap(
            paragraph,
            width=width,
            initial_indent="• " if bullets else "",
            subsequent_indent="   " if bullets else "",
            break_on_hyphens=False,
        )
        for line in wrapped:
            buffer.append(line)
            if len(buffer) == lines:
                yield "\n".join(buffer)
                buffer = []
    if buffer:
        yield "\n".join(buffer)


class TemplatePptxRenderer:
    def __init__(self, resources: Path, catalog: FolderSongCatalog):
        self.resources = resources
        self.catalog = catalog

    def render(self, program: WorshipProgram) -> bytes:
        try:
            config = json.loads((self.resources / "plantillas.json").read_text(encoding="utf-8-sig"))
            indices = config["diapositivas"]
            if not isinstance(indices, dict):
                raise ValueError
            pagination = config.get("paginacion", {})
            if not isinstance(pagination, dict):
                raise ValueError
        except (OSError, KeyError, TypeError, ValueError) as exc:
            raise PowerPointError("Revisa el archivo de configuración plantillas.json.") from exc
        with ExitStack() as stack:
            sources: dict[Path, PptxSource] = {}

            def source_for(path: Path) -> PptxSource:
                if path not in sources:
                    try:
                        sources[path] = PptxSource(stack.enter_context(ZipFile(path)), path.name)
                    except PowerPointError:
                        raise
                    except (OSError, BadZipFile, etree.XMLSyntaxError, KeyError, ValueError, TypeError) as exc:
                        raise PowerPointError(f"No se pudo leer «{path.name}» como presentación .pptx.") from exc
                return sources[path]

            def paginate(role: str, content: str, *, bullets: bool = False):
                options = pagination.get(role, {})
                try:
                    width = options.get("columnas", 55)
                    lines = options.get("lineas", 7)
                    if type(width) is not int or type(lines) is not int or not 10 <= width <= 120 or not 1 <= lines <= 25:
                        raise ValueError
                except (AttributeError, ValueError) as exc:
                    raise PowerPointError(f"Revisa la paginación de «{role}» en plantillas.json.") from exc
                return pages(content, width, lines, bullets)

            template = source_for(self.resources / "plantillas.pptx")
            deck = Deck(template)

            def add_template(role: str, required: set[str], **values: str) -> None:
                number = indices.get(role)
                if type(number) is not int or not 1 <= number <= len(template.slides):
                    raise PowerPointError(f"Indica una diapositiva válida para «{role}» en plantillas.json.")
                deck.append(template, [template.slides[number - 1]], (values, required, role))

            add_template("portada", {"titulo", "fecha"}, titulo=program.title, fecha=display_date(program.date))
            for section in program.sections:
                role = section.key if section.key in indices else "cita"
                add_template(role, {"referencia"}, seccion=section.title,
                             referencia=section.passage.reference)
                try:
                    song_path = self.catalog.file_for(section.song.id)
                except (OSError, RuntimeError) as exc:
                    raise PowerPointError(f"El canto «{section.song.title}» ya no está disponible.") from exc
                song = source_for(song_path)
                deck.append(song, song.slides)
                prayer_pages = paginate("pedidos", "\n".join(section.prayers), bullets=True)
                for number, content in enumerate(prayer_pages, 1):
                    add_template("pedidos", {"pedidos"}, pedidos=content,
                                 tiempo=f"{number}° TIEMPO", seccion=section.title)
            for content in paginate("anuncios", "\n".join(program.announcements), bullets=True):
                add_template("anuncios", {"anuncios"}, anuncios=content)
            add_template("despedida", {"despedida"}, despedida=program.farewell)
            return deck.to_bytes()
