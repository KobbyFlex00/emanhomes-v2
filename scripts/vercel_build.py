"""Vercel build step: collect static files and, when enabled, migrate the database.

Vercel runs this after installing requirements.txt (see [tool.vercel.scripts] in
pyproject.toml). The project's environment variables are available here.

Migrations run on production builds by default. Preview builds skip them unless
MIGRATE_ON_BUILD=true, so a preview can never change the production database.
Only turn it on for previews whose DATABASE_URL points at their own Neon branch.
Set MIGRATE_ON_BUILD=false to skip migrations on production too.

Migrations use Neon's direct connection (DATABASE_URL_UNPOOLED) when it is set,
because the pooled endpoint does not support every statement migrations need.
"""
import os
import subprocess
import sys


def manage(*args, env=None):
    print(f'$ manage.py {" ".join(args)}', flush=True)
    subprocess.run([sys.executable, 'manage.py', *args], check=True, env=env)


def should_migrate():
    setting = os.environ.get('MIGRATE_ON_BUILD', '').strip().lower()
    if setting in ('1', 'true', 'yes', 'on'):
        return True
    if setting in ('0', 'false', 'no', 'off'):
        return False
    return os.environ.get('VERCEL_ENV') == 'production'


def main():
    manage('collectstatic', '--noinput')

    if not should_migrate():
        print('Skipping migrations (set MIGRATE_ON_BUILD=true to run them on this build).')
        return
    if not os.environ.get('DATABASE_URL'):
        sys.exit('DATABASE_URL is not set, so migrations cannot run.')

    env = dict(os.environ)
    direct_url = os.environ.get('DATABASE_URL_UNPOOLED')
    if direct_url:
        env['DATABASE_URL'] = direct_url
    manage('migrate', '--noinput', env=env)
    manage('createcachetable', env=env)
    # Creates the first admin account from DJANGO_SUPERUSER_* variables, if set.
    manage('ensure_superuser', env=env)


if __name__ == '__main__':
    main()
