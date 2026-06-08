"""Stack preset definitions for supported app templates."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel


class StackPreset(BaseModel):
    id: str
    name: str
    description: str
    frontend: dict[str, Any]
    backend: dict[str, Any]
    database: dict[str, Any]
    features: dict[str, Any]
    validation_commands: list[str]
    risk_rules: dict[str, str]


PRESETS: dict[str, StackPreset] = {
    "react-express-postgres": StackPreset(
        id="react-express-postgres",
        name="React + Vite + Express + PostgreSQL + Prisma",
        description="Full-stack SaaS demo preset. React/Vite frontend, Express/TypeScript backend, PostgreSQL + Prisma ORM.",
        frontend={
            "framework": "React",
            "build_tool": "Vite",
            "language": "TypeScript",
            "package_manager": "npm",
            "dev_command": "npm run dev",
            "lint_command": "npm run lint",
            "typecheck_command": "npm run typecheck",
        },
        backend={
            "framework": "Express",
            "language": "TypeScript",
            "package_manager": "npm",
            "dev_command": "npm run dev",
            "test_command": "npm test",
        },
        database={
            "engine": "PostgreSQL",
            "orm": "Prisma",
            "migration_command": "npx prisma migrate dev",
            "seed_command": "npx prisma db seed",
        },
        features={
            "auth": {"supported": True, "default": "mock"},
            "billing": {"supported": True, "default": "disabled"},
            "dashboard": {"supported": True, "default": True},
        },
        validation_commands=["npm run lint", "npm run typecheck", "npm test"],
        risk_rules={
            "dependency_installs": "ask_first",
            "migrations": "ask_first",
            "docker": "ask_first",
        },
    ),
    "django-postgres": StackPreset(
        id="django-postgres",
        name="Django + PostgreSQL",
        description="Python-first SaaS demo preset with Django, PostgreSQL, and optional React frontend.",
        frontend={
            "framework": "Django templates",
            "language": "HTML/Python",
            "package_manager": "pip",
        },
        backend={
            "framework": "Django",
            "language": "Python",
            "package_manager": "pip",
            "dev_command": "python manage.py runserver",
            "test_command": "python manage.py test",
        },
        database={
            "engine": "PostgreSQL",
            "orm": "Django ORM",
            "migration_command": "python manage.py migrate",
            "seed_command": "python manage.py loaddata seed.json",
        },
        features={
            "auth": {"supported": True, "default": "django_auth"},
            "billing": {"supported": True, "default": "disabled"},
            "dashboard": {"supported": True, "default": True},
        },
        validation_commands=["python manage.py check", "python manage.py test"],
        risk_rules={
            "dependency_installs": "ask_first",
            "migrations": "ask_first",
        },
    ),
}
