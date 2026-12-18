"""Scaling, worker settings, models, and disruption budgets in the rendered chart."""

from __future__ import annotations

from typing import Any

from chart import budgets, containers, env_of, named, of_kind, refusal, render, workloads


def test_parsing_and_indexing_scale_separately(manifests: list[dict[str, Any]]) -> None:
    """Parsing is CPU-heavy and holds documents in memory; indexing waits on a
    network call. One deployment would make them share a bottleneck."""
    parse = named(manifests, "Deployment", "-worker-parse")
    index = named(manifests, "Deployment", "-worker-index")

    parse_queues = containers(parse)[0]["command"][-1]
    index_queues = containers(index)[0]["command"][-1]

    assert parse_queues == "ingestion.parse"
    assert "ingestion.embed" in index_queues
    assert "ingestion.parse" not in index_queues


def test_component_topology_spread_is_configurable_without_post_rendering() -> None:
    """A release can spread its own pods while each service stays independent."""
    rendered = render(
        "podTopologySpread.enabled=true",
        "podTopologySpread.whenUnsatisfiable=DoNotSchedule",
        "podTopologySpread.matchLabelKeys[0]=pod-template-hash",
    )
    control = named(rendered, "Deployment", "-control")
    index = named(rendered, "Deployment", "-worker-index")

    constraint = control["spec"]["template"]["spec"]["topologySpreadConstraints"][0]
    assert constraint["topologyKey"] == "kubernetes.io/hostname"
    assert constraint["whenUnsatisfiable"] == "DoNotSchedule"
    assert constraint["labelSelector"]["matchLabels"]["app.kubernetes.io/component"] == "control"
    assert constraint["matchLabelKeys"] == ["pod-template-hash"]
    assert (
        index["spec"]["template"]["spec"]["topologySpreadConstraints"][0]["labelSelector"][
            "matchLabels"
        ]["app.kubernetes.io/component"]
        == "worker-index"
    )


def test_topology_spread_is_off_by_default(manifests: list[dict[str, Any]]) -> None:
    """A hard hostname rule would make the default chart unschedulable on one node."""
    for deployment in of_kind(manifests, "Deployment"):
        assert "topologySpreadConstraints" not in deployment["spec"]["template"]["spec"]


def test_the_parse_worker_keeps_its_model_cache(manifests: list[dict[str, Any]]) -> None:
    """Without it every pod restart re-downloads half a gigabyte."""
    claims = of_kind(manifests, "PersistentVolumeClaim")
    assert len(claims) == 1

    parse = named(manifests, "Deployment", "-worker-parse")
    mounts = {m["mountPath"] for m in containers(parse)[0]["volumeMounts"]}
    assert "/var/cache/primer/huggingface" in mounts


def test_scaling_the_parse_worker_is_all_it_takes(manifests: list[dict[str, Any]]) -> None:
    """The access mode follows the replica count rather than being chosen.

    Every parse replica mounts the one cache claim, so what the volume has
    to support is decided entirely by how many replicas there are. Asking
    an operator to set both is asking them to keep two values in step, and
    the failure when they drift is silent: extra pods that can never attach
    anything and sit Pending with no explanation.
    """
    one = named(manifests, "PersistentVolumeClaim", "-model-cache")
    several = named(render("workers.parse.replicas=2"), "PersistentVolumeClaim", "-model-cache")

    assert one["spec"]["accessModes"] == ["ReadWriteOnce"]
    assert several["spec"]["accessModes"] == ["ReadWriteMany"]


def test_one_replica_is_not_put_on_a_shared_volume() -> None:
    """ReadWriteMany is not the better mode, only the one that scales.

    Longhorn and its like serve it through an NFS share-manager pod, so
    defaulting to it would add a second workload and a network hop for a
    volume exactly one pod opens - and would fail outright on the block
    storage behind EBS, GCE PD, Azure Disk and local-path, which is what a
    chart installed on k3s or kind is sitting on.
    """
    claim = named(render("workers.parse.replicas=1"), "PersistentVolumeClaim", "-model-cache")

    assert claim["spec"]["accessModes"] == ["ReadWriteOnce"]


def test_several_replicas_on_a_single_node_volume_are_refused() -> None:
    """Only reachable by asking for the contradiction outright.

    Deriving the mode means nobody arrives here by omission, but someone
    who sets ReadWriteOnce and scales anyway has asked for a deployment
    that installs cleanly and does not run.
    """
    message = refusal(
        "workers.parse.replicas=2", "workers.parse.modelCache.accessMode=ReadWriteOnce"
    )

    # The way out is named, not just the problem.
    assert "Leave accessMode unset" in message
    assert "modelCache.enabled" in message


