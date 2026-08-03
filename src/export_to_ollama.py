"""Export the trained LoRA adapter to a locally served Ollama model.

Steps: load base + adapter -> merge -> save merged HF model -> convert
to GGUF f16 via llama.cpp's convert_hf_to_gguf.py -> write Modelfile ->
`ollama create` -> smoke-test generation.

Run after src/lora_finetune.py: python -m src.export_to_ollama
"""

import logging
import shutil
import subprocess
import sys
from pathlib import Path

from src.config import (
    FINETUNE_BASE_MODEL,
    LORA_OUTPUT_DIR,
    OLLAMA_NUM_PREDICT,
    OLLAMA_SUMMARIZER_MODEL,
)
from src.finetune_data_builder import SYSTEM_PROMPT

logger = logging.getLogger(__name__)

LLAMACPP_CONVERTER = Path("/tmp/llamacpp-clone/convert_hf_to_gguf.py")
# Git Bash /tmp maps to this Windows path for native processes.
LLAMACPP_CONVERTER_WIN = Path("C:/Users/HOME/AppData/Local/Temp/llamacpp-clone/convert_hf_to_gguf.py")


def merge_adapter(merged_dir: Path) -> None:
    import torch
    from peft import PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer

    adapter = LORA_OUTPUT_DIR / "adapter"
    logger.info("Merging adapter %s into base %s", adapter, FINETUNE_BASE_MODEL)
    base = AutoModelForCausalLM.from_pretrained(FINETUNE_BASE_MODEL, dtype=torch.float32)
    model = PeftModel.from_pretrained(base, str(adapter))
    merged = model.merge_and_unload()
    merged_dir.mkdir(parents=True, exist_ok=True)
    merged.save_pretrained(str(merged_dir))
    AutoTokenizer.from_pretrained(str(adapter)).save_pretrained(str(merged_dir))
    logger.info("Merged model saved -> %s", merged_dir)


def convert_to_gguf(merged_dir: Path, gguf_path: Path) -> None:
    converter = next(
        (p for p in (LLAMACPP_CONVERTER_WIN, LLAMACPP_CONVERTER) if p.is_file()), None
    )
    if converter is None:
        raise FileNotFoundError(
            "convert_hf_to_gguf.py not found — clone llama.cpp first "
            "(git clone --depth 1 https://github.com/ggml-org/llama.cpp)"
        )
    cmd = [
        sys.executable,
        str(converter),
        str(merged_dir),
        "--outfile",
        str(gguf_path),
        "--outtype",
        "f16",
    ]
    logger.info("Converting to GGUF: %s", " ".join(cmd))
    proc = subprocess.run(cmd, capture_output=True, timeout=1800)
    if proc.returncode != 0:
        raise RuntimeError(f"GGUF conversion failed:\n{proc.stderr.decode('utf-8', 'replace')[-2000:]}")
    logger.info("GGUF written -> %s (%.0f MB)", gguf_path, gguf_path.stat().st_size / 1e6)


def write_modelfile(gguf_path: Path) -> Path:
    """Modelfile with the Qwen2.5 ChatML TEMPLATE spelled out — without
    it Ollama feeds the raw prompt with no <|im_start|> structure and the
    model degenerates into incoherent output (observed, not theoretical)."""
    modelfile = LORA_OUTPUT_DIR / "Modelfile"
    system = SYSTEM_PROMPT.replace('"', '\\"')
    template = (
        'TEMPLATE """{{ if .System }}<|im_start|>system\n'
        "{{ .System }}<|im_end|>\n"
        "{{ end }}{{ if .Prompt }}<|im_start|>user\n"
        "{{ .Prompt }}<|im_end|>\n"
        "{{ end }}<|im_start|>assistant\n"
        '{{ .Response }}"""\n'
    )
    modelfile.write_text(
        f"FROM ./{gguf_path.name}\n"
        + template
        + f'SYSTEM "{system}"\n'
        + "PARAMETER temperature 0\n"
        + f"PARAMETER num_predict {OLLAMA_NUM_PREDICT}\n"
        + 'PARAMETER stop "<|im_end|>"\n',
        encoding="utf-8",
    )
    return modelfile


def create_and_smoke_test(modelfile: Path) -> str:
    subprocess.run(
        ["ollama", "create", OLLAMA_SUMMARIZER_MODEL, "-f", str(modelfile)],
        check=True,
        capture_output=True,
        timeout=600,
        cwd=str(LORA_OUTPUT_DIR),
    )
    logger.info("ollama create %s OK", OLLAMA_SUMMARIZER_MODEL)
    probe = (
        "INCIDENT smoke\nRANKED ALERTS (top candidates first):\n"
        "  #1 checkoutservice score=0.810 (emb=0.40 ts=0.90 graph=0.95)\n"
        "RANKER CONFIDENCE SIGNALS:\n  confidence_margin=0.390\n"
        "  low_confidence=False\n  dominant_signal_is_unreliable_embedding=False\n"
        "  reason: clear margin"
    )
    out = subprocess.run(
        ["ollama", "run", OLLAMA_SUMMARIZER_MODEL],
        input=probe.encode("utf-8"),
        capture_output=True,
        timeout=600,
    )
    text = out.stdout.decode("utf-8", "replace").strip()
    if not text:
        raise RuntimeError(f"empty generation from Ollama: {out.stderr.decode('utf-8', 'replace')[-500:]}")
    return text


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    merged_dir = LORA_OUTPUT_DIR / "merged"
    gguf_path = LORA_OUTPUT_DIR / "incident-summarizer-f16.gguf"

    merge_adapter(merged_dir)
    convert_to_gguf(merged_dir, gguf_path)
    modelfile = write_modelfile(gguf_path)
    sample = create_and_smoke_test(modelfile)
    # Merged HF dir no longer needed once GGUF exists (saves ~2GB disk).
    shutil.rmtree(merged_dir, ignore_errors=True)

    print("=" * 70)
    print("ollama export summary")
    print("=" * 70)
    print(f"  model      : {OLLAMA_SUMMARIZER_MODEL}")
    print(f"  gguf       : {gguf_path}")
    print(f"  modelfile  : {modelfile}")
    print(f"  smoke test : {sample[:300]}")


if __name__ == "__main__":
    main()
