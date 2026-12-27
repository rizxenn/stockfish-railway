# Stockfish Server (Railway) v2

Endpoint:
- `POST /analyse` `{"fen": "...", "movetime": 1500, "multipv": 3, "stream": true}`
  - `stream: true` -> NDJSON, satu baris per pembaruan `{"depth","final","bestmove","lines":[{"rank","move","cp"|"mate","wdl":[w,d,l],"pv"}]}` (panah muncul bertahap, tidak menunggu selesai)
  - `stream: false` -> satu JSON
- `POST /` format lama `{"bestmove","depth","cp","wdl","pv"}` tetap jalan.
- `GET /health`

Fitur: permintaan baru langsung menggantikan pencarian lama (tanpa antre), cache posisi, validasi FEN.

Variabel Railway (opsional): `API_KEY` (header `X-API-Key`; isi juga di Pengaturan aplikasi), `THREADS`, `HASH_MB` (default 256).
Disarankan mengisi `API_KEY` karena alamat server ada di repo publik.
