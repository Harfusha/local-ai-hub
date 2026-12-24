from __future__ import annotations

import argparse
import json
import logging
import random
import time
from pathlib import Path
from typing import Any

import torch
import torch.nn.functional as F
from torch.utils.data import DataLoader, Dataset
from sentence_transformers import SentenceTransformer

from tools.model_training.embedding_training_dataset import load_partitions, evaluate_rankings, compare_metrics

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)



class TripletDataset(Dataset):
    def __init__(self, triplets: list[dict[str, Any]]) -> None:
        self.triplets = triplets

    def __len__(self) -> int:
        return len(self.triplets)

    def __getitem__(self, idx: int) -> dict[str, str]:
        item = self.triplets[idx]
        return {
            "query": item["query"],
            "positive": item["positive"],
            "negative": item["negative"],
        }


def collate_triplets(batch: list[dict[str, str]]) -> dict[str, list[str]]:
    return {
        "query": [x["query"] for x in batch],
        "positive": [x["positive"] for x in batch],
        "negative": [x["negative"] for x in batch],
    }


def compute_matryoshka_loss(
    q_emb: torch.Tensor,
    pos_emb: torch.Tensor,
    neg_emb: torch.Tensor,
    dims: tuple[int, ...] = (384,),
    temperature: float = 0.05,
) -> torch.Tensor:
    total_loss = torch.tensor(0.0, device=q_emb.device)
    for dim in dims:
        d = min(dim, q_emb.shape[-1])
        q_norm = F.normalize(q_emb[:, :d], p=2, dim=-1)
        pos_norm = F.normalize(pos_emb[:, :d], p=2, dim=-1)
        neg_norm = F.normalize(neg_emb[:, :d], p=2, dim=-1)

        sim_pos = torch.sum(q_norm * pos_norm, dim=-1) / temperature
        sim_neg = torch.sum(q_norm * neg_norm, dim=-1) / temperature

        # InfoNCE loss between positive and negative
        loss = F.softplus(sim_neg - sim_pos).mean()
        total_loss = total_loss + loss
    return total_loss / len(dims)


def evaluate_embeddings(model: SentenceTransformer, dataset: dict[str, Any]) -> dict[str, Any]:
    """Rank each frozen full candidate set at the deployed 384 dimensions."""
    docs = sorted(dataset["documents"], key=lambda row: row["document_id"])
    cases = dataset["cases"]
    doc_ids = [row["document_id"] for row in docs]
    doc_index = {identifier: index for index, identifier in enumerate(doc_ids)}
    model.eval()
    started = time.perf_counter()
    with torch.inference_mode():
        doc_vectors = model.encode([row["text"] for row in docs], batch_size=32, convert_to_tensor=True,
                                   normalize_embeddings=True, prompt="", show_progress_bar=False).float()
        query_vectors = model.encode([row["text"] for row in cases], batch_size=32, convert_to_tensor=True,
                                     normalize_embeddings=True, prompt="", show_progress_bar=False).float()
        if doc_vectors.shape[-1] != 384 or query_vectors.shape[-1] != 384:
            raise ValueError("embedding evaluation must match deployed 384 dimensions")
        similarity = (query_vectors @ doc_vectors.T).cpu().tolist()
    rankings = {}
    for i, case in enumerate(cases):
        candidates = case.get("candidate_document_ids", doc_ids)
        rankings[case["case_id"]] = sorted(candidates, key=lambda identifier: (-similarity[i][doc_index[identifier]], identifier))
    result = evaluate_rankings(dataset, rankings)
    result["evaluation_seconds"] = round(time.perf_counter() - started, 4)
    return result


def _validation_key(metrics: dict[str, Any]) -> tuple[float, float, float]:
    row = metrics["by_language"]["all"]
    return row["mrr"], row["hit_at_1"], row["recall_at_10"]


def _load_model(path: Path) -> SentenceTransformer:
    model = SentenceTransformer(str(path), device="cuda", local_files_only=True, trust_remote_code=False)
    if model.get_sentence_embedding_dimension() != 384:
        raise ValueError("selected model does not match deployed 384-dimensional BGE retrieval")
    model.max_seq_length = 512
    return model


