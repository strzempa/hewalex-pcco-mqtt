ARG BUILD_FROM=ghcr.io/home-assistant/amd64-base:3.21
FROM ${BUILD_FROM}

# pyserial: polaczenie socket:// z konwerterem DR164; paho: MQTT; tzdata: zegar lokalny
RUN apk add --no-cache python3 py3-pip tzdata \
    && pip3 install --no-cache-dir --break-system-packages "paho-mqtt>=1.6" "pyserial>=3.5"

WORKDIR /app
COPY hewalex2mqtt.py /app/
COPY hewalex_geco /app/hewalex_geco
COPY run.sh /run.sh
RUN chmod a+x /run.sh

CMD ["/run.sh"]
