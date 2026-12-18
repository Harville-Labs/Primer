"""Helpers the Lab tests share that are not fixtures.

A module of its own rather than `conftest`, because every service has a
`conftest` and an import of that name resolves to whichever one the type
checker finds first.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any, cast

import torch
from fastapi import FastAPI
from fastapi.testclient import TestClient
from primer_contracts.lab_status import HubModel, LocalModel
from primer_lab.app import create_app
from primer_lab.config import Settings
from primer_service.credentials import WEB_TOKEN_HEADER
from primer_service.db import Database
from tokenizers import Tokenizer, models, pre_tokenizers
from transformers import (
    PreTrainedTokenizerFast,
    Qwen3_5Config,
    Qwen3_5ForConditionalGeneration,
    Qwen3_5Tokenizer,
    Qwen3Config,
    Qwen3ForCausalLM,
)

TINY = "tiny"
#: The tiny model published to the fake hub, and the SAEs mapped to it.
MODEL = "lab/tiny"
SAES = "lab/tiny-saes"


def build_tiny_model(
    directory: Path,
    *,
    seed: int = 0,
    layers: int = 2,
    positions: int = 64,
    chat_template: str | None = None,
) -> Path:
    vocab = {f"w{i}": i for i in range(60)} | {"<unk>": 60, "<eos>": 61, "hello": 62, "world": 63}
    tokenizer = Tokenizer(models.WordLevel(vocab=vocab, unk_token="<unk>"))
    tokenizer.pre_tokenizer = pre_tokenizers.Whitespace()
    config = Qwen3Config(
        vocab_size=64,
        hidden_size=16,
        intermediate_size=32,
        num_hidden_layers=layers,
        num_attention_heads=2,
        num_key_value_heads=1,
        head_dim=8,
        max_position_embeddings=positions,
        eos_token_id=61,
        pad_token_id=61,
    )
    torch.manual_seed(seed)
    Qwen3ForCausalLM(config).save_pretrained(directory, safe_serialization=True)
    fast = PreTrainedTokenizerFast(
        tokenizer_object=tokenizer, unk_token="<unk>", eos_token="<eos>", pad_token="<eos>"
    )
    fast.chat_template = chat_template
    fast.save_pretrained(directory)
    return directory


#: The tiny hybrid model's layers, in Qwen3.5's pattern of three linear-attention
#: layers to every softmax one.
HYBRID_LAYERS = ["linear_attention", "linear_attention", "linear_attention", "full_attention"]
#: The tiny hybrid model's end-of-sequence token, in its text config.
HYBRID_EOS = 60


def save_qwen3_5_tokenizer(directory: Path) -> None:
    """A byte-level tokenizer of the kind Qwen3.5 ships, covering the test prompts.

    `transformers` loads every `qwen3_5` checkpoint's tokenizer as
    `Qwen3_5Tokenizer`, whatever its files name, so the word-level one the
    other tiny models use would encode a prompt to nothing here.
    """
    merges = [("h", "e"), ("he", "l"), ("hel", "l"), ("hell", "o"), ("Ġ", "w")]
    merges += [("Ġw", "o"), ("Ġwo", "r"), ("Ġwor", "l"), ("Ġworl", "d")]
    pieces = [*"helowrdĠ", *"0123456789", *("".join(pair) for pair in merges)]
    vocab = {piece: i for i, piece in enumerate(pieces)} | {"<|endoftext|>": 61}
    # The annotation says `list[str]`, but space-joined strings are refused
    # when the BPE model is built; the pairs are what it accepts.
    tokenizer = Qwen3_5Tokenizer(
        vocab=vocab,
        merges=merges,  # ty: ignore[invalid-argument-type]
        eos_token="<|endoftext|>",
    )
    tokenizer.save_pretrained(directory)


def build_tiny_hybrid_model(directory: Path, *, seed: int = 0) -> Path:
    """A Qwen3.5 checkpoint as Qwen publishes them: an image-text model with a vision tower.

    Saved as the multimodal class, not the text one, because that is what
    `config.json` names in every real Qwen3.5 repository and what Lab has
    to get past to reach the language model.
    """
    config = Qwen3_5Config(
        text_config={
            "vocab_size": 64,
            "hidden_size": 16,
            "intermediate_size": 32,
            "num_hidden_layers": len(HYBRID_LAYERS),
            "layer_types": HYBRID_LAYERS,
            "num_attention_heads": 2,
            "num_key_value_heads": 1,
            "head_dim": 8,
            "linear_num_key_heads": 2,
            "linear_num_value_heads": 2,
            "linear_key_head_dim": 8,
            "linear_value_head_dim": 8,
            "max_position_embeddings": 64,
            # Not the tokenizer's, so a test can tell which one Lab stops at.
            "eos_token_id": HYBRID_EOS,
            "pad_token_id": 61,
        },
        vision_config={
            "depth": 1,
            "hidden_size": 16,
            "intermediate_size": 32,
            "num_heads": 2,
            "out_hidden_size": 16,
        },
    )
    torch.manual_seed(seed)
    Qwen3_5ForConditionalGeneration(config).save_pretrained(directory, safe_serialization=True)
    save_qwen3_5_tokenizer(directory)
    return directory


def build_saes(
    directory: Path,
    *,
    layers: Iterable[int] = (0, 1),
    d_model: int = 16,
    d_sae: int = 64,
    k: int = 8,
    seed: int = 0,
    **config: Any,
) -> Path:
    """An SAE repository laid out as Qwen-Scope's is, small enough for a test.

    It includes a Python file, as the real one does, so a test can prove
    Lab never downloads it.
    """
    directory.mkdir(parents=True, exist_ok=True)
    layers = list(layers)
    settings = {
        "model_type": "topk_sae",
        "d_model": d_model,
        "d_sae": d_sae,
        "k": k,
        "num_layers": 2,
        "layers": layers,
        "hook_point": "resid_post",
        "dtype": "float32",
    }
    (directory / "config.json").write_text(json.dumps(settings | config))
    (directory / "app.py").write_text("raise SystemExit('Lab downloaded the demo application')\n")
    generator = torch.Generator().manual_seed(seed)
    for layer in layers:
        torch.save(
            {
                "W_enc": torch.randn(d_sae, d_model, generator=generator),
                "W_dec": torch.randn(d_model, d_sae, generator=generator),
                "b_enc": torch.randn(d_sae, generator=generator),
                "b_dec": torch.randn(d_model, generator=generator),
            },
            directory / f"layer{layer}.sae.pt",
        )
    return directory


def lab(
    weights_dir: Path, hub, factory, *, database: Database | None = None, **overrides: Any
) -> TestClient:
    """Lab on CPU, starting on the tiny model in `weights_dir`."""
    defaults: dict[str, Any] = {
        "lab_weights_dir": weights_dir,
        "lab_model": LocalModel(path=TINY),
        "lab_device": "cpu",
        "web_token": WEB_TOKEN,
    }
    settings = Settings(**defaults | overrides)
    return TestClient(
        create_app(
            settings, hub=hub, factory=factory, cuda_available=lambda: False, database=database
        )
    )


def lab_with_saes(weights_dir: Path, hub, factory, **overrides: Any) -> TestClient:
    return lab(
        weights_dir,
        hub,
        factory,
        lab_model=HubModel(repository=MODEL),
        lab_saes={MODEL: SAES},
        **overrides,
    )


def settle(client: TestClient) -> dict:
    app = cast(FastAPI, client.app)
    assert client.portal is not None, "settle needs a client inside its `with`"
    client.portal.call(app.state.host.wait)
    return client.get("/api/v1/lab/status").json()


#: Wraps each turn in <eos> markers, so the template's own tokens are ones
#: the tests can tell apart from the text's.
CHAT_TEMPLATE = "{% for m in messages %}<eos> {{ m['content'] }} <eos>{% endfor %}"


def switch_to_chat_model(client: TestClient, weights_dir: Path) -> None:
    """Load the tiny model with a chat template, which the default one has not."""
    build_tiny_model(weights_dir / "chatty", chat_template=CHAT_TEMPLATE)
    client.put("/api/v1/lab/model", json={"model": {"source": "local", "path": "chatty"}})
    assert settle(client)["model"]["reference"]["path"] == "chatty"


#: What the web app presents with the identity headers it forwards.
WEB_TOKEN = "test-web-token"  # noqa: S105 - a test value


def as_user(name: str) -> dict[str, str]:
    """Headers as the web app forwards them, for a Lab running with authentication on."""
    return {"X-Forwarded-User": name, WEB_TOKEN_HEADER: WEB_TOKEN}
