"""Inference for the fine-tuned incident summarizer.

Two paths:
- transformers + PEFT adapter (used by the rubric eval — identical fp32
  precision to the zero-shot baseline, so the comparison isolates
  fine-tuning, not quantization)
- Ollama serving of the merged GGUF model (the production path; its
  loading + generation is verified by test_summarizer_inference.py)
"""

import json
import logging
import re
from functools import lru_cache

from src.config import (
    FINETUNE_BASE_MODEL,
    LORA_OUTPUT_DIR,
    OLLAMA_SUMMARIZER_MODEL,
)
from src.finetune_data_builder import SYSTEM_PROMPT

logger = logging.getLogger(__name__)

SUMMARY_KEYS = ("what_broke", "blast_radius", "suggested_next_action", "confidence_framing")
_JSON_PATTERN = re.compile(r"\{.*\}", re.DOTALL)


def parse_summary_json(text: str) -> dict:
    """Extract the FIRST complete JSON object from model output via
    raw_decode (trailing repetition/junk after the object is ignored —
    a greedy first-{-to-last-} regex would unfairly fail outputs that
    contain a valid object followed by extra text). Missing keys are
    filled with "" (counted against completeness by the rubric — never
    silently invented)."""
    start = text.find("{")
    if start == -1:
        return {k: "" for k in SUMMARY_KEYS} | {"_parse_error": "no JSON object in output"}
    repaired = False
    try:
        data, _ = json.JSONDecoder().raw_decode(text[start:])
    except json.JSONDecodeError:
        # Small-model delimiter slip observed in practice: '"; "' between
        # fields instead of '", "'. Repair ONLY that pattern and retry;
        # the repair is flagged in the output, never silent.
        fixed = re.sub(r'";\s*"', '", "', text[start:])
        try:
            data, _ = json.JSONDecoder().raw_decode(fixed)
            repaired = True
        except json.JSONDecodeError as e:
            return {k: "" for k in SUMMARY_KEYS} | {"_parse_error": f"invalid JSON: {e}"}
    if not isinstance(data, dict):
        return {k: "" for k in SUMMARY_KEYS} | {"_parse_error": "JSON value is not an object"}
    result = {k: str(data.get(k, "")) for k in SUMMARY_KEYS}
    if repaired:
        result["_repaired"] = "delimiter slip ('\"; \"') fixed before parse"
    return result


@lru_cache(maxsize=2)
def _load_finetuned(adapter_dir: str | None = None):
    import torch
    from peft import PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer

    adapter = adapter_dir or str(LORA_OUTPUT_DIR / "adapter")
    tokenizer = AutoTokenizer.from_pretrained(adapter)
    base = AutoModelForCausalLM.from_pretrained(FINETUNE_BASE_MODEL, torch_dtype=torch.float32)
    model = PeftModel.from_pretrained(base, adapter)
    model.eval()
    return tokenizer, model


def generate_finetuned_summary(
    input_text: str,
    max_new_tokens: int = 300,
    adapter_dir: str | None = None,
) -> dict:
    """Generate via a LoRA-adapted model (transformers path, greedy —
    deterministic for the eval). adapter_dir defaults to the Phase 4 v1
    adapter; Phase 4b passes the v2 directory."""
    import torch

    tokenizer, model = _load_finetuned(adapter_dir)
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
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


def generate_via_ollama(
    input_text: str,
    model_name: str = OLLAMA_SUMMARIZER_MODEL,
    timeout_s: int = 300,
    force_json: bool = False,
) -> dict:
    """Generate through the locally served Ollama model (production path).

    Uses the REST API — piping `ollama run` through a Windows console
    interleaves ANSI control sequences into captured stdout. The system
    prompt comes from the Modelfile; only the user input is sent.

    `force_json` exists because that Modelfile guarantee holds only for the
    fine-tuned `incident-summarizer`, whose SYSTEM block carries the
    "produce a JSON object with keys …" instruction. A stock model such as
    `llama3.2:3b` has no Modelfile and is therefore never told the output
    contract, so its prose was being parsed as JSON and recorded as
    `_parse_error`. Callers using a model without that system prompt must
    pass force_json=True, which sets Ollama's structured-output mode and
    appends the key contract explicitly. The fine-tuned path is unchanged
    and still relies on its Modelfile, so Phase 4/4b results are unaffected.
    """
    import requests

    prompt = input_text
    payload: dict = {"model": model_name, "prompt": prompt, "stream": False}
    if force_json:
        payload["prompt"] = (
            f"{input_text}\n\n"
            "Respond with ONLY a JSON object, no prose, with exactly these keys: "
            + ", ".join(f'"{k}"' for k in SUMMARY_KEYS)
            + ". Every value must be a string."
        )
        payload["format"] = "json"

    resp = requests.post(
        "http://localhost:11434/api/generate",
        json=payload,
        timeout=timeout_s,
    )
    resp.raise_for_status()
    return parse_summary_json(resp.json()["response"])
