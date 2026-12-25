"""QLoRA training loop of the Colab pilot (docs/plans/finetune-gemma-colab-pilot.md). Offline, never used by the app.

Needs torch and peft, which Colab has; they are not dependencies of this project. `build_notebook.py` copies this file
unchanged into the notebook.

A plain loop instead of TRL's SFTTrainer, for three reasons:
- the prompt tokens must be exactly what `llama-server --jinja` sends at inference, so the model's own chat template is
  used and only the reply (with its end-of-turn token) is learned;
- logits are computed for the reply tokens only (`logits_to_keep`): a full 2,500 x 262,144 logits matrix would not fit
  next to the model on a 16 GB T4;
- the loop stops on a non-finite loss or gradient. Gemma 4 trains in float32 on a T4 (no bf16, and float16 overflows).
"""
from __future__ import annotations

import math
import random
from contextlib import nullcontext
from pathlib import Path

import torch
import torch.nn.functional as F
from peft import get_peft_model_state_dict, set_peft_model_state_dict

END_OF_TURN = "<turn|>"
MAX_SKIPPED_IN_A_ROW = 5


def chat_prompt(processor, prompt: str) -> str:
    """The text `llama-server` builds from one user message with `enable_thinking: false`, with exactly one leading
    <bos> whether or not the template writes it."""
    text = processor.apply_chat_template([{"role": "user", "content": prompt}], tokenize=False,
                                         add_generation_prompt=True, enable_thinking=False)
    bos = getattr(processor, "tokenizer", processor).bos_token
    return bos + text.removeprefix(bos)


def encode(processor, sample: dict) -> dict:
    """Token ids of one sample and the number of reply tokens at their end. `chat_prompt` already wrote <bos>."""
    tokenizer = getattr(processor, "tokenizer", processor)
    prompt = tokenizer(chat_prompt(processor, sample["prompt"]), add_special_tokens=False)["input_ids"]
    reply = tokenizer(sample["completion"].strip() + END_OF_TURN, add_special_tokens=False)["input_ids"]
    if prompt.count(tokenizer.bos_token_id) != 1:
        raise ValueError("the prompt must hold exactly one <bos>")
    if reply[-1] != tokenizer.convert_tokens_to_ids(END_OF_TURN):
        raise ValueError(f"{END_OF_TURN} is not one token of this tokenizer")
    return {"input_ids": prompt + reply, "reply_tokens": len(reply)}


def reply_loss(model, example: dict) -> torch.Tensor:
    """Mean cross-entropy of the reply tokens."""
    ids = torch.tensor([example["input_ids"]], device=next(model.parameters()).device)
    n = example["reply_tokens"]
    logits = model(input_ids=ids, attention_mask=torch.ones_like(ids), logits_to_keep=n + 1).logits
    if logits.shape[1] != n + 1:
        raise RuntimeError(f"logits_to_keep was ignored: {logits.shape[1]} positions instead of {n + 1}")
    return F.cross_entropy(logits[0, :-1].float(), ids[0, -n:])


def _autocast(fp16: bool):
    return torch.autocast("cuda", dtype=torch.float16) if fp16 else nullcontext()


@torch.no_grad()
def mean_loss(model, examples: list[dict], fp16: bool) -> float:
    was_training = model.training
    model.eval()
    with _autocast(fp16):
        losses = [reply_loss(model, example).item() for example in examples]
    model.train(was_training)
    return sum(losses) / len(losses)


def _learning_rate(step: int, total: int, peak: float) -> float:
    warmup = max(1, round(total * 0.1))
    if step < warmup:
        return peak * (step + 1) / warmup
    return peak * 0.5 * (1 + math.cos(math.pi * (step - warmup) / max(1, total - warmup)))


