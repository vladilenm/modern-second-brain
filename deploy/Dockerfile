FROM python:3.12-slim
COPY brain/ /app/brain/
RUN useradd -u 10001 -M brain && mkdir /data && chown brain /data && rm -rf /app/brain/app
USER brain
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
VOLUME /data
CMD ["python", "-m", "brain.remote_server"]
