"""Loads data files into one SQLite workspace and answers read-only queries about them.

SQLite databases are attached read-only. CSV, TSV, JSON and Excel files are copied into an
in-memory database, one table per file (one per sheet for Excel).
"""
import csv
import io
import json
import math
import re
import sqlite3
from collections import Counter
from pathlib import Path

SQLITE_SUFFIXES = {".db", ".sqlite", ".sqlite3", ".db3"}
TABLE_SUFFIXES = {".csv", ".tsv", ".json", ".jsonl", ".xlsx", ".xlsm"}
PAGE_SIZE = 100
OPERATORS = {"contains": "LIKE", "equals": "=", "not": "!=", "above": ">", "below": "<", "empty": "IS NULL"}


class WorkspaceError(Exception):
    """A problem with a file or a query, with a message to show the user."""


def quote(name):
    return '"' + str(name).replace('"', '""') + '"'


def clean_name(text):
    name = re.sub(r"\W+", "_", text.strip().lower()).strip("_")
    return name or "table"


def guess_type(values):
    """INTEGER, REAL or TEXT, from a sample of non-empty strings."""
    sample = [v for v in values if v not in ("", None)][:500]
    if not sample:
        return "TEXT"

    def all_parse(kind):
        for v in sample:
            if isinstance(v, bool):
                return False
            if isinstance(v, (int, float)):
                if kind is int and isinstance(v, float) and not v.is_integer():
                    return False
                continue
            try:
                kind(str(v).replace(",", ""))
            except ValueError:
                return False
        return True

    if all_parse(int):
        return "INTEGER"
    if all_parse(float):
        return "REAL"
    return "TEXT"


def convert(value, kind):
    if value in ("", None):
        return None
    if kind == "INTEGER":
        try:
            return int(str(value).replace(",", ""))
        except ValueError:
            return float(str(value).replace(",", ""))
    if kind == "REAL":
        return float(str(value).replace(",", ""))
    return value if isinstance(value, str) else str(value)


