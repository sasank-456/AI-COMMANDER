"""Zero-shot baseline: the identical base model, no fine-tuning.

Fairness rules: same base weights, same fp32 precision, same system
prompt content (including the confidence signals — the baseline receives
the same information, it just wasn't trained on how to use it), same
greedy decoding, same JSON parser.
"""

import logging
from functools import lru_cache

from src.config import FINETUNE_BASE_MODEL
from src.finetune_data_builder import SYSTEM_PROMPT
from src.summarizer_inference import parse_summary_json

logger = logging.getLogger(__name__)

# The baseline gets an expanded instruction (few-shot-style field spec)
# because it never saw training examples — this is the strongest
# reasonable zero-shot prompt, not a strawman.
ZERO_SHOT_INSTRUCTION = (
    SYSTEM_PROMPT
    + "\nRespond with ONLY the JSON object. Example shape: "
    '{"what_broke": "<service> — <fault> (why ranked #1)", '
    '"blast_radius": "<N> services alerting: <list>", '
    '"suggested_next_action": "<concrete action on the top candidate>", '
    '"confidence_framing": "<hedge if low_confidence or unreliable flags are true>"}'
)


@lru_cache(maxsize=1)
def _load_base():
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(FINETUNE_BASE_MODEL)
    model = AutoModelForCausalLM.from_pretrained(FINETUNE_BASE_MODEL, torch_dtype=torch.float32)
    model.eval()
    return tokenizer, model


def generate_zero_shot_summary(
    input_text: str,
    base_model_name: str = FINETUNE_BASE_MODEL,
    max_new_tokens: int = 300,
) -> dict:
    """Prompt the un-fine-tuned base model; parse the same structured shape."""
    import torch

    if base_model_name != FINETUNE_BASE_MODEL:
        raise ValueError(
            "zero-shot baseline must use the identical base model for a fair comparison"
        )
    tokenizer, model = _load_base()
    messages = [
        {"role": "system", "content": ZERO_SHOT_INSTRUCTION},
        {"role": "user", "content": input_text},
    ]
    enc = tokenizer.apply_chat_template(
        messages,
        tokenize=True,
        add_generation_prompt=True,
        return_tensors="pt",
        return_dict=True,
    )
    with torch.no_grad():
        out = model.generate(
            input_ids=enc["input_ids"],
            attention_mask=enc["attention_mask"],
            max_new_tokens=max_new_tokens,
            do_sample=False,
            pad_token_id=tokenizer.eos_token_id,
        )
    text = tokenizer.decode(out[0][enc["input_ids"].shape[1] :], skip_special_tokens=True)
    parsed = parse_summary_json(text)
    parsed["_raw"] = text
    return parsed
