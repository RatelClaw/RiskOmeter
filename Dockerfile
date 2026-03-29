# Use a slim Python image
FROM python:3.11-slim

# Install uv
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

# Set working directory
WORKDIR /app

# Copy dependency files
COPY pyproject.toml README.md .

# Install dependencies using uv
# --system tells uv to install into the system site-packages
RUN uv pip install --system . 

# Copy the rest of the application
COPY . .

# Expose the API port
EXPOSE 8080

# Run the application
# We use the module execution to ensure paths are correct
CMD ["python", "-m", "riskometer.main"]
