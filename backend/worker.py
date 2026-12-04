"""Relay Operations outbox events and process them without accessing other databases."""
import json
import logging
import os
import time
from uuid import UUID

from confluent_kafka import Consumer, Producer
from openai import APIError

from database import connect, initialize
from documind import NO_ANSWER, generate_answer
from service_client import ServiceClientError, request_json
from sms import configuration, submit

TOPIC = os.getenv("DISPATCH_TOPIC", "dispatch.events.v1")
LOG = logging.getLogger("dispatch-worker")
OPERATIONS_URL = os.getenv("OPERATIONS_API_URL", "http://operations:8000")
DOCUMIND_URL = os.getenv("DOCUMIND_API_URL", "http://documind:8000")


def processed(event_id):
    with connect() as db:
        return db.execute(
            "SELECT 1 FROM worker_processed_events WHERE event_id=%s", (event_id,)
        ).fetchone() is not None


def process(event):
    message_id = UUID(event["id"])
    if processed(message_id):
        return

    if event["kind"] == "driver.support_requested":
        message = request_json(
            OPERATIONS_URL,
            f"/api/operations/internal/support/{message_id}",
            method="GET",
        )
        if message and message["status"] == "queued":
            process_support(message_id, message["question"])

    with connect() as db:
        db.execute("""INSERT INTO worker_processed_events(event_id,kind,topic)
                      VALUES (%s,%s,%s) ON CONFLICT(event_id) DO NOTHING""",
                   (message_id,event["kind"],TOPIC))


def process_support(message_id, question):
    sources = []
    answer = ""
    mode, status = "policy", "answered"
    use_ai = bool(os.getenv("OPENAI_API_KEY", "").strip())
    try:
        sources = request_json(
            DOCUMIND_URL,
            "/internal/driver-policies/search",
            {"question": question, "use_ai": use_ai},
        )
        if sources and use_ai:
            answer, cited = generate_answer(
                question, [(source["id"], source["passage"]) for source in sources]
            )
            cited_ids = {identifier for identifier, _ in cited}
            sources = [source for source in sources if source["id"] in cited_ids]
            mode = "ai"
        elif sources:
            answer = "Here are the relevant procedures from the field guide."
    except ServiceClientError as error:
        if error.status != 502:
            raise
        LOG.warning("Policy search failed event=%s status=%s", message_id, error.status)
    except (APIError, ValueError) as error:
        LOG.warning("Support model unavailable event=%s error=%s", message_id, type(error).__name__)

    if not sources or not answer or answer == NO_ANSWER:
        mode, status = "escalation", "escalated"
        answer = "A dispatcher needs to review this question. It is in the support inbox."
        sources = []
    citations = [
        {key: source[key] for key in ("document", "page", "version", "passage")}
        for source in sources
    ]
    request_json(
        OPERATIONS_URL,
        f"/api/operations/internal/support/{message_id}/result",
        {"status": status, "answer": answer, "sources": citations, "mode": mode},
    )
    LOG.info("Support event=%s status=%s", message_id, status)


def process_sms():
    if configuration() is None:
        return
    item = request_json(
        OPERATIONS_URL, "/api/operations/internal/sms/claim"
    )
    if not item:
        return
    state, provider_id, error = submit(
        configuration(), item["recipient"], item["body"]
    )
    request_json(
        OPERATIONS_URL,
        f"/api/operations/internal/sms/{item['id']}/result",
        {"status": state, "provider_id": provider_id, "error_code": error},
    )


def publish_one(producer):
    event = request_json(
        OPERATIONS_URL, "/api/operations/internal/outbox/claim"
    )
    if not event:
        return
    try:
        errors = []
        producer.produce(
            TOPIC,
            key=str(event["route_id"]),
            value=json.dumps({
                "id": str(event["id"]),
                "route_id": event["route_id"],
                "kind": event["kind"],
            }),
            on_delivery=lambda error, _: errors.append(error) if error else None,
        )
        if producer.flush(8) or errors:
            raise RuntimeError("Kafka publish did not complete.")
        request_json(
            OPERATIONS_URL,
            f"/api/operations/internal/outbox/{event['id']}/published",
            {"lease_token": event["lease_token"]},
        )
    except Exception:
        try:
            request_json(
                OPERATIONS_URL,
                f"/api/operations/internal/outbox/{event['id']}/release",
                {"lease_token": event["lease_token"]},
            )
        except Exception as release_error:
            LOG.warning("Outbox lease will expire event=%s error=%s",
                        event["id"], type(release_error).__name__)
        raise


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    initialize("worker_schema.sql")
    brokers = os.environ["KAFKA_BOOTSTRAP_SERVERS"]
    producer = Producer({"bootstrap.servers": brokers, "enable.idempotence": True, "message.timeout.ms": 7000})
    consumer = Consumer({"bootstrap.servers": brokers, "group.id": "dispatch-support-v1", "auto.offset.reset": "earliest", "enable.auto.commit": False})
    consumer.subscribe([TOPIC])
    try:
        while True:
            try:
                process_sms()
            except Exception as error:
                LOG.warning("SMS queue processing failed: %s", type(error).__name__)
            try:
                publish_one(producer)
            except Exception as error:
                LOG.warning("Outbox will retry: %s", type(error).__name__)
                time.sleep(1)
            message = consumer.poll(1)
            if message is None:
                continue
            if message.error():
                LOG.warning("Kafka consumer: %s", message.error())
                continue
            try:
                process(json.loads(message.value()))
                consumer.commit(message=message, asynchronous=False)
            except (KeyError, ValueError):
                LOG.error("Invalid event offset=%s", message.offset())
                consumer.commit(message=message, asynchronous=False)
            except Exception as error:
                LOG.error("Restarting worker to replay uncommitted event: %s", type(error).__name__)
                raise
    finally:
        consumer.close()


if __name__ == "__main__":
    main()