def test_a_shared_cache_rolls_without_going_to_zero() -> None:
    """Recreate exists only because a ReadWriteOnce volume cannot be held
    by the outgoing pod and a surge pod at once. A shared cache has no such
    problem, and keeping Recreate would take parsing to zero on every
    release for nothing.
    """
    parse = named(render("workers.parse.replicas=2"), "Deployment", "-worker-parse")

    assert parse["spec"]["replicas"] == 2
    assert parse["spec"].get("strategy", {}).get("type") != "Recreate"


def test_a_cache_that_only_one_node_can_hold_still_rolls_by_recreating(
    manifests: list[dict[str, Any]],
) -> None:
    """The default, and the reason the strategy is conditional at all."""
    parse = named(manifests, "Deployment", "-worker-parse")

    assert parse["spec"]["strategy"]["type"] == "Recreate"


def test_scaling_the_parse_worker_without_a_cache_is_allowed() -> None:
    """Each pod re-downloads the models, which is a cost and not a fault."""
    rendered = render("workers.parse.replicas=2", "workers.parse.modelCache.enabled=false")

    assert not [
        claim
        for claim in of_kind(rendered, "PersistentVolumeClaim")
        if claim["metadata"]["name"].endswith("-model-cache")
    ]


def test_every_worker_is_told_how_many_processes_to_run(
    manifests: list[dict[str, Any]],
) -> None:
    """Celery sizes its prefork pool from the node otherwise.

    A worker scheduled onto a large node forks a child per CPU against a
    memory limit set for a couple of them, and is killed on startup - before
    doing any work, for a reason that has nothing to do with the work. The
    number belongs to the container, so the container has to state it.
    """
    workers = {
        name: workload for name, workload in workloads(manifests).items() if "-worker-" in name
    }
    assert workers, "no workers were rendered"

    for name, workload in workers.items():
        command = containers(workload)[0]["command"]
        assert "--concurrency" in command, name
        # A number, not an empty string: `--concurrency ""` is how a
        # required value that was set to nothing would reach Celery.
        assert int(command[command.index("--concurrency") + 1]) >= 1, name


def test_the_parse_worker_runs_one_document_at_a_time(
    manifests: list[dict[str, Any]],
) -> None:
    """It holds a whole document and Docling's models; two is two of both."""
    command = containers(named(manifests, "Deployment", "-worker-parse"))[0]["command"]

    assert command[command.index("--concurrency") + 1] == "1"


def test_no_relevance_floor_unless_one_is_measured() -> None:
    """The scale belongs to the scorer, so the chart must not guess.

    A default here would drop good passages on a deployment using one
    embedding model and admit everything on the next, and both failures are
    silent.
    """
    env = env_of(named(render(), "Deployment", "-retrieval"))

    assert "PRIMER_MIN_SCORE" not in env


def test_a_measured_floor_reaches_retrieval() -> None:
    rendered = render("inference.minScore=0.45")
    env = env_of(named(rendered, "Deployment", "-retrieval"))

    assert env["PRIMER_MIN_SCORE"] == "0.45"


def test_the_parse_worker_is_told_the_embedding_model() -> None:
    """The whole bug, as one assertion.

    The worker finds the model's tokenizer from the name, which is what lets
    chunks be bounded by tokens and small pieces merged; without it the
    worker falls back to structure alone. Nothing downstream reports the
    difference, so this is the only place it can be caught.
    """
    rendered = render("inference.embeddings.model=qwen3-embedding:0.6b")
    env = env_of(named(rendered, "Deployment", "-worker-parse"))

    assert env["PRIMER_EMBEDDING_MODEL"] == "qwen3-embedding:0.6b"
    assert env["PRIMER_MAX_CHUNK_TOKENS"] == "512"


def test_the_chart_does_not_derive_a_tokenizer_itself() -> None:
    """The worker's table does that, and knows Ollama's names; a template cannot.

    A second derivation here is the copy that drifts: it would hand
    `nomic-embed-text` to the worker as a repository it cannot fetch.
    """
    rendered = render("inference.embeddings.model=nomic-embed-text")
    env = env_of(named(rendered, "Deployment", "-worker-parse"))

    assert "PRIMER_CHUNK_TOKENIZER" not in env


def test_a_tokenizer_can_be_named_when_the_model_does_not_name_one() -> None:
    """The way out for a hosted model, which publishes none."""
    rendered = render(
        "inference.embeddings.model=text-embedding-3-small",
        "ingestion.chunkTokenizer=BAAI/bge-m3",
        "ingestion.maxChunkTokens=1024",
    )
    env = env_of(named(rendered, "Deployment", "-worker-parse"))

    assert env["PRIMER_CHUNK_TOKENIZER"] == "BAAI/bge-m3"
    assert env["PRIMER_MAX_CHUNK_TOKENS"] == "1024"


