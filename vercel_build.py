"""Build step on Vercel (vercel.json "buildCommand").

Applies database migrations, and only for a production deployment: preview deployments
must never change the production database. Vercel collects static files by itself.
"""
import os
import subprocess
import sys


def main() -> int:
    env = os.environ.get("VERCEL_ENV", "")
    if env != "production":
        print(f"vercel_build: VERCEL_ENV={env or 'unset'}, skipping migrate")
        return 0
    if not os.environ.get("DATABASE_URL"):
        print("vercel_build: DATABASE_URL is not set, cannot migrate", file=sys.stderr)
        return 1
    print("vercel_build: applying migrations")
    return subprocess.call([sys.executable, "manage.py", "migrate", "--noinput"])


if __name__ == "__main__":
    sys.exit(main())
