"""LoRA fine-tuning of the incident summarizer (HuggingFace PEFT, local CPU).

Loss is computed on the assistant completion only (prompt tokens masked
to -100) — the model learns to produce the summary JSON, not to imitate
the input. Training time is measured and written back into
docs/finetune_model_choice.md next to the pre-training estimate.
"""

import json
import logging
import platform
import time
from pathlib import Path

from src.config import (
    CPU_TRAINING_BUDGET_HOURS,
    FINETUNE_BASE_MODEL,
    FINETUNE_MODEL_CHOICE_MD,
    FINETUNE_TRAIN_JSONL,
    FINETUNE_VAL_JSONL,
    LORA_ALPHA,
    LORA_BATCH_SIZE,
    LORA_EPOCHS,
    LORA_GRAD_ACCUM,
    LORA_LEARNING_RATE,
    LORA_MAX_SEQ_LEN,
    LORA_OUTPUT_DIR,
    LORA_RANK,
    LORA_TARGET_MODULES,
)

logger = logging.getLogger(__name__)


def _load_examples(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f]


def _plain_ids(encoded) -> list[int]:
    """apply_chat_template returns (depending on tokenizers/transformers
    version) a plain list, a tokenizers.Encoding, or a BatchEncoding dict,
    possibly with a batch dimension; datasets' arrow writer needs plain
    int lists."""
    if hasattr(encoded, "ids"):
        return list(encoded.ids)
    if hasattr(encoded, "keys"):
        encoded = encoded["input_ids"]
    if encoded and isinstance(encoded[0], (list, tuple)):
        encoded = encoded[0]
    return [int(t) for t in encoded]


def _tokenize_masked(example: dict, tokenizer, max_len: int) -> dict:
    """Chat-template tokenization with prompt tokens masked out of loss."""
    messages = example["messages"]
    prompt_ids = _plain_ids(
        tokenizer.apply_chat_template(messages[:-1], tokenize=True, add_generation_prompt=True)
    )
    full_ids = _plain_ids(tokenizer.apply_chat_template(messages, tokenize=True))
    full_ids = full_ids[:max_len]
    labels = list(full_ids)
    for i in range(min(len(prompt_ids), len(labels))):
        labels[i] = -100
    return {
        "input_ids": full_ids,
        "attention_mask": [1] * len(full_ids),
        "labels": labels,
    }


def train_lora_adapter(
    base_model_name: str = FINETUNE_BASE_MODEL,
    train_path: str = str(FINETUNE_TRAIN_JSONL),
    val_path: str = str(FINETUNE_VAL_JSONL),
    output_dir: str = str(LORA_OUTPUT_DIR),
    lora_rank: int = LORA_RANK,
    lora_alpha: int = LORA_ALPHA,
    target_modules: list[str] | None = None,
    num_epochs: int = LORA_EPOCHS,
    learning_rate: float = LORA_LEARNING_RATE,
) -> dict:
    """Run LoRA fine-tuning; returns measured losses, time, hardware.

    target_modules defaults to attention projections (q/k/v/o) — the
    standard LoRA placement that captures instruction-following behavior
    at minimal parameter cost; MLP modules were left out to keep CPU
    training inside the time budget.
    """
    import torch
    from datasets import Dataset
    from peft import LoraConfig, get_peft_model
    from transformers import (
        AutoModelForCausalLM,
        AutoTokenizer,
        DataCollatorForSeq2Seq,
        Trainer,
        TrainingArguments,
    )

    if target_modules is None:
        target_modules = LORA_TARGET_MODULES

    tokenizer = AutoTokenizer.from_pretrained(base_model_name)
    model = AutoModelForCausalLM.from_pretrained(base_model_name, torch_dtype=torch.float32)
    peft_config = LoraConfig(
        r=lora_rank,
        lora_alpha=lora_alpha,
        target_modules=target_modules,
        lora_dropout=0.05,
        task_type="CAUSAL_LM",
    )
    model = get_peft_model(model, peft_config)
    model.print_trainable_parameters()
    # Gradient checkpointing discards intermediate activations; with all
    # base weights frozen the checkpointed graph has no grad-requiring
    # inputs unless embeddings are told to require them.
    model.enable_input_require_grads()

    train_ds = Dataset.from_list(
        [_tokenize_masked(e, tokenizer, LORA_MAX_SEQ_LEN) for e in _load_examples(train_path)]
    )
    val_ds = Dataset.from_list(
        [_tokenize_masked(e, tokenizer, LORA_MAX_SEQ_LEN) for e in _load_examples(val_path)]
    )

    from src.config import LORA_GRADIENT_CHECKPOINTING

    args = TrainingArguments(
        output_dir=output_dir,
        num_train_epochs=num_epochs,
        per_device_train_batch_size=LORA_BATCH_SIZE,
        gradient_accumulation_steps=LORA_GRAD_ACCUM,
        learning_rate=learning_rate,
        gradient_checkpointing=LORA_GRADIENT_CHECKPOINTING,
        gradient_checkpointing_kwargs={"use_reentrant": False},
        logging_strategy="epoch",
        eval_strategy="epoch",
        save_strategy="epoch",
        save_total_limit=1,
        report_to=[],
        seed=42,
        use_cpu=not torch.cuda.is_available(),
    )
    collator = DataCollatorForSeq2Seq(tokenizer, padding=True, label_pad_token_id=-100)
    trainer = Trainer(
        model=model,
        args=args,
        train_dataset=train_ds,
        eval_dataset=val_ds,
        data_collator=collator,
    )

    hardware = f"CPU ({platform.processor() or platform.machine()})" if not torch.cuda.is_available() else torch.cuda.get_device_name(0)
    logger.info("Training on %s — budget %dh", hardware, CPU_TRAINING_BUDGET_HOURS)

    t0 = time.perf_counter()
    trainer.train()
    elapsed = time.perf_counter() - t0

    train_losses, val_losses = [], []
    for entry in trainer.state.log_history:
        if "loss" in entry and "epoch" in entry:
            train_losses.append(round(entry["loss"], 4))
        if "eval_loss" in entry:
            val_losses.append(round(entry["eval_loss"], 4))

    adapter_path = str(Path(output_dir) / "adapter")
    trainer.save_model(adapter_path)
    tokenizer.save_pretrained(adapter_path)

    result = {
        "train_loss_by_epoch": train_losses,
        "val_loss_by_epoch": val_losses,
        "training_time_seconds": elapsed,
        "hardware_used": hardware,
        "final_adapter_path": adapter_path,
    }
    (Path(output_dir) / "training_result.json").write_text(json.dumps(result, indent=2))

    # Write the measured time back into the model-choice doc.
    doc = FINETUNE_MODEL_CHOICE_MD.read_text(encoding="utf-8")
    actual_line = (
        f"- **Actual: {elapsed / 60:.1f} minutes** ({elapsed:.0f}s wall clock, {hardware}; "
        f"train loss by epoch {train_losses}, val loss {val_losses})"
    )
    marker = "- **Actual: [TO BE FILLED"
    if marker in doc:
        head = doc[: doc.index(marker)]
        FINETUNE_MODEL_CHOICE_MD.write_text(head + actual_line + "\n", encoding="utf-8")
    if elapsed > CPU_TRAINING_BUDGET_HOURS * 3600:
        logger.warning(
            "Training exceeded the %dh budget (%.1fh) — documented in results.",
            CPU_TRAINING_BUDGET_HOURS,
            elapsed / 3600,
        )
    return result


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    result = train_lora_adapter()
    print("=" * 70)
    print("lora training summary")
    print("=" * 70)
    for k, v in result.items():
        print(f"  {k}: {v}")
