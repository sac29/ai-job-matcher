import json
import logging
from typing import Optional, List, Dict, Any
import redis.asyncio as redis
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from backend.config import settings
from backend.models import Resume, JobMatch

logger = logging.getLogger(__name__)

# Async Redis client
redis_client: Optional[redis.Redis] = None


def get_redis_client() -> redis.Redis:
    """Gets or initializes the global async Redis client."""
    global redis_client
    if redis_client is None:
        try:
            redis_client = redis.from_url(
                settings.REDIS_URL,
                encoding="utf-8",
                decode_responses=True
            )
            logger.info("Connected to Redis successfully.")
        except Exception as e:
            logger.error(f"Failed to connect to Redis: {e}")
            raise
    return redis_client


async def close_redis():
    """Closes the Redis client connection."""
    global redis_client
    if redis_client is not None:
        await redis_client.close()
        redis_client = None
        logger.info("Redis connection closed.")

# --- Exact & Granular Redis Caching ---


async def get_cached_job_match(resume_hash: str, job_id: str) -> Optional[Dict[str, Any]]:
    """Retrieves cached LLM evaluation for a single resume-job pair from Redis."""
    try:
        r = get_redis_client()
        key = f"match:eval:{resume_hash}:{job_id}"
        data = await r.get(key)
        if data:
            logger.debug(f"Redis cache HIT for evaluation: {key}")
            return json.loads(data)
    except Exception as e:
        logger.error(f"Error reading from Redis evaluation cache: {e}")
    return None


async def cache_job_match(resume_hash: str, job_id: str, evaluation: Dict[str, Any], expire: int = 86400):
    """Caches LLM evaluation for a single resume-job pair in Redis for 24 hours."""
    try:
        r = get_redis_client()
        key = f"match:eval:{resume_hash}:{job_id}"
        await r.set(key, json.dumps(evaluation), ex=expire)
        logger.debug(f"Cached evaluation in Redis: {key}")
    except Exception as e:
        logger.error(f"Error writing to Redis evaluation cache: {e}")


async def get_cached_results(resume_hash: str) -> Optional[List[Dict[str, Any]]]:
    """Retrieves cached top-5 matches for a specific resume hash from Redis."""
    try:
        r = get_redis_client()
        key = f"match:results:{resume_hash}"
        data = await r.get(key)
        if data:
            logger.info(f"Redis cache HIT for exact resume hash: {key}")
            return json.loads(data)
    except Exception as e:
        logger.error(f"Error reading from Redis results cache: {e}")
    return None


async def cache_results(resume_hash: str, results: List[Dict[str, Any]], expire: int = 86400):
    """Caches final ranked top-5 matching results for a resume in Redis."""
    try:
        r = get_redis_client()
        key = f"match:results:{resume_hash}"
        await r.set(key, json.dumps(results), ex=expire)
        logger.info(f"Cached matches in Redis: {key}")
    except Exception as e:
        logger.error(f"Error writing to Redis results cache: {e}")

# --- Semantic Caching ---


async def check_semantic_cache(
    db: AsyncSession,
    resume_embedding: List[float],
    similarity_threshold: float = 0.96
) -> Optional[str]:
    """
    Checks if a semantically similar resume has been processed in the past.
    Returns the resume_hash of the similar resume if found, else None.
    Uses pgvector similarity comparison on the resumes table.
    """
    try:
        # Cosine distance: 0 is identical, 2 is opposite.
        # Similarity = 1 - distance
        stmt = select(
            Resume.resume_hash,
            (1.0 - Resume.embedding.cosine_distance(resume_embedding)).label("similarity")
        ).order_by(
            Resume.embedding.cosine_distance(resume_embedding)
        ).limit(1)

        result = await db.execute(stmt)
        row = result.first()

        if row:
            similar_hash, similarity = row[0], float(row[1])
            if similarity >= similarity_threshold:
                logger.info(
                    f"Semantic Cache HIT! Similarity: {similarity:.4f} against resume {similar_hash}")
                return similar_hash
    except Exception as e:
        logger.error(f"Error checking semantic cache in PostgreSQL: {e}")
    return None


async def get_cached_matches_from_db(db: AsyncSession, resume_hash: str) -> List[Dict[str, Any]]:
    """Retrieves matching jobs and evaluation scores from DB matches table."""
    try:
        # Get evaluations from DB
        stmt = select(JobMatch).filter(JobMatch.resume_hash == resume_hash)
        result = await db.execute(stmt)
        matches = result.scalars().all()

        # Format results to return to frontend
        results = []
        for m in matches:
            results.append({
                "job_id": m.job_id,
                "match_score": m.match_score,
                "reasoning": m.reasoning,
                "highlighted_bullet": m.highlighted_bullet
            })

        # Sort by match score descending
        results.sort(key=lambda x: x["match_score"], reverse=True)
        return results
    except Exception as e:
        logger.error(f"Error loading matches from DB: {e}")
        return []
