"""Broker topology and failure policy.

Every setting here exists to make redelivery safe rather than rare. Messages
are acknowledged late, so a worker killed mid-stage causes redelivery instead
of silent loss, and the stage protocol in Control turns that redelivery into
a no-op.
"""

from __future__ import annotations

from celery import Celery
from kombu import Exchange, Queue
from primer_contracts.ingestion import StageName

from primer_ingestion.config import Settings

TASK_NAMES: dict[StageName, str] = {
    StageName.PARSE: "ingestion.parse",
    StageName.EMBED: "ingestion.embed",
    StageName.INDEX: "ingestion.index",
    StageName.DELETE: "ingestion.delete",
}

QUEUE_NAMES: dict[StageName, str] = dict(TASK_NAMES)

DEAD_LETTER_EXCHANGE = "ingestion.dlx"
DEAD_LETTER_QUEUE = "ingestion.dead"
DEAD_LETTER_ROUTING_KEY = "dead"


def build_queues() -> tuple[Queue, ...]:
    """One queue per stage, each dead-lettering to a single holding queue.

    A message the broker gives up on lands somewhere an operator can inspect
    it. Dropping it instead would leave a document stuck in a non-terminal
    state with nothing to explain why.

    Quorum queues, because an ingestion job is work that must survive the
    broker restarting under it. They also settle a second question: RabbitMQ
    has deprecated channel-wide prefetch, and Celery only stops asking for it
    once it sees a queue declared this way.
    """
    exchange = Exchange("ingestion", type="direct")
    dead_exchange = Exchange(DEAD_LETTER_EXCHANGE, type="direct")
    stage_queues = [
        Queue(
            name,
            exchange,
            routing_key=name,
            queue_arguments={
                "x-queue-type": "quorum",
                "x-dead-letter-exchange": DEAD_LETTER_EXCHANGE,
                "x-dead-letter-routing-key": DEAD_LETTER_ROUTING_KEY,
            },
        )
        for name in QUEUE_NAMES.values()
    ]
    return (
        *stage_queues,
        Queue(
            DEAD_LETTER_QUEUE,
            dead_exchange,
            routing_key=DEAD_LETTER_ROUTING_KEY,
            queue_arguments={"x-queue-type": "quorum"},
        ),
    )


def create_celery(settings: Settings | None = None) -> Celery:
    """Build the Celery application from validated settings."""
    settings = settings or Settings()
    app = Celery("primer_ingestion", broker=settings.broker_url)
    app.conf.update(
        task_acks_late=True,
        task_reject_on_worker_lost=True,
        worker_prefetch_multiplier=1,
        broker_transport_options={"confirm_publish": True},
        control_queue_exclusive=True,
        event_queue_exclusive=True,
        task_time_limit=settings.task_time_limit_seconds,
        task_soft_time_limit=settings.task_soft_time_limit_seconds,
        task_queues=build_queues(),
        task_default_queue=QUEUE_NAMES[StageName.PARSE],
        task_default_exchange="ingestion",
        task_routes={TASK_NAMES[stage]: {"queue": queue} for stage, queue in QUEUE_NAMES.items()},
        task_ignore_result=True,
        task_serializer="json",
        accept_content=["json"],
        timezone="UTC",
        enable_utc=True,
    )
    app.conf.primer_settings = settings
    return app
