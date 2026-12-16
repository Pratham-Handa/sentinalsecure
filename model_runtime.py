"""Lightweight pure-NumPy runtime for SentinelSecure's stacked intrusion ensemble.

Evaluates the exported XGBoost, LightGBM, and CatBoost base estimators plus the
final XGBoost meta-estimator using only NumPy, eliminating heavy C++/plotting
runtime dependencies (catboost, xgboost, lightgbm, scikit-learn, scipy) from
serverless deployments while preserving prediction and feature-importance parity.
"""

from __future__ import annotations

import json
import math
import os
import tempfile
from pathlib import Path
from typing import Any

import numpy as np


def _sigmoid(x: np.ndarray) -> np.ndarray:
    x64 = np.asarray(x, dtype=np.float64)
    return np.where(
        x64 >= 0.0,
        1.0 / (1.0 + np.exp(-x64)),
        np.exp(x64) / (1.0 + np.exp(x64)),
    )


def _eval_binary_trees(
    X: np.ndarray,
    offsets: np.ndarray,
    left: np.ndarray,
    right: np.ndarray,
    feat: np.ndarray,
    thresh: np.ndarray,
    default_left: np.ndarray,
    weights: np.ndarray,
    *,
    strict_lt: bool,
    nan_as_zero: bool,
    base_margin: float,
    raw_dtype: Any,
) -> np.ndarray:
    """Evaluate a forest of binary decision trees in vectorized NumPy."""
    X_arr = np.asarray(X, dtype=raw_dtype)
    n_rows = X_arr.shape[0]
    if n_rows == 0:
        return np.empty(0, dtype=np.float64)
    n_trees = len(offsets) - 1

    # Start every (row, tree) pair at the root node of its tree.
    nodes = np.broadcast_to(offsets[:-1], (n_rows, n_trees)).copy()
    row_grid = np.broadcast_to(np.arange(n_rows, dtype=np.intp)[:, None], (n_rows, n_trees))

    while True:
        is_leaf = left[nodes] == -1
        if np.all(is_leaf):
            break
        active = ~is_leaf
        active_nodes = nodes[active]
        active_rows = row_grid[active]

        vals = X_arr[active_rows, feat[active_nodes]]
        node_thresh = thresh[active_nodes]
        isnan = np.isnan(vals)

        if strict_lt:
            cmp_res = vals < node_thresh
        else:
            cmp_res = vals <= node_thresh

        if nan_as_zero:
            nan_go_left = (0.0 < node_thresh) if strict_lt else (0.0 <= node_thresh)
        else:
            nan_go_left = default_left[active_nodes]

        go_left = np.where(isnan, nan_go_left, cmp_res)
        nodes[active] = np.where(go_left, left[active_nodes], right[active_nodes])

    raw = np.sum(weights[nodes], axis=1, dtype=raw_dtype) + raw_dtype(base_margin)
    return _sigmoid(raw)


def _eval_catboost_oblivious(
    X: np.ndarray,
    fidx: np.ndarray,
    borders: np.ndarray,
    leaves: np.ndarray,
    scale: float,
    bias: float,
) -> np.ndarray:
    """Evaluate CatBoost symmetric (oblivious) trees in vectorized NumPy."""
    X32 = np.asarray(X, dtype=np.float32)
    if X32.shape[0] == 0:
        return np.empty(0, dtype=np.float64)
    n_trees, depth = fidx.shape

    # nan_mode='Min' routes NaNs as -inf, i.e. split bit = 0.
    vals = X32[:, fidx]
    bits = (~np.isnan(vals)) & (vals > borders[None, :, :])
    bit_weights = (1 << np.arange(depth, dtype=np.int32))[None, None, :]
    leaf_indices = np.sum(bits.astype(np.int32) * bit_weights, axis=2)

    tree_indices = np.arange(n_trees, dtype=np.intp)[None, :]
    raw = np.sum(leaves[tree_indices, leaf_indices], axis=1, dtype=np.float64)
    return _sigmoid(raw * float(scale) + float(bias))


