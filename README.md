# RiskOmeter — Global Geopolitical Risk Engine

Real-time geopolitical risk monitor focused on Middle East conflict scenarios.

## Setup

```bash
uv venv .venv
uv pip install -e . --python .venv/bin/python
cp .env.example .env
source .venv/bin/activate
python -m riskometer.main
```

Dashboard: http://localhost:8080 | API Docs: http://localhost:8080/docs



🧪 How to Test Locally
1. Open the Dashboard
Go to http://localhost:8080 — you'll see the map with R5 in dark red and R4 in light red (not purple anymore).

Click "Refresh Now" to trigger a live ingest from all feeds including the 4 new ones (BBC Middle East, Yahoo Finance, Google News war/MEA/Iran).

2. Test the RSS Feeds (in terminal)
Trigger an ingest and check how many events came in:

bash
curl -X POST http://localhost:8080/api/ingest/now
sleep 15
curl http://localhost:8080/api/health
Check the feed source breakdown:

bash
curl "http://localhost:8080/api/events?limit=50&hours=24" | python3 -c "
import sys, json, collections
d = json.load(sys.stdin)
sources = collections.Counter(e['source'] for e in d['events'])
for src, cnt in sources.most_common(): print(f'{src}: {cnt}')
"
You'll see entries like rss_google_mea: 8, rss_bbc_middle_east: 5, rss_yahoo_finance: 3 etc.

3. Test the Risk Override API
Get all available region IDs first:

bash
curl -s http://localhost:8080/api/regions | python3 -c "
import sys, json
d = json.load(sys.stdin)
for f in d['features']:
  p = f['properties']
  print(p['region_id'], f\"→ {p['name']} [{p['risk_level']}]\")
"
Override a region UP (e.g. set Iran to R5):

bash
curl -X POST http://localhost:8080/api/override/risk \
  -H "Content-Type: application/json" \
  -d '{"region_id":"MEA-IRN","risk_level":"R5","note":"simulating escalation"}'
Override a region DOWN (e.g. set Korean Peninsula to R1):

bash
curl -X POST http://localhost:8080/api/override/risk \
  -H "Content-Type: application/json" \
  -d '{"region_id":"ASIA-KOR","risk_level":"R1","note":"simulating de-escalation"}'
See all active overrides:

bash
curl http://localhost:8080/api/override/risk
Clear an override (reverts on next auto-recalc):

bash
curl -X DELETE http://localhost:8080/api/override/risk/MEA-IRN
API docs (full Swagger UI): http://localhost:8080/docs

The override changes are immediately visible on the map and table at http://localhost:8080 — refresh the page after each override to see the color change. Let me know when you're happy and I'll deploy!