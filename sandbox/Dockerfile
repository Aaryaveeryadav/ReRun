# ReRun Sandbox Image
#
# Disposable execution image for agent-generated Python. The host engine runs it
# with:
#   --network none            (unless the task's NetworkPolicy allows egress)
#   --memory/--cpus/--pids-limit
#   --cap-drop ALL --security-opt no-new-privileges --read-only --tmpfs /tmp
#   --user <host uid>:<host gid>
#   -v <workspace>:/workspace -w /workspace
#
# The image only needs to run `runner.py <entrypoint>`; policy comes from the
# host via environment variables (see sandbox/runner.py).

FROM python:3.11-slim

LABEL org.opencontainers.image.title="rerun-sandbox" \
      org.opencontainers.image.description="Isolated execution image for ReRun agent-generated Python" \
      org.opencontainers.image.source="https://github.com/Aaryaveeryadav/ReRun"

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    MPLBACKEND=Agg \
    MPLCONFIGDIR=/tmp/mpl \
    HOME=/tmp

# libgomp1 is required by numpy/matplotlib wheels on slim images.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/*

# Scientific stack used by generated analysis code. Pinned to major lines so the
# image is reproducible without freezing every transitive dependency.
RUN pip install --no-cache-dir \
        "pandas>=2.2,<3" \
        "numpy>=2.0,<3" \
        "matplotlib>=3.9,<4" \
        "openpyxl>=3.1,<4"

# The runner must be readable/executable by the arbitrary UID the host engine
# maps in (never assume the image's own user).
COPY runner.py /opt/rerun/runner.py
RUN chmod 0755 /opt/rerun/runner.py \
    && mkdir -p /workspace \
    && chmod 0777 /workspace

WORKDIR /workspace

ENTRYPOINT ["python", "/opt/rerun/runner.py"]
CMD ["main.py"]
