"""Back-compat shim - real implementation is embed_rag.py."""
from app.engine.nodes.embed_rag import run_embed_rag as run_embed_rag_sim
from app.engine.nodes.embed_rag import run_embed_rag

__all__ = ["run_embed_rag_sim", "run_embed_rag"]
