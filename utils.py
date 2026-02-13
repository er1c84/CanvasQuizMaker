import math
import random
import re
import hashlib
from itertools import product
from typing import Any, Dict, Optional

# -----------------------
# Seeding / RNG helpers
# -----------------------

def make_rng(seed: str = "", question_id: str = "", variant_idx: int = 0) -> random.Random:
    """
    Creates a deterministic RNG based on (seed, question_id, variant_idx).
    - If seed is empty, it returns a non-deterministic RNG (system randomness).
    """
    if not seed:
        return random.Random()  # system-random seed

    payload = f"{seed}::{question_id}::{variant_idx}".encode("utf-8")
    digest = hashlib.sha256(payload).digest()
    seed_int = int.from_bytes(digest[:8], "big", signed=False)  # 64-bit seed
    return random.Random(seed_int)

# -----------------------
# Helpers
# -----------------------

def _to_number(v: Any):
    if isinstance(v, (int, float)):
        return v
    try:
        if isinstance(v, str):
            s = v.strip()
            try:
                return int(s, 0)  # supports 0x, 0b, 0o, and normal ints
            except Exception:
                pass
            return float(s)
    except Exception:
        return v

def _eval_expr(expr: str, context: Dict[str, Any]):
    """Evaluate an expression using context variables and math funcs.
    Returns (value, error_flag)
    """
    locals_ = {k: getattr(math, k) for k in dir(math) if not k.startswith("__")}
    for k, v in context.items():
        locals_[k] = _to_number(v)

    safe_builtins = {
        "int": int,
        "float": float,
        "str": str,
        "bin": bin,
        "hex": hex,
        "oct": oct,
        "round": round,
        "abs": abs,
        "pow": pow,
        "sum": sum,
        "min": min,
        "max": max,
        "len": len,
        "sorted": sorted,
        "range": range,
        "list": list,
        "tuple": tuple,
        "dict": dict,
    }
    locals_.update(safe_builtins)

    def select(key, mapping, default=None):
        if mapping is None:
            return default
        if isinstance(mapping, dict):
            return mapping.get(key, default)
        try:
            for k, v in mapping:
                if k == key:
                    return v
        except Exception:
            pass
        return default

    locals_["select"] = select
    locals_["case"] = select

    try:
        val = eval(expr, {"__builtins__": {}}, locals_)
        return val, False
    except Exception:
        return "<err>", True

# -----------------------
# Generation
# -----------------------

def generate_value(
    var_name: str,
    var_def: Dict[str, Any],
    current: Dict[str, Any],
    rng: Optional[random.Random] = None,
) -> Any:
    """Generate a single variable value based on its rule."""
    rng = rng or random
    t = var_def.get("rule_data", {}).get("type", "custom")

    try:
        if t == "random_number":
            mn = int(var_def["rule_data"].get("min", 1))
            mx = int(var_def["rule_data"].get("max", 10))
            step = int(var_def["rule_data"].get("step", 1))

            if step <= 1:
                return rng.randint(mn, mx)

            choices = list(range(mn, mx + 1, step))
            return rng.choice(choices) if choices else rng.randint(mn, mx)

        if t == "random_choice":
            choices = var_def["rule_data"].get("choices", [])
            return rng.choice(choices) if choices else ""

        if t == "math_expression":
            expr = var_def["rule_data"].get("expression", "")
            val, err = _eval_expr(expr, current)
            if err:
                return "<err>"
            return val

        if t == "custom":
            desc = var_def.get("rule_data", {}).get("description", "")
            if "{{" in desc and "}}" in desc:
                rendered = render_with_sample(desc, current)
                return rendered
            val, err = _eval_expr(desc, current)
            if not err:
                return val
            return desc

        return var_def.get("rule_data", {}).get("description", "")

    except Exception:
        return "<err>"

def generate_sample(variables: Dict[str, Any], rng: Optional[random.Random] = None) -> Dict[str, Any]:
    """Attempt to generate a consistent sample for all variables."""
    sample: Dict[str, Any] = {}
    for _ in range(5):
        for name, vdef in variables.items():
            if name in sample:
                continue
            val = generate_value(name, vdef, sample, rng=rng)
            if val == "<err>":
                continue
            sample[name] = val

    for name in variables:
        sample.setdefault(name, "?")
    return sample

def generate_all_combinations(
    variables: Dict[str, Any],
    seed: str = "",
    question_id: str = "",
) -> list:
    """
    Generate all possible combinations for random_choice vars.
    For non-choice vars, we still generate deterministically (if seed provided),
    using a per-combo variant index.
    """
    choice_vars = {}
    other_vars = {}

    for name, vdef in variables.items():
        if vdef.get("rule_data", {}).get("type") == "random_choice":
            choice_vars[name] = vdef.get("rule_data", {}).get("choices", [])
        else:
            other_vars[name] = vdef

    if not choice_vars:
        rng = make_rng(seed, question_id, 0)
        return [generate_sample(variables, rng=rng)]

    choice_names = list(choice_vars.keys())
    choice_lists = [choice_vars[name] for name in choice_names]

    all_samples = []
    combo_idx = 0
    for combo in product(*choice_lists):
        rng = make_rng(seed, question_id, combo_idx)
        combo_idx += 1

        sample = {}
        for i, name in enumerate(choice_names):
            sample[name] = combo[i]

        for name, vdef in other_vars.items():
            val = generate_value(name, vdef, sample, rng=rng)
            sample[name] = val if val != "<err>" else "?"

        all_samples.append(sample)

    return all_samples

# -----------------------
# Rendering
# -----------------------

def format_text(text: str) -> str:
    if not text:
        return text

    text = re.sub(r"~~([^~]+)~~", r"<s>\1</s>", text)
    text = re.sub(r"==([^=]+)==", r"<mark>\1</mark>", text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"__([^_]+)__", r"<strong>\1</strong>", text)
    text = re.sub(r"(?<!\*)\*(?!\*)([^*]+?)\*(?!\*)", r"<em>\1</em>", text)
    text = re.sub(r"(?<!_)_(?!_)([^_]+?)_(?!_)", r"<em>\1</em>", text)
    return text

def render_with_sample(text: str, sample: Dict[str, Any]) -> str:
    def repl(m):
        token = m.group(1).strip()
        if token in sample:
            return str(sample[token])
        val, err = _eval_expr(token, sample)
        if err:
            return f"{{{{{token}}}}}"
        return str(val)

    rendered = re.sub(r"\{\{(.*?)\}\}", repl, text)
    return format_text(rendered)

def evaluate_expression(expr: str, sample: Dict[str, Any]) -> str:
    if not expr:
        return ""
    if "{{" in expr and "}}" in expr:
        return render_with_sample(expr, sample)

    val, err = _eval_expr(expr, sample)
    if err:
        return expr
    return str(val)
