import json
import sys
import time

from umqtt.simple import MQTTClient
from umqtt.robust import MQTTClient as RobustClient


PORT = int(sys.argv[1])
USER = "us\u00e9r"
PASSWORD = "p\u00e1ss\u00b0F"
clients = []


class TrackedClient(RobustClient):
    def connect(self, clean_session=True, timeout=5):
        result = super().connect(clean_session, timeout)
        self.sessions.append((clean_session, result))
        return result

    def reconnect(self):
        self.reconnects += 1
        return super().reconnect()


def new_client(client_id, client_class=MQTTClient):
    c = client_class(client_id, "127.0.0.1", port=PORT, user=USER, password=PASSWORD)
    if client_class is TrackedClient:
        c.sessions = []
        c.reconnects = 0
    clients.append(c)
    return c


def test_simple():
    topic = "simple1073/\u00e9"
    will_topic = topic + "/will"
    received = []
    subscriber = new_client("simple-subscriber-\u00e9")
    subscriber.set_callback(lambda topic, msg: received.append((topic, msg)))
    assert subscriber.connect(timeout=5) == 0
    subscriber.subscribe(topic + "/#", qos=1)
    publisher = new_client("simple-publisher-\u00e9")
    publisher.set_last_will(will_topic, "\u00b0F", retain=True, qos=1)
    assert publisher.connect(timeout=5) == 0
    print("PASS: UTF-8 client IDs, authentication and last-will fields")

    for qos in (0, 1):
        for msg in ("F", "\u00b0F", "F", "\u00e9" * 62, b"\x00\xff"):
            publisher.publish(topic, msg, qos=qos)
            subscriber.wait_msg()
            payload = msg.encode() if isinstance(msg, str) else msg
            assert received[-1] == (topic.encode(), payload), received[-1]
        print("PASS: simple QoS", qos, "ASCII/UTF-8/ASCII, length boundary and binary payload")

    subscriber.unsubscribe(topic + "/#")
    subscriber.subscribe(topic, qos=1)
    publisher.publish(topic, "after resubscribe", qos=1)
    subscriber.wait_msg()
    assert received[-1] == (topic.encode(), b"after resubscribe")
    print("PASS: UTF-8 unsubscribe and resubscription")

    subscriber.subscribe(will_topic, qos=1)
    publisher.sock.close()
    publisher.sock = None
    subscriber.wait_msg()
    assert received[-1] == (will_topic.encode(), b"\xc2\xb0F")
    retained = new_client("simple-retained-\u00e9")
    retained.set_callback(lambda topic, msg: received.append((topic, msg)))
    retained.connect(timeout=5)
    before = len(received)
    retained.subscribe(will_topic, qos=1)
    if len(received) == before:
        retained.wait_msg()
    assert received[-1] == (will_topic.encode(), b"\xc2\xb0F")
    retained.publish(will_topic, b"", retain=True, qos=1)
    print("PASS: UTF-8 will delivered after abrupt disconnect and retained for new subscribers")


def test_home_assistant():
    unique_id = "AABBCCDDEEFF"
    received = []
    expected = []
    subscriber = new_client("issue746-subscriber")
    subscriber.set_callback(lambda topic, msg: received.append((topic, msg)))
    subscriber.connect(timeout=5)
    subscriber.subscribe("homeassistant/sensor/#")
    publisher = new_client("enviro_plus")
    publisher.connect(timeout=5)
    measurements = (
        ("gas", "Gas resistance", "\u03a9"),
        ("pm1", "PM1", "\u00b5g/m\u00b3"),
        ("pm25", "PM2.5", "\u00b5g/m\u00b3"),
        ("pm10", "PM10", "\u00b5g/m\u00b3"),
        ("T", "Temperature", "\u00b0C"),
        ("H", "Humidity", "%"),
    )
    for key, name, unit in measurements:
        topic = "homeassistant/sensor/enviroplus_%s_%s/config1" % (unique_id, key)
        # Literal UTF-8 JSON, without the padding used in issue #746.
        payload = (
            '{"name":"%s","state_topic":"homeassistant/sensor/enviroplus_%s/state",'
            '"value_template":"{{ value_json.%s }}","unique_id":"enviroplus_%s_%s",'
            '"unit_of_measurement":"%s",'
            '"device":{"identifiers":["enviroplus_%s"],"name":"Workshop Environment"}}'
        ) % (name, unique_id, key, unique_id, key, unit, unique_id)
        publisher.publish(topic, payload)
        expected.append((topic.encode(), payload.encode()))
    publisher.disconnect()
    publisher.sock = None
    for _ in measurements:
        subscriber.wait_msg()
    assert received == expected, (received, expected)
    units = [json.loads(payload)["unit_of_measurement"] for _, payload in received]
    assert units == [unit for _, _, unit in measurements], units
    print("PASS: issue #746 six discovery payloads arrive intact without padding")

    publisher = new_client("issue746-json")
    publisher.connect(timeout=5)
    for unit in ("\u03a9", "\u00b5g/m\u00b3", "\u00b0C"):
        payload = json.dumps({"name": "Temperature", "unit_of_measurement": unit})
        publisher.publish("homeassistant/sensor/json/config", payload)
        subscriber.wait_msg()
        assert received[-1][1] == payload.encode(), received[-1]
        assert json.loads(received[-1][1])["unit_of_measurement"] == unit
    publisher.publish("homeassistant/sensor/json/config", b"after-unicode")
    subscriber.wait_msg()
    assert received[-1][1] == b"after-unicode"
    print("PASS: json.dumps Unicode payloads followed by an ASCII message")


