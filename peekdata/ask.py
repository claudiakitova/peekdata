"""Turns a question in plain language into a SQL query, using an AI service.

Only the tables' names, their columns, and three example rows per table are sent, never the whole
data. The query comes back to the page, where it runs read-only and can be edited.
"""
import json
import re
import urllib.error
import urllib.request

SERVICES = {
    "Gemini": {"url": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
               "model": "gemini-3.5-flash-lite", "key_url": "https://aistudio.google.com/apikey"},
    "Mistral": {"url": "https://api.mistral.ai/v1/chat/completions",
                "model": "mistral-medium-latest", "key_url": "https://console.mistral.ai/api-keys"},
    "Groq": {"url": "https://api.groq.com/openai/v1/chat/completions",
             "model": "openai/gpt-oss-120b", "key_url": "https://console.groq.com/keys"},
    # Amazon's Ergo, an open-weights model, through the Hugging Face router; paid from the account's credits
    "Hugging Face": {"url": "https://router.huggingface.co/v1/chat/completions",
                     "model": "Amazon-FMR/Ergo", "key_url": "https://huggingface.co/settings/tokens"},
}

INSTRUCTIONS = (
    "You write one SQLite SELECT query that answers the user's question about the tables below. "
    "Use only these tables and columns, quoting names with double quotes. "
    "Include the values the answer rests on (the counts, sums or averages used to rank or compare), "
    "with short readable column aliases. "
    "Reply with the query only, no explanation and no code fences."
)


class AskError(Exception):
    """The message is ready to show to the user."""


def examples(workspace, table, n=3):
    rows = workspace.rows(table, size=n)["rows"]
    return "\n".join("  " + json.dumps(r, ensure_ascii=False, default=str)[:300] for r in rows)


def to_sql(workspace, question, service, key, model=None):
    if service not in SERVICES:
        raise AskError(f"unknown AI service {service}")
    if not key:
        raise AskError(f"enter a {service} API key (get one at {SERVICES[service]['key_url']})")
    context = []
    for t in workspace.tables():
        context.append(f"Table {workspace._ref(t['name'])}, {t['rows']} rows:\n  columns: "
                       + ", ".join(f"{c['name']} ({c['type'] or 'any'})" for c in workspace.columns(t["name"]))
                       + "\n  example rows:\n" + examples(workspace, t["name"]))
    body = {"model": model or SERVICES[service]["model"], "temperature": 0,
            "messages": [{"role": "system", "content": INSTRUCTIONS + "\n\n" + "\n\n".join(context)},
                         {"role": "user", "content": question}]}
    request = urllib.request.Request(SERVICES[service]["url"], data=json.dumps(body).encode(),
                                     headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=90) as response:
            reply = json.load(response)
    except urllib.error.HTTPError as error:
        text = error.read().decode(errors="replace")
        if error.code in (401, 403) or "api key" in text.lower():
            raise AskError(f"that {service} API key didn't work")
        if error.code == 402:
            raise AskError(f"your {service} account is out of credits")
        if error.code == 429:
            raise AskError(f"{service}'s free limit was reached; wait a minute and try again")
        if error.code >= 500:
            raise AskError(f"{service} is busy right now; try again in a minute")
        raise AskError(f"{service} returned an error ({error.code}): {text[:200]}")
    except urllib.error.URLError:
        raise AskError(f"couldn't reach {service}; check the connection")
    content = reply["choices"][0]["message"].get("content") or ""
    if isinstance(content, list):   # some models also send their reasoning
        content = "".join(p.get("text", "") for p in content if p.get("type") == "text")
    return clean_sql(content)


def clean_sql(text):
    text = re.sub(r"^```(?:sql)?\s*|\s*```$", "", text.strip(), flags=re.I)
    match = re.search(r"\b(WITH|SELECT)\b.*", text, flags=re.I | re.S)
    if not match:
        raise AskError("the answer wasn't a query; try rephrasing the question")
    return match.group(0).strip().rstrip(";")
