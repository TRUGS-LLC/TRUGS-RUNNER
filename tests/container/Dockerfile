ARG BASE_IMAGE
FROM ${BASE_IMAGE}
ENV PIP_NO_INDEX=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONDONTWRITEBYTECODE=1
COPY prerequisites /prerequisites
# Only previously hash-verified Debian packages, never apt resolution.
RUN dpkg -i /prerequisites/os/*.deb
RUN python -m venv /opt/test-env
ENV PATH=/opt/test-env/bin:$PATH
RUN python -m pip install --no-index --find-links=/prerequisites/wheels --require-hashes -r /prerequisites/requirements.lock
COPY checkout /opt/checkout
WORKDIR /opt/checkout
RUN python -m pip install --no-index --no-build-isolation --no-deps . \
    && python -m pip check \
    && make --version \
    && mkdir /work && chown 65532:65532 /work
USER 65532:65532
WORKDIR /work
# Writable disposable checkout uses image-copied inputs, never a host package mount.
ENTRYPOINT ["python", "/opt/checkout/tests/container/entrypoint.py"]
CMD ["make", "check"]
