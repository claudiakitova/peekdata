"""Run: python -m unittest discover -s tests"""
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tablescope import ask  # noqa: E402
from tablescope.workspace import Workspace, WorkspaceError  # noqa: E402


class Files(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        (self.dir / "sales.csv").write_text("city;month;amount\nLisbon;2024-01;120\nPorto;2024-01;80\nLisbon;2024-02;\n", encoding="utf-8")
        (self.dir / "people.json").write_text(json.dumps([{"name": "Ana", "age": 31, "tags": ["a"]}, {"name": "Leo"}]), encoding="utf-8")
        db = sqlite3.connect(self.dir / "shop.db")
        db.executescript("CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT);"
                         "CREATE TABLE orders (id INTEGER, customer INTEGER REFERENCES customers(id), total REAL);"
                         "INSERT INTO customers VALUES (1, 'Ana'), (2, 'Leo');"
                         "INSERT INTO orders VALUES (10, 1, 9.5), (11, 1, 20.0), (12, 2, 3.25);")
        db.commit(); db.close()
        self.ws = Workspace()
        self.ws.add(self.dir / "sales.csv")
        self.ws.add(self.dir / "people.json")
        self.ws.add(self.dir / "shop.db")

    def test_tables_and_types(self):
        names = {t["name"]: t for t in self.ws.tables()}
        self.assertEqual(set(names), {"sales", "people", "shop.customers", "shop.orders"})
        self.assertEqual(names["sales"]["rows"], 3)
        types = {c["name"]: c["type"] for c in self.ws.columns("sales")}
        self.assertEqual(types["amount"], "INTEGER")
        self.assertEqual(types["city"], "TEXT")

    def test_json_nested_values_are_kept_as_text(self):
        rows = self.ws.rows("people")["rows"]
        self.assertEqual(rows[0][2], '["a"]')

    def test_foreign_keys_become_links(self):
        link = {c["name"]: c["link"] for c in self.ws.columns("shop.orders")}["customer"]
        self.assertEqual(link, {"table": "shop.customers", "column": "id"})

    def test_filter_search_sort_page(self):
        r = self.ws.rows("sales", filters=[{"column": "city", "op": "equals", "value": "Lisbon"}])
        self.assertEqual(r["total"], 2)
        r = self.ws.rows("sales", filters=[{"column": "amount", "op": "above", "value": "100"}])
        self.assertEqual(r["rows"], [["Lisbon", "2024-01", 120]])
        r = self.ws.rows("sales", search="porto")
        self.assertEqual(r["total"], 1)
        r = self.ws.rows("sales", sort="amount", descending=True, size=1, page=2)
        self.assertEqual((r["rows"][0][2], r["pages"]), (80, 3))
        r = self.ws.rows("sales", filters=[{"column": "amount", "op": "empty", "value": ""}])
        self.assertEqual(r["total"], 1)

    def test_bad_filter_is_explained(self):
        with self.assertRaises(WorkspaceError):
            self.ws.rows("sales", filters=[{"column": "nope", "op": "equals", "value": 1}])

    def test_facet_and_profile(self):
        self.assertEqual(self.ws.facet("sales", "city")[0], {"value": "Lisbon", "count": 2})
        prof = {c["name"]: c for c in self.ws.profile("sales")["columns"]}
        self.assertAlmostEqual(prof["amount"]["empty"], 1 / 3)
        self.assertEqual((prof["amount"]["min"], prof["amount"]["max"]), (80, 120))
        self.assertTrue(prof["amount"]["histogram"])
        self.assertNotIn("histogram", prof["city"])

    def test_sql_joins_across_files(self):
        r = self.ws.query('SELECT c.name, SUM(o.total) AS spent FROM shop.orders o JOIN shop.customers c ON c.id = o.customer '
                          'GROUP BY c.name ORDER BY spent DESC')
        self.assertEqual(r["rows"], [["Ana", 29.5], ["Leo", 3.25]])

    def test_sql_is_read_only(self):
        for statement in ["DELETE FROM sales", "DROP TABLE sales", "UPDATE shop.orders SET total = 0",
                          "INSERT INTO sales VALUES ('x', 'y', 1)", "SELECT 1; DELETE FROM sales",
                          f"ATTACH DATABASE '{self.dir / 'x.db'}' AS x"]:
            with self.assertRaises(WorkspaceError, msg=statement):
                self.ws.query(statement)
        self.assertEqual(self.ws.count("sales"), 3)

    def test_attached_file_is_not_changed(self):
        before = (self.dir / "shop.db").read_bytes()
        self.ws.query("SELECT * FROM shop.orders")
        self.assertEqual((self.dir / "shop.db").read_bytes(), before)

    def test_unknown_file_type_is_explained(self):
        (self.dir / "notes.docx").write_bytes(b"x")
        with self.assertRaisesRegex(WorkspaceError, "can't open"):
            self.ws.add(self.dir / "notes.docx")


class Asking(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        (self.dir / "sales.csv").write_text("city,amount\nLisbon,120\nPorto,80\n", encoding="utf-8")
        self.ws = Workspace()
        self.ws.add(self.dir / "sales.csv")

    def reply(self, content):
        response = mock.MagicMock()
        response.__enter__.return_value = response
        response.read.return_value = json.dumps({"choices": [{"message": {"content": content}}]}).encode()
        return response

    def test_question_becomes_sql_and_only_schema_and_examples_are_sent(self):
        with mock.patch("urllib.request.urlopen", return_value=self.reply('```sql\nSELECT city FROM "sales" ORDER BY amount DESC LIMIT 1;\n```')) as call:
            sql = ask.to_sql(self.ws, "Which city sold most?", "Groq", "key")
        self.assertEqual(sql, 'SELECT city FROM "sales" ORDER BY amount DESC LIMIT 1')
        sent = json.loads(call.call_args.args[0].data)
        self.assertIn("city (TEXT)", sent["messages"][0]["content"])
        self.assertEqual(self.ws.query(sql)["rows"], [["Lisbon"]])

    def test_missing_key_is_explained(self):
        with self.assertRaisesRegex(ask.AskError, "API key"):
            ask.to_sql(self.ws, "anything", "Gemini", "")


if __name__ == "__main__":
    unittest.main()
