"""Publish the transactional outbox and consume support requests from Kafka."""
import json
import logging
import os
import time
from uuid import UUID

from confluent_kafka import Consumer, Producer
from openai import APIError

from documind import generate_answer, NO_ANSWER, terms
from openai import OpenAI
from operations import connect, initialize
from sms import process_sms
from psycopg.types.json import Jsonb

TOPIC = os.getenv("DISPATCH_TOPIC", "dispatch.events.v1")
LOG = logging.getLogger("dispatch-worker")


def vector_literal(values):
    return "[" + ",".join(str(float(value)) for value in values) + "]"


def retrieve(db, question, use_ai):
    keywords = db.execute("""
        SELECT id,document,page,passage,version,
               ts_rank(search_tokens, plainto_tsquery('english',%s)) AS rank
        FROM driver_policy_chunks WHERE search_tokens @@ plainto_tsquery('english',%s)
        ORDER BY rank DESC,id LIMIT 4
    """, (question, question)).fetchall()
    if not keywords:
        words = terms(question)
        rows = db.execute("SELECT id,document,page,passage,version FROM driver_policy_chunks ORDER BY id").fetchall()
        keywords = sorted((row for row in rows if words & terms(row["passage"])),
                          key=lambda row: -len(words & terms(row["passage"])))[:4]
    if not use_ai:
        return keywords[:3]
    model = os.getenv("OPENAI_EMBEDDING_MODEL", "text-embedding-3-small")
    missing = db.execute("SELECT id,passage FROM driver_policy_chunks WHERE embedding_model IS DISTINCT FROM %s ORDER BY id LIMIT 64", (model,)).fetchall()
    response = OpenAI(timeout=15, max_retries=0).embeddings.create(
        model=model, dimensions=1536, input=[question] + [row["passage"] for row in missing],
    )
    vectors = [item.embedding for item in sorted(response.data, key=lambda value: value.index)]
    for row, vector in zip(missing, vectors[1:], strict=True):
        db.execute("UPDATE driver_policy_chunks SET embedding=%s::vector, embedding_model=%s WHERE id=%s",
                   (vector_literal(vector), model, row["id"]))
    semantic = db.execute("""
        SELECT id,document,page,passage,version FROM driver_policy_chunks
        WHERE embedding_model=%s AND embedding IS NOT NULL ORDER BY embedding <=> %s::vector LIMIT 4
    """, (model, vector_literal(vectors[0]))).fetchall()
    scores, records = {}, {}
    for listing in (keywords, semantic):
        for rank, row in enumerate(listing, 1):
            identifier = row["id"]
            records[identifier] = row
            scores[identifier] = scores.get(identifier, 0) + 1 / (60 + rank)
    return [records[identifier] for identifier in sorted(scores, key=scores.get, reverse=True)[:3]]


def process(event):
    if event["kind"] != "driver.support_requested":
        return
    message_id = UUID(event["id"])
    with connect() as db:
        message = db.execute("SELECT question,status FROM support_messages WHERE id=%s", (message_id,)).fetchone()
        if not message or message["status"] != "queued":
            return
        question = message["question"]
        use_ai = bool(os.getenv("OPENAI_API_KEY", "").strip())
        mode, status = "policy", "answered"
        answer, sources = "", []
        try:
            sources = retrieve(db, question, use_ai)
            if sources and use_ai:
                answer, cited = generate_answer(question, [(source["id"], source["passage"]) for source in sources])
                cited_ids = {identifier for identifier, _ in cited}
                sources = [source for source in sources if source["id"] in cited_ids]
                mode = "ai"
            elif sources:
                answer = "Here are the relevant procedures from the field guide."
        except (APIError, ValueError) as error:
            LOG.warning("Support model unavailable event=%s error=%s", message_id, type(error).__name__)
        if not sources or not answer or answer == NO_ANSWER:
            mode, status = "escalation", "escalated"
            answer, sources = "A dispatcher needs to review this question. It is in the support inbox.", []
        citations = [{key: row[key] for key in ("document", "page", "version", "passage")} for row in sources]
        db.execute("""UPDATE support_messages SET status=%s,answer=%s,sources=%s,mode=%s
                      WHERE id=%s AND status='queued'""", (status, answer, Jsonb(citations), mode, message_id))
        LOG.info("Support event=%s status=%s", message_id, status)


def publish(producer):
    with connect() as db:
        row = db.execute("""SELECT id,route_id,kind FROM dispatch_outbox WHERE published_at IS NULL
                            ORDER BY created_at,id LIMIT 1 FOR UPDATE SKIP LOCKED""").fetchone()
        if not row:
            return
        errors = []
        producer.produce(TOPIC, key=str(row["route_id"]), value=json.dumps(row, default=str),
                         on_delivery=lambda error, _: errors.append(error) if error else None)
        if producer.flush(8) or errors:
            raise RuntimeError("Kafka publish did not complete.")
        db.execute("UPDATE dispatch_outbox SET published_at=now() WHERE id=%s", (row["id"],))


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    initialize()
    brokers = os.environ["KAFKA_BOOTSTRAP_SERVERS"]
    producer = Producer({"bootstrap.servers": brokers, "enable.idempotence": True, "message.timeout.ms": 7000})
    consumer = Consumer({"bootstrap.servers": brokers, "group.id": "dispatch-support-v1", "auto.offset.reset": "earliest", "enable.auto.commit": False})
    consumer.subscribe([TOPIC])
    try:
        while True:
            try:
                process_sms(connect)
            except Exception as error:
                LOG.warning("SMS queue processing failed: %s", type(error).__name__)
            try:
                publish(producer)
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

