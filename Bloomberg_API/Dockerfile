FROM debian:11-slim AS build
RUN apt-get update && \
    apt-get install --no-install-suggests --no-install-recommends --yes python3-venv gcc libpython3-dev && \
    python3 -m venv /venv && \
    /venv/bin/pip install --upgrade pip setuptools wheel
WORKDIR /app
COPY . .
RUN /venv/bin/pip install -r requirements.txt
RUN /venv/bin/pip install numpy
RUN /venv/bin/pip install --index-url=https://blpapi.bloomberg.com/repository/releases/python/simple blpapi
CMD ["/venv/bin/python3", "app.py"]