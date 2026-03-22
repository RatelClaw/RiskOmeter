#!/usr/bin/env bash
# RiskOmeter — Bootstrap Script
set -e

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

echo "🚀 Setting up RiskOmeter..."

# Check for uv
if ! command -v uv &> /dev/null; then
  echo "Installing uv..."
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.cargo/bin:$PATH"
fi

# Create virtual environment
echo "📦 Creating virtual environment with uv..."
uv venv .venv

# Install dependencies
echo "📥 Installing dependencies..."
uv pip install -e . --python .venv/bin/python

# Copy env file if not exists
if [ ! -f .env ]; then
  cp .env.example .env
  echo "📝 Created .env from .env.example (edit to add API keys)"
fi

echo ""
echo "✅ Setup complete!"
echo ""
echo "To start RiskOmeter:"
echo "  source .venv/bin/activate"
echo "  python -m riskometer.main"
echo ""
echo "Dashboard: http://localhost:8080"
echo "API Docs:  http://localhost:8080/docs"
