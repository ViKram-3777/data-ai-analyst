# Spill the Tea: an AI data analyst agent

Add a data file, ask a question in plain English, and get the SQL, the charts and a report you can share. It runs on your own computer.

- **Generates SQL** for your question, and shows every query it ran.
- **Analyses datasets**: missing values, duplicates, outliers, trends and what explains a number.
- **Creates visual reports** as one HTML file that opens in any browser, even offline.

## Start it

You need Python 3.11 or newer. Run these in the project folder, in PowerShell:

```powershell
python -m venv .venv
```
```powershell
.venv\Scripts\python -m pip install -r requirements.txt
```
```powershell
.venv\Scripts\python -m app
```

Then open http://127.0.0.1:8321. On macOS or Linux, use `.venv/bin/python` instead. To use another port, add `--port 9000`.

If the first command fails on Windows, the folder path is probably too long. Move the project somewhere shorter, such as `C:\projects\spill-the-tea`.

## Connect an AI model

Without one, you can still use the starter questions (saved queries, no AI), SQL mode, data checks, charts and reports. To ask questions in your own words, connect a model. Gemini has a free plan, so the steps use that:

1. Create a free key at [aistudio.google.com/apikey](https://aistudio.google.com/apikey).
2. Copy `.env.example` to `.env`:
   ```powershell
   Copy-Item .env.example .env
   ```
3. Open `.env` and put your key after `GEMINI_API_KEY=`.
4. In the app, choose **Check again**. The line under the question box shows which model is answering.

To use another AI, change `ANALYST_PROVIDER` in `.env` and fill in its key:

| `ANALYST_PROVIDER` | Key | Default model | Good to know |
|---|---|---|---|
| `gemini` | `GEMINI_API_KEY` | `gemini-3.8-flash` | Free plan with limits, which [AI Studio](https://aistudio.google.com/rate-limit) shows for your account |
| `claude` | `ANTHROPIC_API_KEY`, from [platform.claude.com](https://platform.claude.com) | `claude-opus-5-5` | Paid per use, separate from a claude.ai plan. Also picks up an `ant auth login` sign-in |
| `groq` | `GROQ_API_KEY`, from [console.groq.com](https://console.groq.com) | `openai/gpt-oss-120b` | Free plan with a low limit per minute, so long questions may hit it |
| `openrouter` | `OPENROUTER_API_KEY`, from [openrouter.ai](https://openrouter.ai) | `openrouter/free` | Free models with a low daily limit. The model can differ between requests |
| `ollama` | None | `qwen3:4b` | Runs on your computer. Small models make more mistakes, so check the SQL |

One question uses several requests, because the model runs a query, reads the result and carries on. If `ANALYST_PROVIDER` is not set, the app uses Claude.

`ANALYST_MODEL` picks another model from the same provider, and `ANALYST_EFFORT` sets how hard it thinks. Changing the provider or model starts a new conversation for the model, so it will not remember earlier questions.

**For Ollama:** download the model first with `ollama pull qwen3:4b`. Ollama's default memory for a conversation is short on small graphics cards. Set the Windows environment variable `OLLAMA_CONTEXT_LENGTH` to `8192`, then restart Ollama.

## What leaves your computer

When you ask a question, the AI provider you chose receives your question, the table and column names, and the results of the queries and checks the model runs. A query returns at most 200 rows to it, and a check includes common values from each column. The whole file is never sent. With a model that Ollama runs on your computer, nothing leaves it.

On Gemini's free plan, Google uses what you send to improve its products. Do not use it for customer, company or personal data.

Everything else stays in the app's memory and is gone when you stop it, so download the reports you want to keep.

## What keeps it safe

The database enforces the limits, not the prompt:

- Only a single `SELECT` can run. Nothing can change your data.
- Queries cannot read other files on your computer or reach the internet.
- A query is stopped after 20 seconds.
- The server accepts requests only from its own page on this computer.

## How it is organised

| File | What it does |
|---|---|
| `app/engine.py` | Loads files, runs read-only SQL, checks tables |
| `app/agent.py` | The instructions, the four tools and the loop that runs them |
| `app/providers.py` | Talks to Claude, Gemini, Groq, OpenRouter or Ollama |
| `app/charts.py` | Checks that a query result suits the chart |
| `app/reports.py` | Writes the report file |
| `app/main.py` | The web server |
| `app/sample.py`, `app/saved.py` | The invented tea-shop data and starter questions |
| `static/` | The page. `viz.js` draws the charts in the app and in reports |

## Run the tests

The tests need no key and cost nothing: small local servers play the parts of Claude and Gemini.

```powershell
.venv\Scripts\python -m pip install -r requirements-dev.txt
```
```powershell
.venv\Scripts\python -m pytest
```