class _GainBoosterShim:
    """Minimal booster shim exposing get_score(importance_type='gain') for explain.py."""

    def __init__(self, gain_scores: dict[str, float]) -> None:
        self._gain_scores = dict(gain_scores)

    def get_score(self, importance_type: str = "gain") -> dict[str, float]:
        if importance_type != "gain":
            raise ValueError(
                f"Lite model only stores 'gain' feature importances, got {importance_type!r}."
            )
        return dict(self._gain_scores)


class _FinalEstimatorShim:
    """Minimal final_estimator_ shim providing get_booster() for explain.py."""

    def __init__(self, gain_scores: dict[str, float]) -> None:
        self._booster = _GainBoosterShim(gain_scores)

    def get_booster(self) -> _GainBoosterShim:
        return self._booster


class LiteStackingModel:
    """Pure-NumPy inference wrapper matching the trained StackingClassifier interface."""

    def __init__(self, arrays: dict[str, np.ndarray]) -> None:
        self.feature_names_in_ = np.asarray(arrays["feature_names"], dtype=str)
        self.classes_ = np.array([0, 1], dtype=np.int64)

        gain_keys = [str(k) for k in arrays["gain_keys"]]
        gain_vals = [float(v) for v in arrays["gain_values"]]
        self.final_estimator_ = _FinalEstimatorShim(dict(zip(gain_keys, gain_vals)))

        self._xgb = {
            "offsets": arrays["xgb_offsets"],
            "left": arrays["xgb_left"],
            "right": arrays["xgb_right"],
            "feat": arrays["xgb_feat"],
            "thresh": arrays["xgb_cond"],
            "default_left": arrays["xgb_default_left"],
            "weights": arrays["xgb_weights"],
            "base_margin": float(arrays["xgb_base_margin"][0]),
        }
        self._lgb = {
            "offsets": arrays["lgb_offsets"],
            "left": arrays["lgb_left"],
            "right": arrays["lgb_right"],
            "feat": arrays["lgb_feat"],
            "thresh": arrays["lgb_thresh"],
            "default_left": arrays["lgb_default_left"],
            "weights": arrays["lgb_weights"],
            "base_margin": 0.0,
        }
        self._cat = {
            "fidx": arrays["cat_fidx"],
            "borders": arrays["cat_borders"],
            "leaves": arrays["cat_leaves"],
            "scale": float(arrays["cat_scale"][0]),
            "bias": float(arrays["cat_bias"][0]),
        }
        self._fin = {
            "offsets": arrays["fin_offsets"],
            "left": arrays["fin_left"],
            "right": arrays["fin_right"],
            "feat": arrays["fin_feat"],
            "thresh": arrays["fin_cond"],
            "default_left": arrays["fin_default_left"],
            "weights": arrays["fin_weights"],
            "base_margin": float(arrays["fin_base_margin"][0]),
        }

    def _prepare_matrix(self, X: Any) -> np.ndarray:
        """Align DataFrame columns to feature_names_in_ or validate 2D array width."""
        expected = list(self.feature_names_in_)
        if hasattr(X, "columns") and hasattr(X, "__getitem__"):
            missing = [col for col in expected if col not in X.columns]
            if missing:
                raise ValueError(f"Input DataFrame is missing required features: {missing}")
            arr = X[expected].to_numpy(dtype=np.float64)
        else:
            arr = np.asarray(X, dtype=np.float64)
            if arr.ndim == 1:
                arr = arr.reshape(1, -1)
            if arr.shape[1] != len(expected):
                raise ValueError(
                    f"Expected {len(expected)} features, got {arr.shape[1]}."
                )
        return arr

    def predict_proba(self, X: Any) -> np.ndarray:
        """Return class probabilities [P(Benign), P(Intrusion)] for each row."""
        X_mat = self._prepare_matrix(X)

        p_xgb = _eval_binary_trees(
            X_mat,
            **self._xgb,
            strict_lt=True,
            nan_as_zero=False,
            raw_dtype=np.float32,
        )
        p_lgb = _eval_binary_trees(
            X_mat,
            **self._lgb,
            strict_lt=False,
            nan_as_zero=True,
            raw_dtype=np.float64,
        )
        p_cat = _eval_catboost_oblivious(X_mat, **self._cat)

        # StackingClassifier(passthrough=True) feeds [p_xgb, p_lgb, p_cat, *X].
        X_meta = np.column_stack([p_xgb, p_lgb, p_cat, X_mat])
        p_pos = _eval_binary_trees(
            X_meta,
            **self._fin,
            strict_lt=True,
            nan_as_zero=False,
            raw_dtype=np.float32,
        )
        return np.column_stack([1.0 - p_pos, p_pos])

    def predict(self, X: Any) -> np.ndarray:
        """Return binary class predictions (0 = Benign, 1 = Intrusion)."""
        proba = self.predict_proba(X)
        return (proba[:, 1] >= 0.5).astype(np.int64)


