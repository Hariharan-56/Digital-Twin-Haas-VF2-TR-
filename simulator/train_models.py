#!/usr/bin/env python3
"""train_models.py - train and test the predictive-maintenance models.

Reads dataset.csv (from make_dataset.py) and trains:
  1. Anomaly detectors (trained on HEALTHY data only):
       a) raw        IsolationForest on the window features
       b) residual   learns what each signal SHOULD be for the current cutting
                     conditions, then scores how far the real signal is from that
  2. Fault classifier  (healthy / worn_tool / bearing_fault / coolant_fault)
  3. Tool wear regressor (mm) and remaining tool life regressor (minutes)

Train and test sets are split BY RUN, so test windows come from runs the models
never saw. Results and models are saved in the output folder.

Usage:
  python train_models.py [--data dataset.csv] [--out models] [--seed 3]
Needs: pandas, scikit-learn, joblib (installed with scikit-learn).
"""
import argparse
import json
import os

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor, IsolationForest, RandomForestClassifier
from sklearn.metrics import (accuracy_score, classification_report, confusion_matrix,
                             mean_absolute_error, r2_score, roc_auc_score)
from sklearn.model_selection import GroupKFold, GroupShuffleSplit, cross_val_predict

CONTEXT = ["material_steel", "rpm", "feed_mm_s", "mrr_mm3_s", "t_start"]
SIGNALS = ["load_mean", "load_std", "load_max", "vib_mean", "vib_std", "vib_max",
           "temp_mean", "temp_slope_c_s"]