def main() -> None:
    parser = argparse.ArgumentParser(description="Train a bi-encoder against independently curated retrieval partitions.")
    parser.add_argument("--method", choices=("full", "lora"), default="lora")
    parser.add_argument("--epochs", type=int, default=2)
    parser.add_argument("--batch-size", type=int, default=32)
    parser.add_argument("--base-model", type=Path, required=True, help="Existing local 384-dimension base snapshot")
    parser.add_argument("--train-triplets", type=Path, required=True, help="Curated explicit train JSONL; not runtime pseudo-label inbox")
    parser.add_argument("--validation", type=Path, required=True, help="Independent validation candidate corpus and qrels JSON")
    parser.add_argument("--holdout", type=Path, required=True, help="Independent final heldout candidate corpus and qrels JSON")
    parser.add_argument("--output-dir", type=Path, required=True, help="New research run directory; existing outputs never overwritten")
    args = parser.parse_args()
    if args.epochs < 1 or args.batch_size < 1:
        raise ValueError("epochs and batch-size must be positive")
    if args.output_dir.exists():
        raise ValueError("research output directory already exists")
    # Provenance and disjointness are checked before loading a model or writing artifacts.
    train, validation, holdout, dataset_report = load_partitions(args.train_triplets, args.validation, args.holdout)
    if not args.base_model.is_dir():
        raise ValueError("existing local base snapshot required")
    if not torch.cuda.is_available() or not torch.cuda.is_bf16_supported():
        raise RuntimeError("Optimized embedding training requires CUDA BF16 support")
    seed = 20261110
    random.seed(seed)
    torch.manual_seed(seed)
    torch.cuda.manual_seed_all(seed)
    torch.backends.cuda.matmul.allow_tf32 = True
    args.output_dir.mkdir(parents=True, exist_ok=False)
    model = _load_model(args.base_model)
    # Final holdout baseline is recorded but not used for model selection.
    baseline_validation = evaluate_embeddings(model, validation)
    baseline_holdout = evaluate_embeddings(model, holdout)
    (args.output_dir / "dataset_manifest.json").write_text(json.dumps(dataset_report, indent=2), encoding="utf-8")
    logger.info("Baseline validation MRR %.4f, hit@1 %.4f", *_validation_key(baseline_validation)[:2])
    if args.method == "lora":
        from peft import LoraConfig, TaskType, get_peft_model
        transformer = model[0]
        transformer.model = get_peft_model(transformer.auto_model, LoraConfig(
            r=8, lora_alpha=16, lora_dropout=0.05, bias="none", task_type=TaskType.FEATURE_EXTRACTION,
            target_modules=["query", "value"],
        ))
        del transformer
    loader = DataLoader(TripletDataset(train), batch_size=args.batch_size, shuffle=True, collate_fn=collate_triplets, pin_memory=True)
    trainable = {name: parameter for name, parameter in model.named_parameters() if parameter.requires_grad}
    parameter_count = sum(parameter.numel() for parameter in trainable.values())
    optimizer = torch.optim.AdamW(list(trainable.values()), lr=2e-5, weight_decay=0.01)
    best_key = None
    best_state = None
    best_epoch = 0
    validation_history = []
    started = time.perf_counter()
    for epoch in range(1, args.epochs + 1):
        model.train()
        for batch in loader:
            optimizer.zero_grad()
            texts = batch["query"] + batch["positive"] + batch["negative"]
            features = model.tokenize(texts)
            features = {key: value.to("cuda", non_blocking=True) for key, value in features.items()}
            with torch.autocast("cuda", dtype=torch.bfloat16):
                vectors = model(features)["sentence_embedding"].float()
            size = len(batch["query"])
            # Judged explicit negatives only. Optimize the full deployed vector,
            # not unconsumed truncations or implicit false in-batch negatives.
            loss = compute_matryoshka_loss(vectors[:size], vectors[size:2*size], vectors[2*size:], dims=(384,))
            loss.backward()
            torch.nn.utils.clip_grad_norm_(list(trainable.values()), max_norm=1.0)
            optimizer.step()
        measured = evaluate_embeddings(model, validation)
        key = _validation_key(measured)
        validation_history.append({"epoch": epoch, "metrics": measured["by_language"]})
        logger.info("Epoch %d validation MRR %.4f hit@1 %.4f", epoch, key[0], key[1])
        if best_key is None or key > best_key:
            best_key = key
            best_epoch = epoch
            best_state = {name: param.detach().cpu().clone() for name, param in trainable.items()}
    if best_state is None:
        raise RuntimeError("no validation checkpoint selected")
    with torch.no_grad():
        for name, param in trainable.items():
            param.copy_(best_state[name].to(param.device))
    if args.method == "lora":
        adapter = args.output_dir / "adapter"
        model[0].model.save_pretrained(adapter)
        model[0].tokenizer.save_pretrained(adapter)
        model[0].model = model[0].model.merge_and_unload()
    merged = args.output_dir / "merged_model"
    model.save(str(merged))
    # Assess the exact merged artifact reloaded from disk, not PEFT adapter state.
    del model, optimizer, trainable, best_state
    torch.cuda.empty_cache()
    deployed_candidate = _load_model(merged)
    candidate_validation = evaluate_embeddings(deployed_candidate, validation)
    candidate_holdout = evaluate_embeddings(deployed_candidate, holdout)
    report = {"model_name": "bge-small-en-v1.5-code", "base_model": str(args.base_model), "dataset": dataset_report,
              "training": {"method": args.method, "epochs": args.epochs, "selected_epoch": best_epoch,
                           "batch_size": args.batch_size, "learning_rate": 2e-5, "dimensions": 384,
                           "trainable_parameters": parameter_count, "candidate_path": str(merged),
                           "duration_seconds": round(time.perf_counter() - started, 2)},
              "validation": {"before": baseline_validation, "after_merged": candidate_validation, "history": validation_history},
              "holdout": {"before": baseline_holdout, "after_merged": candidate_holdout,
                          "comparison": compare_metrics(baseline_holdout, candidate_holdout)},
              "training_evidence": "validation selected checkpoint; final holdout never used in selection",
              "candidate_activation": False}
    (args.output_dir / "train_report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    logger.info("Merged candidate report: %s", args.output_dir / "train_report.json")
    print(json.dumps(report["holdout"]["comparison"], indent=2))


if __name__ == "__main__":
    main()
