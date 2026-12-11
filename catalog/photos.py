from collections import defaultdict
import hashlib
import mimetypes
from pathlib import PurePosixPath
import posixpath
import re
from xml.etree import ElementTree
from zipfile import ZipFile

from catalog import ROOT


PICTURE_COLUMNS = {
    "Linyi Tianyi": (10, "Supplier catalog"),
    "1Strut": (5, "Supplier catalog"),
    "Valve Block": (5, "Supplier catalog"),
    "repair kits": (3, "Repair kit quotation"),
}
ALLOWED_IMAGES = {"image/jpeg", "image/png", "image/gif", "image/webp", "image/bmp"}


def xml(archive, member):
    return ElementTree.fromstring(archive.read(member))


def relationship_id(element, key):
    return next((value for name, value in element.attrib.items() if name.endswith("}" + key)), None)


def relationships(archive, member):
    path = PurePosixPath(member)
    rels = str(path.parent / "_rels" / (path.name + ".rels"))
    if rels not in archive.namelist():
        return {}
    return {
        rel.get("Id"): posixpath.normpath(posixpath.join(str(path.parent), rel.get("Target"))).lstrip("/")
        for rel in xml(archive, rels)
        if rel.get("TargetMode") != "External"
    }


def sheet_photos(archive, sheet_name, column):
    workbook = "xl/workbook.xml"
    sheets = xml(archive, workbook).findall(".//{*}sheet")
    workbook_rels = relationships(archive, workbook)
    sheet = next((sheet for sheet in sheets if sheet.get("name") == sheet_name), None)
    if sheet is None:
        return
    member = workbook_rels[relationship_id(sheet, "id")]
    sheet_rels = relationships(archive, member)
    for drawing in xml(archive, member).findall("{*}drawing"):
        drawing_member = sheet_rels[relationship_id(drawing, "id")]
        drawing_rels = relationships(archive, drawing_member)
        for anchor in xml(archive, drawing_member):
            start = anchor.find("{*}from")
            end = anchor.find("{*}to")
            blip = anchor.find("{*}pic/{*}blipFill/{*}blip")
            if start is None or blip is None or int(start.findtext("{*}col")) != column:
                continue
            row = int(start.findtext("{*}row"))
            if end is not None and int(end.findtext("{*}row")) != row:
                continue
            image = drawing_rels.get(relationship_id(blip, "embed"))
            if image and image.startswith("xl/media/"):
                yield row + 1, image


def import_photos(db):
    matches = defaultdict(set)
    for row in db.execute(
        """SELECT DISTINCT c.gs_code, e.source_id, e.locator
           FROM claim c JOIN evidence e ON c.id = e.claim_id"""
    ):
        cell = re.fullmatch(r"(.+)![A-Z]+([0-9]+)", row["locator"])
        if cell:
            matches[row["source_id"], cell[1], int(cell[2])].add(row["gs_code"])

    with db:
        for source in db.execute("SELECT * FROM source ORDER BY id").fetchall():
            path = ROOT / source["location"]
            if path.suffix.lower() != ".xlsx" or not path.is_file() or not path.is_relative_to(ROOT / "data" / "source"):
                continue
            spec = next((item for marker, item in PICTURE_COLUMNS.items() if marker in path.name), None)
            if not spec:
                continue
            with path.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != source["revision"]:
                    continue
            column, scope = spec
            sheet_names = {sheet for source_id, sheet, _ in matches if source_id == source["id"]}
            with ZipFile(path) as archive:
                for sheet in sheet_names:
                    for row, image in sheet_photos(archive, sheet, column):
                        codes = matches.get((source["id"], sheet, row), ())
                        content_type = mimetypes.guess_type(image)[0]
                        if not codes or content_type not in ALLOWED_IMAGES:
                            continue
                        content = archive.read(image)
                        photo_id = hashlib.sha256(content).hexdigest()
                        db.execute("INSERT OR IGNORE INTO photo VALUES (?, ?, ?)", (photo_id, content_type, content))
                        locator = f"{sheet}!{chr(65 + column)}{row}"
                        db.executemany(
                            "INSERT OR IGNORE INTO article_photo VALUES (?, ?, ?, ?, ?)",
                            ((code, photo_id, source["id"], locator, scope) for code in codes),
                        )
    count = db.execute("SELECT COUNT(DISTINCT gs_code) FROM article_photo").fetchone()[0]
    print(f"Supplier photos attached to {count} GS articles.")
