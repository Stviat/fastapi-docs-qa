"""CPU index for fixed, public corpus. Cache embeddings, never conversation data."""

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
MODELS = Path(os.getenv("RAG_MODELS") or ROOT / "models").expanduser().resolve()
CACHE = Path(os.getenv("RAG_CACHE") or ROOT / "state" / "adaptive-index").expanduser().resolve()
ENDPOINT = "https://api.deepseek.com/chat/completions"
MODEL = "deepseek-flash"
MANIFEST = "f55be76fb21043924096e58adbcf3380ad45959f21afb64bd1b1cabc56208647"
SOURCE = "2fa81fc17dda8c0aa880aabe2ed7c23076a042c09844c7bc60f3bd600d0dbb94"


def sha(data):
    return hashlib.sha256(data).hexdigest()


_segment = r"(?:[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*|\{[A-Za-z_][A-Za-z0-9_]*(?::[A-Za-z]+)?\})"
_path = re.compile(
    r"(?<![A-Za-z0-9_/.:<])/(?:" + _segment + r"/)*" + _segment + r"/?(?![a-zA-Z0-9_/{}-])"
)


def common_paths(retrieve, catalog):
    """Keep all original chunks. Add up to two exact joint matches for path comparisons."""
    matches = []
    for chunk in catalog:
        literals = _path.findall(chunk["text"])
        if len(set(literals)) >= 2:
            matches.append((set(literals), literals, chunk))

    def find(question):
        result = list(retrieve(question))
        wanted = set(_path.findall(question))
        if not 2 <= len(wanted) <= 4:
            return result
        present = {item["chunk_id"] for item in result}
        candidates = [
            (sum(parts.count(k) for k in wanted), item)
            for paths, parts, item in matches
            if wanted.issubset(paths)
        ]
        if not candidates or any(c["chunk_id"] in present for _, c in candidates):
            return result
        candidates.sort(key=lambda pair: (-pair[0], pair[1]["doc_id"], pair[1]["char_start"]))
        for _, item in candidates[:2]:
            result.append(
                dict(
                    item,
                    rank=len(result) + 1,
                    retrieval_origin="literal_paths",
                    similarity_score=None,
                    retrieval_score=None,
                )
            )
        return result

    return find


def build_index():
    os.environ.update(
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        HF_HUB_DISABLE_TELEMETRY="1",
        TOKENIZERS_PARALLELISM="false",
    )
    if sha((ROOT / "vendor/runner.py").read_bytes()) != SOURCE:
        raise ValueError("检索程序版本已改变，需重新核对配置。")
    if not (MODELS / "embedding").is_dir():
        raise FileNotFoundError("请先运行 setup.cmd 或 python prepare_models.py 安装检索模型。")
    from vendor import runner

    corpus, signature = runner.read_corpus(ROOT / "corpus")
    if signature != MANIFEST:
        raise ValueError("公开资料指纹不匹配。")
    config = json.loads((ROOT / "backend/pipeline_config.json").read_text(encoding="utf8"))
    config.update(
        retrieval_only=True,
        corpus_manifest_sha256=signature,
        embedding_model=str(MODELS / "embedding"),
    )
    config["rerank_settings"]["model"] = str(MODELS / "reranker")
    if (config["device"], config["candidate_k"], config["k"], config["neighbor_radius"]) != (
        "cpu",
        20,
        5,
        1,
    ):
        raise ValueError("公开版检索配置已变化，请复核索引参数。")
    CACHE.mkdir(exist_ok=True, parents=True)
    from importlib.metadata import version

    import langchain_huggingface as hf
    import numpy as np

    version_hash = hashlib.sha256()
    for f in sorted((MODELS / "embedding").rglob("*")):
        if (
            f.is_file()
            and ".cache" not in f.parts
            and f.suffix in (".json", ".safetensors", ".txt", ".bin")
        ):
            version_hash.update(str(f.relative_to(MODELS / "embedding")).encode())
            version_hash.update(f.read_bytes())
    meta = [
        signature,
        SOURCE,
        version_hash.hexdigest(),
        config["retrieval_text_mode"],
        [
            version(n)
            for n in ["torch", "sentence-transformers", "langchain-huggingface", "transformers"]
        ],
    ]
    cache_hits = []

    class PublicEmbeddings(hf.HuggingFaceEmbeddings):
        def embed_documents(self, texts):
            # Cache the fixed catalogue only. Never keep queries, generated text or keys.
            if len(texts) != 1167:
                return super().embed_documents(texts)
            tag = sha(json.dumps([meta, texts], ensure_ascii=False).encode())
            path = CACHE / (tag + ".npz")
            if path.is_file():
                try:
                    with np.load(path, allow_pickle=False) as z:
                        a = z["vectors"]
                        if (
                            a.shape == (len(texts), 512)
                            and a.dtype == np.float32
                            and np.isfinite(a).all()
                            and str(z["digest"]) == sha(a.tobytes())
                            and str(z["tag"]) == tag
                        ):
                            cache_hits.append(True)
                            return a.tolist()
                except Exception:
                    pass
            a = np.asarray(super().embed_documents(texts), dtype=np.float32)
            if a.shape != (len(texts), 512) or not np.isfinite(a).all():
                raise ValueError("嵌入向量形状异常")
            with tempfile.TemporaryDirectory(dir=CACHE) as scratch:
                tmp = Path(scratch) / "vectors.npz"
                np.savez(tmp, vectors=a, tag=tag, digest=sha(a.tobytes()))
                os.replace(tmp, path)
            cache_hits.append(False)
            return a.tolist()

    # native_pipeline imports its embedding class when constructing the index.
    # The override is scoped to setup in this standalone process.
    with patch.object(hf, "HuggingFaceEmbeddings", PublicEmbeddings):
        active = dict(config, retriever="rrf")
        with tempfile.TemporaryDirectory(dir=CACHE) as tmp:
            find, _, info = runner.native_pipeline(corpus, active, Path(tmp))
            catalog = runner.jsonl(Path(tmp) / "chunks.jsonl")
    if info["chunk_count"] != 1167:
        raise ValueError("切块数异常")
    return runner, find, catalog, any(cache_hits), config["rerank_settings"]
