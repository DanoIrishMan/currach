# Currach

A daily Irish trivia game. Each day has seven questions, one from each category. A correct answer scores by rarity, and the day's voyage resets at midnight Irish time. Players can stay on one device, or create an account with an email and password to keep the same name, leagues and history after switching devices.

## Updates

- Players can create an account with an email and password, then sign in on another device to keep the same name, leagues and voyage history.
- After each question the game pauses on the answer, rarity and distance, and waits for Next question.
- The end of a voyage shows a score curve, a voyage log and the creature list.
- After finishing, a player can suggest a question. Suggestions appear on the admin Suggestions tab.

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
