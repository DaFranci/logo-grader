# Grader image: FMSLogo 8.5.0 under Wine (32-bit) on a virtual display + the grader.
# Build from the repository root:  docker build -f deploy/Dockerfile -t logo-grader .
# Needs third_party/fmslogo-8.5.0/ (only fmslogo.exe, its library and startup file are used).
FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive
RUN dpkg --add-architecture i386 \
 && apt-get update \
 && apt-get install -y --no-install-recommends \
      wine wine32:i386 xvfb xauth python3 python3-venv ca-certificates fonts-dejavu-core procps util-linux \
 && rm -rf /var/lib/apt/lists/*

# FMSLogo (English build only)
COPY third_party/fmslogo-8.5.0/fmslogo.exe third_party/fmslogo-8.5.0/fmslogo.scr \
     third_party/fmslogo-8.5.0/startup.logoscript third_party/fmslogo-8.5.0/turtle.bmp \
     third_party/fmslogo-8.5.0/LICENSE.TXT /opt/fmslogo/
COPY third_party/fmslogo-8.5.0/Logolib /opt/fmslogo/Logolib

# the grader
COPY pyproject.toml README.md /src/
COPY logo_grader /src/logo_grader
RUN python3 -m venv /opt/venv && /opt/venv/bin/pip install --no-cache-dir "/src[test]"
COPY tests /src/tests

# users: "grader" runs the API, "sandbox" runs FMSLogo (and nothing else)
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin grader \
 && useradd --uid 10002 --no-create-home --shell /usr/sbin/nologin sandbox

# Wine setup template, made by the sandbox user. Windows' system files and
# "Program Files" become root-owned and read-only: shared by every run, and a
# submission can't change them. The runner copies the small rest (registry,
# user folders) fresh for every job.
ENV WINEARCH=win32 WINEDEBUG=-all WINEDLLOVERRIDES="mscoree,mshtml="
RUN install -d -o sandbox -g sandbox /opt/wine-template /tmp/sandbox-home \
 && su -s /bin/sh sandbox -c "HOME=/tmp/sandbox-home WINEPREFIX=/opt/wine-template xvfb-run -a wineboot --init && WINEPREFIX=/opt/wine-template wineserver -w" \
 && chown -R root:root "/opt/wine-template/drive_c/windows" "/opt/wine-template/drive_c/Program Files" \
 && chmod -R go-w "/opt/wine-template/drive_c/windows" "/opt/wine-template/drive_c/Program Files" \
 && rm -rf /tmp/sandbox-home /tmp/.X* /tmp/.wine-*

# queue (API user) and task cache (runner only): closed to the sandbox user
RUN install -d -o 10001 -g 10001 -m 700 /spool && install -d -m 700 /cache

ENV PATH=/opt/venv/bin:$PATH \
    SANDBOX_UID=10002 SANDBOX_HOME=/run/sandbox WINE_TEMPLATE=/opt/wine-template \
    FMSLOGO_SHARED_WORKDIR=1 \
    FMSLOGO_CMD="setpriv --reuid=10002 --regid=10002 --clear-groups --inh-caps=-all env -i HOME=/run/sandbox USER=sandbox WINEPREFIX=/run/sandbox/.wine WINEARCH=win32 WINEDEBUG=-all WINEDLLOVERRIDES=mscoree,mshtml= DISPLAY=:99 PATH=/usr/bin:/bin wine /opt/fmslogo/fmslogo.exe"

COPY deploy/entrypoint.sh /usr/local/bin/entrypoint.sh
RUN chmod 755 /usr/local/bin/entrypoint.sh
WORKDIR /src
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
CMD ["test"]
