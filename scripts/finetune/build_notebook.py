"""Writes notebooks/finetune/gemma4_e2b_qlora_pilot.ipynb, the self-contained Colab notebook of the fine-tuning pilot.

    python scripts/finetune/build_notebook.py

The notebook embeds sft_data.py, sft_train.py and config/prompts/answer_v3.md, so Colab needs no access to the
repository. Edit those files or the cells below, never the notebook; a unit test checks that they are in sync.
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NOTEBOOK = ROOT / "notebooks" / "finetune" / "gemma4_e2b_qlora_pilot.ipynb"

INTRO = """# Gemma 4 E2B: QLoRA pilot 2 trên T4 (Kaggle hoặc Colab)

Mục đích: dạy Gemma **không bỏ sót ý** khi câu hỏi có nhiều phần. Pilot 1 đã chứng minh pipeline train chạy được, nhưng dữ liệu của nó làm model trả lời ngắn và thiếu ý hơn.

**Ý tưởng:** Gemma gốc tự trả lời trước, teacher chấm từng ý. Câu thiếu ý thì được bổ sung, câu đã đủ thì giữ nguyên văn.

**Cách chạy**
1. Chọn GPU. Kaggle: Settings → Accelerator → **GPU T4 x2**, bật **Internet**, Persistence → **Files only**. Colab: Runtime → Change runtime type → **T4 GPU**.
2. Bấm **Run All**. Notebook tạo dữ liệu, in mẫu ở cell 5b rồi dừng ở cell 6 với thông báo "Chưa train". Đây là chủ ý, không phải lỗi.
3. Đọc mẫu ở cell 5b. Dữ liệu ổn thì sửa `DATA_REVIEWED = True` ở cell 1 rồi bấm **Run All** lần nữa. Phần đã xong được bỏ qua.

