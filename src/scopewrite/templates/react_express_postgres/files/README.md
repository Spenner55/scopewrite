# {{APP_TITLE}}

> {{APP_IDEA}}

**Stack:** {{STACK_NAME}}

---

## Local Setup

### Prerequisites
- Node.js 20+
- PostgreSQL (local or Docker)
- npm

### 1. Install dependencies

```bash
cd frontend && npm install
cd ../backend && npm install
```

### 2. Configure environment

```bash
cp .env.example backend/.env
# Edit backend/.env with your database credentials
```

### 3. Initialize the database

```bash
cd backend
npx prisma migrate dev --name init
```

### 4. Start the app

In one terminal:
```bash
cd backend && npm run dev
```

In another terminal:
```bash
cd frontend && npm run dev
```

The frontend runs on http://localhost:5173  
The backend API runs on http://localhost:3001

### 5. Health check

```bash
curl http://localhost:3001/health
# {"status":"ok","app":"{{APP_NAME}}"}
```

---

## Project Structure

```
{{APP_NAME}}/
  frontend/       # React + Vite + TypeScript
  backend/        # Express + TypeScript
  prisma/         # Prisma schema and migrations
  .env.example    # Environment variable template
  .scopewrite/    # ScopeWrite project state
```

---

## Development Commands

| Command | Description |
|---------|-------------|
| `cd frontend && npm run dev` | Start frontend dev server |
| `cd backend && npm run dev` | Start backend dev server |
| `cd frontend && npm run lint` | Lint frontend |
| `cd backend && npm run lint` | Lint backend |
| `cd frontend && npm run typecheck` | Type-check frontend |
| `cd backend && npm run typecheck` | Type-check backend |
| `cd backend && npx prisma migrate dev` | Run database migrations |
| `cd backend && npx prisma studio` | Open Prisma Studio |

---

*Scaffolded by [ScopeWrite](https://github.com/Spenner55/scopewrite)*