FEATURES = CONTEXT + SIGNALS
CLASSES = ["healthy", "worn_tool", "bearing_fault", "coolant_fault"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="dataset.csv")
    ap.add_argument("--out", default="models")
    ap.add_argument("--seed", type=int, default=3)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    lines = []

    def say(s=""):
        print(s)
        lines.append(s)

    d = pd.read_csv(a.data)
    gss = GroupShuffleSplit(n_splits=1, test_size=0.25, random_state=a.seed)
    tr_idx, te_idx = next(gss.split(d, groups=d["run_id"]))
    tr, te = d.iloc[tr_idx].reset_index(drop=True), d.iloc[te_idx].reset_index(drop=True)
    say("train: %d windows from %d runs   test: %d windows from %d runs (different runs)" % (
        len(tr), tr.run_id.nunique(), len(te), te.run_id.nunique()))

    # ---------------- 1. anomaly detection ----------------
    say("\n== 1. ANOMALY DETECTION (trained on healthy windows only) ==")
    th = tr[tr.label == "healthy"].reset_index(drop=True)
    te_healthy = (te.label == "healthy").to_numpy()

    iso = IsolationForest(n_estimators=300, random_state=a.seed).fit(th[FEATURES])
    raw_tr = -iso.score_samples(th[FEATURES])
    raw_thr = float(np.percentile(raw_tr, 95))
    raw_te = -iso.score_samples(te[FEATURES])

    baselines, sigma = {}, {}
    gkf = GroupKFold(n_splits=5)
    for s in SIGNALS:
        m = HistGradientBoostingRegressor(random_state=a.seed)
        oof = cross_val_predict(m, th[CONTEXT], th[s], groups=th["run_id"], cv=gkf)
        sigma[s] = float(np.std(th[s] - oof)) + 1e-9
        baselines[s] = HistGradientBoostingRegressor(random_state=a.seed).fit(th[CONTEXT], th[s])
        th["oof_" + s] = oof

    def residual_score(frame, oof=False):
        z = []
        for s in SIGNALS:
            pred = frame["oof_" + s] if oof else baselines[s].predict(frame[CONTEXT])
            z.append(((frame[s] - pred) / sigma[s]) ** 2)
        return np.sqrt(np.mean(z, axis=0))

    res_thr = float(np.percentile(residual_score(th, oof=True), 95))
    res_te = residual_score(te)

    for name, score, thr in (("raw IsolationForest", raw_te, raw_thr), ("residual (context-aware)", res_te, res_thr)):
        y_fault = (~te_healthy).astype(int)
        auc = roc_auc_score(y_fault, score)
        alarm = score > thr
        say("%s: AUROC %.3f   false alarms on healthy %.1f %%" % (name, auc, 100 * alarm[te_healthy].mean()))
        for c in CLASSES[1:]:
            mk = (te.label == c).to_numpy()
            say("    detected %-14s %.1f %%  (%d windows)" % (c, 100 * alarm[mk].mean(), mk.sum()))

    # ---------------- 2. fault classifier ----------------
    say("\n== 2. FAULT CLASSIFIER ==")
    clf = RandomForestClassifier(n_estimators=300, random_state=a.seed, n_jobs=-1)
    clf.fit(tr[FEATURES], tr.label)
    pred = clf.predict(te[FEATURES])
    say("accuracy on unseen runs: %.1f %%" % (100 * accuracy_score(te.label, pred)))
    say(classification_report(te.label, pred, labels=CLASSES, digits=3))
    cm = confusion_matrix(te.label, pred, labels=CLASSES)
    say("confusion matrix (rows = true, columns = predicted)")
    say("%-15s" % "" + "".join("%14s" % c for c in CLASSES))
    for c, row in zip(CLASSES, cm):
        say("%-15s" % c + "".join("%14d" % v for v in row))

    # ---------------- 3. wear and remaining life ----------------
    say("\n== 3. TOOL WEAR AND REMAINING LIFE ==")
    wear = HistGradientBoostingRegressor(random_state=a.seed).fit(tr[FEATURES], tr.wear_mm)
    rul = HistGradientBoostingRegressor(random_state=a.seed).fit(tr[FEATURES], tr.rul_min)
    pw, pr = wear.predict(te[FEATURES]), rul.predict(te[FEATURES])
    say("tool wear:   MAE %.4f mm   R2 %.3f   (test wear range %.2f..%.2f mm)" % (
        mean_absolute_error(te.wear_mm, pw), r2_score(te.wear_mm, pw), te.wear_mm.min(), te.wear_mm.max()))
    say("tool life:   MAE %.2f min  R2 %.3f   (test range %.1f..%.1f min)" % (
        mean_absolute_error(te.rul_min, pr), r2_score(te.rul_min, pr), te.rul_min.min(), te.rul_min.max()))

    # ---------------- save ----------------
    bundle = {"features": FEATURES, "context": CONTEXT, "signals": SIGNALS, "classes": CLASSES,
              "iforest": iso, "raw_threshold": raw_thr,
              "baselines": baselines, "sigma": sigma, "residual_threshold": res_thr,
              "classifier": clf, "wear_model": wear, "rul_model": rul}
    joblib.dump(bundle, os.path.join(a.out, "models.joblib"))
    with open(os.path.join(a.out, "report.txt"), "w") as fh:
        fh.write("\n".join(lines))
    with open(os.path.join(a.out, "meta.json"), "w") as fh:
        json.dump({"features": FEATURES, "classes": CLASSES, "raw_threshold": raw_thr,
                   "residual_threshold": res_thr, "sigma": sigma}, fh, indent=2)
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        fig, ax = plt.subplots(1, 2, figsize=(10, 4))
        ax[0].scatter(te.wear_mm, pw, s=4, alpha=0.4)
        ax[0].plot([0, 0.35], [0, 0.35], "r--")
        ax[0].set_xlabel("true wear (mm)")
        ax[0].set_ylabel("predicted wear (mm)")
        ax[0].set_title("Tool wear, unseen runs")
        ax[1].hist(res_te[te_healthy], bins=40, alpha=0.6, label="healthy")
        ax[1].hist(res_te[~te_healthy], bins=40, alpha=0.6, label="faulty")
        ax[1].axvline(res_thr, color="r", linestyle="--", label="alarm threshold")
        ax[1].set_xlabel("anomaly score")
        ax[1].set_title("Residual anomaly score")
        ax[1].legend()
        fig.tight_layout()
        fig.savefig(os.path.join(a.out, "results.png"), dpi=120)
        say("\nplot saved: " + os.path.join(a.out, "results.png"))
    except ImportError:
        say("\n(matplotlib not installed, plot skipped)")
    say("models saved in: " + a.out)


if __name__ == "__main__":
    main()