def load_lite_model(path: str | Path) -> LiteStackingModel:
    """Load a compressed pure-NumPy ensemble archive created by export_lite_model."""
    with np.load(path, allow_pickle=False) as data:
        arrays = {key: data[key] for key in data.files}
    return LiteStackingModel(arrays)


def _pack_xgb_trees(booster_est: Any, prefix: str) -> dict[str, np.ndarray]:
    fd, tmp_path = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    try:
        booster_est.get_booster().save_model(tmp_path)
        with open(tmp_path, encoding="utf-8") as fh:
            payload = json.load(fh)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)

    base_prob = float(payload["learner"]["learner_model_param"]["base_score"])
    base_margin = math.log(base_prob / (1.0 - base_prob))
    trees = payload["learner"]["gradient_booster"]["model"]["trees"]

    offsets = [0]
    left_all, right_all, feat_all, cond_all, def_all, wt_all = [], [], [], [], [], []
    for tree in trees:
        base_offset = len(left_all)
        left_all.extend(c + base_offset if c != -1 else -1 for c in tree["left_children"])
        right_all.extend(c + base_offset if c != -1 else -1 for c in tree["right_children"])
        feat_all.extend(tree["split_indices"])
        cond_all.extend(tree["split_conditions"])
        def_all.extend(tree["default_left"])
        wt_all.extend(tree["base_weights"])
        offsets.append(len(left_all))

    return {
        f"{prefix}_base_margin": np.array([base_margin], dtype=np.float32),
        f"{prefix}_offsets": np.asarray(offsets, dtype=np.int32),
        f"{prefix}_left": np.asarray(left_all, dtype=np.int32),
        f"{prefix}_right": np.asarray(right_all, dtype=np.int32),
        f"{prefix}_feat": np.asarray(feat_all, dtype=np.int32),
        f"{prefix}_cond": np.asarray(cond_all, dtype=np.float32),
        f"{prefix}_default_left": np.asarray(def_all, dtype=bool),
        f"{prefix}_weights": np.asarray(wt_all, dtype=np.float32),
    }


