ARG PYTHON_BASE_IMAGE=python:3.9-slim
FROM ${PYTHON_BASE_IMAGE}

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

RUN addgroup --system soundstep \
    && adduser --system --ingroup soundstep soundstep

COPY requirements.lock /app/requirements.lock
RUN python -m pip install --no-cache-dir --requirement /app/requirements.lock

COPY app.py /app/app.py
COPY templates /app/templates
COPY static /app/static
COPY data/*.json /app/data/
COPY scripts /app/scripts

RUN mkdir -p /var/lib/sound-step \
    && chown -R soundstep:soundstep /app /var/lib/sound-step \
    && chmod 1777 /var/lib/sound-step

USER soundstep

CMD ["gunicorn", "--workers", "1", "--threads", "4", "--timeout", "60", "--bind", "0.0.0.0:8501", "app:app"]
