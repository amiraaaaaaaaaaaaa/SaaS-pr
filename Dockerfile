ARG PYTHON_VERSION=3.12-slim-bookworm
FROM python:${PYTHON_VERSION}

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

WORKDIR /code

# Requirements first, so Docker can reuse this step when only the code changes.
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt

COPY ./src /code

# These steps need no database and no real secrets. Django only wants the key to
# exist, so the real one is never stored in the image. It is set at runtime.
RUN DJANGO_SECRET_KEY=build-only python manage.py vendor_pull
# allauth_ui ships input.css, a Tailwind *source* file whose `@import "tailwindcss"`
# the manifest storage cannot resolve. Only output.css is actually referenced.
RUN DJANGO_SECRET_KEY=build-only python manage.py collectstatic --noinput --ignore=input.css

# Threads, not more processes: while one request waits for Stripe or the
# database, the others go on. The sign-in limits are kept in this process's
# memory, so a second process would count separately.
# Runs when the container starts and the database is available. If a migration
# fails, stop here instead of serving the site with a wrong database.
CMD python manage.py migrate --no-input && \
    exec gunicorn amircfe.wsgi:application --threads 4 --bind "[::]:${PORT:-8000}"
