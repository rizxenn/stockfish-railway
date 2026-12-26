FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends curl tar ca-certificates && rm -rf /var/lib/apt/lists/*
RUN TAG=$(curl -s https://api.github.com/repos/official-stockfish/Stockfish/releases/latest | grep '"tag_name"' | cut -d'"' -f4) \
 && echo "Stockfish $TAG" \
 && curl -L -o /tmp/sf.tar "https://github.com/official-stockfish/Stockfish/releases/download/$TAG/stockfish-ubuntu-x86-64.tar" \
 && tar xf /tmp/sf.tar -C /tmp \
 && find /tmp -type f -name "stockfish*" -exec cp {} /usr/local/bin/stockfish \; \
 && chmod +x /usr/local/bin/stockfish && /usr/local/bin/stockfish --help | head -1 || true
WORKDIR /app
COPY server.py .
CMD ["python", "server.py"]
