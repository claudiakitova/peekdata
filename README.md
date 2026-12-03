# peekdata

Open data files in your browser to browse, filter, profile, query, and chart them, or ask questions about them in plain language.

```
pip install .
peekdata sales.csv customers.xlsx shop.db
```

The page opens at http://127.0.0.1:8765. Everything runs on your computer, and your files are only read, never changed.

## What it opens

- SQLite databases (`.db`, `.sqlite`, `.sqlite3`), opened read-only, with their tables and foreign keys
- CSV and TSV files, with the separator detected
- JSON (a list of records) and JSON Lines
- Excel (`.xlsx`), one table per sheet (needs `pip install .[excel]`)
- Any of these compressed with gzip (`.csv.gz`, `.json.gz`)

Each file becomes one or more tables in the same workspace, so a query can join a CSV with a table from a database.

## What you can do

- Browse: page through any table, sort by a column, search all its text, and add filters (contains, equals, above, below, empty).
- Count by a column: see the most common values of any column, and click one to filter by it.
- Profile: for every column, its type, how much of it is empty, how many distinct values it has, and either a histogram of its numbers or its most common values.
- SQL: run any read-only query across all the files. Changes to the data are refused.
- Ask: type a question, and an AI service turns it into a SQL query that runs here. The query is shown so you can check and edit it.
- Charts: any result with a number column can be drawn as bars or a line.
- Export: the current table, filters included, or any query result, as CSV or JSON.

## Asking questions

Asking needs an API key from [Gemini](https://aistudio.google.com/apikey), [Mistral](https://console.mistral.ai/api-keys), [Groq](https://console.groq.com/keys), or [Hugging Face](https://huggingface.co/settings/tokens) (for Amazon's Ergo model), entered on the page. Gemini and Groq give free keys. Mistral's API needs prepaid credits from January 1, 2027. Hugging Face runs Amazon's Ergo model and charges a fraction of a cent per question to your Hugging Face credits. To write the query, the service gets the tables' names, their columns, and three example rows from each table. It never gets the rest of the data, and the query itself runs on your computer.

## For other programs

The page uses a JSON API that scripts can call too:

| Address | Returns |
|---|---|
| `/api/tables` | the tables, their row counts and columns |
| `/api/rows?table=&filters=&search=&sort=&desc=&page=` | one page of rows |
| `/api/facet?table=&column=` | the most common values of a column |
| `/api/profile?table=` | a profile of every column |
| `/api/query?sql=` | the result of a read-only query |
| `/api/export?table=` or `?sql=`, `&format=csv` or `json` | the same as a file |

## Options

```
peekdata FILE [FILE ...] [--port 8765] [--no-browser]
```

`--port 0` picks a free port.

## Tests

```
python -m unittest discover -s tests
```

## License

MIT. See [LICENSE](LICENSE).
