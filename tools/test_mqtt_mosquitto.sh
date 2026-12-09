#!/bin/bash
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
MICROPYTHON=${MICROPYTHON:-"$ROOT/../../ports/unix/build-standard/micropython"}
if [[ ! -x "$MICROPYTHON" ]]; then
    echo "Set MICROPYTHON to a MicroPython Unix executable." >&2
    exit 1
fi
command -v timeout >/dev/null
docker info >/dev/null

WORK=$(mktemp -d)
CONTAINER="micropython-mqtt-$(basename "$WORK")"
cleanup() {
    local result=$?
    trap - EXIT
    if docker container inspect "$CONTAINER" >/dev/null 2>&1; then
        if [[ $result -ne 0 ]]; then
            docker logs "$CONTAINER" >&2
        fi
        docker rm --force "$CONTAINER" >/dev/null
    fi
    rm -f -- "$WORK/umqtt/simple.py" "$WORK/umqtt/robust.py" \
        "$WORK/test_mosquitto.py" "$WORK/mosquitto.conf"
    rmdir "$WORK/umqtt" "$WORK"
    exit "$result"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

mkdir "$WORK/umqtt"
ln -s "$ROOT/micropython/umqtt.simple/umqtt/simple.py" "$WORK/umqtt/simple.py"
ln -s "$ROOT/micropython/umqtt.robust/umqtt/robust.py" "$WORK/umqtt/robust.py"
cp "$ROOT/micropython/umqtt.simple/test_mosquitto.py" "$WORK/test_mosquitto.py"
cat > "$WORK/mosquitto.conf" <<'EOF'
listener 1883
allow_anonymous false
password_file /tmp/mqtt-passwords
persistence true
persistence_location /tmp/
log_dest stdout
log_type all
EOF

USER_NAME=$'us\xc3\xa9r'
PASSWORD=$'p\xc3\xa1ss\xc2\xb0F'
docker create --name "$CONTAINER" --publish 127.0.0.1::1883 \
    --entrypoint sh eclipse-mosquitto:2 -ec '
        mosquitto_passwd -b -c /tmp/mqtt-passwords "$1" "$2"
        chown mosquitto:mosquitto /tmp/mqtt-passwords
        chmod 600 /tmp/mqtt-passwords
        exec mosquitto -c /mosquitto/config/mosquitto.conf
    ' sh "$USER_NAME" "$PASSWORD" >/dev/null
docker cp "$WORK/mosquitto.conf" "$CONTAINER:/mosquitto/config/mosquitto.conf"
docker start "$CONTAINER" >/dev/null

READY=false
for ((i = 0; i < 30; i++)); do
    if docker exec "$CONTAINER" mosquitto_pub -h 127.0.0.1 \
        -u "$USER_NAME" -P "$PASSWORD" -t readiness -m ready -q 1 >/dev/null 2>&1; then
        READY=true
        break
    fi
    sleep 1
done
if [[ $READY != true ]]; then
    echo "Mosquitto did not become ready." >&2
    exit 1
fi
PORT=$(docker inspect "$CONTAINER" \
    --format '{{(index (index .NetworkSettings.Ports "1883/tcp") 0).HostPort}}')
echo "Testing MicroPython against Mosquitto at 127.0.0.1:$PORT"
MICROPYPATH="$WORK:.frozen" timeout 60s "$MICROPYTHON" \
    "$WORK/test_mosquitto.py" "$PORT"

LOGS=$(docker logs "$CONTAINER" 2>&1)
if grep -Ei 'malformed|protocol error' <<< "$LOGS"; then
    echo "Mosquitto reported invalid MQTT packets." >&2
    exit 1
fi
echo "PASS: no malformed-packet or protocol errors in broker logs"
