import logging
from typing import List

logger = logging.getLogger(__name__)

_local_model = None

def init_embeddings():
    """Initializes the local SentenceTransformer embedding model."""
    global _local_model
    if _local_model is None:
        try:
            from sentence_transformers import SentenceTransformer
            # Load the pre-downloaded model
            _local_model = SentenceTransformer("all-MiniLM-L6-v2")
            logger.info("SentenceTransformer (all-MiniLM-L6-v2) initialized successfully.")
        except Exception as e:
            logger.error(f"Failed to load sentence-transformers model: {e}")
            raise

def get_embedding(text: str) -> List[float]:
    """Generates a 384-dimensional vector embedding for the given text."""
    if not text:
        return [0.0] * 384
        
    global _local_model
    if _local_model is None:
        init_embeddings()
        
    try:
        # Generate the embedding vector
        embedding = _local_model.encode(text, convert_to_numpy=True)
        return [float(val) for val in embedding]
    except Exception as e:
        logger.error(f"Error generating embedding: {e}")
        raise
