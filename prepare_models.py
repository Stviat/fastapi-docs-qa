"""Download only the two pinned retrieval models, never an answer LLM."""
from pathlib import Path
import json, os
os.environ['HF_HUB_DISABLE_XET']='1'
from huggingface_hub import snapshot_download

ROOT=Path(__file__).resolve().parent
MODELS={
    'embedding': ('BAAI/bge-small-zh-v1.5','7999e1d3359715c523056ef9478215996d62a620'),
    'reranker': ('cross-encoder/mmarco-mMiniLMv2-L12-H384-v1','1427fd652930e4ba29e8149678df786c240d8825'),
}
if __name__=='__main__':
    for name,(repo,revision) in MODELS.items():
        print('Preparing',repo,revision,flush=True)
        snapshot_download(repo,revision=revision,local_dir=ROOT/'models'/name,
            allow_patterns=['*.json','*.txt','*.safetensors','sentencepiece.bpe.model','README.md','1_Pooling/*'],max_workers=2)
    (ROOT/'models/manifest.json').write_text(json.dumps(MODELS,indent=2)+'\n',encoding='utf-8')
    print('Retrieval models ready.')
