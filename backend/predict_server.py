from __future__ import annotations

import json
import os
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from flask import Flask, jsonify, request
from flask_cors import CORS

try:
    import joblib  # type: ignore
except Exception:  # pragma: no cover
    joblib = None
import pickle


def load_model(path: str):
    if joblib is not None:
        try:
            return joblib.load(path)
        except Exception:
            pass
    with open(path, "rb") as f:
        return pickle.load(f)


def _normalize_header(header: str) -> str:
    return header.strip().strip('"').lower()


def _index_of(headers: List[str], names: set[str]) -> int:
    for i, header in enumerate(headers):
        if header in names:
            return i
    return -1


def _parse_date_iso(date_str: Optional[str]) -> Optional[datetime]:
    if not date_str:
        return None
    try:
        return datetime.fromisoformat(date_str)
    except ValueError:
        pass
    try:
        return datetime.strptime(date_str, "%Y-%m-%d")
    except Exception:
        return None


def _load_latest_csv_row(commodity: str, context: Dict[str, Any]) -> Dict[str, Any]:
    csv_path = os.path.join(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")), f"{commodity}.csv")
    if not os.path.exists(csv_path):
        return {}

    with open(csv_path, "r", encoding="utf-8") as f:
        header = [_normalize_header(h) for h in f.readline().strip().split(",")]
        idx_state = _index_of(header, {"your_state", "state"})
        idx_district = _index_of(header, {"your_district", "district"})
        idx_market = _index_of(header, {"your_market", "market"})
        idx_variety = _index_of(header, {"your_variety", "variety"})
        idx_grade = _index_of(header, {"grade"})
        idx_min = _index_of(header, {"min_price", "min price", "min"})
        idx_max = _index_of(header, {"max_price", "max price", "max"})
        idx_code = _index_of(header, {"commodity_code", "commodity code"})
        idx_date = _index_of(header, {"arrival_date", "date", "arrival date"})

        best_row: Optional[Dict[str, Any]] = None
        best_score = -1

        for line in f:
            if not line.strip():
                continue
            parts = [p.strip().strip('"') for p in line.strip().split(",")]
            if len(parts) <= max(idx_state, idx_district, idx_market, idx_variety, idx_grade, idx_min, idx_max, idx_code, idx_date):
                continue

            state = parts[idx_state] if idx_state >= 0 else ""
            district = parts[idx_district] if idx_district >= 0 else ""
            market = parts[idx_market] if idx_market >= 0 else ""
            variety = parts[idx_variety] if idx_variety >= 0 else ""
            grade = parts[idx_grade] if idx_grade >= 0 else ""

            score = 0
            if context.get("state") and state.lower() == str(context.get("state")).lower():
                score += 20
            if context.get("district") and district.lower() == str(context.get("district")).lower():
                score += 10
            if context.get("market") and market.lower() == str(context.get("market")).lower():
                score += 6
            if context.get("variety") and variety.lower() == str(context.get("variety")).lower():
                score += 4
            if context.get("grade") and grade.lower() == str(context.get("grade")).lower():
                score += 2

            if score > best_score:
                best_score = score
                best_row = {
                    "min_price": float(parts[idx_min]) if idx_min >= 0 else 0.0,
                    "max_price": float(parts[idx_max]) if idx_max >= 0 else 0.0,
                    "commodity_code": float(parts[idx_code]) if idx_code >= 0 else 0.0,
                    "arrival_date": parts[idx_date] if idx_date >= 0 else "",
                }

        return best_row or {}


def _get_feature_names(model: Any) -> List[str]:
    if hasattr(model, "get_booster"):
        try:
            booster = model.get_booster()
            names = getattr(booster, "feature_names", None)
            if names:
                return list(names)
        except Exception:
            pass
    names = getattr(model, "feature_names_in_", None)
    if names is not None:
        return list(names)
    return []


def _set_one_hot_feature(features: Dict[str, float], prefix: str, value: Optional[str]):
    if not value:
        return
    feature_name = f"{prefix}_{value}"
    if feature_name in features:
        features[feature_name] = 1.0


def _build_sklearn_feature_rows(model: Any, commodity: str, context: Dict[str, Any], steps: int) -> List[List[float]]:
    feature_names = _get_feature_names(model)
    if not feature_names:
        return []

    base_features = {name: 0.0 for name in feature_names}
    row = _load_latest_csv_row(commodity, context)
    if "Min_Price" in base_features and row.get("min_price") is not None:
        base_features["Min_Price"] = float(row["min_price"])
    if "Max_Price" in base_features and row.get("max_price") is not None:
        base_features["Max_Price"] = float(row["max_price"])
    if "Commodity_Code" in base_features and row.get("commodity_code") is not None:
        base_features["Commodity_Code"] = float(row["commodity_code"])

    _set_one_hot_feature(base_features, "State", context.get("state"))
    _set_one_hot_feature(base_features, "District", context.get("district"))
    _set_one_hot_feature(base_features, "Market", context.get("market"))
    _set_one_hot_feature(base_features, "Variety", context.get("variety"))
    _set_one_hot_feature(base_features, "Grade", context.get("grade"))

    date_value = context.get("date") or context.get("dateISO")
    date_obj = _parse_date_iso(date_value)
    if not date_obj:
        date_obj = datetime.now()

    rows: List[List[float]] = []
    for step in range(steps):
        features = base_features.copy()
        step_date = date_obj + timedelta(days=step)
        date_feature = step_date.strftime("%d/%m/%Y")
        _set_one_hot_feature(features, "Arrival_Date", date_feature)
        rows.append([float(features[name]) for name in feature_names])

    return rows


def predict_series(model: Any, steps: int, context: Optional[Dict[str, Any]] = None) -> list[float]:
    # 1) pmdarima
    try:
        return list(map(float, model.predict(n_periods=steps)))
    except Exception:
        pass
    # 2) statsmodels SARIMAXResults
    try:
        fc = model.get_forecast(steps=steps)
        pm = getattr(fc, "predicted_mean", None)
        if pm is not None:
            return [float(x) for x in list(pm)]
    except Exception:
        pass
    # 3) statsmodels ARIMAResults
    try:
        return [float(x) for x in list(model.forecast(steps=steps))]
    except Exception:
        pass
    # 4) generic sklearn / XGBoost regressors
    try:
        rows = _build_sklearn_feature_rows(model, context.get("commodity", "onion") if context else "onion", context or {}, steps)
        if rows:
            return [float(x) for x in list(model.predict(rows))]
    except Exception:
        pass
    raise RuntimeError(
        "Unsupported model interface for automatic forecasting. "
        "The current backend only supports models with predict(n_periods=steps), "
        "statsmodels get_forecast, or statsmodels forecast interfaces. "
        "A scikit-learn/XGBoost regressor requires feature data; provide state, district, market, variety, grade, and date." 
    )


def create_app(model_path: str = None) -> Flask:
    app = Flask(__name__)
    CORS(app, resources={r"/*": {"origins": "*"}})

    # Load models for all supported commodities if present
    base = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    model_files = {
        "onion": os.path.abspath(model_path) if model_path else os.path.join(base, "onion.pkl"),
        "potato": os.path.join(base, "potato.pkl"),
        "wheat": os.path.join(base, "wheat.pkl"),
        "rice": os.path.join(base, "rice.pkl"),
    }
    models = {}
    for name, p in model_files.items():
        try:
            if os.path.exists(p):
                models[name] = load_model(p)
        except Exception:
            pass
    # Fallback: if some models missing, reuse onion model when available
    if "onion" in models:
        for k in model_files.keys():
            models.setdefault(k, models["onion"])
    app.config["MODELS"] = models
    app.config["MODEL_PATH"] = model_files.get("onion")
    app.config["PRICE_BOUNDS"] = {}

    @app.errorhandler(Exception)
    def handle_uncaught_exception(error: Exception) -> Any:
        response = jsonify({"error": str(error)})
        response.status_code = 500
        return response

    def compute_price_bounds(commodity: str):
        commodity = commodity.lower()
        if commodity in app.config["PRICE_BOUNDS"]:
            return app.config["PRICE_BOUNDS"][commodity]
        csv_path = os.path.join(base, f"{commodity}.csv")
        bounds = {"min": None, "max": None}
        if os.path.exists(csv_path):
            try:
                with open(csv_path, "r", encoding="utf-8") as f:
                    header = f.readline().strip().split(",")
                    # Normalize headers
                    lower = [h.strip().strip('"').lower() for h in header]
                    idx_min = None
                    idx_max = None
                    idx_modal = None
                    for i, h in enumerate(lower):
                        if h in ("min_price", "min price", "min"):
                            idx_min = i
                        if h in ("max_price", "max price", "max"):
                            idx_max = i
                        if h in ("modal_price", "modal price", "price"):
                            idx_modal = i
                    local_min = None
                    local_max = None
                    for line in f:
                        if not line.strip():
                            continue
                        parts = [p.strip().strip('"') for p in line.strip().split(",")]
                        vals = []
                        for idx in (idx_min, idx_modal, idx_max):
                            if idx is not None and idx < len(parts):
                                try:
                                    vals.append(float(parts[idx]))
                                except Exception:
                                    pass
                        if not vals:
                            continue
                        vmin = min(vals)
                        vmax = max(vals)
                        local_min = vmin if local_min is None else min(local_min, vmin)
                        local_max = vmax if local_max is None else max(local_max, vmax)
                    if local_min is not None and local_max is not None:
                        bounds = {"min": float(local_min), "max": float(local_max)}
            except Exception:
                pass
        # Reasonable fallbacks if CSV missing or unreadable
        if bounds["min"] is None or bounds["max"] is None:
            defaults = {
                "onion": {"min": 200.0, "max": 7000.0},
                "potato": {"min": 200.0, "max": 6000.0},
                "wheat": {"min": 1000.0, "max": 4000.0},
                "rice": {"min": 1500.0, "max": 6000.0},
            }
            bounds = defaults.get(commodity, {"min": 0.0, "max": 10000.0})
        app.config["PRICE_BOUNDS"][commodity] = bounds
        return bounds

    def read_meta(commodity: str, scope: str, state_filter: str = "", district_filter: str = ""):
        commodity = commodity.lower()
        csv_path = os.path.join(base, f"{commodity}.csv")
        items: Dict[str, int] = {}
        if not os.path.exists(csv_path):
            return []
        try:
            with open(csv_path, "r", encoding="utf-8") as f:
                header = f.readline().strip().split(",")
                lower = [h.strip().strip('"').lower() for h in header]
                def idx_of(names):
                    for i, h in enumerate(lower):
                        if h in names:
                            return i
                    return -1
                i_state = idx_of({"your_state", "state"})
                i_district = idx_of({"your_district", "district"})
                i_market = idx_of({"your_market", "market"})
                i_variety = idx_of({"your_variety", "variety"})
                for line in f:
                    if not line.strip():
                        continue
                    parts = [p.strip().strip('"') for p in line.strip().split(",")]
                    state = parts[i_state] if 0 <= i_state < len(parts) else ""
                    district = parts[i_district] if 0 <= i_district < len(parts) else ""
                    market = parts[i_market] if 0 <= i_market < len(parts) else ""
                    variety = parts[i_variety] if 0 <= i_variety < len(parts) else ""
                    if state_filter and state.lower() != state_filter.lower():
                        continue
                    if district_filter and district.lower() != district_filter.lower():
                        continue
                    key = ""
                    if scope == "states":
                        key = state
                    elif scope == "districts":
                        key = district
                    elif scope == "markets":
                        key = market
                    else:
                        key = variety
                    if key:
                        items[key] = items.get(key, 0) + 1
        except Exception:
            return []
        return sorted(items.keys(), key=lambda x: x.lower())

    @app.get("/")
    def root() -> Any:
        return jsonify({"status": "ok", "model_path": app.config["MODEL_PATH"]})

    @app.post("/predict")
    def predict() -> Any:
        body: Dict[str, Any] = request.get_json(silent=True) or {}
        steps = int(body.get("steps", 7))
        # Optional context
        ctx = {k: body.get(k) for k in ["state", "district", "market", "variety", "grade", "dateISO"]}
        commodity = (body.get("commodity") or "Onion").lower()
        bounds = compute_price_bounds(commodity)
        model = app.config["MODELS"].get(commodity)
        if model is None:
            # Last resort fallback: raise error for client-side fallback
            raise RuntimeError("Model not loaded for commodity: " + commodity)
        series = predict_series(model, steps, {**ctx, "commodity": commodity})
        return jsonify({
            "commodity": commodity.capitalize(),
            "steps": steps,
            "predictions": series,
            "priceBounds": bounds,
            "context": ctx,
        })

    @app.get("/meta")
    def meta() -> Any:
        commodity = (request.args.get("commodity") or "onion").lower()
        scope = (request.args.get("scope") or "states").lower()
        state_filter = request.args.get("state") or ""
        district_filter = request.args.get("district") or ""
        items = read_meta(commodity, scope, state_filter, district_filter)
        return jsonify({"commodity": commodity, "scope": scope, "items": items})

    return app


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8000))
    app = create_app()
    app.run(host="127.0.0.1", port=port, debug=True)


