import re
import evaluate as hf_evaluate

compute_ = hf_evaluate.load("code_eval")


def pass_at_k(references, predictions, k=None):
    if isinstance(k, int):
        k = [k]
    return compute_.compute(references=references, predictions=predictions, k=k)[0]


_FENCE = re.compile(r"```(?:python|py)?[ \t]*\n(.*?)(?:```|\Z)", re.S)


def build_predictions_chat(resps, docs):
    out = []
    for resp, doc in zip(resps, docs):
        ep = doc["entry_point"]
        preds = []
        for r in resp:
            blocks = _FENCE.findall(r)
            code = next((b for b in blocks if f"def {ep}" in b), blocks[0] if blocks else r)
            if f"def {ep}" not in code:          # body-only answer: continue the original prompt
                code = doc["prompt"] + code
            preds.append(code)
        out.append(preds)
    return out
