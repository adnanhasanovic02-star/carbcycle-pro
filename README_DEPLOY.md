# CarbCycle Pro - Deployment

## Local Run

```bash
pip install -r requirements.txt
python api_server.py
```

Open `http://localhost:8000`.

## Render Deployment

1. Push this project to GitHub.
2. Create a new Render Web Service from the repo.
3. Render picks up `render.yaml` automatically.
4. Set secret env vars in Render dashboard:
   - `ADMIN_EMAIL` (your admin email)
   - `ANTHROPIC_API_KEY` (optional for real AI meals)
5. Deploy.

## Production Notes

- Healthcheck endpoint: `/healthz`
- CORS is controlled by `CORS_ORIGINS`.
- Admin APIs:
  - `GET /api/admin/users`
  - `POST /api/admin/set-role`
- Use HTTPS domain from Render for global access.
