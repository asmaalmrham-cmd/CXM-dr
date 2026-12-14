"""
مرحلة 3: مقارنة 3 نماذج على نفس بنك الأسئلة ونفس الأدوات ونفس البرومبت.
python compare_models.py --models claude-opus-5-5 claude-sonnet-5-5 claude-haiku-5-5
(كل الطلبات تنحسب على رصيد مفتاح الـ API.)
"""
import argparse
import gc
import json
from pathlib import Path

import pandas as pd

from evaluate import compute_metrics, load_bank, run_eval
from model import LLM
from pipeline import Assistant

ap = argparse.ArgumentParser()
ap.add_argument("--models", nargs=3, required=True)
ap.add_argument("--bank", default="question_bank.csv")
ap.add_argument("--out", default="model_comparison")
a = ap.parse_args()
out = Path(a.out)
out.mkdir(exist_ok=True)
bank = load_bank(a.bank)

table = {}
for mid in a.models:
    llm = LLM(mid)
    df = run_eval(Assistant(llm), bank, compose=True)
    m = compute_metrics(df)
    table[mid] = {"نسبة اختيار الأداة الصحيحة %": m["نسبة اختيار الأداة الصحيحة %"],
                  "نسبة المدخلات الصحيحة %": m["نسبة المدخلات الصحيحة %"],
                  "جودة العربي وفهم اللهجة (1–5)": "قيّموها يدويًا من ملف sample_answers",
                  "متوسط زمن الاستجابة (ثانية)": m["متوسط زمن الاستجابة (ثانية)"]}
    tag = mid.replace("/", "_")
    df[df["answer"] != ""].head(15)[["question", "answer"]].to_csv(out / f"sample_answers_{tag}.csv", index=False, encoding="utf-8-sig")
    df.to_csv(out / f"results_{tag}.csv", index=False, encoding="utf-8-sig")
    del llm
    gc.collect()

res = pd.DataFrame(table)
res.to_csv(out / "comparison.csv", encoding="utf-8-sig")
print(res.to_string())
