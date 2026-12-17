"""Quantized MiniLM + mean pooling. Persist the five policy vectors and finite query vocabulary."""

import hashlib
import json
import urllib.request
from functools import lru_cache
from pathlib import Path

from .core import POLICY, REQUIRED

ASSET = Path(__file__).with_name("vectors.json")
BASE = "https://huggingface.co/Xenova/all-MiniLM-L6-v2/resolve/751bff37182d3f1213fa05d7196b954e230abad9/"
FILES = {
    "onnx/model_quantized.onnx": "afdb6f1a0e45b715d0bb9b11772f032c399babd23bfc31fed1c170afc848bdb1",
    "tokenizer.json": "da0e79933b9ed51798a3ae27893d3c5fa4a201126cef75586296df9b4d2c62a0",
}


class Encoder:
    def __init__(self):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        folder = Path("models")
        folder.mkdir(exist_ok=True)
        for name, checksum in FILES.items():
            file = folder / ("model.onnx" if name.endswith("onnx") else name)
            if not file.exists():
                urllib.request.urlretrieve(BASE + name, file)
            if hashlib.sha256(file.read_bytes()).hexdigest() != checksum:
                raise RuntimeError(f"Invalid hash for {file}")
        self.tok = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self.tok.enable_padding()
        self.tok.enable_truncation(max_length=256)
        self.model = ort.InferenceSession(
            str(folder / "model.onnx"), providers=["CPUExecutionProvider"]
        )

    def encode(self, texts):
        import numpy as np

        batch = self.tok.encode_batch(texts)
        ids = np.asarray([b.ids for b in batch], dtype=np.int64)
        mask = np.asarray([b.attention_mask for b in batch], dtype=np.int64)
        data = {
            "input_ids": ids,
            "attention_mask": mask,
            "token_type_ids": np.zeros_like(ids),
        }
        last = self.model.run(
            None, {v.name: data[v.name] for v in self.model.get_inputs()}
        )[0]
        matrix = (last * mask[:, :, None]).sum(axis=1) / mask.sum(axis=1, keepdims=True)
        return (matrix / np.linalg.norm(matrix, axis=1, keepdims=True)).astype(
            "float32"
        )


def digest():
    return hashlib.sha256(json.dumps(POLICY, sort_keys=True).encode()).hexdigest()


def build():
    queries = {
        code: code.replace("_", " ").lower()
        for code in [*REQUIRED, "DUPLICATE_TRANSACTION_ID", "CLEAN"]
    }
    labels = {**POLICY, **queries}
    vectors = Encoder().encode(list(labels.values()))
    ASSET.write_text(
        json.dumps(
            dict(policy_hash=digest(), vectors=dict(zip(labels, vectors.tolist()))),
            separators=(",", ":"),
        )
    )


@lru_cache
def index():
    import faiss
    import numpy as np

    bundle = json.loads(ASSET.read_text())
    if bundle["policy_hash"] != digest():
        raise RuntimeError("Rebuild policy vectors with python -m backend.search")
    vec = bundle["vectors"]
    db = faiss.IndexFlatIP(384)
    db.add(np.array([vec[k] for k in POLICY], dtype="float32"))
    return db, vec


def top3(query):
    return [list(POLICY)[i] for i in index()[0].search(query.reshape(1, -1), 3)[1][0]]


def search(codes):
    import numpy as np

    vec = index()[1]
    return top3(np.mean([vec[k] for k in codes or ["CLEAN"]], axis=0, dtype="float32"))


if __name__ == "__main__":
    build()
