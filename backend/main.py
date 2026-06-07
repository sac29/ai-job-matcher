import os
import json
import hashlib
import logging
import asyncio
from typing import AsyncGenerator, Optional
from fastapi import FastAPI, UploadFile, File, Form, Depends, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
import sentry_sdk
from sentry_sdk.integrations.fastapi import FastApiIntegration


from backend.config import settings
from backend.database import engine, Base, get_db, init_vector_extension
from backend.models import Job, Resume, JobMatch
from backend.embeddings import init_embeddings, get_embedding
from backend.matcher import extract_text_from_pdf, extract_text_from_docx, get_top_vector_matches, evaluate_job_match, is_likely_resume, extract_resume_skills, get_all_job_skills
from backend.cache import (
    get_redis_client, close_redis, get_cached_results, cache_results,
    check_semantic_cache, get_cached_matches_from_db, get_cached_job_match,
    cache_job_match
)

# Configure logging
logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

# Initialize Sentry
if settings.SENTRY_DSN:
    sentry_sdk.init(
        dsn=settings.SENTRY_DSN,
        integrations=[FastApiIntegration()],
        traces_sample_rate=1.0,
        environment=settings.ENVIRONMENT
    )
    logger.info("Sentry initialized successfully.")
else:
    logger.warning("SENTRY_DSN not provided. Sentry integration is disabled.")

# Define FastAPI Lifespan


async def lifespan(app: FastAPI):
    # Startup actions
    logger.info("Starting up Smart Job Matcher Backend...")

    # 1. Initialize embeddings model
    init_embeddings()

    # 2. Init pgvector extension and create tables
    await init_vector_extension()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    logger.info("Database tables initialized.")

    # 3. Connect to Redis
    get_redis_client()

    # 4. Seed jobs from jobs.json
    await seed_jobs()

    yield

    # Shutdown actions
    logger.info("Shutting down Smart Job Matcher Backend...")
    await close_redis()
    await engine.dispose()

app = FastAPI(
    title="Smart Job Matcher API",
    description="Backend service matching resumes to job descriptions.",
    version="1.0.0",
    lifespan=lifespan
)

# CORS Configuration
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


async def seed_jobs():
    """Seeds the database with jobs from jobs.json if empty."""
    async with AsyncSession(engine) as session:
        try:
            # Check if jobs already exist
            stmt = select(Job).limit(1)
            result = await session.execute(stmt)
            if result.first() is not None:
                logger.info(
                    "Database already seeded with jobs. Skipping seeding.")
                return

            jobs_file_path = os.path.join(
                os.path.dirname(__file__), "jobs.json")
            if not os.path.exists(jobs_file_path):
                logger.error(
                    f"jobs.json not found at {jobs_file_path}. Cannot seed database.")
                return

            with open(jobs_file_path, "r") as f:
                data = json.load(f)
                jobs_list = data.get("jobs", [])

            logger.info(
                f"Seeding {len(jobs_list)} jobs into the database. Generating embeddings...")

            for index, job_data in enumerate(jobs_list):
                # Form description string to embed
                text_to_embed = f"{job_data['title']} at {job_data['company']}. Location: {job_data['location']}. Skills: {', '.join(job_data['skills_required'])}. Description: {job_data['description']}"
                embedding = get_embedding(text_to_embed)

                # Extract experience bounds
                exp_min = job_data.get("experience_min_years")
                exp_max = job_data.get("experience_max_years")

                # Handle salary
                salary = job_data.get("salary_range_inr_lpa") or job_data.get(
                    "salary_range_usd")

                db_job = Job(
                    id=job_data["id"],
                    title=job_data["title"],
                    company=job_data["company"],
                    location=job_data["location"],
                    remote=job_data["remote"],
                    experience_min_years=exp_min,
                    experience_max_years=exp_max,
                    salary_range=str(salary) if salary else None,
                    posted_date=job_data.get("posted_date"),
                    skills_required=job_data.get("skills_required", []),
                    description=job_data["description"],
                    apply_url=job_data.get("apply_url"),
                    embedding=embedding
                )
                session.add(db_job)

            await session.commit()
            logger.info("Database seeding completed successfully.")
        except Exception as e:
            logger.error(f"Error seeding jobs: {e}")
            await session.rollback()


@app.get("/api/health")
async def health_check():
    """Health check endpoint to verify database and Redis statuses."""
    db_healthy = True
    redis_healthy = True

    # Test DB
    try:
        async with AsyncSession(engine) as session:
            await session.execute(select(1))
    except Exception as e:
        logger.error(f"DB health check failed: {e}")
        db_healthy = False

    # Test Redis
    try:
        r = get_redis_client()
        await r.ping()
    except Exception as e:
        logger.error(f"Redis health check failed: {e}")
        redis_healthy = False

    status_code = status.HTTP_200_OK if db_healthy and redis_healthy else status.HTTP_503_SERVICE_UNAVAILABLE

    return StreamingResponse(
        content=iter([json.dumps({
            "status": "healthy" if db_healthy and redis_healthy else "unhealthy",
            "database": "connected" if db_healthy else "disconnected",
            "redis": "connected" if redis_healthy else "disconnected"
        })]),
        status_code=status_code,
        media_type="application/json"
    )