def test_retrieval_takes_the_width_and_prompts_from_the_model() -> None:
    """Emitting a chart default would override the model's own values.

    The chart once defaulted the width to 1536, which was right for one
    hosted model and wrong for every self-hosted one.
    """
    rendered = render("inference.embeddings.model=Qwen/Qwen3-Embedding-0.6B")
    env = env_of(named(rendered, "Deployment", "-retrieval"))

    assert env["PRIMER_EMBEDDING_MODEL"] == "Qwen/Qwen3-Embedding-0.6B"
    assert "PRIMER_EMBEDDING_DIMENSIONS" not in env
    assert "PRIMER_EMBEDDING_QUERY_PREFIX" not in env
    assert "PRIMER_EMBEDDING_DOCUMENT_PREFIX" not in env


def test_an_unknown_model_can_be_described() -> None:
    rendered = render(
        "inference.embeddings.model=someone/their-own-finetune",
        "inference.embeddings.dimensions=1024",
        "inference.embeddings.queryPrefix=query: ",
        "inference.embeddings.documentPrefix=passage: ",
    )
    env = env_of(named(rendered, "Deployment", "-retrieval"))

    assert env["PRIMER_EMBEDDING_DIMENSIONS"] == "1024"
    assert env["PRIMER_EMBEDDING_QUERY_PREFIX"] == "query: "
    assert env["PRIMER_EMBEDDING_DOCUMENT_PREFIX"] == "passage: "


def test_the_parse_worker_is_told_when_to_join_fragments() -> None:
    """Structural splitting leaves values stranded from their labels.

    A form whose labels are recognised as headings chunks to one value
    apiece - "52,000.00" on its own - which answers nothing and scores
    against questions it cannot answer.
    """
    rendered = render("inference.embeddings.model=Qwen/Qwen3-Embedding-0.6B")
    env = env_of(named(rendered, "Deployment", "-worker-parse"))

    assert env["PRIMER_MIN_CHUNK_CHARS"] == "40"


def test_fragments_are_joined_even_without_a_tokenizer() -> None:
    """The case that needs it most, so it is the one that must not skip it.

    A hosted model with no tokenizer named falls back to structural
    chunking, which merges nothing at all and so produces the most
    fragments of any configuration.
    """
    rendered = render("inference.embeddings.model=text-embedding-3-small")
    env = env_of(named(rendered, "Deployment", "-worker-parse"))

    assert env["PRIMER_MIN_CHUNK_CHARS"] == "40"


def test_joining_fragments_can_be_switched_off() -> None:
    """Zero is off, and has to survive being rendered rather than read falsy."""
    rendered = render(
        "inference.embeddings.model=Qwen/Qwen3-Embedding-0.6B",
        "ingestion.minChunkChars=0",
    )
    env = env_of(named(rendered, "Deployment", "-worker-parse"))

    assert env["PRIMER_MIN_CHUNK_CHARS"] == "0"


def test_only_the_worker_that_chunks_downloads_a_tokenizer() -> None:
    """The index worker embeds what parse already split. It needs none."""
    rendered = render(
        "inference.embeddings.model=text-embedding-3-small",
        "ingestion.chunkTokenizer=BAAI/bge-m3",
    )
    env = env_of(named(rendered, "Deployment", "-worker-index"))

    assert "PRIMER_CHUNK_TOKENIZER" not in env
    assert "PRIMER_EMBEDDING_MODEL" not in env


def test_the_parse_worker_is_told_how_many_pictures_to_read() -> None:
    """Only the PDF pipeline does OCR of its own.

    Every other format is converted by one that has none, so a slide deck
    of pasted charts is read by this or not at all - and each picture costs
    a full pass, which is why there is a number rather than no bound.
    """
    env = env_of(named(render(), "Deployment", "-worker-parse"))

    assert int(env["PRIMER_MAX_PICTURES_PER_DOCUMENT"]) > 0


def test_picture_reading_can_be_turned_off_without_disabling_ocr() -> None:
    """A deployment that wants PDFs read but not every image in a deck."""
    rendered = render("ingestion.maxPicturesPerDocument=0")
    env = env_of(named(rendered, "Deployment", "-worker-parse"))

    assert env["PRIMER_MAX_PICTURES_PER_DOCUMENT"] == "0"


def test_only_the_worker_that_parses_reads_pictures() -> None:
    """The index worker embeds what parse produced. It opens no documents."""
    env = env_of(named(render(), "Deployment", "-worker-index"))

    assert "PRIMER_MAX_PICTURES_PER_DOCUMENT" not in env


