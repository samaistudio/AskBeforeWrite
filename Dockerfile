FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_ROOT_USER_ACTION=ignore
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY askbeforewrite ./askbeforewrite
RUN pip install --no-cache-dir .
COPY demo/policy.yaml /rules/policy.yaml
RUN useradd --uid 10001 desk && mkdir /data && chown desk /data
USER desk
ENV ABW_DATA=/data ABW_POLICY=/rules/policy.yaml
VOLUME /data
ENTRYPOINT ["askbeforewrite"]
CMD ["desk"]