def format_sse(event: str, data: any) -> str:
    """Helper to format Server-Sent Event data blocks."""
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


@app.post("/api/match")
async def match_resume(
    file: Optional[UploadFile] = File(None),
    text: Optional[str] = Form(None),
    db: AsyncSession = Depends(get_db)
):
    """
    Main endpoint for matching resumes.
    Streams progress updates and top 5 job matches using Server-Sent Events (SSE).
    """
    # Verify input exists
    if not file and not text:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please provide a resume PDF file upload or paste its text."
        )

    uploaded_pdf_bytes: Optional[bytes] = None
    submitted_text = text.strip() if text else ""

    if file:
        filename = file.filename or ""
        uploaded_pdf_bytes = await file.read()
        if not uploaded_pdf_bytes:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Uploaded PDF file is empty."
            )

    # Begin Sentry Transaction for Performance Tracking
    transaction = sentry_sdk.start_transaction(
        op="match_resume", name="Resume Matching Session")
    sentry_sdk.set_tag("handler", "match_resume")

    async def sse_generator() -> AsyncGenerator[str, None]:
        nonlocal transaction
        try:
            # 1. Parse Resume Text
            yield format_sse("status", {"message": "Extracting resume text..."})
            resume_content = ""

            if uploaded_pdf_bytes is not None:
                if filename.lower().endswith(".pdf"):
                    resume_content = extract_text_from_pdf(uploaded_pdf_bytes)
                else:
                    resume_content = extract_text_from_docx(uploaded_pdf_bytes)
            else:
                resume_content = submitted_text

            # Validate that the uploaded PDF looks like a resume
            if not is_likely_resume(resume_content):
                yield format_sse("error", {"message": "Uploaded document does not appear to be a resume. Please provide a valid resume PDF or text."})
                return

            # Ensure at least one skill matches any job in the database
            resume_skills = extract_resume_skills(resume_content)
            all_job_skills = await get_all_job_skills(db)
            if not resume_skills.intersection(all_job_skills):
                yield format_sse("error", {"message": "No matching skills found between the resume and any job listings. No jobs can be suggested."})
                return

            if not resume_content:
                yield format_sse("error", {"message": "Resume text is empty or could not be parsed."})
                return

            # 2. Compute Resume SHA-256 Hash
            resume_hash = hashlib.sha256(
                resume_content.encode("utf-8")).hexdigest()
            sentry_sdk.set_tag("resume_hash", resume_hash)
            yield format_sse("status", {"message": f"Resume parsed (Hash: {resume_hash[:8]}). checking caches..."})

            # 3. Check Exact Cache in Redis
            cached_results = await get_cached_results(resume_hash)
            if cached_results:
                yield format_sse("status", {"message": "Exact match found in cache! Retrieving results..."})

                # Fetch full jobs from DB to merge metadata
                for index, match in enumerate(cached_results):
                    job_id = match["job_id"]
                    stmt = select(Job).filter(Job.id == job_id)
                    result = await db.execute(stmt)
                    job = result.scalars().first()

                    if job:
                        payload = {
                            "job_id": job.id,
                            "title": job.title,
                            "company": job.company,
                            "location": job.location,
                            "remote": job.remote,
                            "salary_range": job.salary_range,
                            "skills_required": job.skills_required,
                            "apply_url": job.apply_url,
                            "match_score": match["match_score"],
                            "reasoning": match["reasoning"],
                            "highlighted_bullet": match["highlighted_bullet"]
                        }
                        # Stream with slight delay for realistic visual rendering flow
                        await asyncio.sleep(0.1)
                        yield format_sse("match", payload)

                yield format_sse("status", {"message": "All matches loaded from cache!"})
                yield format_sse("complete", {})
                transaction.finish()
                return

            # 4. Generate Resume Embedding (Used for Semantic caching & Vector search)
            yield format_sse("status", {"message": "Generating resume vector embedding..."})
            resume_embedding = get_embedding(resume_content)

            # 5. Check Semantic Cache
            # Check if any previously stored resume is semantically similar (> 0.96)
            similar_hash = await check_semantic_cache(db, resume_embedding, similarity_threshold=0.96)
            if similar_hash:
                yield format_sse("status", {"message": "Semantically similar resume found! Loading matches..."})
                cached_db_matches = await get_cached_matches_from_db(db, similar_hash)

                if cached_db_matches:
                    # Save these matches to cache under the new hash
                    await cache_results(resume_hash, cached_db_matches)

                    # Store matches under the new hash in DB as well to keep them linked
                    for match in cached_db_matches:
                        db_match = JobMatch(
                            resume_hash=resume_hash,
                            job_id=match["job_id"],
                            match_score=match["match_score"],
                            reasoning=match["reasoning"],
                            highlighted_bullet=match["highlighted_bullet"]
                        )
                        db.add(db_match)
                    await db.commit()

                    # Stream matches to frontend
                    for match in cached_db_matches:
                        stmt = select(Job).filter(Job.id == match["job_id"])
                        result = await db.execute(stmt)
                        job = result.scalars().first()
                        if job:
                            payload = {
                                "job_id": job.id,
                                "title": job.title,
                                "company": job.company,
                                "location": job.location,
                                "remote": job.remote,
                                "salary_range": job.salary_range,
                                "skills_required": job.skills_required,
                                "apply_url": job.apply_url,
                                "match_score": match["match_score"],
                                "reasoning": match["reasoning"],
                                "highlighted_bullet": match["highlighted_bullet"]
                            }
                            await asyncio.sleep(0.1)
                            yield format_sse("match", payload)

                    yield format_sse("status", {"message": "All matches loaded from semantic cache!"})
                    yield format_sse("complete", {})
                    transaction.finish()
                    return

            # Cache miss! Add new resume entry to PostgreSQL DB
            db_resume = Resume(
                resume_hash=resume_hash,
                parsed_text=resume_content,
                embedding=resume_embedding
            )
            db.add(db_resume)
            await db.commit()

            # 6. Retrieve Top 5 Job Candidates using pgvector
            yield format_sse("status", {"message": "Querying vector database for top candidates..."})
            vector_matches = await get_top_vector_matches(db, resume_embedding, limit=5)

            if not vector_matches:
                yield format_sse("error", {"message": "No job descriptions found in database to match against."})
                return

            yield format_sse("status", {"message": f"Found {len(vector_matches)} candidates. Evaluating with AI..."})

            evaluated_matches = []

            # 7. Evaluate each of the top 5 matches
            for index, (job, similarity) in enumerate(vector_matches):
                yield format_sse("status", {"message": f"Evaluating Match {index+1}/5: {job.title} at {job.company}..."})

                # Check granular Redis evaluation cache first
                cached_eval = await get_cached_job_match(resume_hash, job.id)
                if cached_eval:
                    eval_res = cached_eval
                    logger.info(f"Granular Redis cache hit for job: {job.id}")
                else:
                    # Call LLM via ChatGroq (or fallback)
                    eval_obj = await evaluate_job_match(resume_content, job, similarity)
                    eval_res = {
                        "match_score": eval_obj.match_score,
                        "reasoning": eval_obj.reasoning,
                        "highlighted_bullet": eval_obj.highlighted_bullet
                    }
                    # Cache in Redis
                    await cache_job_match(resume_hash, job.id, eval_res)

                # Persist match in PostgreSQL DB
                db_match = JobMatch(
                    resume_hash=resume_hash,
                    job_id=job.id,
                    match_score=eval_res["match_score"],
                    reasoning=eval_res["reasoning"],
                    highlighted_bullet=eval_res["highlighted_bullet"]
                )
                db.add(db_match)

                # Compile payload and stream it
                payload = {
                    "job_id": job.id,
                    "title": job.title,
                    "company": job.company,
                    "location": job.location,
                    "remote": job.remote,
                    "salary_range": job.salary_range,
                    "skills_required": job.skills_required,
                    "apply_url": job.apply_url,
                    **eval_res
                }

                yield format_sse("match", payload)
                evaluated_matches.append({
                    "job_id": job.id,
                    "match_score": eval_res["match_score"],
                    "reasoning": eval_res["reasoning"],
                    "highlighted_bullet": eval_res["highlighted_bullet"]
                })

            await db.commit()

            # 8. Cache the sorted list of matching IDs and scores in Redis
            # Sort by match score descending before caching
            evaluated_matches.sort(
                key=lambda x: x["match_score"], reverse=True)
            await cache_results(resume_hash, evaluated_matches)

            yield format_sse("status", {"message": "Matching complete!"})
            yield format_sse("complete", {})
            transaction.finish()

        except Exception as e:
            logger.error(f"Uncaught error in SSE stream: {e}", exc_info=True)
            sentry_sdk.capture_exception(e)
            yield format_sse("error", {"message": f"An error occurred during matching: {str(e)}"})
            if transaction:
                transaction.set_status("internal_error")
                transaction.finish()

    return StreamingResponse(sse_generator(), media_type="text/event-stream")