def test_a_drain_cannot_take_a_multi_replica_component_to_zero(
    manifests: list[dict[str, Any]],
) -> None:
    """A drain evicts as fast as the pods will go, and two is not many."""
    protected = budgets(manifests)

    assert set(protected) == {"control", "chat", "retrieval", "web", "auth"}
    for name, policy in protected.items():
        assert policy["spec"]["maxUnavailable"] == 1, name


def test_a_single_replica_component_gets_no_budget(manifests: list[dict[str, Any]]) -> None:
    """Any budget at all would make its one pod unevictable.

    A node drain that never finishes is a worse failure than the restart it
    was avoiding, and a component running one pod had already accepted that
    restart.
    """
    assert "worker-parse" not in budgets(manifests)
    assert "worker-index" not in budgets(manifests)


def test_a_worker_scaled_up_is_protected_like_anything_else() -> None:
    """The rule is the replica count, not which component it is.

    The shared cache the replicas need comes with them: the access mode
    follows the replica count, so scaling is the only thing stated here.
    """
    rendered = render("workers.parse.replicas=3")

    assert "worker-parse" in budgets(rendered)
    assert "worker-index" not in budgets(rendered)


def test_every_container_is_sized(manifests: list[dict[str, Any]]) -> None:
    """Including the proxy, which is the workload in front of every request."""
    for name, workload in workloads(manifests).items():
        for container in containers(workload):
            resources = container.get("resources") or {}
            assert resources.get("requests"), f"{name}/{container['name']} has no requests"
            assert resources.get("limits"), f"{name}/{container['name']} has no limits"


def test_autoscaling_is_off_unless_it_is_asked_for(manifests: list[dict[str, Any]]) -> None:
    """A chart that autoscaled by default would scale on a metric nobody chose."""
    assert of_kind(manifests, "HorizontalPodAutoscaler") == []


def test_one_service_can_be_autoscaled_without_the_others() -> None:
    rendered = render("autoscaling.chat.enabled=true")
    scalers = of_kind(rendered, "HorizontalPodAutoscaler")

    assert [scaler["metadata"]["name"] for scaler in scalers] == ["primer-primer-chat"]
    # Merged over the shared defaults, so turning one on does not mean
    # restating every threshold.
    assert scalers[0]["spec"]["minReplicas"] == 2
    assert scalers[0]["spec"]["maxReplicas"] == 6


def test_an_autoscaled_deployment_does_not_also_state_its_replicas() -> None:
    """Otherwise every upgrade writes the configured number back.

    The autoscaler then undoes it, which reads as a service that scales down
    for no reason a few seconds after every release.
    """
    rendered = render("autoscaling.chat.enabled=true")

    assert "replicas" not in named(rendered, "Deployment", "-chat")["spec"]
    assert named(rendered, "Deployment", "-control")["spec"]["replicas"] == 2


def test_an_autoscaled_component_is_protected_at_its_floor() -> None:
    """The configured count is not the count once an autoscaler owns it."""
    rendered = render("autoscaling.chat.enabled=true", "autoscaling.chat.minReplicas=1")

    assert "chat" not in budgets(rendered)
    assert "control" in budgets(rendered)


def test_the_workers_are_not_autoscaled_on_cpu() -> None:
    """Their work arrives on a queue, and CPU does not describe a queue.

    An embedding worker waits on a network call, so its CPU is near zero
    exactly when the backlog is longest: a CPU autoscaler would add pods
    while they compute and none while they fall behind.
    """
    rendered = render("autoscaling.enabled=true")
    scaled = {
        scaler["metadata"]["labels"]["app.kubernetes.io/component"]
        for scaler in of_kind(rendered, "HorizontalPodAutoscaler")
    }

    assert scaled == {"control", "chat", "retrieval", "web"}


def test_memory_is_not_a_scaling_signal_until_someone_measures_it() -> None:
    """A Python service that has grown does not give the memory back."""
    default = render("autoscaling.enabled=true")
    measured = render(
        "autoscaling.enabled=true", "autoscaling.targetMemoryUtilizationPercentage=80"
    )

    def metrics(rendered: list[dict[str, Any]]) -> set[str]:
        scaler = next(
            doc
            for doc in of_kind(rendered, "HorizontalPodAutoscaler")
            if doc["metadata"]["name"].endswith("-chat")
        )
        return {metric["resource"]["name"] for metric in scaler["spec"]["metrics"]}

    assert metrics(default) == {"cpu"}
    assert metrics(measured) == {"cpu", "memory"}