class Workspace:
    def __init__(self):
        # URI mode lets SQLite files be attached read-only (mode=ro)
        self.db = sqlite3.connect("file:workspace?mode=memory", uri=True, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.sources = {}        # table -> where it came from
        self.attached = []       # schema names of attached SQLite files

    # ---------- loading ----------
    def add(self, path):
        path = Path(path)
        if not path.exists():
            raise WorkspaceError(f"{path}: file not found")
        suffix = path.suffix.lower()
        stem = path.stem
        packed = suffix == ".gz"
        if packed:                                   # data.csv.gz, data.json.gz
            suffix, stem = Path(stem).suffix.lower(), Path(stem).stem
        if suffix in SQLITE_SUFFIXES and not packed:
            return self._attach(path)
        if suffix in (".csv", ".tsv"):
            text = _read_bytes(path, packed).decode("utf-8-sig", errors="replace")
            dialect = csv.excel_tab if suffix == ".tsv" else _sniff(text)
            rows = list(csv.reader(io.StringIO(text), dialect))
            if not rows:
                raise WorkspaceError(f"{path.name}: the file is empty")
            return [self._import(clean_name(stem), rows[0], rows[1:], path.name)]
        if suffix in (".json", ".jsonl"):
            return [self._import_records(clean_name(stem), _read_json(path, suffix, packed), path.name)]
        if suffix in (".xlsx", ".xlsm"):
            return self._import_excel(path)
        raise WorkspaceError(f"{path.name}: can't open {suffix or 'these'} files (use SQLite, CSV, TSV, JSON or Excel, or .csv.gz / .json.gz)")

    def _attach(self, path):
        schema = clean_name(path.stem)
        while schema in self.attached or schema in ("main", "temp"):
            schema += "_"
        uri = "file:" + path.resolve().as_posix().replace("?", "%3f").replace("#", "%23") + "?mode=ro"
        self.db.execute(f"ATTACH DATABASE ? AS {quote(schema)}", (uri,))
        self.attached.append(schema)
        names = [r[0] for r in self.db.execute(
            f"SELECT name FROM {quote(schema)}.sqlite_master WHERE type IN ('table','view') AND name NOT LIKE 'sqlite_%'")]
        for n in names:
            self.sources[f"{schema}.{n}"] = path.name
        return [f"{schema}.{n}" for n in names]

    def _unique(self, name):
        base, k = name, 2
        while name in self.sources:
            name = f"{base}_{k}"
            k += 1
        return name

    def _import(self, name, header, rows, source):
        name = self._unique(name)
        header = [h.strip() or f"column_{i + 1}" for i, h in enumerate(header)]
        seen = Counter()
        columns = []
        for h in header:
            seen[h] += 1
            columns.append(h if seen[h] == 1 else f"{h}_{seen[h]}")
        width = len(columns)
        rows = [list(r) + [""] * (width - len(r)) if len(r) < width else list(r[:width]) for r in rows if any(c != "" for c in r)]
        kinds = [guess_type([r[i] for r in rows]) for i in range(width)]
        self.db.execute(f"CREATE TABLE {quote(name)} ({', '.join(f'{quote(c)} {k}' for c, k in zip(columns, kinds))})")
        self.db.executemany(f"INSERT INTO {quote(name)} VALUES ({', '.join('?' * width)})",
                            ([convert(v, k) for v, k in zip(r, kinds)] for r in rows))
        self.db.commit()
        self.sources[name] = source
        return name

    def _import_records(self, name, records, source):
        columns = []
        for rec in records:
            for key in rec:
                if key not in columns:
                    columns.append(key)
        rows = [[_flat(rec.get(c)) for c in columns] for rec in records]
        return self._import(name, [str(c) for c in columns], rows, source)

    def _import_excel(self, path):
        try:
            import openpyxl
        except ImportError:
            raise WorkspaceError(f"{path.name}: Excel files need openpyxl (pip install openpyxl)")
        book = openpyxl.load_workbook(path, read_only=True, data_only=True)
        made = []
        for sheet in book.worksheets:
            rows = [["" if v is None else v for v in row] for row in sheet.iter_rows(values_only=True)]
            rows = [r for r in rows if any(v != "" for v in r)]
            if rows:
                name = clean_name(path.stem if len(book.worksheets) == 1 else f"{path.stem}_{sheet.title}")
                made.append(self._import(name, [str(h) for h in rows[0]], rows[1:], f"{path.name}, sheet {sheet.title}"))
        return made

    # ---------- describing ----------
    def tables(self):
        out = []
        for name in self.sources:
            out.append({"name": name, "rows": self.count(name), "source": self.sources[name],
                        "columns": [c["name"] for c in self.columns(name)]})
        return out

    def _check(self, table):
        if table not in self.sources:
            raise WorkspaceError(f"no table called {table}")

    def _ref(self, table):
        if "." in table and table.split(".", 1)[0] in self.attached:
            schema, name = table.split(".", 1)
            return f"{quote(schema)}.{quote(name)}"
        return quote(table)

    def columns(self, table):
        self._check(table)
        if "." in table and table.split(".", 1)[0] in self.attached:
            schema, name = table.split(".", 1)
            info = self.db.execute(f"PRAGMA {quote(schema)}.table_info({quote(name)})").fetchall()
            keys = self.db.execute(f"PRAGMA {quote(schema)}.foreign_key_list({quote(name)})").fetchall()
            prefix = schema + "."
        else:
            info = self.db.execute(f"PRAGMA table_info({quote(table)})").fetchall()
            keys, prefix = [], ""
        links = {k["from"]: {"table": prefix + k["table"], "column": k["to"]} for k in keys}
        return [{"name": r["name"], "type": r["type"] or "", "link": links.get(r["name"])} for r in info]

    def count(self, table, where="", params=()):
        return self.db.execute(f"SELECT COUNT(*) FROM {self._ref(table)} {where}", params).fetchone()[0]

    # ---------- browsing ----------
    def _where(self, table, filters, search):
        cols = {c["name"] for c in self.columns(table)}
        parts, params = [], []
        for f in filters or []:
            col, op, value = f.get("column"), f.get("op", "equals"), f.get("value", "")
            if col not in cols or op not in OPERATORS:
                raise WorkspaceError(f"can't filter on {col!r} with {op!r}")
            if op == "empty":
                parts.append(f"({quote(col)} IS NULL OR {quote(col)} = '')")
            elif op == "contains":
                parts.append(f"CAST({quote(col)} AS TEXT) LIKE ?")
                params.append(f"%{value}%")
            else:
                parts.append(f"{quote(col)} {OPERATORS[op]} ?")
                params.append(_number_or_text(value))
        if search:
            parts.append("(" + " OR ".join(f"CAST({quote(c)} AS TEXT) LIKE ?" for c in cols) + ")")
            params += [f"%{search}%"] * len(cols)
        return ("WHERE " + " AND ".join(parts)) if parts else "", params

    def rows(self, table, filters=None, search="", sort=None, descending=False, page=1, size=PAGE_SIZE):
        self._check(table)
        where, params = self._where(table, filters, search)
        order = ""
        if sort:
            if sort not in {c["name"] for c in self.columns(table)}:
                raise WorkspaceError(f"no column called {sort}")
            order = f"ORDER BY {quote(sort)} {'DESC' if descending else 'ASC'}"
        total = self.count(table, where, params)
        page = max(1, int(page))
        cur = self.db.execute(f"SELECT * FROM {self._ref(table)} {where} {order} LIMIT ? OFFSET ?",
                              params + [size, (page - 1) * size])
        return {"columns": [d[0] for d in cur.description], "rows": [list(r) for r in cur.fetchall()],
                "total": total, "page": page, "pages": max(1, math.ceil(total / size))}

    def facet(self, table, column, filters=None, search="", limit=15):
        self._check(table)
        where, params = self._where(table, filters, search)
        cur = self.db.execute(f"SELECT {quote(column)} AS value, COUNT(*) AS n FROM {self._ref(table)} {where} "
                              f"GROUP BY {quote(column)} ORDER BY n DESC LIMIT ?", params + [limit])
        return [{"value": r["value"], "count": r["n"]} for r in cur.fetchall()]

    def profile(self, table):
        """For each column: type, empty share, distinct values, numbers' range and mean, top values, a histogram."""
        self._check(table)
        total = self.count(table)
        ref = self._ref(table)
        out = []
        for col in self.columns(table):
            q = quote(col["name"])
            empty = self.db.execute(f"SELECT COUNT(*) FROM {ref} WHERE {q} IS NULL OR {q} = ''").fetchone()[0]
            distinct = self.db.execute(f"SELECT COUNT(DISTINCT {q}) FROM {ref}").fetchone()[0]
            numeric = self.db.execute(f"SELECT COUNT(*) FROM {ref} WHERE typeof({q}) IN ('integer','real')").fetchone()[0]
            item = {"name": col["name"], "type": col["type"], "empty": empty / total if total else 0,
                    "distinct": distinct, "top": self.facet(table, col["name"], limit=5)}
            if numeric and numeric >= (total - empty) * 0.9:
                lo, hi, mean = self.db.execute(f"SELECT MIN({q}), MAX({q}), AVG({q}) FROM {ref} "
                                               f"WHERE typeof({q}) IN ('integer','real')").fetchone()
                item.update(min=lo, max=hi, mean=mean, histogram=self._histogram(ref, q, lo, hi))
            out.append(item)
        return {"rows": total, "columns": out}

    def _histogram(self, ref, q, lo, hi, bins=12):
        if lo is None or hi is None or lo == hi:
            return []
        width = (hi - lo) / bins
        counts = [0] * bins
        for (v,) in self.db.execute(f"SELECT {q} FROM {ref} WHERE typeof({q}) IN ('integer','real')"):
            counts[min(bins - 1, int((v - lo) / width))] += 1
        return [{"from": lo + i * width, "to": lo + (i + 1) * width, "count": c} for i, c in enumerate(counts)]

    # ---------- SQL ----------
    def query(self, sql, limit=1000):
        """Runs one read-only statement. Writes, schema changes and attaching files are refused."""
        statement = sql.strip().rstrip(";")
        if not statement:
            raise WorkspaceError("the query is empty")
        if ";" in statement:
            raise WorkspaceError("run one statement at a time")

        def guard(action, *args):
            allowed = (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION)
            return sqlite3.SQLITE_OK if action in allowed else sqlite3.SQLITE_DENY

        self.db.set_authorizer(guard)
        try:
            cur = self.db.execute(statement)
            rows = cur.fetchmany(limit + 1)
        except sqlite3.DatabaseError as error:
            text = str(error)
            if "not authorized" in text:
                text = "only reading queries are allowed (SELECT)"
            raise WorkspaceError(text)
        finally:
            self.db.set_authorizer(None)
        columns = [d[0] for d in cur.description] if cur.description else []
        return {"columns": columns, "rows": [list(r) for r in rows[:limit]], "truncated": len(rows) > limit}

    def schema_text(self):
        """The tables and columns, for a language model writing SQL."""
        lines = []
        for t in self.tables():
            cols = ", ".join(f"{c['name']} {c['type']}".strip() for c in self.columns(t["name"]))
            lines.append(f"{self._ref(t['name'])} ({cols})  -- {t['rows']} rows")
        return "\n".join(lines)


def _sniff(text):
    try:
        return csv.Sniffer().sniff(text[:5000], delimiters=",;\t|")
    except csv.Error:
        return csv.excel


def _read_bytes(path, packed):
    if packed:
        import gzip
        with gzip.open(path, "rb") as f:
            return f.read()
    return path.read_bytes()


def _read_json(path, suffix, packed):
    text = _read_bytes(path, packed).decode("utf-8-sig")
    if suffix == ".jsonl":
        records = [json.loads(line) for line in text.splitlines() if line.strip()]
    else:
        data = json.loads(text)
        if isinstance(data, dict):
            lists = [v for v in data.values() if isinstance(v, list)]
            data = lists[0] if len(lists) == 1 else [data]
        records = data
    if not isinstance(records, list) or not all(isinstance(r, dict) for r in records):
        raise WorkspaceError(f"{path.name}: expected a list of records (objects)")
    return records


def _flat(value):
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return "" if value is None else value


def _number_or_text(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        try:
            return float(value)
        except (TypeError, ValueError):
            return value
