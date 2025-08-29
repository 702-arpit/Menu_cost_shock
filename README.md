# Menu Cost Shock & Substitution Chatbot (Ollama `llama3.2`)

Parses free‑text ops scenarios into structured shocks/delays, computes pre/post dish costs, simulates supply delays with one‑to‑one substitutions, and returns an explainable trace.  
LLM is used **only** for NL parsing + optional narrative; all math is deterministic.

Includes:
- **CLI** tool
- **FastAPI** endpoint
- **n8n** workflow (webhook + daily cron)
- Optional **USDA AMS** market‑news context

---

## 0) Requirements

- Python **3.10+**
- [Ollama](https://ollama.com/) running locally
- Pull exact model (no fallback):
  ```bash
  ollama pull llama3.2
  export OLLAMA_MODEL=llama3.2
  export OLLAMA_HOST=http://localhost:11434
  ```

---

## 1) Install

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```


---

## 2) CLI – quick demo

**Free‑text:**
```bash
python -m src.cli --scenario "The price of tomatoes has increased by 22% and flour shipments are delayed by 6 days. Lead time threshold is 5."
```

**Structured JSON:**
```bash
python -m src.cli --json '{"price_shocks":[{"ingredient":"tomato_sauce","pct":22}],"delays":[{"ingredient":"00_flour","extra_days":6}],"assumptions":{"lead_time_threshold_days":5}}'
```

**Disable narrative (optional):**
```bash
python -m src.cli --scenario "Olive oil down 8%." --no-narrative
```

**Optional market context (USDA AMS); see §5 to enable:**
```bash
python -m src.cli --scenario "Tomatoes up 15% and flour delayed 6 days" --usda
```

**What you’ll see:**
- Parsed Scenario JSON
- Dish costs pre vs post
- Monthly COGS delta
- Top exposure (by Δ USD)
- Substitution trace
- Optional: USDA AMS Context and Narrative

---

## 3) API server

**Start:**
```bash
uvicorn src.app:app --reload --port 8000
```

**Test:**
```bash
curl -s http://localhost:8000/api/analyze \
  -H "Content-Type: application/json" \
  -d '{"scenario":"The price of tomatoes has increased by 22% and flour shipments are delayed by 6 days. Lead time threshold is 5."}' | jq
```

**Response shape:**
```json
{
  "scenario_json": {...},
  "tables": {
    "pre_dish": [...],
    "post_dish": [...],
    "monthly_pre": [...],
    "monthly_post": [...],
    "exposures": [...]
  },
  "trace": ["... substitution notes ..."],
  "notes": ["... LLM/model notes + (optional) narrative bullets ..."]
}
```

---

## 4) n8n workflow (webhook + cron)

### A) Run n8n in Docker
```bash
docker run -it --rm \
  -p 5678:5678 \
  -v ~/.n8n:/home/node/.n8n \
  --add-host=host.docker.internal:host-gateway \
  -e N8N_HOST=localhost \
  -e N8N_PORT=5678 \
  -e N8N_PROTOCOL=http \
  -e WEBHOOK_URL=http://localhost:5678/ \
  --name n8n \
  n8nio/n8n
```
Open the editor at **http://localhost:5678**

### B) Import workflow
- In n8n: **Import from File** → select `n8n/workflow_menu_cost.json`.
- The **HTTP Request** node URL:
  - If n8n in Docker and API on your host: `http://host.docker.internal:8000/api/analyze`
  - If n8n local desktop: `http://localhost:8000/api/analyze`
- The **Webhook** node path is `/scenario` and expects body:
  ```json
  {"scenario":"<free text here>"}
  ```

### C) Test (development `/webhook-test`)
- Click **Execute Workflow** (top right) in n8n.
- From a terminal:
  ```bash
  curl -sS -X POST 'http://localhost:5678/webhook-test/scenario' \
    -H 'Content-Type: application/json' \
    -d '{"scenario":"The price of tomatoes has increased by 22% — how will this impact our monthly costs?"}' | jq
  ```
If you see “webhook not registered”, click **Execute Workflow** again and retry.

### D) Production URL (activate)
- Toggle **Active** in n8n (top right).
- Then call:
  ```bash
  curl -sS -X POST 'http://localhost:5678/webhook/scenario' \
    -H 'Content-Type: application/json' \
    -d '{"scenario":"Shipments of flour are delayed by 6 days. Lead time threshold is 5."}' | jq
  ```
- Check **Executions** in n8n for history.

### E) Daily Cron
The imported workflow includes a **Cron (8am)** → **Function (sample scenarios)** → **HTTP Request** to your API.  
Change time or samples inside the Cron/Function nodes as you wish.

---

## 5) Optional: USDA AMS market‑news context

We ship a helper that can enrich outputs with recent report titles/dates.

**Enable (file‑first, zero code changes):**
```bash
mkdir -p config
printf '1\n' > config/enable_usda_context.txt
printf 'YOUR_API_KEY_HERE\n' > config/usda_api_key.txt   # or use your existing key
```

**Run CLI with context on:**
```bash
python -m src.cli --scenario "Tomatoes up 15% and flour delayed 6 days" --usda
```



Happy shipping!