def _pack_lgb_trees(lgb_est: Any) -> dict[str, np.ndarray]:
    dump = lgb_est.booster_.dump_model()
    offsets = [0]
    left_all, right_all, feat_all, thresh_all, def_all, wt_all = [], [], [], [], [], []

    for tree in dump["tree_info"]:
        base_offset = len(left_all)

        def _flatten(node: dict[str, Any]) -> int:
            local_idx = len(left_all) - base_offset
            global_idx = len(left_all)
            if "split_feature" in node:
                left_all.append(0)
                right_all.append(0)
                feat_all.append(int(node["split_feature"]))
                thresh_all.append(float(node["threshold"]))
                def_all.append(bool(node.get("default_left", True)))
                wt_all.append(0.0)
                l_idx = _flatten(node["left_child"])
                r_idx = _flatten(node["right_child"])
                left_all[global_idx] = l_idx
                right_all[global_idx] = r_idx
            else:
                left_all.append(-1)
                right_all.append(-1)
                feat_all.append(-1)
                thresh_all.append(0.0)
                def_all.append(True)
                wt_all.append(float(node["leaf_value"]))
            return base_offset + local_idx

        _flatten(tree["tree_structure"])
        offsets.append(len(left_all))

    return {
        "lgb_offsets": np.asarray(offsets, dtype=np.int32),
        "lgb_left": np.asarray(left_all, dtype=np.int32),
        "lgb_right": np.asarray(right_all, dtype=np.int32),
        "lgb_feat": np.asarray(feat_all, dtype=np.int32),
        "lgb_thresh": np.asarray(thresh_all, dtype=np.float64),
        "lgb_default_left": np.asarray(def_all, dtype=bool),
        "lgb_weights": np.asarray(wt_all, dtype=np.float64),
    }


def _pack_cat_trees(cat_est: Any) -> dict[str, np.ndarray]:
    fd, tmp_path = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    try:
        cat_est.save_model(tmp_path, format="json")
        with open(tmp_path, encoding="utf-8") as fh:
            payload = json.load(fh)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)

    trees = payload["oblivious_trees"]
    depths = {len(t["splits"]) for t in trees}
    if len(depths) != 1:
        raise ValueError(f"Expected uniform oblivious tree depths, got {sorted(depths)}")
    depth = next(iter(depths))
    n_trees = len(trees)

    fidx = np.zeros((n_trees, depth), dtype=np.int32)
    borders = np.zeros((n_trees, depth), dtype=np.float32)
    leaves = np.zeros((n_trees, 1 << depth), dtype=np.float64)

    for ti, tree in enumerate(trees):
        for d, split in enumerate(tree["splits"]):
            fidx[ti, d] = int(split["float_feature_index"])
            borders[ti, d] = np.float32(split["border"])
        leaves[ti] = np.asarray(tree["leaf_values"], dtype=np.float64)

    scale, bias = payload["scale_and_bias"]
    return {
        "cat_fidx": fidx,
        "cat_borders": borders,
        "cat_leaves": leaves,
        "cat_scale": np.array([float(scale)], dtype=np.float64),
        "cat_bias": np.array([float(bias[0])], dtype=np.float64),
    }


def export_lite_model(
    pkl_path: str | Path = "best_threshold.pkl",
    out_path: str | Path = "best_threshold_lite.npz",
) -> Path:
    """Export a trained StackingClassifier .pkl to a dependency-free .npz archive."""
    import joblib

    model = joblib.load(pkl_path)
    fin = model.final_estimator_
    gain_scores = fin.get_booster().get_score(importance_type="gain")

    arrays: dict[str, np.ndarray] = {
        "feature_names": np.asarray(model.feature_names_in_, dtype=str),
        "gain_keys": np.asarray(list(gain_scores.keys()), dtype=str),
        "gain_values": np.asarray(list(gain_scores.values()), dtype=np.float64),
    }
    arrays.update(_pack_xgb_trees(model.named_estimators_["xgb"], "xgb"))
    arrays.update(_pack_lgb_trees(model.named_estimators_["lgb"]))
    arrays.update(_pack_cat_trees(model.named_estimators_["cat"]))
    arrays.update(_pack_xgb_trees(fin, "fin"))

    out = Path(out_path)
    np.savez_compressed(out, **arrays)
    return out


if __name__ == "__main__":
    base_dir = Path(__file__).resolve().parent
    exported = export_lite_model(
        base_dir / "best_threshold.pkl",
        base_dir / "best_threshold_lite.npz",
    )
    print(f"Exported {exported} ({exported.stat().st_size / 1024:.1f} KB)")
