FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends curl tar ca-certificates && rm -rf /var/lib/apt/lists/*
RUN TAG=$(curl -s https://api.github.com/repos/official-stockfish/Stockfish/releases/latest | grep '"tag_name"' | cut -d'"' -f4) \
 && echo "Stockfish $TAG" \
 && curl -L -o /tmp/sf.tar "https://github.com/official-stockfish/Stockfish/releases/download/$TAG/stockfish-linux-x86-64-universal.tar.gz" \
 && mkdir -p /tmp/sf && tar xzf /tmp/sf.tar -C /tmp/sf && find /tmp/sf -type f | sort \
 && BIN=$(find /tmp/sf -type f -name "stockfish*" -type f | head -1) \
 && echo "binary: $BIN" && cp "$BIN" /usr/local/bin/stockfish && chmod +x /usr/local/bin/stockfish \
 && echo quit | /usr/local/bin/stockfish | head -2
WORKDIR /app
COPY server.py .
CMD ["python", "server.py"]
