"""Writes notebooks/finetune/gemma4_e2b_qlora_pilot.ipynb, the self-contained Colab notebook of the fine-tuning pilot.

    python scripts/finetune/build_notebook.py

The notebook embeds sft_data.py, sft_train.py and config/prompts/answer_v3.md, so Colab needs no access to the
repository. Edit those files or the cells below, never the notebook; a unit test checks that they are in sync.
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NOTEBOOK = ROOT / "notebooks" / "finetune" / "gemma4_e2b_qlora_pilot.ipynb"

INTRO = """# Gemma 4 E2B: QLoRA pilot trên Colab T4

Mục đích: **kiểm tra pipeline** (dữ liệu → train → GGUF), chưa phải để ra model tốt hơn. App vẫn chạy CPU.

**Cách chạy:** Runtime → Change runtime type → **T4 GPU**, rồi chạy từng cell từ trên xuống.

- Mọi kết quả nằm trong `DRIVE_DIR` (cell 1). Bị ngắt giữa chừng thì chạy lại từ đầu: phần đã xong được bỏ qua.
- Bước 3 (teacher) và bước 4 (student) dùng chung GPU. Hết VRAM thì Runtime → Restart session rồi chạy lại từ cell 1.
- Không cần API key hay token."""

CONFIG = '''# 1. Cấu hình
DRIVE_DIR = "/content/drive/MyDrive/rag-finetune/pilot-1"  # nơi lưu dữ liệu, checkpoint, GGUF (cần khoảng 5 GB)

STUDENT = "unsloth/gemma-4-E2B-it"
TEACHER = "unsloth/gemma-4-E4B-it"   # Apache 2.0, vừa T4 ở 4-bit
UNSLOTH_VERSION = "2026.12.16"

# (ngôn ngữ tài liệu, ngôn ngữ câu hỏi): số mẫu trả lời được, số mẫu không đủ thông tin
TARGETS = {("vi", "vi"): (35, 11), ("en", "en"): (30, 10), ("en", "vi"): (26, 8), ("vi", "en"): (9, 3)}  # 132 mẫu
VAL_SHARE = 0.1
MAX_TOKENS = 4096        # bằng -c của llama-server
LORA_RANK, EPOCHS, ACCUMULATION, LEARNING_RATE = 16, 2, 8, 1e-4
SEED = 42'''

INSTALL = '''# 2. Cài đặt, Drive, GPU
%pip install -q "unsloth=={UNSLOTH_VERSION}"
import json, os, random, subprocess, sys
from pathlib import Path
import unsloth  # phải import trước transformers
import torch
from google.colab import drive

drive.mount("/content/drive")
OUT = Path(DRIVE_DIR)
OUT.mkdir(parents=True, exist_ok=True)
assert torch.cuda.is_available(), "Chưa có GPU: Runtime > Change runtime type > T4 GPU"
print(torch.cuda.get_device_name(0), f"{torch.cuda.get_device_properties(0).total_memory / 2**30:.1f} GB")
FP16 = False  # Gemma 4 bị NaN gradient với float16 và T4 không có bf16: Unsloth nạp model ở float32, train cũng vậy
(OUT / "versions.txt").write_text(subprocess.run([sys.executable, "-m", "pip", "freeze"], capture_output=True,
                                                 text=True).stdout)'''

MODULES = '''# 2b. Nạp code chung
sys.path.insert(0, "/content")
import sft_data as D
import sft_train as T
TEMPLATE = Path("/content/answer_v3.md").read_text(encoding="utf-8")

def read_jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

def write_jsonl(path, rows):
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\\n" for row in rows), encoding="utf-8")

def free_gpu():
    import gc
    gc.collect()
    torch.cuda.empty_cache()'''

DATA = '''# 3. Tạo dữ liệu: Wikipedia (CC BY-SA) + teacher. Mỗi bài viết cho tối đa một mẫu.
from collections import Counter
from datasets import load_dataset
from unsloth import FastModel

SAMPLES = OUT / "samples.jsonl"
BATCH = 4
samples = read_jsonl(SAMPLES) if SAMPLES.exists() else []
first = len(samples)
used = {s["document"] for s in samples}
count = Counter((s["passage_language"], s["language"], s["kind"]) for s in samples)
dropped = Counter()
REJECTED = OUT / "rejected.jsonl"  # câu trả lời thô bị loại, để tìm nguyên nhân
tried = 0

def reject(problems, reply):
    dropped.update(problems)
    with REJECTED.open("a", encoding="utf-8") as file:
        file.write(json.dumps({"problems": problems, "reply": reply}, ensure_ascii=False) + "\\n")

def stop_if_too_many_rejected(made):
    # Dừng sớm thay vì đốt hết giờ GPU khi dữ liệu hỏng hàng loạt.
    if tried >= 40 and made < 0.2 * tried:
        last = read_jsonl(REJECTED)[-1]
        raise RuntimeError(f"Chỉ {made}/{tried} mẫu đạt: {dict(dropped)}. Mẫu bị loại gần nhất ({last['problems']}):\\n{last['reply'][:1500]}")

def missing(pair):
    answerable, insufficient = TARGETS[pair]
    return answerable - count[(*pair, "answerable")], insufficient - count[(*pair, "insufficient")]

def articles(language):
    rows = load_dataset("wikimedia/wikipedia", f"20231101.{language}", split="train", streaming=True)
    for row in rows.shuffle(seed=SEED, buffer_size=5000):
        passages = D.split_article(row["title"], row["text"])
        if len(passages) >= 7 and row["title"] not in used:
            used.add(row["title"])
            yield passages

if any(max(missing(pair)) > 0 for pair in TARGETS):
    teacher, teacher_processor = FastModel.from_pretrained(TEACHER, max_seq_length=MAX_TOKENS, load_in_4bit=True)
    FastModel.for_inference(teacher)
    streams = {language: articles(language) for language in ("vi", "en")}
    for pair in TARGETS:
        passage_language, question_language = pair
        rng = random.Random(f"{SEED}-{pair}-{len(samples)}")
        while max(missing(pair)) > 0:
            jobs = []
            for _ in range(BATCH):
                passages, others = next(streams[passage_language]), next(streams[passage_language])
                start = rng.randrange(len(passages) - 1)
                golds = passages[start:start + rng.choice([1, 1, 2])]
                same = [p for p in passages if p not in golds]
                rng.shuffle(same)
                # Đủ mẫu trả lời được thì chỉ tạo mẫu từ chối, và ngược lại.
                need_answerable, need_insufficient = missing(pair)
                kind = "answerable" if rng.random() * (max(need_answerable, 0) + max(need_insufficient, 0)) < need_answerable else "insufficient"
                # Mẫu từ chối: toàn đoạn cùng bài, là loại nhiễu khó nhất.
                distractors = same[:D.TOP_K] if kind == "insufficient" else [*same[:2], *rng.sample(others, 3)]
                jobs.append((kind, golds, distractors))
            replies = T.generate(teacher, teacher_processor,
                                 [D.teacher_prompt(golds, question_language) for _, golds, _ in jobs], 700, BATCH)
            tried += len(jobs)
            checked = []
            for (kind, golds, distractors), reply in zip(jobs, replies):
                data = D.parse_teacher(reply)
                problems = ["json"] if data is None else D.answer_problems(data, golds, question_language)
                if problems:
                    reject(problems, reply)
                else:
                    checked.append((kind, golds, distractors, data))
            if not checked:
                stop_if_too_many_rejected(len(samples) - first)
                continue
            # Teacher chấm lại: đáp án có đủ và đúng nguồn không; mẫu từ chối có thật sự thiếu thông tin không.
            verdicts = T.generate(teacher, teacher_processor, [
                D.verifier_prompt(data["question"], golds, data["answer"]) if kind == "answerable"
                else D.verifier_prompt(data["question"], distractors, None)
                for kind, golds, distractors, data in checked], 5, BATCH)
            for (kind, golds, distractors, data), verdict in zip(checked, verdicts):
                if D.parse_verdict(verdict) is not (kind == "answerable"):
                    reject(["verifier_" + kind], json.dumps(data, ensure_ascii=False))
                    continue
                if kind == "answerable":
                    sample = D.answerable_sample(TEMPLATE, data, question_language, golds, distractors, rng)
                else:
                    note = T.generate(teacher, teacher_processor, [D.note_prompt(data["question"], question_language)], 120, 1)[0]
                    if not D.note_ok(note, question_language):
                        reject(["note"], note)
                        continue
                    sample = D.insufficient_sample(TEMPLATE, data, note, question_language, distractors, golds[0].document_name)
                key = (*pair, kind)
                if count[key] >= TARGETS[pair][kind == "insufficient"]:
                    continue
                count[key] += 1
                sample["passage_language"] = passage_language
                samples.append(sample)
                with SAMPLES.open("a", encoding="utf-8") as file:
                    file.write(json.dumps(sample, ensure_ascii=False) + "\\n")
            stop_if_too_many_rejected(len(samples) - first)
            print(f"{len(samples)} mẫu, bị loại: {dict(dropped)}")
    del teacher, teacher_processor
    free_gpu()
print(dict(count))'''

INSPECT = '''# 3b. Chia train/val theo bài viết. ĐỌC các mẫu này trước khi train: dữ liệu sai thì model sẽ tệ hơn bản gốc.
train_set, val_set = D.split_by_document(samples, VAL_SHARE, SEED)
write_jsonl(OUT / "train.jsonl", train_set)
write_jsonl(OUT / "val.jsonl", val_set)
print(len(train_set), "train,", len(val_set), "val")
for s in random.Random(SEED).sample(samples, 6):
    print("=" * 100, f"\\n[{s['kind']}, tài liệu {s['passage_language']}] {s['document']}\\nQ: {s['question']}\\nA: {s['completion']}")'''

STUDENT = '''# 4. Student + LoRA. Dùng chat template gốc của model: KHÔNG gọi get_chat_template.
from unsloth import FastModel
model, processor = FastModel.from_pretrained(STUDENT, max_seq_length=MAX_TOKENS, load_in_4bit=True)
model = FastModel.get_peft_model(
    model, r=LORA_RANK, lora_alpha=LORA_RANK, lora_dropout=0, bias="none", random_state=SEED,
    finetune_vision_layers=False, finetune_language_layers=True, finetune_attention_modules=True, finetune_mlp_modules=True,
    use_gradient_checkpointing="unsloth")

def encode_all(rows):
    encoded = [T.encode(processor, row) for row in rows]
    kept = [e for e in encoded if len(e["input_ids"]) <= MAX_TOKENS]
    print(f"{len(kept)}/{len(rows)} mẫu, dài nhất {max(len(e['input_ids']) for e in kept)} token")
    return kept

train_ids, val_ids = encode_all(train_set), encode_all(val_set)
print(repr(T.chat_prompt(processor, "PROMPT")))  # phần đầu mà llama-server cũng phải tạo ra, so ở bước 7'''

BASELINE = '''# 5. Trước khi train: câu trả lời gốc, và kiểm tra forward lúc train khớp với lúc sinh
FastModel.for_inference(model)
val_prompts = [s["prompt"] for s in val_set]
before = T.generate(model, processor, val_prompts, 512, 4)
FastModel.for_training(model)
own = T.encode(processor, {"prompt": val_prompts[0], "completion": before[0]})
with torch.no_grad():
    own_loss = T.reply_loss(model, own).item()
print("loss trên chính câu trả lời của model:", round(own_loss, 3))
# Lỗi use_cache=False của Gemma 4 E2B/E4B làm forward lúc train ra rác; khi đó loss này rất cao.
assert own_loss < 1.0, "Forward lúc train không khớp lúc sinh. Cập nhật unsloth, đừng train tiếp."
print(json.dumps(D.format_metrics(val_set, before), indent=2))'''

TRAIN = '''# 6. Train. Dừng ngay nếu loss NaN; checkpoint ở Drive nên chạy lại cell này sẽ tiếp tục.
val_loss_before = T.mean_loss(model, val_ids, FP16)
print("val loss trước train:", round(val_loss_before, 4))
history = T.train(model, train_ids, val_ids, OUT / "checkpoint.pt", epochs=EPOCHS, accumulation=ACCUMULATION,
                  learning_rate=LEARNING_RATE, fp16=FP16, eval_every=10, seed=SEED)
model.save_pretrained(OUT / "adapter")
processor.save_pretrained(OUT / "adapter")
print("VRAM cao nhất:", round(torch.cuda.max_memory_allocated() / 2**30, 1), "GB")

FastModel.for_inference(model)
after = T.generate(model, processor, val_prompts, 512, 4)
metrics = {"before": D.format_metrics(val_set, before), "after": D.format_metrics(val_set, after)}
write_jsonl(OUT / "val_replies.jsonl", [{"question": s["question"], "kind": s["kind"], "expected": s["completion"],
                                         "before": b, "after": a} for s, b, a in zip(val_set, before, after)])
for name in metrics["before"]:
    print(f"{name:32} {metrics['before'][name]:>4} -> {metrics['after'][name]}")'''

EXPORT = '''# 7. Xuất GGUF Q4_K_M với cùng imatrix như GGUF gốc của Unsloth mà app đang dùng, để so sánh công bằng
model.save_pretrained_gguf("/content/export", processor, quantization_method="q4_k_m", imatrix_file=True)
found = [p for p in Path("/content").rglob("*.gguf") if "q4_k_m" in p.name.lower() and "mmproj" not in p.name.lower()]
assert len(found) == 1, found
GGUF = found[0]
print(GGUF, f"{GGUF.stat().st_size:,} byte (bản gốc: 3,106,738,272)")'''

SERVE = '''# 7b. Chạy GGUF bằng llama-server như app, so chat template và thử 4 câu
import time, urllib.request
servers = [p for root in ("/content", "/root/.unsloth") if Path(root).exists() for p in Path(root).rglob("llama-server") if p.is_file()]
assert servers, "Không thấy llama-server; chép GGUF về máy rồi kiểm tra bước này ở đó."
log = open("/content/llama-server.log", "w")
server = subprocess.Popen([str(servers[0]), "-m", str(GGUF), "-c", "4096", "--parallel", "1", "--jinja", "--seed", "42",
                           "--port", "8080", "--cache-ram", "0"], stdout=log, stderr=log)

def call(path, body=None):
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request("http://127.0.0.1:8080" + path, data, {"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(request, timeout=900).read())

try:
    for _ in range(120):
        assert server.poll() is None, "llama-server đã thoát, xem /content/llama-server.log"
        try:
            call("/health"); break
        except OSError:
            time.sleep(2)
    no_think = {"enable_thinking": False}
    message = lambda text: [{"role": "user", "content": text}]
    served = call("/apply-template", {"messages": message("PROMPT"), "chat_template_kwargs": no_think})["prompt"]
    trained = T.chat_prompt(processor, "PROMPT")
    template_ok = served.removeprefix("<bos>") == trained.removeprefix("<bos>")
    print("chat template khớp:", template_ok, "" if template_ok else f"\\n{served!r}\\n{trained!r}")
    gguf_samples = val_set[:4]
    gguf_replies = [call("/v1/chat/completions", {"messages": message(s["prompt"]), "temperature": 0, "seed": 42, "max_tokens": 512,
                         "chat_template_kwargs": no_think})["choices"][0]["message"]["content"] for s in gguf_samples]
finally:
    server.terminate()
for s, r in zip(gguf_samples, gguf_replies):
    print("=" * 100, f"\\nQ: {s['question']}\\nGGUF: {r}\\nMẫu: {s['completion']}")'''

SUMMARY = '''# 8. Tổng kết và chép GGUF sang Drive
import shutil
shutil.copy(GGUF, OUT / "gemma-4-e2b-rag-pilot-1-Q4_K_M.gguf")
gates = {
    "P1 train xong, loss hữu hạn, val loss giảm": history[-1]["val_loss"] < val_loss_before,
    "P2 chat template của GGUF khớp lúc train": template_ok,
    "P3 GGUF trả lời đúng định dạng trên 4 câu": not any(
        D.format_metrics(gguf_samples, gguf_replies)[k] for k in ("answers_without_valid_marker", "wrong_language")),
    "P4 kích thước GGUF lệch dưới 5% so với bản gốc": abs(GGUF.stat().st_size / 3_106_738_272 - 1) < 0.05,
}
(OUT / "summary.json").write_text(json.dumps({"gates": gates, "val_loss_before": val_loss_before, "history": history,
    "metrics": metrics, "gguf_replies": gguf_replies, "samples": len(samples)}, ensure_ascii=False, indent=2), encoding="utf-8")
for name, ok in gates.items():
    print("ĐẠT     " if ok else "KHÔNG ĐẠT", name)
print("Gửi lại summary.json và val_replies.jsonl trong", OUT)'''


def _cell(kind: str, source: str) -> dict:
    cell = {"cell_type": kind, "metadata": {}, "source": source.splitlines(keepends=True)}
    return cell if kind == "markdown" else {**cell, "execution_count": None, "outputs": []}


def _file_cell(name: str, path: Path) -> str:
    return f"%%writefile /content/{name}\n" + path.read_text(encoding="utf-8")


def build() -> str:
    here = ROOT / "scripts" / "finetune"
    cells = [
        _cell("markdown", INTRO),
        _cell("code", CONFIG),
        _cell("code", INSTALL),
        _cell("code", _file_cell("answer_v3.md", ROOT / "config" / "prompts" / "answer_v3.md")),
        _cell("code", _file_cell("sft_data.py", here / "sft_data.py")),
        _cell("code", _file_cell("sft_train.py", here / "sft_train.py")),
        *(_cell("code", source) for source in (MODULES, DATA, INSPECT, STUDENT, BASELINE, TRAIN, EXPORT, SERVE, SUMMARY)),
    ]
    for number, cell in enumerate(cells):
        cell["id"] = f"cell-{number:02d}"
    notebook = {
        "cells": cells,
        "metadata": {
            "accelerator": "GPU",
            "colab": {"gpuType": "T4", "provenance": []},
            "kernelspec": {"display_name": "Python 3", "name": "python3"},
            "language_info": {"name": "python"},
        },
        "nbformat": 4,
        "nbformat_minor": 5,
    }
    return json.dumps(notebook, ensure_ascii=False, indent=1) + "\n"


if __name__ == "__main__":
    NOTEBOOK.parent.mkdir(parents=True, exist_ok=True)
    NOTEBOOK.write_text(build(), encoding="utf-8", newline="\n")
    print(NOTEBOOK.relative_to(ROOT).as_posix())
