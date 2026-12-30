#!/usr/bin/with-contenv bashio
# Opcje z UI dodatku -> zmienne srodowiskowe -> hewalex2mqtt.py
set -e

export HEWALEX_HOST="$(bashio::config 'host')"
export HEWALEX_PORT="$(bashio::config 'port')"
export POLL_INTERVAL="$(bashio::config 'interval')"
export CONFIG_EVERY="$(bashio::config 'config_every')"
export DEVICE_NAME="$(bashio::config 'device_name')"
export MQTT_BASE_TOPIC="$(bashio::config 'base_topic')"
export ALLOW_WRITE="$(bashio::config 'allow_write')"
export LOG_LEVEL="$(bashio::config 'log_level')"
export EKO_MIRROR="$(bashio::config 'eko_rowne_komfort')"
export CWU_EKO_REG="$(bashio::config 'cwu_eko_reg')"
export SKAN="$(bashio::config 'skan_rejestrow' 'true')"
export CO1_LUSTRO_1182="$(bashio::config 'co1_lustro_1182' 'false')"
export SKAN_OD="$(bashio::config 'skan_od' '0')"
export SKAN_DO="$(bashio::config 'skan_do' '2600')"
export ENERGIA_START_KWH="$(bashio::config 'energia_start_kwh' '0')"
export STATE_FILE="/data/hewalex2mqtt_energy.json"
export TZ="${TZ:-Europe/Warsaw}"

if bashio::config.true 'mqtt_override.enabled'; then
    bashio::log.info "Używam ręcznie podanego brokera MQTT"
    export MQTT_HOST="$(bashio::config 'mqtt_override.host')"
    export MQTT_PORT="$(bashio::config 'mqtt_override.port')"
    export MQTT_USER="$(bashio::config 'mqtt_override.user' '')"
    export MQTT_PASSWORD="$(bashio::config 'mqtt_override.password' '')"
elif bashio::services.available 'mqtt'; then
    bashio::log.info "Pobieram dane brokera MQTT z Supervisora (dodatek Mosquitto)"
    export MQTT_HOST="$(bashio::services 'mqtt' 'host')"
    export MQTT_PORT="$(bashio::services 'mqtt' 'port')"
    export MQTT_USER="$(bashio::services 'mqtt' 'username')"
    export MQTT_PASSWORD="$(bashio::services 'mqtt' 'password')"
else
    bashio::exit.nok "Brak brokera MQTT: zainstaluj dodatek 'Mosquitto broker' albo włącz mqtt_override."
fi

bashio::log.info "Start hewalex2mqtt: pompa=${HEWALEX_HOST}:${HEWALEX_PORT} interwał=${POLL_INTERVAL}s broker=${MQTT_HOST}:${MQTT_PORT}"
exec python3 /app/hewalex2mqtt.py