def train(model, examples: list[dict], validation: list[dict], checkpoint: Path, *, epochs: int, accumulation: int,
          learning_rate: float, fp16: bool, eval_every: int, seed: int = 42, log=print) -> list[dict]:
    """Trains the LoRA parameters of `model`; returns the log. Continues from `checkpoint` when the file exists."""
    parameters = [p for p in model.parameters() if p.requires_grad]
    optimizer = torch.optim.AdamW(parameters, lr=learning_rate, weight_decay=0.01)
    scaler = torch.amp.GradScaler("cuda", enabled=fp16)
    order = [i for epoch in range(epochs) for i in random.Random(seed + epoch).sample(range(len(examples)),
                                                                                    len(examples))]
    batches = [order[i:i + accumulation] for i in range(0, len(order), accumulation)]
    history, first = [], 0
    if checkpoint.is_file():
        state = torch.load(checkpoint, map_location="cpu", weights_only=True)
        if state["total_steps"] != len(batches):
            raise ValueError(f"{checkpoint} belongs to a run of {state['total_steps']} steps, not {len(batches)}; "
                             "delete it to start again")
        set_peft_model_state_dict(model, state["adapter"])
        optimizer.load_state_dict(state["optimizer"])
        scaler.load_state_dict(state["scaler"])
        history, first = state["history"], state["step"]
        log(f"resumed after step {first}/{len(batches)}")

    model.train()
    skipped = 0
    for step in range(first, len(batches)):
        for group in optimizer.param_groups:
            group["lr"] = _learning_rate(step, len(batches), learning_rate)
        total = 0.0
        for index in batches[step]:
            with _autocast(fp16):
                loss = reply_loss(model, examples[index]) / len(batches[step])
            if not torch.isfinite(loss):
                raise FloatingPointError(f"step {step + 1}, sample {index}: loss is {loss.item()} (fp16 overflow?)")
            scaler.scale(loss).backward()
            total += loss.item()
        scaler.unscale_(optimizer)
        norm = torch.nn.utils.clip_grad_norm_(parameters, 1.0).item()
        # The scaler lowers its scale after an overflow, so a few skipped steps at the start are normal.
        skipped = 0 if math.isfinite(norm) else skipped + 1
        if skipped >= MAX_SKIPPED_IN_A_ROW or (skipped and not fp16):
            raise FloatingPointError(f"step {step + 1}: gradients are not finite {skipped} times in a row")
        scaler.step(optimizer)
        scaler.update()
        optimizer.zero_grad(set_to_none=True)
        entry = {"step": step + 1, "loss": round(total, 4), "grad_norm": round(norm, 4) if skipped == 0 else None}
        done = step + 1 == len(batches)
        if (step + 1) % eval_every == 0 or done:
            entry["val_loss"] = round(mean_loss(model, validation, fp16), 4)
        history.append(entry)
        log(f"{entry}  ({len(batches)} steps)")
        if "val_loss" in entry:
            checkpoint.parent.mkdir(parents=True, exist_ok=True)
            partial = checkpoint.with_suffix(".tmp")
            torch.save({"adapter": get_peft_model_state_dict(model), "optimizer": optimizer.state_dict(),
                        "scaler": scaler.state_dict(), "history": history, "step": step + 1,
                        "total_steps": len(batches)}, partial)
            partial.replace(checkpoint)
    return history


@torch.no_grad()
def generate(model, processor, prompts: list[str], max_new_tokens: int, batch_size: int) -> list[str]:
    """Greedy replies, in the order of `prompts`."""
    tokenizer = getattr(processor, "tokenizer", processor)
    device = next(model.parameters()).device
    replies = []
    for start in range(0, len(prompts), batch_size):
        texts = [chat_prompt(processor, prompt) for prompt in prompts[start:start + batch_size]]
        batch = tokenizer(texts, add_special_tokens=False, padding=True, padding_side="left",
                          return_tensors="pt").to(device)
        output = model.generate(**batch, max_new_tokens=max_new_tokens, do_sample=False, use_cache=True)
        replies.extend(tokenizer.batch_decode(output[:, batch["input_ids"].shape[1]:], skip_special_tokens=True))
    return [reply.strip() for reply in replies]
