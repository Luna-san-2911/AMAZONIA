FROM python:3.11-slim
RUN apt-get update && apt-get install -y --no-install-recommends git openssh-client && rm -rf /var/lib/apt/lists/*
WORKDIR /opt/amazonia
COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-cache-dir '.[agents]'
RUN useradd --create-home --uid 10001 researcher
USER researcher
WORKDIR /home/researcher
ENTRYPOINT ["amazonia"]
CMD ["--help"]
