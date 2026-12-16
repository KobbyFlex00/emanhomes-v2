"""Create the first admin account from environment variables, once.

Set DJANGO_SUPERUSER_USERNAME, DJANGO_SUPERUSER_EMAIL and DJANGO_SUPERUSER_PASSWORD
(e.g. as sensitive Vercel environment variables) and run:

    python manage.py ensure_superuser

The Vercel build runs it after migrating. It does nothing when the username is
not set, and never changes an account that already exists, so leaving the
variables in place cannot reset a password. Remove them once you have logged in.
"""
import os

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = 'Create a superuser from DJANGO_SUPERUSER_* environment variables if it does not exist.'

    def handle(self, *args, **options):
        username = os.environ.get('DJANGO_SUPERUSER_USERNAME', '').strip()
        email = os.environ.get('DJANGO_SUPERUSER_EMAIL', '').strip()
        password = os.environ.get('DJANGO_SUPERUSER_PASSWORD', '')

        if not username:
            self.stdout.write('DJANGO_SUPERUSER_USERNAME is not set; no admin account created.')
            return

        User = get_user_model()
        if User.objects.filter(username=username).exists():
            self.stdout.write(f'Admin account "{username}" already exists; left unchanged.')
            return

        if not password:
            raise CommandError('DJANGO_SUPERUSER_PASSWORD must be set to create the admin account.')
        candidate = User(username=username, email=email)
        try:
            validate_password(password, user=candidate)
        except ValidationError as exc:
            # Report the rules that failed, never the password itself.
            raise CommandError('DJANGO_SUPERUSER_PASSWORD is too weak: ' + ' '.join(exc.messages)) from exc

        User.objects.create_superuser(username=username, email=email, password=password)
        self.stdout.write(self.style.SUCCESS(f'Created admin account "{username}".'))
