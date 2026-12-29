# fx_trade_bot.Dockerfile
FROM python:3.12-slim

# Set workdir
WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    git \
    && rm -rf /var/lib/apt/lists/*

# Copy requirements first (cache optimization)
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy all project files
COPY . .

# ⚠️ Do NOT use this image to trade.
# The historical entry point `fx_trade_bot.py` is deprecated (not on the live path and
# reads LIVE_LOT_SIZE/DEMO_LOT_SIZE which were removed from run.env). The sanctioned entry
# point is fx_trade_bot_v685.py, launched through the shell wrappers
# (clear_cd_and_run.sh / launch_dual_bot.sh / launch_fcv2_demo.sh), not this CMD.
# Default command — override with cron or direct run
CMD ["python", "fx_trade_bot_v685.py"]