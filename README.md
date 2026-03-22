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
