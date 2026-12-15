"""Guards against the schema.sql bug Graphify found: apply_schema splits the file at every semicolon.
Run from backend/:   python -m pytest test_schema_sql.py      (or:  python test_schema_sql.py)
"""
import re
from pathlib import Path

SCHEMA = Path(__file__).resolve().parent / "app" / "db" / "schema.sql"
KEYWORDS = re.compile(r"^(CREATE|ALTER|INSERT|UPDATE|DELETE|DROP|COMMENT|GRANT|DO)\b", re.IGNORECASE)


def statements(text: str) -> list[str]:
    """The same splitting app/apply_schema.py does."""
    result = []
    for part in text.split(";"):
        sql = "\n".join(line for line in part.splitlines() if not line.lstrip().startswith("--")).strip()
        if sql:
            result.append(sql)
    return result


def test_no_semicolons_in_comments():
    bad = [(number, line.strip()) for number, line in enumerate(SCHEMA.read_text(encoding="utf-8").splitlines(), 1)
           if line.lstrip().startswith("--") and ";" in line]
    assert not bad, f"semicolon inside a comment breaks apply_schema (line, text): {bad[:3]}"


def test_every_statement_starts_with_sql():
    bad = [sql[:70] for sql in statements(SCHEMA.read_text(encoding="utf-8")) if not KEYWORDS.match(sql)]
    assert not bad, f"these fragments are not valid statements: {bad[:3]}"


if __name__ == "__main__":
    test_no_semicolons_in_comments()
    test_every_statement_starts_with_sql()
    print("schema.sql is safe for apply_schema")
