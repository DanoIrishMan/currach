# Currach

A daily Irish trivia game. Each day has seven questions, one from each category. A correct answer scores by rarity, and the day's voyage resets at midnight Irish time.

## Run

```bash
cp .env.example .env
# set ADMIN_PASSWORD in .env
docker compose up -d
```

The game listens on port 8090. The admin page is at `/admin`.

## Files

- `server.py` — game server
- `questions.json` — question bank
- `static/` — website
- `compose.yml` — Docker setup
