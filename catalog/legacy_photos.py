"""Extract single-cell pictures from the two legacy YOUKEY BIFF8 catalogues."""
from contextlib import closing
from hashlib import sha256
import struct

import xlrd

from catalog import connect, DATABASE, ROOT, normalize, encode, inherited_cells, youkey_keys


def records(data):
    offset = 0
    while offset + 8 <= len(data):
        flags, tag, length = struct.unpack_from("<HHI", data, offset)
        offset += 8
        if offset + length > len(data):
            raise ValueError("Incomplete drawing record")
        yield flags, tag, data[offset:offset+length]
        offset += length


def walk(data):
    for flags, tag, raw in records(data):
        yield flags, tag, raw
        if flags & 15 == 15:
            yield from walk(raw)


def pictures(book):
    # Join MSODRAWINGGROUP and MSODRAWING with their BIFF CONTINUE records.
    chunks = {235: [], 236: []}
    offset, kind = book.base, None
    while offset + 4 <= book.base + book.stream_len:
        tag, size = struct.unpack_from("<HH", book.mem, offset)
        offset += 4
        if tag != 60:
            kind = tag
        if kind in chunks:
            chunks[kind].append(book.mem[offset:offset+size])
        offset += size
    images = [raw for _, tag, raw in walk(b"".join(chunks[235])) if tag == 0xF007]
    for _, tag, shape in walk(b"".join(chunks[236])):
        if tag != 0xF004:
            continue
        anchor = image_id = None
        for flags, prop, raw in records(shape):
            if prop == 0xF010 and len(raw) == 18:
                anchor = struct.unpack("<9H", raw)
            elif prop == 0xF00B:
                for i in range(flags >> 4):
                    key, val = struct.unpack_from("<HI", raw, i*6)
                    if key == 0x4104:
                        image_id = val
        if not anchor or not image_id or anchor[1] != 5 or anchor[5] != 5 or anchor[3] != anchor[7]:
            continue
        # These workbooks embed one UID and a one-byte tag after the BLIP header.
        entry = images[image_id-1]
        data = entry[61:]
        if data.startswith(b"\x89PNG\r\n\x1a\n"):
            mime = "image/png"
        elif data.startswith(b"\xff\xd8\xff"):
            mime = "image/jpeg"
        else:
            continue
        yield anchor[3], mime, data


def attach(db, *, merged_only=False, multiline_only=False):
    mapping = {}
    for row in db.execute("""SELECT c.gs_code,t.value FROM claim c JOIN tech_info t ON t.claim_id=c.id
                             WHERE c.kind='identifier' AND t.field='YOUKEY'"""):
        for key in youkey_keys(row["value"]):
            mapping.setdefault(key, set()).add((row["gs_code"], normalize(row["value"])))
    for src in db.execute("SELECT DISTINCT location FROM source WHERE origin='YOUKEY' AND location LIKE '%.xls'").fetchall():
        path = (ROOT / src["location"]).resolve()
        if path.parent != ROOT / "data/source":
            continue
        revision = sha256(path.read_bytes()).hexdigest()
        source = db.execute("SELECT id FROM source WHERE origin='YOUKEY' AND location=? AND revision=?",
                            (src["location"], revision)).fetchone()
        if not source:
            continue
        source_id = source["id"]
        with xlrd.open_workbook(str(path), on_demand=True, formatting_info=True) as book:
            if any(sheet.nrows for sheet in book.sheets()[1:]):
                continue
            sheet = book.sheet_by_index(0)
            inherited = inherited_cells(sheet.merged_cells, sheet.cell_value)
            for row, mime, data in pictures(book):
                if merged_only and (row, 2) not in inherited:
                    continue
                raw, address = inherited.get((row, 2), (sheet.cell_value(row, 2), f"C{row+1}"))
                value = str(sheet.cell_value(row, 1))
                for code, original in {pair for key in youkey_keys(value) for pair in mapping.get(key, ())}:
                    if multiline_only and original == normalize(value):
                        continue
                    # Require an exact supplier key and independent imported evidence from the same row.
                    if not db.execute("""SELECT 1 FROM evidence e JOIN claim c ON c.id=e.claim_id
                        JOIN source s ON s.id=e.source_id
                        WHERE s.id=? AND c.gs_code=? AND e.locator=? AND e.raw=?""",
                        (source_id, code, f"{sheet.name}!{address}", encode(raw))).fetchone():
                        continue
                    photo = sha256(data).hexdigest()
                    db.execute("INSERT OR IGNORE INTO photo VALUES (?,?,?)", (photo,mime,data))
                    db.execute("INSERT OR IGNORE INTO article_photo VALUES (?,?,?,?,?)",
                               (code,photo,source_id,f"{sheet.name}!F{row+1}","Supplier catalog"))


if __name__ == "__main__":
    with closing(connect(DATABASE)) as db, db:
        attach(db)
        print(f"{db.total_changes} rows added")