def test_ascii_lengths():
    received = []
    subscriber = new_client("issue994-subscriber")
    subscriber.set_callback(lambda topic, msg: received.append((topic, msg)))
    subscriber.connect(timeout=5)
    subscriber.subscribe("ascii994/#", qos=1)
    publisher = new_client("issue994-publisher")
    publisher.connect(timeout=5)
    pattern = "".join(chr(i) for i in range(32, 127))
    topics = (
        "ascii994/t",
        "ascii994/sensors/blinktaeller/28cdc101dd54/mqtt_as",
        "ascii994/" + "t" * 391,
    )
    for topic in topics:
        for qos in (0, 1):
            lengths = list(range(120, 131))
            lengths.extend((1024, 20000))
            overhead = 2 + len(topic) + 2 * qos
            # Cross the one-byte and two-byte Remaining Length boundaries.
            for remaining in (127, 128, 16383, 16384):
                length = remaining - overhead
                if length >= 0 and length not in lengths:
                    lengths.append(length)
            for length in lengths:
                payload = (pattern * ((length + len(pattern) - 1) // len(pattern)))[:length]
                expected = (topic.encode(), payload.encode())
                for arg in (payload, payload.encode()):
                    publisher.publish(topic, arg, qos=qos)
                    subscriber.wait_msg()
                    assert received.pop() == expected, (len(topic), length, qos)
            print("PASS: issue #994 ASCII lengths, topic bytes", len(topic), "QoS", qos)
    publisher.publish(topics[0], b"after-long-message", qos=1)
    subscriber.wait_msg()
    assert received.pop() == (topics[0].encode(), b"after-long-message")
    print("PASS: ASCII str/bytes payloads 120-130 bytes, length boundaries and up to 20000 bytes")
    for c in (publisher, subscriber):
        c.disconnect()
        c.sock = None


def disconnect_at_broker(client_id):
    replacement = new_client(client_id)
    assert replacement.connect(clean_session=False, timeout=5) == 1
    replacement.disconnect()
    replacement.sock = None


def test_robust():
    topic = "robust1073/\u00e9"
    received = []
    subscriber = new_client("robust-subscriber-\u00e9", TrackedClient)
    subscriber.set_callback(lambda topic, msg: received.append((topic, msg)))
    assert subscriber.connect(clean_session=False) == 0
    subscriber.subscribe(topic, qos=1)
    publisher = new_client("robust-publisher-\u00e9", TrackedClient)
    publisher.set_last_will(topic + "/will", "\u00b0F", qos=1)
    assert publisher.connect(clean_session=False) == 0
    for qos in (0, 1):
        for msg in ("F", "\u00b0F", "F", "\u00e9" * 62, b"\x00\xff"):
            publisher.publish(topic, msg, qos=qos)
            subscriber.wait_msg()
            payload = msg.encode() if isinstance(msg, str) else msg
            assert received[-1] == (topic.encode(), payload), received[-1]
    print("PASS: robust UTF-8 authentication, subscription, QoS 0/1 and binary payloads")

    publisher.sock.close()
    publisher.publish(topic, "retry-\u00b0F", qos=1)
    subscriber.wait_msg()
    assert received[-1] == (topic.encode(), b"retry-\xc2\xb0F")
    assert publisher.reconnects == 1, publisher.reconnects
    assert publisher.sessions[-1] == (False, 1), publisher.sessions
    print("PASS: robust.publish reconnects, resumes the session and retries UTF-8 data")

    # A duplicate client ID makes the broker close the original connection.
    disconnect_at_broker(subscriber.client_id)
    publisher.publish(topic, "queued-\u00e9", qos=1)
    subscriber.wait_msg()
    assert received[-1] == (topic.encode(), b"queued-\xc3\xa9"), received[-1]
    assert subscriber.reconnects == 1, subscriber.reconnects
    assert subscriber.sessions[-1] == (False, 1), subscriber.sessions
    print("PASS: robust.wait_msg reconnects and receives queued UTF-8 data")

    disconnect_at_broker(subscriber.client_id)
    deadline = time.ticks_add(time.ticks_ms(), 5000)
    while subscriber.reconnects < 2:
        subscriber.check_msg()
        assert time.ticks_diff(deadline, time.ticks_ms()) > 0, "check_msg did not reconnect"
        time.sleep_ms(10)
    assert subscriber.sessions[-1] == (False, 1), subscriber.sessions
    before = len(received)
    publisher.publish(topic, "after-check-\u00e9", qos=1)
    while len(received) == before:
        subscriber.check_msg()
        assert time.ticks_diff(deadline, time.ticks_ms()) > 0, "check_msg did not receive data"
        time.sleep_ms(10)
    assert received[-1] == (topic.encode(), b"after-check-\xc3\xa9")
    print("PASS: robust.check_msg reconnects and preserves UTF-8 subscriptions")

    subscriber.unsubscribe(topic)
    subscriber.subscribe(topic, qos=1)
    publisher.publish(topic, "final-\u00e9", qos=1)
    subscriber.wait_msg()
    assert received[-1] == (topic.encode(), b"final-\xc3\xa9")
    print("PASS: robust UTF-8 unsubscribe and resubscription after recovery")


try:
    test_simple()
    test_home_assistant()
    test_ascii_lengths()
    test_robust()
finally:
    for c in clients:
        if c.sock:
            c.sock.close()
