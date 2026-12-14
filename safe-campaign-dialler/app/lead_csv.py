import csv
import io
import re


def parse_leads(content: bytes) -> tuple[list[str], int]:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError("Upload a UTF-8 CSV") from None

    rows = csv.reader(io.StringIO(text, newline=""), strict=True)
    phones = []
    seen = set()
    duplicates = 0

    try:
        header = next(rows, [])
        if [column.strip().lower() for column in header] != ["phone"]:
            raise ValueError("CSV must have exactly one column named phone")

        for row in rows:
            if not row:
                continue
            if len(row) != 1:
                raise ValueError(f"Line {rows.line_num}: expected one phone number")

            phone = re.sub(r"[\s()-]", "", row[0])
            if not re.fullmatch(r"\+[1-9][0-9]{7,14}", phone):
                raise ValueError(f"Line {rows.line_num}: use + and country code")

            if phone in seen:
                duplicates += 1
            else:
                seen.add(phone)
                phones.append(phone)
    except csv.Error:
        raise ValueError(f"Malformed CSV near line {rows.line_num}") from None

    if not phones:
        raise ValueError("CSV has no leads")

    return phones, duplicates