- Kết quả từng bước nằm trong thư mục `pilot-2` (Kaggle: `/kaggle/working`, Colab: Google Drive). Hết giờ GPU thì lần sau bấm Run All để chạy tiếp.
- Hết VRAM thì khởi động lại session rồi bấm Run All. Không cần API key hay token."""

CONFIG = '''# 1. Cấu hình
DATA_REVIEWED = False    # đổi thành True sau khi đọc mẫu ở cell 5b, rồi Run All lại để train

# Nơi lưu dữ liệu, checkpoint, adapter (cần dưới 1 GB)
DRIVE_DIR = "/content/drive/MyDrive/rag-finetune/pilot-2"  # Colab
KAGGLE_DIR = "/kaggle/working/pilot-2"

STUDENT = "unsloth/gemma-4-E2B-it"
TEACHER = "unsloth/gemma-4-E4B-it"   # Apache 2.0, vừa T4 ở 4-bit
UNSLOTH_VERSION = "2026.12.16"

# (ngôn ngữ tài liệu, ngôn ngữ câu hỏi): số câu trả lời được, số câu không đủ thông tin
TARGETS = {("vi", "vi"): (75, 14), ("en", "en"): (60, 11), ("en", "vi"): (65, 11), ("vi", "en"): (20, 4)}  # 260 câu
VAL_SHARE = 0.2          # val không lọc: gồm cả câu Gemma gốc đã trả lời đủ
MIN_FIXED = 20           # ít hơn số này thì không đủ câu sai để học
MAX_TOKENS = 4096        # bằng -c của llama-server
LORA_RANK, EPOCHS, ACCUMULATION, LEARNING_RATE = 16, 2, 8, 1e-4
SEED = 42'''

INSTALL = '''# 2. Cài đặt, thư mục lưu, GPU
%pip install -q "unsloth=={UNSLOTH_VERSION}"
import json, os, random, subprocess, sys
from pathlib import Path
os.environ["CUDA_VISIBLE_DEVICES"] = "0"  # Kaggle có 2 T4, notebook chỉ dùng một
import unsloth  # phải import trước transformers
import torch

if Path("/kaggle/working").is_dir():
    OUT = Path(KAGGLE_DIR)
else:
    from google.colab import drive
    drive.mount("/content/drive")
    OUT = Path(DRIVE_DIR)
OUT.mkdir(parents=True, exist_ok=True)
assert torch.cuda.is_available(), "Chưa có GPU: xem bước 1 ở đầu notebook"
print(torch.cuda.get_device_name(0), f"{torch.cuda.get_device_properties(0).total_memory / 2**30:.1f} GB")
(OUT / "versions.txt").write_text(subprocess.run([sys.executable, "-m", "pip", "freeze"], capture_output=True,
                                                 text=True).stdout)'''

MODULES = '''# 2b. Nạp code chung
sys.path.insert(0, "/tmp")
import gc
from collections import Counter
import sft_data as D
import sft_train as T
from unsloth import FastModel
TEMPLATE = Path("/tmp/answer_v3.md").read_text(encoding="utf-8")

def read_jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()] if path.exists() else []

def append_jsonl(path, rows):
    with path.open("a", encoding="utf-8") as file:
        file.writelines(json.dumps(row, ensure_ascii=False) + "\\n" for row in rows)

model = None  # Run All lại: bỏ model của lần chạy trước khỏi GPU
loaded = {}  # mỗi lúc chỉ một model trong GPU

def load(name):
    if loaded.get("name") != name:
        loaded.clear()
        gc.collect()
        torch.cuda.empty_cache()
        model, processor = FastModel.from_pretrained(name, max_seq_length=MAX_TOKENS, load_in_4bit=True)
        FastModel.for_inference(model)
        loaded.update(name=name, model=model, processor=processor)
    return loaded["model"], loaded["processor"]

def ask(name, prompts, max_new_tokens, batch_size):
    if not prompts:
        return []
    try:
        return T.generate(*load(name), prompts, max_new_tokens, batch_size)
    except torch.OutOfMemoryError:
        print("Thiếu VRAM, chạy lại từng câu một")
    torch.cuda.empty_cache()
    return T.generate(*load(name), prompts, max_new_tokens, 1)

def run_stage(path, items, batch_size, step):
    """Chạy step() trên các item chưa có trong file, lưu file sau mỗi lượt. Trả về {id: kết quả}."""
    done = {row["id"]: row for row in read_jsonl(path)}
    todo = [item for item in items if item["id"] not in done]
    for start in range(0, len(todo), batch_size):
        rows = step(todo[start:start + batch_size])
        append_jsonl(path, rows)
        done.update({row["id"]: row for row in rows})
        print(f"{path.name}: {len(done)}/{len(items)}")
    return done

def grade(batch, replies):
    """Teacher chấm từng ý: câu trả lời có nêu ý đó không. Câu từ chối thì mọi ý đều thiếu."""
    jobs = [(case["id"], D.fact_prompt(case["question"], reply, point["fact"]))
            for case, reply in zip(batch, replies) if D.SENTINEL not in reply for point in case["points"]]
    verdicts = ask(TEACHER, [prompt for _, prompt in jobs], 5, 8)
    facts = {case["id"]: [] for case in batch}
    for (case_id, _), verdict in zip(jobs, verdicts):
        facts[case_id].append(D.parse_verdict(verdict) is True)
    return [{"id": case["id"], "facts": facts[case["id"]] or [False] * len(case["points"])} for case in batch]'''

QUESTIONS = '''# 3. Teacher viết câu hỏi nhiều phần từ Wikipedia (CC BY-SA). Mỗi bài viết cho tối đa một câu.
from datasets import load_dataset

CASES, REJECTED = OUT / "cases.jsonl", OUT / "rejected.jsonl"
BATCH = 4
cases = read_jsonl(CASES)
first, tried, dropped = len(cases), 0, Counter()
used = {c["document"] for c in cases}
count = Counter((c["passage_language"], c["language"], c["kind"]) for c in cases)

def missing(pair):
    answerable, insufficient = TARGETS[pair]
    return max(0, answerable - count[(*pair, "answerable")]), max(0, insufficient - count[(*pair, "insufficient")])

def reject(problems, reply):
    dropped.update(problems)
    append_jsonl(REJECTED, [{"problems": problems, "reply": reply}])

def articles(language):
    rows = load_dataset("wikimedia/wikipedia", f"20231101.{language}", split="train", streaming=True)
    for row in rows.shuffle(seed=SEED + first, buffer_size=5000):
        if row["title"] in used or not D.is_study_topic(row["text"]):
            continue
        passages = D.split_article(row["title"], row["text"])
        if len(passages) >= 7:
            used.add(row["title"])
            yield passages

streams = {language: articles(language) for language in ("vi", "en")}
for pair in TARGETS:
    passage_language, question_language = pair
    rng = random.Random(f"{SEED}-{pair}-{len(cases)}")
    while sum(missing(pair)) > 0:
        jobs = []
        for _ in range(BATCH):
            passages, others = next(streams[passage_language]), next(streams[passage_language])
            start = rng.randrange(len(passages) - 1)
            golds = passages[start:start + rng.choice([1, 2])]
            same = [p for p in passages if p not in golds]
            rng.shuffle(same)
            need_answerable, need_insufficient = missing(pair)
            kind = "answerable" if rng.random() * (need_answerable + need_insufficient) < need_answerable else "insufficient"
            distractors = same[:D.TOP_K] if kind == "insufficient" else [*same[:2], *rng.sample(others, 3)]
            jobs.append((kind, golds, distractors))
        tried += len(jobs)
        replies = ask(TEACHER, [D.question_prompt(golds, question_language) for _, golds, _ in jobs], 600, BATCH)
        good = []
        for (kind, golds, distractors), reply in zip(jobs, replies):
            data = D.parse_question(reply)
            problems = ["json"] if data is None else D.question_problems(data, golds, question_language)
            if problems:
                reject(problems, reply)
            else:
                good.append((kind, golds, distractors, data))
        refusals = [g for g in good if g[0] == "insufficient"]
        verdicts = ask(TEACHER, [D.answerable_prompt(data["question"], distractors) for _, _, distractors, data in refusals], 5, BATCH)
        for g, verdict in zip(refusals, verdicts):
            if D.parse_verdict(verdict) is not False:
                reject(["still_answerable"], g[3]["question"])
                good.remove(g)
        for kind, golds, distractors, data in good:
            if missing(pair)[kind == "insufficient"] == 0:
                continue
            case = D.make_case(len(cases), data, question_language, passage_language, golds, distractors, kind, rng)
            count[(*pair, kind)] += 1
            cases.append(case)
            append_jsonl(CASES, [case])
        print(f"{len(cases)} câu, bị loại: {dict(dropped)}")
        # Dừng sớm thay vì đốt hết giờ GPU khi dữ liệu hỏng hàng loạt.
        if tried >= 40 and len(cases) - first < 0.2 * tried:
            last = read_jsonl(REJECTED)[-1]
            raise RuntimeError(f"Chỉ {len(cases) - first}/{tried} câu đạt: {dict(dropped)}. Câu bị loại gần nhất ({last['problems']}):\\n{last['reply'][:1500]}")'''

DRAFTS = '''# 4. Gemma gốc trả lời bằng đúng prompt của app
drafts = run_stage(OUT / "drafts.jsonl", cases, 4, lambda batch: [
    {"id": case["id"], "reply": reply}
    for case, reply in zip(batch, ask(STUDENT, [D.case_prompt(TEMPLATE, case) for case in batch], 512, 4))])
draft = {case_id: row["reply"] for case_id, row in drafts.items()}'''

TARGET = '''# 5. Teacher chấm từng ý, rồi tạo đáp án để học
answerable = [c for c in cases if c["kind"] == "answerable"]
grades = run_stage(OUT / "grades.jsonl", answerable, 8, lambda batch: grade(batch, [draft[c["id"]] for c in batch]))
train_cases, val_cases = D.split_by_document(cases, VAL_SHARE, SEED)

def make_target(case):
    """(đáp án, nguồn, lý do loại)."""
    reply = draft[case["id"]]
    if case["kind"] == "insufficient":
        note = reply.removeprefix(D.SENTINEL).strip()
        if reply.startswith(D.SENTINEL) and D.note_ok(note, case["language"]):
            return f"{D.SENTINEL}\\n{note}", "refusal", []
        note = ask(TEACHER, [D.note_prompt(case["question"], case["language"])], 120, 1)[0]
        return f"{D.SENTINEL}\\n{note}", "refusal", [] if D.note_ok(note, case["language"]) else ["note"]
    facts = grades[case["id"]]["facts"]
    if all(facts):
        problems = D.answer_problems(reply, case)
        text, origin = reply, "kept"
    else:
        old = "" if D.SENTINEL in reply else reply
        lost = [point for point, stated in zip(case["points"], facts) if not stated]
        text = ask(TEACHER, [D.revise_prompt(case, old or "(empty)", lost)], 500, 1)[0]
        problems, origin = D.revision_problems(text, old, case), "fixed"
        if not problems and not all(grade([case], [text])[0]["facts"]):
            problems = ["still_incomplete"]
    if not problems and D.parse_verdict(ask(TEACHER, [D.support_prompt(text, D.case_passages(case))], 5, 1)[0]) is not True:
        problems = ["unsupported"]
    return text, origin, problems

def target_step(batch):
    rows = []
    for case in batch:
        text, origin, problems = make_target(case)
        rows.append({"id": case["id"], "completion": text, "origin": origin, "problems": problems})
    return rows

# Câu Gemma gốc trả lời đủ rất nhiều, chỉ cần kiểm tra một phần để làm mẫu giữ nguyên.
incomplete = [c for c in train_cases if c["kind"] == "answerable" and not all(grades[c["id"]]["facts"])]
complete = [c for c in train_cases if c["kind"] == "answerable" and all(grades[c["id"]]["facts"])]
refusal = [c for c in train_cases if c["kind"] == "insufficient"]
targets = run_stage(OUT / "targets.jsonl", [*incomplete, *complete[:2 * len(incomplete)], *refusal], 4, target_step)'''

INSPECT = '''# 5b. ĐỌC phần này trước khi train
by_id = {c["id"]: c for c in cases}
usable = [t for t in targets.values() if not t["problems"]]
fixed = [t for t in usable if t["origin"] == "fixed"]
kept = [t for t in usable if t["origin"] == "kept"][:len(fixed)]
refusals = [t for t in usable if t["origin"] == "refusal"][:max(8, len(fixed) // 3)]
train_set = [D.make_sample(TEMPLATE, by_id[t["id"]], t["completion"], t["origin"]) for t in [*fixed, *kept, *refusals]]
(OUT / "train.jsonl").unlink(missing_ok=True)
append_jsonl(OUT / "train.jsonl", train_set)

print(f"Gemma gốc trả lời đủ ý: {len(answerable) - sum(not all(g['facts']) for g in grades.values())}/{len(answerable)} câu")
print("Đáp án bị loại:", dict(Counter(p for t in targets.values() for p in t["problems"])))
print(f"Train: {len(fixed)} câu bổ sung ý, {len(kept)} câu giữ nguyên, {len(refusals)} câu từ chối. Val: {len(val_cases)} câu")
for t in random.Random(SEED).sample(fixed, min(5, len(fixed))):
    case = by_id[t["id"]]
    print("=" * 100, f"\\n[{case['passage_language']} -> {case['language']}] {case['document']}\\nQ: {case['question']}")
    for point, stated in zip(case["points"], grades[t["id"]]["facts"]):
        print("  có   " if stated else "  THIẾU", point["fact"])
    print(f"GỐC: {draft[t['id']]}\\nSỬA: {t['completion']}")
assert len(fixed) >= MIN_FIXED, f"Chỉ có {len(fixed)} câu bổ sung ý, chưa đủ để train. Gửi phần in ra ở trên cho Claude."'''

STUDENT = '''# 6. Student + LoRA. Dùng chat template gốc của model: KHÔNG gọi get_chat_template.
assert DATA_REVIEWED, "Chưa train: đọc mẫu ở cell 5b. Nếu ổn, sửa DATA_REVIEWED = True ở cell 1 rồi Run All lại."
load(STUDENT)
model, processor = loaded["model"], loaded["processor"]
loaded.clear()
model = FastModel.get_peft_model(
    model, r=LORA_RANK, lora_alpha=LORA_RANK, lora_dropout=0, bias="none", random_state=SEED,
    finetune_vision_layers=False, finetune_language_layers=True, finetune_attention_modules=True, finetune_mlp_modules=True,
    use_gradient_checkpointing="unsloth")
FastModel.for_training(model)

def encode_all(rows):
    encoded = [T.encode(processor, row) for row in rows]
    kept_rows = [e for e in encoded if len(e["input_ids"]) <= MAX_TOKENS]
    print(f"{len(kept_rows)}/{len(rows)} mẫu, dài nhất {max(len(e['input_ids']) for e in kept_rows)} token")
    return kept_rows

# Theo dõi loss trên vài mẫu train được giữ lại; chất lượng thật đo ở bước 7.
random.Random(SEED).shuffle(train_set)
held = max(4, len(train_set) // 10)
train_ids, watch_ids = encode_all(train_set[held:]), encode_all(train_set[:held])

# Lỗi use_cache=False của Gemma 4 E2B/E4B làm forward lúc train ra rác; khi đó loss này rất cao.
own = T.encode(processor, {"prompt": D.case_prompt(TEMPLATE, val_cases[0]), "completion": draft[val_cases[0]["id"]]})
with torch.no_grad():
    own_loss = T.reply_loss(model, own).item()
print("loss trên chính câu trả lời của model:", round(own_loss, 3))
assert own_loss < 1.0, "Forward lúc train không khớp lúc sinh. Cập nhật unsloth, đừng train tiếp."'''

TRAIN = '''# 6b. Train (float32). Checkpoint nằm trong OUT nên chạy lại cell này sẽ tiếp tục.
if not (OUT / "checkpoint.pt").is_file():  # train mới thì bỏ kết quả của lần train cũ
    for name in ("after.jsonl", "after_grades.jsonl"):
        (OUT / name).unlink(missing_ok=True)
watch_before = T.mean_loss(model, watch_ids, False)
print("loss theo dõi trước train:", round(watch_before, 4))
history = T.train(model, train_ids, watch_ids, OUT / "checkpoint.pt", epochs=EPOCHS, accumulation=ACCUMULATION,
                  learning_rate=LEARNING_RATE, fp16=False, eval_every=5, seed=SEED)
model.save_pretrained(OUT / "adapter")
processor.save_pretrained(OUT / "adapter")
print("VRAM cao nhất:", round(torch.cuda.max_memory_allocated() / 2**30, 1), "GB")

FastModel.for_inference(model)
after_rows = run_stage(OUT / "after.jsonl", val_cases, 4, lambda batch: [
    {"id": case["id"], "reply": reply}
    for case, reply in zip(batch, T.generate(model, processor, [D.case_prompt(TEMPLATE, c) for c in batch], 512, 4))])
after = {case_id: row["reply"] for case_id, row in after_rows.items()}'''

MEASURE = '''# 7. Teacher chấm val sau khi train, cùng cách chấm như trước khi train
del model
val_answerable = [c for c in val_cases if c["kind"] == "answerable"]
val_grades = run_stage(OUT / "after_grades.jsonl", val_answerable, 8, lambda batch: grade(batch, [after[c["id"]] for c in batch]))
result = D.coverage(val_cases, {i: g["facts"] for i, g in grades.items()}, {i: g["facts"] for i, g in val_grades.items()})

def supported(replies):
    answers = [(c, replies[c["id"]]) for c in val_answerable if D.SENTINEL not in replies[c["id"]]]
    verdicts = ask(TEACHER, [D.support_prompt(text, D.case_passages(c)) for c, text in answers], 5, 4)
    return sum(D.parse_verdict(v) is not True for v in verdicts)

result["unsupported_before"], result["unsupported_after"] = supported(draft), supported(after)
words = lambda replies: round(sum(len(replies[c["id"]].split()) for c in val_answerable) / len(val_answerable))
result["words_before"], result["words_after"] = words(draft), words(after)
formats = {name: D.format_metrics(val_cases, [replies[c["id"]] for c in val_cases]) for name, replies in (("before", draft), ("after", after))}
print(json.dumps(result, indent=2))
for name in formats["before"]:
    print(f"{name:32} {formats['before'][name]:>4} -> {formats['after'][name]}")

(OUT / "val_replies.jsonl").unlink(missing_ok=True)
append_jsonl(OUT / "val_replies.jsonl", [{
    "question": c["question"], "kind": c["kind"], "facts": [p["fact"] for p in c["points"]], "before": draft[c["id"]], "after": after[c["id"]],
    "facts_before": grades[c["id"]]["facts"] if c["points"] else [], "facts_after": val_grades[c["id"]]["facts"] if c["points"] else []} for c in val_cases])
b, a = formats["before"], formats["after"]
gates = {
    "Q1 nêu được nhiều ý hơn": result["facts_after"] > result["facts_before"] and result["cases_better"] > result["cases_worse"],
    "Q2 không thêm câu có nội dung thiếu căn cứ": result["unsupported_after"] <= result["unsupported_before"],
    "Q3 từ chối không tệ đi": a["false_refusals"] <= b["false_refusals"] and a["answered_instead_of_refusing"] <= b["answered_instead_of_refusing"],
    "Q4 trích dẫn và ngôn ngữ không tệ đi": all(a[k] <= b[k] for k in ("answers_without_valid_marker", "answers_with_uncited_sentence", "wrong_language")),
}
def save_summary(**extra):
    (OUT / "summary.json").write_text(json.dumps({"gates": gates, "result": result, "formats": formats, "history": history,
        "train": dict(Counter(s["origin"] for s in train_set)), **extra}, ensure_ascii=False, indent=2), encoding="utf-8")
save_summary()
for name, ok in gates.items():
    print("ĐẠT     " if ok else "KHÔNG ĐẠT", name)
print("Gửi lại summary.json và val_replies.jsonl trong", OUT)'''

EXPORT = '''# 8. Xuất riêng adapter thành GGUF. llama-server nạp nó bằng --lora cùng GGUF gốc mà app đang dùng.
# Không gộp vào model: bước gộp rồi chuyển đổi cần nhiều RAM hơn Colab miễn phí có (pilot 1 bị dừng ở đó).
assert all(gates.values()), "Q1-Q4 chưa đạt hết nên không xuất GGUF. Gửi kết quả bước 7 cho Claude."
import shutil
from huggingface_hub import hf_hub_download
from unsloth.save import install_llama_cpp
install_llama_cpp()  # bản dựng sẵn, có llama-server
model, processor = load(str(OUT / "adapter"))
model.save_pretrained_gguf("/tmp/export", processor, quantization_method="f16", save_method="lora")
del model
loaded.clear()
gc.collect()
torch.cuda.empty_cache()
found = list(Path("/tmp/export").glob("*lora*.gguf"))
assert len(found) == 1, found
ADAPTER = OUT / "gemma-4-e2b-rag-pilot-2-lora-f16.gguf"
shutil.copy(found[0], ADAPTER)
BASE = Path(hf_hub_download("unsloth/gemma-4-E2B-it-GGUF", "gemma-4-E2B-it-Q4_K_M.gguf", local_dir="/tmp/base"))  # 3,1 GB, chỉ nằm ở ổ tạm
print(ADAPTER, f"{ADAPTER.stat().st_size / 1e6:.0f} MB")'''

SERVE = '''# 8b. Chạy GGUF gốc + adapter bằng llama-server như app, so chat template và thử 4 câu
import time, urllib.request
servers = [p for p in (Path.home() / ".unsloth").rglob("llama-server") if p.is_file()]
assert servers, "Không thấy llama-server; chép adapter về máy rồi kiểm tra bước này ở đó."
log = open("/tmp/llama-server.log", "w")
server = subprocess.Popen([str(servers[0]), "-m", str(BASE), "--lora", str(ADAPTER), "-c", "4096", "--parallel", "1", "--jinja", "--seed", "42",
                           "--port", "8080", "--cache-ram", "0"], stdout=log, stderr=log)

def call(path, body=None):
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request("http://127.0.0.1:8080" + path, data, {"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(request, timeout=900).read())

try:
    for _ in range(120):
        assert server.poll() is None, "llama-server đã thoát, xem /tmp/llama-server.log"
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
    gguf_samples = val_cases[:4]
    gguf_replies = [call("/v1/chat/completions", {"messages": message(D.case_prompt(TEMPLATE, s)), "temperature": 0, "seed": 42, "max_tokens": 512,
                         "chat_template_kwargs": no_think})["choices"][0]["message"]["content"] for s in gguf_samples]
finally:
    server.terminate()
for s, r in zip(gguf_samples, gguf_replies):
    print("=" * 100, f"\\nQ: {s['question']}\\nGGUF: {r}\\nTrước export: {after[s['id']]}")'''

SUMMARY = '''# 9. Tổng kết
gates.update({
    "P1 chat template của GGUF khớp lúc train": template_ok,
    "P2 GGUF trả lời đúng định dạng trên 4 câu": not any(
        D.format_metrics(gguf_samples, gguf_replies)[k] for k in ("answers_without_valid_marker", "wrong_language")),
    "P3 GGUF gốc cùng kích thước với file app đang dùng": BASE.stat().st_size == 3_106_738_272,
})
save_summary(gguf_replies=gguf_replies)
for name, ok in gates.items():
    print("ĐẠT     " if ok else "KHÔNG ĐẠT", name)'''


def _cell(kind: str, source: str) -> dict:
    cell = {"cell_type": kind, "metadata": {}, "source": source.splitlines(keepends=True)}
    return cell if kind == "markdown" else {**cell, "execution_count": None, "outputs": []}


def _file_cell(name: str, path: Path) -> str:
    return f"%%writefile /tmp/{name}\n" + path.read_text(encoding="utf-8")


def build() -> str:
    here = ROOT / "scripts" / "finetune"
    cells = [
        _cell("markdown", INTRO),
        _cell("code", CONFIG),
        _cell("code", INSTALL),
        _cell("code", _file_cell("answer_v3.md", ROOT / "config" / "prompts" / "answer_v3.md")),
        _cell("code", _file_cell("sft_data.py", here / "sft_data.py")),
        _cell("code", _file_cell("sft_train.py", here / "sft_train.py")),
        *(_cell("code", source) for source in (MODULES, QUESTIONS, DRAFTS, TARGET, INSPECT, STUDENT, TRAIN, MEASURE,
                                                    EXPORT, SERVE, SUMMARY)),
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
